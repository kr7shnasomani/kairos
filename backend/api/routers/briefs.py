"""
Briefs router — Layer 8: Proactive brief delivery to field workers.
EEMUA 191 governor: ≤6 push events/operator/hour; PTW (critical) briefs always exempt.
"""

import asyncio
import hashlib
import hmac
from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status

from api.config import settings as app_settings
from api.dependencies import BriefIdDep, CurrentUserDep, DbDep, RedisDep, SettingsDep, require_role, site_scope
from api.models.brief import BriefFeedback
from api.services import tenant
from api.services.brief_engine import distinct_sources
from api.services.brief_facts import newer_permits, raised_deviation_open, replaced_drawings
from api.services.brief_recheck import queue_recheck
from api.services.event_bus import EventBusService, governor_exempt
from api.services.identity import display_names, readable_signer
from api.services.metrics import governor_suppressed

log = structlog.get_logger(__name__)

router = APIRouter()

# Inbox fetch headroom. The row limit is applied AFTER the frozen/governor filters,
# so the query fetches wider than the caller's `limit` and the page is trimmed once
# the filters have run. The cap keeps a large `limit` from becoming an unbounded scan.
# ponytail: fixed 3x headroom, not a cursor. Paginate if an operator can realistically
# hold more than `_INBOX_FETCH_MULTIPLIER * limit` unacknowledged briefs.
_INBOX_FETCH_MULTIPLIER = 3
_INBOX_FETCH_CAP = 150

# Priority order within what is delivered (architecture Layer 8, trigger governance): PTW
# safety briefs first, then recurring-failure detections ahead of first-occurrence, then
# everything else. Previously the split was only critical-vs-rest and the remainder kept
# created_at order, so a routine brief could sit above a recurring-failure one.
_RANK = {"critical": 0, "high": 1, "normal": 2, "medium": 2, "low": 3}


def _priority_rank(b: dict) -> tuple[int, int]:
    rank = _RANK.get(b.get("priority") or "normal", 2)
    # Alarms come last of their kind: a bad hour of them would take every slot from the shift handover.
    kind = {"recurring_failure_detected": 0, "alarm_acknowledged": 2}.get(b.get("trigger_event_type") or "", 1)
    return (rank, kind)


