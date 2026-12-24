"""
Alerts on a person's own devices (Layer 8): standard Web Push, with no provider account and no cost.

A browser that is allowed to notify gives us an address at its maker's push service. We encrypt a short
message for that browser alone (RFC 8291) and sign the request (RFC 8292), so the service in between can
read neither. The text names the kind of brief and the asset, never what somebody typed: it shows on a
locked phone, and one demo visitor must not be able to write on another's screen.

The signing key is made from APP_SECRET_KEY, so there is no second secret to keep the same on Lambda and
the worker. If that secret changes, each device subscribes again the next time Kairos is opened.
"""

import asyncio
import base64
import hashlib
import json
import os
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import jwt
import structlog
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from api.cognito import AuthApiError
from api.config import Settings
from api.services import tenant
from api.services.event_bus import EventBusService, governor_exempt
from api.services.http import shared_client
from api.services.timeline import as_utc

log = structlog.get_logger(__name__)

# shortcut: every device in one hash, read whole for each alert. Fine for some thousand devices; past
# that, keep one hash per person.
_DEVICES = "kairos:push:devices"
_MAX_DEVICES = 5000
# Past these a person's oldest browser makes room. The demo is one login shared by every visitor.
_PER_PERSON, _PER_DEMO = 20, 300
# Alerts of the demo account in an hour, permits included: any visitor can make a permit, and each one rings
# every visitor's device. Far above what a room of judges makes, and it stops a script.
_DEMO_ALERTS_PER_HOUR = 60
# What one demo visitor may use of it. Past that their briefs still arrive and ring nobody.
DEMO_ALERTS_PER_SIGN_IN = 10
_ACCOUNT_READ_FOR = 600  # how long a person's role and site are kept before the sign-in store is asked again
_ACCOUNT_TIMEOUT = 1  # well inside _ALERT_BUDGET_S: past it, the alert goes out by what the device was saved with
# Threads of their own: a sign-in store that hangs holds each one for many seconds, and the tables share the usual ones.
_LOOKUPS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="push-account")
_STALE_AFTER = 30 * 86400  # every visit renews a device, so one this old has stopped using Kairos
_TIMEOUT = 5
_ALERT_BUDGET_S = 3  # a push service that does not answer must not hold up the brief, or the event that made it
_CURVE = ec.SECP256R1()
_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551

# The only addresses the server will call. A browser names its own, so anything else is somebody asking
# our server to make a request for them.
_PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
_PUSH_SUFFIXES = (".notify.windows.com", ".push.apple.com")

_KINDS = {
    "ptw_generated": "Permit to work",
    "alarm_acknowledged": "Alarm",
    "shift_handover": "Shift handover",
    "recurring_failure_detected": "Repeat failure",
    "equipment_tag_out": "Equipment tag-out",
    "inspection_complete": "Inspection",
}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hkdf(salt: bytes | None, secret: bytes, info: bytes, length: int) -> bytes:
    return HKDF(hashes.SHA256(), length, salt, info).derive(secret)


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def _signing_key(settings: Settings) -> ec.EllipticCurvePrivateKey:
    seed = int.from_bytes(_hkdf(None, settings.APP_SECRET_KEY.encode(), b"kairos web push", 48))
    return ec.derive_private_key(seed % (_ORDER - 1) + 1, _CURVE)


def public_key(settings: Settings) -> str:
    """What a browser needs to subscribe: only messages signed with our key then reach it."""
    return _b64(_point(_signing_key(settings).public_key()))


def allowed_address(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    try:
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https" and port in (None, 443) and parts.username is None
        and (host in _PUSH_HOSTS or host.endswith(_PUSH_SUFFIXES))
    )


def valid_keys(p256dh: str, auth: str) -> bool:
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(_CURVE, _unb64(p256dh))
        return len(_unb64(auth)) == 16
    except ValueError:
        return False


