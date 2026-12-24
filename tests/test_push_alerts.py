"""Alerts on a person's own devices: who gets one, what it says, and that only a push service is ever called."""

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import ValidationError

from api.cognito import AuthApiError
from api.config import Settings
from api.routers.alerts import Device
from api.services import push

P256DH = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
SETTINGS = Settings(APP_SECRET_KEY="s" * 32)


class FakeRedis:
    """The few commands alerts use, in memory."""

    def __init__(self):
        self.hashes, self.keys = {}, {}

    async def hget(self, name, field): return self.hashes.get(name, {}).get(field)
    async def hlen(self, name): return len(self.hashes.get(name, {}))
    async def hgetall(self, name): return dict(self.hashes.get(name, {}))
    async def hset(self, name, field, value): self.hashes.setdefault(name, {})[field] = value

    async def hdel(self, name, *fields):
        for f in fields:
            self.hashes.get(name, {}).pop(f, None)

    async def exists(self, *keys): return sum(k in self.keys for k in keys)
    async def get(self, key): return self.keys.get(key)
    async def expire(self, *_a): pass
    async def delete(self, key): self.keys.pop(key, None)

    async def incr(self, key):
        self.keys[key] = self.keys.get(key, 0) + 1
        return self.keys[key]

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys[key] = value
        return True


class Db:
    """`briefs` answers with whether the brief is held, `quarantine_items` with the asset's flags, and `auth` with
    who a person is now (`people`; anyone not named there cannot be looked up)."""

    def __init__(self, frozen=False, flags=(), people=None):
        self.frozen, self.flags, self.asked = frozen, flags, None
        self.auth = SimpleNamespace(get_user_by_id=lambda user_id: self._person(people[user_id]))

    @staticmethod
    def _person(found):
        if found is None:
            raise AuthApiError("User is disabled", 401)
        return SimpleNamespace(user=SimpleNamespace(app_metadata={"role": found[0], "site_id": found[1]}))

    def table(self, name):
        self.asked = name
        return self

    def __getattr__(self, _name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=list(self.flags) if self.asked == "quarantine_items" else [{"delivery_frozen": self.frozen}])


@pytest.fixture
def world(monkeypatch):
    """Devices of six people, the messages sent, and the state of the plant and the hourly budget."""
    redis, sent = FakeRedis(), []
    state = SimpleNamespace(redis=redis, sent=sent, plant="normal", budget=6, counted=[])
    people = {
        "tech": ("field_worker", "SITE_A"), "mate": ("field_worker", "SITE_A"), "other": ("field_worker", "SITE_B"),
        "boss": ("reliability", "SITE_A"), "demo": ("demo", ""), "admin": ("admin", ""),
    }

    async def seed():
        for name, (role, site) in people.items():
            await push.save_device(redis, {"user_id": name, "role": role, "site_id": site},
                                   f"https://fcm.googleapis.com/fcm/send/{name}", P256DH, AUTH)
    asyncio.run(seed())

    async def fake_send(_redis, _settings, devices, message, *, urgent=False):
        sent.append((sorted(d["user_id"] for d in devices), message, urgent))
        return len(devices)

    class Bus:
        def __init__(self, *_a): pass
        async def get_plant_state(self, _site, _db): return state.plant
        async def get_governor_state(self, _user): return {"remaining_budget": state.budget}
        async def record_push_once(self, user, brief): state.counted.append((user, brief))

    monkeypatch.setattr(push, "send", fake_send)
    monkeypatch.setattr(push, "EventBusService", Bus)
    return state


def _brief(**over):
    return SimpleNamespace(**({
        "brief_id": "b-1", "recipient_user_id": "tech", "priority": "normal", "requires_countersignature": False,
        "trigger_event_id": "e-1", "trigger_event_type": "work_order_created", "asset_id": "P-1", "headline": "typed by somebody",
    } | over))


def _alert(world, frozen=False, **over):
    asyncio.run(push.alert_brief(world.redis, SETTINGS, Db(frozen), _brief(**over)))
    return [who for who, _message, _urgent in world.sent if who]