def page_inbox(
    all_briefs: list[dict],
    *,
    governor_budget: int,
    plant_suppressed: bool,
    limit: int,
    already_pushed: frozenset[str] | set[str] = frozenset(),
) -> dict:
    """
    Pure inbox paging: split, suppress, rank, trim. No I/O — the caller resolves
    governor and plant state and passes the verdicts in.

    Extracted so the paging rules are testable without the stack. Three are
    load-bearing and easy to break by reordering:

      * `limit` applies AFTER filtering, never in SQL. Limiting the query made held
        and frozen briefs compete with critical ones for the same N rows, so a user
        holding N critical briefs never saw a normal-priority brief again even once
        the governor cleared. The governor defers a brief; it must not hide one.
      * The page is trimmed BEFORE the caller records pushes. A brief that did not
        make the page was not delivered and must not spend EEMUA governor budget.
      * `delivered + frozen_page` never exceeds `limit`. `limit` is the caller's
        page size, not a per-category allowance.

    B9b: `governor_budget` replaces the old boolean `governor_suppressed`.
    When plant_suppressed all normal briefs are held (full suppression, as before).
    When the governor budget is positive, up to `governor_budget` ranked normal
    briefs are delivered and the rest are held -- partial delivery instead of
    all-or-nothing, so an operator who has 2 slots left still receives the two
    highest-priority normal briefs.
    """
    # An acknowledged brief is history, not a push: it never spends governor budget, never
    # counts as pending and only fills room the unread ones leave. Governing it held the
    # operator's own unread briefs behind briefs they had already signed.
    acknowledged = [b for b in all_briefs if b.get("acknowledged_at")]
    unread = [b for b in all_briefs if not b.get("acknowledged_at")]
    frozen = [b for b in unread if b.get("delivery_frozen")]
    unfrozen = [b for b in unread if not b.get("delivery_frozen")]

    # Critical and permit (PTW) briefs always pass: never governor-suppressed, never
    # plant-state suppressed, never displaced off the page by a routine brief.
    critical = [b for b in unfrozen if governor_exempt(b)]
    normal = [b for b in unfrozen if not governor_exempt(b)]

    suppressed_count = 0
    suppressed_held: list[dict] = []
    if plant_suppressed and normal:
        # Full plant-state suppression: hold all normal briefs.
        suppressed_count = len(normal)
        suppressed_held = sorted(normal, key=_priority_rank)[:limit]
        normal = []
    elif normal:
        # Governor partial suppression: rank normal briefs and release only up to
        # `governor_budget` of them. When budget >= len(normal) all are released.
        # A brief already pushed this hour was paid for when it was first delivered
        # (`governor_budget` already excludes it), so it stays delivered: charging it
        # again emptied the inbox on a page refresh once six briefs were out.
        ranked_normal = sorted(normal, key=_priority_rank)
        repeat = [b for b in ranked_normal if b["brief_id"] in already_pushed]
        fresh = [b for b in ranked_normal if b["brief_id"] not in already_pushed]
        deliverable = repeat + fresh[:governor_budget]
        held = fresh[governor_budget:]
        if held:
            suppressed_count = len(held)
            suppressed_held = held[:limit]
        normal = deliverable

    ranked = sorted(critical + normal, key=_priority_rank)
    delivered = ranked[:limit]
    frozen_page = frozen[: max(0, limit - len(delivered))]
    acknowledged_page = acknowledged[: max(0, limit - len(delivered) - len(frozen_page))]

    return {
        "delivered": delivered,
        "frozen_page": frozen_page,
        "acknowledged_page": acknowledged_page,
        "suppressed_count": suppressed_count,
        # Held, NOT delivered. Deliberately a separate key rather than appended to `briefs`:
        # the caller records an EEMUA push for everything it delivers, so folding these in
        # would spend governor budget on briefs the governor is currently withholding — the
        # governor would then suppress its own disclosure. Withholding delivery is the point;
        # withholding *knowledge that something is withheld* is just an opaque counter.
        "suppressed_held": suppressed_held,
        # True pending count within the fetch window, not the page length — the UI
        # renders this as a standalone "N pending" figure, so it should report what
        # is waiting rather than what happened to fit on this page.
        "total_pending": len(ranked) + len(frozen),
    }


def _outside_push_window(b: dict, now: datetime) -> bool:
    """True when the brief was delivered more than an hour ago: the rolling EEMUA window has
    already passed it, so showing it again is not a new push."""
    raw = b.get("delivered_at")
    if not raw:
        return False
    try:
        return (now - datetime.fromisoformat(raw.replace("Z", "+00:00"))).total_seconds() > 3600
    except ValueError:
        return False


def _sign_acknowledgment(secret: str, brief_id: str, user_id: str, action: str, at: str) -> str:
    """
    HMAC-SHA256 over the acknowledgment facts, keyed by APP_SECRET_KEY.

    ARCHITECTURE.md Layer 8 requires the acknowledgment to be "cryptographically signed with the
    user's identity" — this endpoint's docstring already claimed it was, but only a plain
    audit_log row was written, which anyone with table access could forge after the fact. The
    signature is stored in the immutable audit_log rather than on `briefs`, so no schema change
    is needed and the signed record lands where the audit trail already lives.

    Same construction as the MoC webhook verifier in routers/governance.py.
    """
    message = f"{brief_id}|{user_id}|{action}|{at}"
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def _brief_recipients(current_user: dict) -> list[str]:
    """Recipient ids a user may read: themselves plus their **site-wide** address
    (`site-{site_id}`). Site-wide briefs carry `recipient_user_id = site-{site_id}` and
    would otherwise be unopenable by any individual user. Mirrors the list endpoint's
    `.in_()` scoping so detail/ack agree with the list."""
    recipients = [current_user.get("user_id", "")]
    site_id = current_user.get("site_id", "")
    if site_id:
        recipients.append(f"site-{site_id}")
    if tenant.sees_showcase(current_user):  # a caller who sees the showcase reads its sites' site-wide briefs too
        recipients += [f"site-{s}" for s in tenant.DEMO_SITES]
    return recipients