def encrypt(message: bytes, p256dh: str, auth: str, *, salt: bytes | None = None,
            sender: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """`message` in one aes128gcm record only this browser can open. `salt` and `sender` are for the test."""
    salt = salt or os.urandom(16)
    sender = sender or ec.generate_private_key(_CURVE)
    theirs = _unb64(p256dh)
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(_CURVE, theirs))
    ours = _point(sender.public_key())
    secret = _hkdf(_unb64(auth), shared, b"WebPush: info\0" + theirs + ours, 32)
    key = _hkdf(salt, secret, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _hkdf(salt, secret, b"Content-Encoding: nonce\0", 12)
    header = salt + (4096).to_bytes(4) + bytes([len(ours)]) + ours
    return header + AESGCM(key).encrypt(nonce, message + b"\x02", None)


def _field(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()


async def save_device(redis, user: Mapping, endpoint: str, p256dh: str, auth: str) -> bool:
    """Remember this browser for the signed-in person. One entry per browser: whoever signs in on a shared
    tablet next takes it over. True when it is new to this person."""
    before = await redis.hget(_DEVICES, _field(endpoint))
    new = not before or json.loads(before)["user_id"] != user.get("user_id")
    if new:
        mine = sorted((d for d in await _devices(redis) if d["user_id"] == user.get("user_id", "")), key=lambda d: d["seen"])
        room = _PER_DEMO if tenant.is_demo_user(user) else _PER_PERSON
        if crowded := mine[:max(0, len(mine) - room + 1)]:
            await redis.hdel(_DEVICES, *[d["field"] for d in crowded])
        if not before and await redis.hlen(_DEVICES) >= _MAX_DEVICES:
            raise OverflowError
    await redis.hset(_DEVICES, _field(endpoint), json.dumps({
        "endpoint": endpoint, "p256dh": p256dh, "auth": auth, "seen": int(time.time()),
        "user_id": user.get("user_id", ""), "role": user.get("role", ""), "site_id": user.get("site_id") or "",
    }))
    await redis.delete(_account_key(user.get("user_id", "")))  # what is kept there may be older than this sign-in
    return new


async def forget_device(redis, endpoint: str) -> None:
    await redis.hdel(_DEVICES, _field(endpoint))


async def _devices(redis) -> list[dict[str, Any]]:
    cutoff = time.time() - _STALE_AFTER
    fresh, stale = [], []
    for field, raw in (await redis.hgetall(_DEVICES)).items():
        device = json.loads(raw)
        (fresh if device["seen"] > cutoff else stale).append(device | {"field": field})
    if stale:
        await redis.hdel(_DEVICES, *[d["field"] for d in stale])
    return fresh


async def send(redis, settings: Settings, devices: list[dict], message: dict[str, str], *, urgent: bool = False) -> int:
    """Deliver `message` ({title, body, url, tag}) to these devices. Never raises: an alert that cannot go
    out must not lose the brief it is about. Returns how many were taken by their push service."""
    key = _signing_key(settings)

    async def one(device: dict) -> bool:
        try:
            address = urlsplit(device["endpoint"])
            token = jwt.encode(
                {"aud": f"{address.scheme}://{address.netloc}", "exp": int(time.time()) + 12 * 3600,
                 "sub": next((o for o in settings.CORS_ORIGINS if o.startswith("https://")), "https://localhost")}, key, algorithm="ES256")
            response = await shared_client().post(
                device["endpoint"], timeout=_TIMEOUT, follow_redirects=False,
                content=encrypt(json.dumps(message).encode(), device["p256dh"], device["auth"]),
                headers={"Authorization": f"vapid t={token}, k={public_key(settings)}", "TTL": "14400",
                         "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                         "Urgency": "high" if urgent else "normal"})
            if response.status_code in (404, 410, 403):  # turned off in the browser, or made with an older key
                await redis.hdel(_DEVICES, device.get("field") or _field(device["endpoint"]))
            if response.status_code >= 400:
                log.warning("push.refused", status=response.status_code, service=address.hostname)
            return response.status_code < 300
        except Exception as exc:  # noqa: BLE001
            log.warning("push.failed", error=type(exc).__name__)
            return False

    return sum(await asyncio.gather(*(one(d) for d in devices)))


def _is_for(device: dict, recipient: str) -> bool:
    """A brief goes to one person, or to everyone at a site (`site-<id>`). The demo account works the
    showcase plant without being pinned to it."""
    if recipient == device["user_id"]:
        return True
    site = recipient.removeprefix("site-")
    return site != recipient and (
        device["site_id"] == site or (tenant.is_demo_user(device) and tenant.is_demo_site(site))
    )


async def note_visitor(redis, event_id: str, visitor: str) -> None:
    """Remember which demo sign-in an event came from, for the alert its brief may send."""
    await redis.set(f"kairos:push:visitor:{event_id}", visitor, ex=86400)


async def _demo_has_room(redis, event_id: str) -> bool:
    """Counts one alert for the demo account: first against the visitor who caused it, then against the hour they all share."""
    hour = f"kairos:push:demo_hour:{int(time.time() // 3600)}"
    windows = [(hour, _DEMO_ALERTS_PER_HOUR)]
    if visitor := await redis.get(f"kairos:push:visitor:{event_id}"):
        windows.insert(0, (f"{hour}:{visitor.decode() if isinstance(visitor, bytes) else visitor}", DEMO_ALERTS_PER_SIGN_IN))
    for key, limit in windows:
        count = await redis.incr(key)
        if count == 1:
            await redis.expire(key, 3600)
        if count > limit:
            return False
    return True


def _account_key(user_id: str) -> str:
    return f"kairos:push:account:{user_id}"


async def _account(redis, db, device: dict) -> dict | None:
    """The role and site this device's owner has now, or None when the account is gone or disabled. The device keeps
    what it was saved with, and that holds when the sign-in store does not answer: a permit must still ring."""
    key = _account_key(device["user_id"])
    try:
        if known := await redis.get(key):
            return json.loads(known)
        try:
            async with asyncio.timeout(_ACCOUNT_TIMEOUT):
                found = await asyncio.get_running_loop().run_in_executor(_LOOKUPS, db.auth.get_user_by_id, device["user_id"])
            meta = found.user.app_metadata
            now = {"role": meta.get("role") or "", "site_id": meta.get("site_id") or ""}
        except AuthApiError as exc:
            if exc.status != 401:
                raise
            now = None
        await redis.set(key, json.dumps(now), ex=_ACCOUNT_READ_FOR)
        return now
    except Exception as exc:  # noqa: BLE001
        log.warning("push.account_unread", error=type(exc).__name__)
        return {k: device[k] for k in ("role", "site_id")}


async def _up_to_date(redis, db, devices: list[dict]) -> list[dict]:
    """These devices with their owner's role and site of today. Those of a disabled account are forgotten."""
    owners = {d["user_id"]: d for d in devices}
    accounts = dict(zip(owners, await asyncio.gather(*(_account(redis, db, d) for d in owners.values())), strict=True))
    if gone := [d["field"] for d in devices if accounts[d["user_id"]] is None]:
        await redis.hdel(_DEVICES, *gone)
    return [d | accounts[d["user_id"]] for d in devices if accounts[d["user_id"]] is not None]


async def alert_brief(redis, settings: Settings, db, brief) -> int:
    """Tell the reader's devices that a brief is waiting, by the inbox's own rules: a routine one is held
    back outside normal plant state and past the hourly ceiling, a critical one or a permit never is."""
    if settings.KAIROS_PHASE < 3:  # briefs wait in the inbox and are not pushed (`BriefEngine._publish`)
        return 0
    sent_key = f"kairos:push:sent:{brief.brief_id}"
    try:
        async with asyncio.timeout(_ALERT_BUDGET_S):
            # For a site, everybody's: the site a device was saved with may no longer be its owner's.
            devices = [d for d in await _devices(redis)
                       if d["user_id"] == brief.recipient_user_id or brief.recipient_user_id.startswith("site-")]
            if not devices or await redis.exists(sent_key):
                return 0
            devices = [d for d in await _up_to_date(redis, db, devices) if _is_for(d, brief.recipient_user_id)]
            stored = await asyncio.to_thread(
                lambda: db.table("briefs").select("delivery_frozen").eq("brief_id", brief.brief_id).limit(1).execute()
            )
            if stored.data and stored.data[0].get("delivery_frozen"):  # held by an open deviation flag, which alerts on release
                return 0
            exempt = governor_exempt({"priority": brief.priority, "requires_countersignature": brief.requires_countersignature})
            bus = EventBusService(redis, settings)
            if not exempt:
                allowed = {}
                for user_id, site_id in {(d["user_id"], d["site_id"]) for d in devices}:
                    held = await bus.get_plant_state(site_id, db) in ("turnaround", "shutdown", "emergency")
                    allowed[user_id] = not held and (await bus.get_governor_state(user_id))["remaining_budget"] > 0
                devices = [d for d in devices if allowed[d["user_id"]]]
            # Delivery runs again after a retry; the alert goes out once. Marked only now, so a check that failed
            # above, or a brief that was held, does not use up its one alert.
            if not devices or not await redis.set(sent_key, "1", nx=True, ex=86400):
                return 0
            if any(tenant.is_demo_user(d) for d in devices) and not await _demo_has_room(redis, brief.trigger_event_id):
                devices = [d for d in devices if not tenant.is_demo_user(d)]
            if not exempt:
                for user_id in {d["user_id"] for d in devices}:
                    await bus.record_push_once(user_id, brief.brief_id)  # the inbox then does not count it again
            kind = _KINDS.get(brief.trigger_event_type, "Work order")
            return await send(redis, settings, devices, {
                "title": "Permit needs your signature" if brief.requires_countersignature
                else f"{kind}, {brief.priority}" if brief.priority in ("critical", "high") else kind,
                "body": f"A brief is ready for {brief.asset_id}." if brief.asset_id else "A brief is ready.",
                "url": f"/briefs/{brief.brief_id}", "tag": brief.brief_id,
            }, urgent=exempt)
    except Exception as exc:  # noqa: BLE001
        log.warning("push.brief_alert_failed", brief_id=brief.brief_id, error=type(exc).__name__)
        return 0


async def alert_released(redis, settings: Settings, db, asset_id: str, rows: list[dict[str, Any]]) -> None:
    """The alerts of briefs written while a deviation flag held the asset, newest first. A flag also holds the older
    ones, whose readers were told when they came. Never raises: the flag is already resolved."""
    try:
        async with asyncio.timeout(2 * _ALERT_BUDGET_S):
            flags = (await asyncio.to_thread(
                lambda: db.table("quarantine_items").select("submitted_at, reviewed_at")
                .eq("asset_id", asset_id).eq("input_type", "deviation_flag").neq("submitted_by", tenant.PIPELINE_SUBMITTER)
                .order("reviewed_at", desc=True).limit(50).execute()
            )).data or []
            # Only the hold that has just ended, back through the flags that overlapped: a brief of an earlier one rang then.
            since = None
            for raised, closed in ((as_utc(f["submitted_at"]), as_utc(f["reviewed_at"])) for f in flags if f.get("reviewed_at")):
                if since and closed < since:
                    break
                since = min(since or raised, raised)
            # A minute earlier: a flag raised while a brief was being written holds it before it could alert.
            for row in sorted(rows, key=lambda r: as_utc(r["created_at"]), reverse=True):
                if since and as_utc(row["created_at"]) >= since - timedelta(minutes=1):
                    await alert_brief(redis, settings, db, SimpleNamespace(**row))
    except Exception as exc:  # noqa: BLE001
        log.warning("push.release_alerts_cut_short", briefs=len(rows), error=type(exc).__name__)


async def alert_overdue(redis, settings: Settings, db, asset_ids: list[str | None]) -> int:
    """Tell the people reviews are escalated to that these have just passed their deadline. A row on a
    showcase asset is the demo account's, any other is the real plant's."""
    try:
        demo = sum(1 for a in asset_ids if tenant.is_demo_id(a))
        real = len(asset_ids) - demo
        devices = await _up_to_date(redis, db, await _devices(redis))
        sent = 0
        for count, group in (
            (real, [d for d in devices if d["role"] in ("reliability", "admin")]),
            (demo, [d for d in devices if tenant.is_demo_user(d)]),
        ):
            if count and group:
                sent += await send(redis, settings, group, {
                    "title": "Reviews overdue",
                    "body": "1 review has passed its deadline." if count == 1 else f"{count} reviews have passed their deadline.",
                    "url": "/governance/sla", "tag": "overdue-reviews",
                })
        return sent
    except Exception as exc:  # noqa: BLE001
        log.warning("push.overdue_alert_failed", error=type(exc).__name__)
        return 0