def test_the_message_is_encrypted_as_the_standard_says():
    """The worked example of RFC 8291, appendix A."""
    sender = ec.derive_private_key(int.from_bytes(push._unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")), ec.SECP256R1())
    body = push.encrypt(b"When I grow up, I want to be a watermelon", P256DH, AUTH,
                        salt=push._unb64("DGv6ra1nlYgDCS1FRnbzlw"), sender=sender)
    assert push._b64(body) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8w"
        "EqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_the_key_stays_the_same_and_changes_with_the_secret():
    assert push.public_key(SETTINGS) == push.public_key(Settings(APP_SECRET_KEY="s" * 32))
    assert push.public_key(SETTINGS) != push.public_key(Settings(APP_SECRET_KEY="t" * 32))


@pytest.mark.parametrize(("url", "ok"), [
    ("https://fcm.googleapis.com/fcm/send/x", True),
    ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
    ("https://web.push.apple.com/x", True),
    ("https://db5p.notify.windows.com/w/?token=x", True),
    ("http://fcm.googleapis.com/x", False),
    ("https://fcm.googleapis.com:8443/x", False),
    ("https://fcm.googleapis.com@169.254.169.254/x", False),
    ("https://169.254.169.254/latest/meta-data", False),
    ("https://evil.example/fcm.googleapis.com", False),
    ("https://evilpush.apple.com.example/x", False),
    ("https://fcm.googleapis.com:nope/x", False),
])
def test_only_a_push_service_is_ever_called(url, ok):
    assert push.allowed_address(url) is ok
    if not ok:
        with pytest.raises(ValidationError):
            Device(endpoint=url, p256dh=P256DH, auth=AUTH)


@pytest.mark.parametrize(("p256dh", "auth"), [("AAAA", AUTH), (P256DH, "AAAA"), ("é" * 87, AUTH), ("A" * 87, AUTH)])
def test_keys_that_cannot_work_are_refused(p256dh, auth):
    with pytest.raises(ValidationError):
        Device(endpoint="https://web.push.apple.com/x", p256dh=p256dh, auth=auth)


def test_a_brief_for_one_person_reaches_only_them(world):
    assert _alert(world) == [["tech"]]
    assert world.counted == [("tech", "b-1")]


def test_a_brief_for_a_site_reaches_that_site(world):
    assert _alert(world, recipient_user_id="site-SITE_A") == [["boss", "mate", "tech"]]


def test_a_showcase_brief_for_the_site_reaches_the_demo_account_only(world):
    assert _alert(world, recipient_user_id="site-SITE_DEMO") == [["demo"]]


def test_a_retry_does_not_alert_twice(world):
    _alert(world)
    assert _alert(world) == [["tech"]]


def test_a_routine_brief_waits_when_the_hour_is_full_or_the_plant_is_not_normal(world):
    world.budget = 0
    assert _alert(world) == []
    world.budget, world.plant = 6, "shutdown"
    assert _alert(world, brief_id="b-2") == []
    assert world.counted == []


@pytest.mark.parametrize("over", [{"priority": "critical"}, {"requires_countersignature": True, "priority": "high"}])
def test_a_critical_brief_or_a_permit_is_never_held_back(world, over):
    world.budget, world.plant = 0, "emergency"
    assert _alert(world, **over) == [["tech"]]
    assert world.sent[0][2] is True


def test_a_brief_held_by_a_deviation_flag_does_not_alert(world):
    assert _alert(world, frozen=True, priority="critical") == []


def test_a_held_brief_alerts_once_when_the_flag_is_resolved(world):
    """Its one alert was used up while it was held, so nobody was ever told of it."""
    _alert(world, frozen=True)
    row = vars(_brief(created_at="2026-12-02T09:00:00+00:00"))
    asyncio.run(push.alert_released(world.redis, SETTINGS, Db(flags=_FLAGS), "P-1", [row, row]))
    assert [who for who, *_ in world.sent] == [["tech"]]


# One flag resolved a day after it was raised, and one still open when the second was resolved.
_FLAGS = [{"submitted_at": "2026-12-01T08:00:00+00:00", "reviewed_at": "2026-12-03T08:00:00+00:00"},
          {"submitted_at": "2026-12-03T07:00:00+00:00", "reviewed_at": "2026-12-04T08:00:00+00:00"}]


def test_resolving_a_flag_does_not_alert_again_for_briefs_older_than_it(world):
    """Every unread brief is held, so weeks-old permits rang again and used up the readers' hour."""
    rows = [vars(_brief(brief_id=b, requires_countersignature=True, created_at=at)) for b, at in (
        ("old", "2026-11-01T08:00:00+00:00"), ("rang", "2026-11-11T08:00:00+00:00"), ("first", "2026-12-01T09:00:00+00:00"),
        ("last", "2026-12-04T08:00:00.040+00:00"))]  # `last` was stored while the resolver was being saved
    earlier = {"submitted_at": "2026-11-10T08:00:00+00:00", "reviewed_at": "2026-11-12T08:00:00+00:00"}  # `rang` alerted then
    asyncio.run(push.alert_released(world.redis, SETTINGS, Db(flags=[*reversed(_FLAGS), earlier]), "P-1", rows))
    assert [m["tag"] for _who, m, _ in world.sent] == ["last", "first"]  # the newest first, both flags counted


def test_nothing_alerts_before_briefs_are_pushed_at_all(world):
    settings = Settings(APP_SECRET_KEY="s" * 32, KAIROS_PHASE=2)
    asyncio.run(push.alert_brief(world.redis, settings, Db(), _brief()))
    assert world.sent == []


def test_a_disabled_or_moved_account_is_not_alerted(world):
    """The role and site were copied when the device was saved, and held for up to a month."""
    people = {"tech": None, "mate": ("field_worker", "SITE_B"), "boss": ("engineer", "SITE_A")}
    asyncio.run(push.alert_brief(world.redis, SETTINGS, Db(people=people), _brief(recipient_user_id="site-SITE_A")))
    assert [who for who, *_ in world.sent] == [["boss"]]
    left = {d["user_id"] for d in asyncio.run(push._devices(world.redis))}
    assert "tech" not in left and "mate" in left
    asyncio.run(push.alert_overdue(world.redis, SETTINGS, Db(people=people), ["P-1"]))
    assert world.sent[-1][0] == ["admin"]  # not the one who is an engineer now; nobody could look up the admin


def test_a_new_site_or_role_brings_its_alerts_too(world):
    people = {"tech": ("reliability", "SITE_B")}
    asyncio.run(push.alert_brief(world.redis, SETTINGS, Db(people=people), _brief(recipient_user_id="site-SITE_B")))
    asyncio.run(push.alert_overdue(world.redis, SETTINGS, Db(people=people), ["P-1"]))
    assert [who for who, *_ in world.sent] == [["other", "tech"], ["admin", "boss", "tech"]]


def test_opening_kairos_again_counts_over_what_was_looked_up_before(world):
    """An account enabled again was still remembered as disabled, and lost the device it had just saved."""
    world.redis.keys[push._account_key("tech")] = "null"
    asyncio.run(push.save_device(world.redis, {"user_id": "tech", "role": "field_worker", "site_id": "SITE_A"},
                                 "https://fcm.googleapis.com/fcm/send/tech", P256DH, AUTH))
    assert _alert(world) == [["tech"]]


def test_a_permit_rings_while_the_sign_in_store_hangs(world, monkeypatch):
    monkeypatch.setattr(push, "_ACCOUNT_TIMEOUT", 0.05)
    db, free = Db(), threading.Event()
    db.auth = SimpleNamespace(get_user_by_id=lambda _id: free.wait(5))
    asyncio.run(push.alert_brief(world.redis, SETTINGS, db, _brief(recipient_user_id="site-SITE_A", requires_countersignature=True)))
    free.set()
    assert [who for who, *_ in world.sent] == [["boss", "mate", "tech"]]


def test_one_demo_visitor_cannot_use_up_the_alerts_of_the_others(world, monkeypatch):
    monkeypatch.setattr(push, "DEMO_ALERTS_PER_SIGN_IN", 1)
    for event, visitor in (("e-1", b"one"), ("e-2", "one"), ("e-3", "two")):  # Redis answers in bytes or text
        asyncio.run(push.note_visitor(world.redis, event, visitor))
        _alert(world, recipient_user_id="demo", brief_id=event, trigger_event_id=event, requires_countersignature=True)
    assert [m["tag"] for who, m, _ in world.sent if who] == ["e-1", "e-3"]


def test_a_lookup_that_failed_does_not_use_up_the_alert(world):
    class Down(Db):
        def execute(self):
            raise ConnectionError
    assert asyncio.run(push.alert_brief(world.redis, SETTINGS, Down(), _brief())) == 0
    assert _alert(world) == [["tech"]]


def test_a_push_service_that_hangs_does_not_hold_up_the_brief(world, monkeypatch):
    async def hangs(*_a, **_k):
        await asyncio.sleep(5)
    monkeypatch.setattr(push, "send", hangs)
    monkeypatch.setattr(push, "_ALERT_BUDGET_S", 0.01)
    assert asyncio.run(push.alert_brief(world.redis, SETTINGS, Db(), _brief())) == 0


def test_one_visitor_cannot_ring_every_demo_device_all_hour(world, monkeypatch):
    monkeypatch.setattr(push, "_DEMO_ALERTS_PER_HOUR", 2)
    for i in range(4):
        _alert(world, brief_id=f"b-{i}", recipient_user_id="site-SITE_DEMO", requires_countersignature=True)
    assert len([who for who, *_ in world.sent if who == ["demo"]]) == 2


def test_the_alert_never_shows_what_somebody_typed(world):
    _alert(world, recipient_user_id="tech")
    assert "typed" not in json.dumps(world.sent[0][1])


def test_overdue_reviews_go_to_who_they_are_escalated_to(world):
    asyncio.run(push.alert_overdue(world.redis, SETTINGS, Db(), ["P-1", None, "DEMO-P-1"]))
    assert [(who, m["body"]) for who, m, _ in world.sent] == [
        (["admin", "boss"], "2 reviews have passed their deadline."), (["demo"], "1 review has passed its deadline.")]


def test_a_shared_tablet_belongs_to_whoever_signed_in_last():
    async def run():
        redis, address = FakeRedis(), "https://web.push.apple.com/tablet"
        first, second = {"user_id": "a", "role": "engineer"}, {"user_id": "b", "role": "engineer"}
        assert await push.save_device(redis, first, address, P256DH, AUTH) is True
        assert await push.save_device(redis, first, address, P256DH, AUTH) is False  # a visit, not a new device
        assert await push.save_device(redis, second, address, P256DH, AUTH) is True
        assert [d["user_id"] for d in await push._devices(redis)] == ["b"]
    asyncio.run(run())


def test_one_person_cannot_fill_the_list(monkeypatch):
    monkeypatch.setattr(push, "_PER_PERSON", 2)

    async def run():
        redis = FakeRedis()
        await push.save_device(redis, {"user_id": "other"}, "https://web.push.apple.com/o", P256DH, AUTH)
        for i in range(4):
            await push.save_device(redis, {"user_id": "a"}, f"https://web.push.apple.com/{i}", P256DH, AUTH)
        assert sorted(d["endpoint"][-1] for d in await push._devices(redis)) == ["2", "3", "o"]
    asyncio.run(run())


@pytest.mark.parametrize("taken, kept", [(1, 1), (0, 0)])
def test_a_browser_that_does_not_take_its_first_alert_is_not_kept(monkeypatch, taken, kept):
    from fastapi import HTTPException

    from api.routers.alerts import add_device

    async def run():
        redis = FakeRedis()

        async def send(*_a, **_k):
            return taken
        monkeypatch.setattr(push, "send", send)
        device = Device(endpoint="https://web.push.apple.com/x", p256dh=P256DH, auth=AUTH)
        try:
            assert await add_device(device, {"user_id": "a"}, redis, SETTINGS) == {"new": True}
        except HTTPException as exc:
            assert exc.status_code == 502 and not taken
        assert len(await push._devices(redis)) == kept
    asyncio.run(run())


def test_a_device_nobody_opened_for_a_month_is_dropped():
    async def run():
        redis = FakeRedis()
        await push.save_device(redis, {"user_id": "a"}, "https://web.push.apple.com/x", P256DH, AUTH)
        field, raw = next(iter(redis.hashes[push._DEVICES].items()))
        redis.hashes[push._DEVICES][field] = json.dumps(json.loads(raw) | {"seen": int(time.time()) - 31 * 86400})
        assert await push._devices(redis) == []
        assert redis.hashes[push._DEVICES] == {}
    asyncio.run(run())


@pytest.mark.parametrize(("status", "kept", "sent"), [(201, True, 1), (410, False, 0), (500, True, 0)])
def test_a_browser_that_turned_alerts_off_is_forgotten(monkeypatch, status, kept, sent):
    calls = []

    async def run():
        redis = FakeRedis()
        await push.save_device(redis, {"user_id": "a"}, "https://web.push.apple.com/x", P256DH, AUTH)
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(status)))
        monkeypatch.setattr(push, "shared_client", lambda: client)
        assert await push.send(redis, SETTINGS, await push._devices(redis), {"title": "t"}) == sent
        assert bool(redis.hashes[push._DEVICES]) is kept
    asyncio.run(run())
    assert calls[0].headers["authorization"].startswith("vapid t=")
    assert b'"title"' not in calls[0].content


def test_a_dead_push_service_does_not_lose_the_brief(monkeypatch):
    async def run():
        redis = FakeRedis()
        await push.save_device(redis, {"user_id": "tech"}, "https://web.push.apple.com/x", P256DH, AUTH)

        def dead(_request):
            raise httpx.ConnectError("down")
        monkeypatch.setattr(push, "shared_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(dead)))
        assert await push.alert_brief(redis, SETTINGS, Db(), _brief(priority="critical")) == 0
    asyncio.run(run())