def _may_read(brief: dict, current_user: dict) -> bool:
    """Recipient (themselves or their site address), or any staff role for a PTW brief: a permit is a
    posted safety document, not private correspondence (see `get_brief`)."""
    return brief.get("recipient_user_id") in _brief_recipients(current_user) or (
        bool(brief.get("requires_countersignature"))
        and tenant.has_role(current_user, "engineer", "reliability", "admin")
    )


async def _on_callers_site(db, brief: dict, current_user: dict) -> bool:
    """Whether a brief belongs to a site the caller may see. The PTW exception in `_may_read` lets
    staff open a permit addressed to someone else, and it used to do so for any site. The site is
    the brief's site-wide address (`site-X`), else its asset's site; an admin sees every site."""
    if brief.get("recipient_user_id") in _brief_recipients(current_user):
        return True
    pinned = site_scope(current_user, None)
    if pinned is None:
        return True
    recipient = brief.get("recipient_user_id") or ""
    site = recipient[len("site-"):] if recipient.startswith("site-") else None
    if site is None and brief.get("asset_id"):
        row = await asyncio.to_thread(
            lambda: db.table("assets").select("site_id").eq("asset_id", brief["asset_id"]).limit(1).execute()
        )
        site = (row.data or [{}])[0].get("site_id")
    elif site is None and brief.get("trigger_event_id"):  # a permit for an area names no equipment
        row = await asyncio.to_thread(
            lambda: db.table("operational_events").select("site_id").eq("event_id", brief["trigger_event_id"]).limit(1).execute()
        )
        site = (row.data or [{}])[0].get("site_id")
    return tenant.on_visible_site(current_user, site, pinned)


async def _refuse_held_or_changed(db, brief: dict) -> None:
    """409 for a brief held by an open deviation flag, and for a permit that was changed: two people signed a permit's
    first brief after its equipment had changed, and neither saw what was added."""
    # Asked again and not only read from the row: a flag whose sending stopped halfway has held nothing yet.
    if brief.get("delivery_frozen") or await asyncio.to_thread(raised_deviation_open, db, brief):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Someone reported that the equipment does not match its drawings. An engineer has to settle that first.",
        )
    if await newer_permits(db, [brief]):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This permit was changed since. Read and sign its newer brief instead.",
        )
    if brief.get("requires_countersignature") and await asyncio.to_thread(replaced_drawings, db, brief):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A drawing this brief was read from was replaced since, so its isolation points may be out of date. Send the permit again to get a brief from the new one.",
        )


def _present(brief: dict) -> dict:
    """A stored brief as the UI shows it. Briefs stored before `distinct_sources` repeat a document."""
    brief["sources"] = distinct_sources(brief.get("sources") or [])
    return tenant.present_asset(brief)


@router.get("/", summary="Get pending briefs for the current user")
async def get_my_briefs(
    current_user: CurrentUserDep,
    db: DbDep,
    redis: RedisDep,
    settings: SettingsDep,
    unacknowledged_only: bool = Query(True),
    limit: int = Query(10, ge=1, le=50),
    offline_copy: bool = Query(False, description="Saved on the device to read without a signal: nobody has seen it, so nothing counts against the hour"),
) -> dict:
    """Your briefs, plus the ones for your whole site. At most six an hour are delivered to one person; the rest
    are listed in `suppressed_held`. Permit briefs always come through.

    A brief counts against the hour once, however often the inbox is opened.
    """
    user_id = current_user.get("user_id", "")
    bus = EventBusService(redis, settings)
    gov = await bus.get_governor_state(user_id)

    site_id = current_user.get("site_id", "")

    query = (
        db.table("briefs")
        .select(
            "brief_id, trigger_event_id, trigger_event_type, asset_id, work_order_id, ptw_id, "
            "recipient_user_id, priority, headline, body, action_items, warnings, "
            "quarantine_flags, sources, confidence, requires_countersignature, "
            "delivered_at, acknowledged_at, acknowledged_by, countersigned_by, countersigned_at, "
            "delivery_frozen, created_at"
        )
        # `.in_`, not an `.or_()` f-string: `site_id` is a token claim, and a value such as
        # `X,recipient_user_id.neq.x` inside a PostgREST filter string adds a condition of its own.
        .in_("recipient_user_id", _brief_recipients(current_user))
        .order("created_at", desc=True)
        .limit(min(limit * _INBOX_FETCH_MULTIPLIER, _INBOX_FETCH_CAP))
    )
    if unacknowledged_only:
        query = query.is_("acknowledged_at", "null")

    result = await asyncio.to_thread(lambda: query.execute())
    # An unsigned brief of a permit that was changed since cannot be signed any more, so it does not wait in the inbox.
    changed = await newer_permits(db, [b for b in result.data or [] if not b.get("acknowledged_at")])
    all_briefs = [b for b in result.data or [] if b["brief_id"] not in changed]

    # Plant state gate: turnaround/shutdown/emergency suppresses all non-critical
    # briefs. Resolved here (I/O) and passed as a verdict into the pure pager.
    plant_suppressed = False
    if site_id:
        plant_state = await bus.get_plant_state(site_id, db)
        plant_suppressed = plant_state in ("turnaround", "shutdown", "emergency")

    # A brief delivered over an hour ago is outside the rolling window and is never charged
    # (the push loop below skips it), so it must not use up budget either: counting it held
    # the backlog behind the first six briefs on every read, while the counter stayed at 0.
    now = datetime.now(UTC)
    paid = set(await bus.pushed_brief_ids(user_id))
    paid |= {b["brief_id"] for b in all_briefs if _outside_push_window(b, now)}
    page = page_inbox(
        all_briefs,
        governor_budget=gov["remaining_budget"],
        plant_suppressed=plant_suppressed,
        limit=limit,
        already_pushed=paid,
    )
    delivered = page["delivered"]
    frozen_page = page["frozen_page"]
    suppressed_count = page["suppressed_count"]

    if suppressed_count and not offline_copy:
        # The governor is applied here, at inbox read, so this is where the dashboard's
        # `kairos_governor_suppressed_total` is counted (it used to sit in an uncalled helper).
        governor_suppressed.add(suppressed_count, {"reason": "plant_state" if plant_suppressed else "rate_ceiling"})
        log.info(
            "governor.suppressed_briefs",
            user_id=user_id,
            site_id=site_id,
            suppressed=suppressed_count,
            reason="plant_state_suppression" if plant_suppressed else "rate_ceiling",
        )

    # Each brief counts against the EEMUA governor exactly ONCE per rolling hour.
    # record_push_once is idempotent per brief_id, so re-opening the inbox (a page
    # refresh) never re-pushes already-delivered briefs — otherwise simply viewing
    # your briefs twice would exhaust the ceiling and suppress your own inbox.
    for b in [] if offline_copy else delivered:
        if not _outside_push_window(b, now):
            await bus.record_push_once(user_id, b["brief_id"])

    # Refresh governor state after recording pushes
    gov = await bus.get_governor_state(user_id)

    # Tag frozen briefs so the frontend can render the freeze banner
    for b in frozen_page:
        b["frozen"] = True
        b["freeze_reason"] = "Physical deviation flag pending resolution"

    # Held briefs are disclosed, never pushed: no `record_push_once` above touches them, so
    # reading the inbox does not spend governor budget on a brief the governor is withholding.
    for b in page["suppressed_held"]:
        b["suppressed"] = True
        b["suppression_reason"] = (
            "Plant state — deliveries paused" if plant_suppressed else "Hourly push limit reached"
        )

    return {
        "briefs": [_present(b) for b in delivered + frozen_page + page["acknowledged_page"]],
        "total_pending": page["total_pending"],
        "suppressed_count": suppressed_count,
        "suppressed_held": [_present(b) for b in page["suppressed_held"]],
        "governor_state": {
            "push_count_last_hour": gov["push_count_last_hour"],
            "ceiling": gov["ceiling"],
            "state": gov["state"],
        },
        "next_delivery_allowed_at": gov.get("next_delivery_allowed_at"),
    }


@router.get("/governor/status", summary="Get push governor state for current user")
async def get_governor_status(
    current_user: CurrentUserDep,
    redis: RedisDep,
    settings: SettingsDep,
) -> dict:
    """Returns the current EEMUA 191 push governor state for the authenticated user."""
    user_id = current_user.get("user_id", "")
    bus = EventBusService(redis, settings)
    return await bus.get_governor_state(user_id)


@router.get("/{brief_id}", summary="Get a specific brief")
async def get_brief(
    brief_id: BriefIdDep,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """Returns a single brief with full evidence lineage. Enforces recipient ownership —
    the user's own briefs plus **site-wide** briefs addressed to their site (`site-{site_id}`),
    which would otherwise be unopenable by anyone.

    One deliberate exception: **any staff role may open a PTW brief addressed to someone else.**
    A permit-to-work brief is a posted safety document for a work area, not private
    correspondence — Flow B has the issuing engineer acknowledge it and a *different* authority
    countersign, so at minimum two people must be able to read it, and in practice anyone working
    that isolation needs to. Restricting it to the recipient made the dual sign-off impossible.

    The exception is narrow: PTW briefs only, staff roles only. It does not widen the inbox
    listing, and it does not grant the right to *sign* — countersigning remains reliability/admin
    (`require_role` + OPA `countersign_brief`)."""
    result = await asyncio.to_thread(
        lambda: db.table("briefs")
        .select("*")
        .eq("brief_id", brief_id)
        .limit(1)
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Brief '{brief_id}' not found")

    brief = _present(result.data[0])
    if not _may_read(brief, current_user) or not await _on_callers_site(db, result.data[0], current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Brief '{brief_id}' not found")
    # Signers are stored as auth UUIDs; the sign-off panel shows who signed, not an opaque id.
    names = await display_names(db, [brief.get("acknowledged_by"), brief.get("countersigned_by")])
    brief["acknowledged_by_name"] = readable_signer(names, brief.get("acknowledged_by"))
    brief["countersigned_by_name"] = readable_signer(names, brief.get("countersigned_by"))
    # The client used to re-derive who may sign from the user id and home site, which missed the
    # showcase site-wide briefs `_brief_recipients` admits, so the inbox listed briefs the detail
    # page then said the user could not sign. The compliance auditor is read-only (OPA denies it writes).
    brief["replaced_by"] = (await newer_permits(db, [result.data[0]])).get(brief_id)
    unsigned = brief.get("requires_countersignature") and not brief.get("acknowledged_at")
    if unsigned and (old := await asyncio.to_thread(replaced_drawings, db, brief)):
        brief["warnings"] = [f"{', '.join(old)} was replaced since this brief was written. Send the permit again to get a brief from the new drawing", *(brief.get("warnings") or [])]
    brief["can_ack"] = not brief["replaced_by"] and not (unsigned and old) and (
        brief.get("recipient_user_id") in _brief_recipients(current_user)
        and current_user.get("role") != "compliance"
    )
    return brief


@router.post("/{brief_id}/ack", summary="Acknowledge a brief (required for PTW / safety-critical)")
async def ack_brief(
    brief_id: BriefIdDep,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """
    Cryptographically logs that the user acknowledged the brief content.
    For PTW briefs (requires_countersignature=True), `acknowledged_at` is deliberately NOT set
    here — it is set by POST /briefs/{id}/countersign once a second distinct authority signs,
    which is the dual sign-off the architecture requires for safety-critical briefs (Flow B).
    """
    from datetime import datetime
    user_id = current_user.get("user_id", "")
    now = datetime.now(UTC).isoformat()
    await tenant.guard_row(db, current_user, "briefs", brief_id)

    result = await asyncio.to_thread(
        lambda: db.table("briefs")
        .select("brief_id, asset_id, requires_countersignature, acknowledged_by, acknowledged_at, ptw_id, trigger_event_id, created_at, delivery_frozen")
        .eq("brief_id", brief_id)
        .in_("recipient_user_id", _brief_recipients(current_user))
        .limit(1)
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Brief '{brief_id}' not found")

    brief_row = result.data[0]
    requires_cs = brief_row.get("requires_countersignature", False)
    # An acknowledgement is final. Re-acking overwrote `acknowledged_by` (and, for a PTW, could swap
    # the acknowledger the countersigner is checked against) and replaced the signed audit row.
    if brief_row.get("acknowledged_by") or brief_row.get("acknowledged_at"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"Brief '{brief_id}' is already acknowledged."
        )

    await _refuse_held_or_changed(db, brief_row)

    update: dict = {"acknowledged_by": user_id}
    if not requires_cs:
        update["acknowledged_at"] = now

    # Conditional on the row still being unacknowledged: two concurrent acks both passed the check
    # above, the second overwrote the first and both wrote a signed audit row.
    won = await asyncio.to_thread(
        lambda: db.table("briefs").update(update).eq("brief_id", brief_id)
        .is_("acknowledged_by", "null").eq("delivery_frozen", False).execute()
    )
    if not won.data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This brief was signed or held a moment ago. Reload it."
        )
    signature = _sign_acknowledgment(app_settings.APP_SECRET_KEY, brief_id, user_id, "acknowledged", now)
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "brief_acknowledged",
            "entity_type": "brief",
            "entity_id": brief_id,
            "performed_by": user_id,
            "details": {
                "acknowledged_at": now,
                "requires_countersignature": requires_cs,
                "signature": signature,
                "signature_alg": "HMAC-SHA256",
            },
        }).execute()
    )
    return {
        "status": "acknowledged" if not requires_cs else "pending_countersignature",
        "brief_id": brief_id,
        "acknowledged_by": user_id,
        "signature": signature,
    }


@router.post("/{brief_id}/countersign", summary="Countersign a PTW brief (second authority)")
async def countersign_brief(
    brief_id: BriefIdDep,
    db: DbDep,
    current_user: dict = Depends(require_role("reliability", "admin")),
) -> dict:
    """
    Completes the dual sign-off required for safety-critical (PTW) briefs — architecture Flow B:
    the issuing engineer acknowledges, a second authority countersigns, and only then is the brief
    logged as delivered-and-accepted.

    Two distinct humans are mandatory: the countersigner may not be the user who acknowledged.
    `acknowledged_at` is set here, because that is the moment both signatures exist.
    """
    from datetime import datetime

    user_id = current_user.get("user_id", "")
    now = datetime.now(UTC).isoformat()
    await tenant.guard_row(db, current_user, "briefs", brief_id)

    # Deliberately NOT scoped by recipient. The countersigner is, by definition, someone other
    # than the person the brief was delivered to — Flow B has the issuing engineer acknowledge and
    # a second authority countersign. Scoping this read the way `ack` scopes its own made the
    # entire flow impossible: the second authority is never in `_brief_recipients`, so every
    # countersign attempt 404'd. Authorisation here is by role (`require_role` above, mirrored by
    # OPA's `countersign_brief`), not by delivery address.
    #
    # Site-scoped below via the brief's address or asset (`_on_callers_site`).
    result = await asyncio.to_thread(
        lambda: db.table("briefs")
        .select("brief_id, asset_id, recipient_user_id, requires_countersignature, acknowledged_by, acknowledged_at, countersigned_by, "
                "ptw_id, trigger_event_id, created_at, delivery_frozen")
        .eq("brief_id", brief_id)
        .limit(1)
        .execute()
    )
    # Same site rule as reading it: a countersigner on one site cannot sign another site's permit.
    if not result.data or not await _on_callers_site(db, result.data[0], current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Brief '{brief_id}' not found")

    brief_row = result.data[0]

    if not brief_row.get("requires_countersignature", False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This brief does not require a countersignature.",
        )
    if brief_row.get("countersigned_by"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Brief '{brief_id}' is already countersigned.",
        )

    acknowledged_by = brief_row.get("acknowledged_by")
    if not acknowledged_by:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Brief must be acknowledged by the issuing authority before it can be countersigned.",
        )
    if acknowledged_by == user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A countersignature requires a second, distinct authority — "
                   "the acknowledging user cannot countersign their own brief.",
        )

    await _refuse_held_or_changed(db, brief_row)

    # Conditional, like `ack`: a second concurrent countersign must not overwrite the first.
    won = await asyncio.to_thread(
        lambda: db.table("briefs").update({
            "countersigned_by": user_id,
            "countersigned_at": now,
            "acknowledged_at": now,  # both signatures now present
        }).eq("brief_id", brief_id).is_("countersigned_by", "null").eq("delivery_frozen", False).execute()
    )
    if not won.data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This brief was signed or held a moment ago. Reload it.",
        )
    countersignature = _sign_acknowledgment(
        app_settings.APP_SECRET_KEY, brief_id, user_id, "countersigned", now
    )
    await asyncio.to_thread(
        lambda: db.table("audit_log").insert({
            "action": "brief_countersigned",
            "entity_type": "brief",
            "entity_id": brief_id,
            "performed_by": user_id,
            "details": {
                "countersigned_at": now,
                "acknowledged_by": acknowledged_by,
                "acknowledged_at": now,
                # Distinct from the acknowledger's signature: the two together are the
                # dual sign-off evidence for a PTW brief (Flow B).
                "signature": countersignature,
                "signature_alg": "HMAC-SHA256",
            },
        }).execute()
    )
    log.info(
        "briefs.countersigned",
        brief_id=brief_id,
        countersigned_by=user_id,
        acknowledged_by=acknowledged_by,
    )
    return {
        "status": "acknowledged",
        "brief_id": brief_id,
        "acknowledged_by": acknowledged_by,
        "countersigned_by": user_id,
        "countersigned_at": now,
    }


@router.post("/{brief_id}/feedback", summary="Submit feedback on brief accuracy")
async def submit_feedback(
    brief_id: BriefIdDep,
    payload: BriefFeedback,
    current_user: CurrentUserDep,
    db: DbDep,
) -> dict:
    """Stores a person's rating of a brief. `incorrect` also puts the brief and the documents it cited in the
    review queue, one item per brief, for a reviewer to settle."""
    user_id = current_user.get("user_id", "")
    await tenant.guard_row(db, current_user, "briefs", brief_id)
    # Same visibility rule as reading the brief: feedback on a brief you cannot open is a 404.
    found = await asyncio.to_thread(
        lambda: db.table("briefs")
        .select(
            "brief_id, recipient_user_id, requires_countersignature, headline, sources, asset_id, work_order_id, "
            "ptw_id, trigger_event_id"
        )
        .eq("brief_id", brief_id)
        .limit(1)
        .execute()
    )
    if not found.data or not _may_read(found.data[0], current_user) or not await _on_callers_site(db, found.data[0], current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Brief {brief_id} not found.")
    try:
        await asyncio.to_thread(
            lambda: db.table("brief_feedback").insert({
                "brief_id": brief_id,
                "submitted_by": user_id,
                "rating": payload.rating,
                "notes": payload.notes,
                "submitted_at": datetime.now(UTC).isoformat(),
            }).execute()
        )
    except Exception as exc:
        detail = getattr(exc, "details", None) or str(exc)
        if "23503" in str(detail) or "23503" in str(exc):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Brief {brief_id} not found.")
        raise

    recheck_item_id = None
    if payload.rating == "incorrect":
        try:
            recheck_item_id = await queue_recheck(db, found.data[0], user_id, payload.notes)
            await asyncio.to_thread(
                lambda: db.table("audit_log").insert({
                    "action": "confidence_recheck_queued",
                    "entity_type": "brief",
                    "entity_id": brief_id,
                    "performed_by": user_id,
                    "details": {"item_id": recheck_item_id, "asset_id": found.data[0].get("asset_id")},
                }).execute()
            )
        except Exception as exc:
            # Said, not swallowed: the page tells the reporter that a recheck is queued.
            log.error("brief.recheck_failed", brief_id=brief_id, error=str(exc))
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Your rating is saved, but the recheck could not be queued. Try again.",
            ) from exc

    return {"status": "received", "brief_id": brief_id, "rating": payload.rating, "recheck_item_id": recheck_item_id}
