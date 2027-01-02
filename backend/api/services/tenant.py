"""
Demo tenant, kept apart from real data inside the same stores.

WHY THIS EXISTS
  The public demo login shows a large showcase plant. Its rows live in the same DSQL, Neo4j,
  Qdrant and Elasticsearch as the real data (no second deployment), so something has to keep the
  two apart. The rule is one-directional and cheap to check:

    * every showcase row is marked: an asset id, event id, MoC id or off-boarding person id that
      starts with `DEMO-`, a site id in `DEMO_SITES`, or a document whose `access_tags.site_id` is
      in `DEMO_SITES`;
    * a real account never reads a marked row (`scope`, `asset_guard`, `search_site_filter`);
    * the `demo` role reads everything, real and showcase, as it always has, and (once the write
      guard lands) may write only to marked rows.

  Marker columns are listed once, below, per table. No schema change is needed: every table that
  can hold showcase data already has a text column the loader controls.

  A third group shares the same switch: PUBLIC RECORDS of real plants (docs/real-data.md), marked `PUB-`
  and a site in `PUBLIC_SITES`. They are read where the showcase is read, live in their own search
  collection so an answer never mixes a real plant with an invented one, and nobody writes to them
  through the API: the loader copies them from published reports.

  Filters are applied in the query, never after it. A Python filter on a paginated or aggregated
  result breaks `count` and `range` (same rule as `corpus.REAL_ASSET_CYPHER`).

WHAT THIS DELIBERATELY DOES NOT DO
  It does not hide a showcase row that is fetched by its own id: the id is the capability, and a
  real account has no way to learn one. List, count, aggregate and search reads are the leak
  surface, and `tests/test_tenant_isolation.py` fails the build if a new one is added unscoped.
"""

import asyncio
import json
import time
import uuid
from collections.abc import Mapping

import structlog
from fastapi import HTTPException, status

log = structlog.get_logger(__name__)

# The document pipeline's own name on the rows it writes (quarantine `submitted_by`, audit
# `performed_by`). Only a deviation flag a person raised holds briefs, so every writer and reader must
# use this one value (`brief_engine`, `governance._refuse_settled_elsewhere`, the pipeline, forms).
PIPELINE_SUBMITTER = "extraction_pipeline"

DEMO_PREFIX = "DEMO-"
DEMO_SITES = ("SITE_DEMO", "SITE_DEMO_B")
PUBLIC_PREFIX = "PUB-"
PUBLIC_SITES = {
    "SITE_PUB_CINIZA": "Ciniza Refinery",
    "SITE_PUB_ITC": "ITC Deer Park Terminal",
    "SITE_PUB_HAMMERFEST": "Hammerfest LNG",
    "SITE_PUB_NEYVELI": "Neyveli Power Station",
    "SITE_PUB_PORTO": "Porto Metro Compressor",
    "SITE_PUB_USBR": "Bureau of Reclamation Manuals",
}
# Display names for the showcase sites (scripts/showcase/spec.py SITE_NAME) and the public ones. A site with
# no entry is shown by its id.
SITE_NAMES = {"SITE_DEMO": "Bharuch Complex", "SITE_DEMO_B": "Dahej Tank Farm", **PUBLIC_SITES}

# PostgREST `like` takes `*` as the wildcard.
_LIKES = (f"{DEMO_PREFIX}*", f"{PUBLIC_PREFIX}*")
GUEST_SITES = (*DEMO_SITES, *PUBLIC_SITES)
_SITES_IN = "(" + ",".join(GUEST_SITES) + ")"


def is_demo_user(user: Mapping | None) -> bool:
    """The demo identity is the `demo` role. `None` (internal callers) is a real caller."""
    return bool(user) and user.get("role") == "demo"


# Whether every caller sees the showcase plant (`SHOWCASE_VISIBLE_TO_ALL`, set at startup). Off in code so
# the isolation tests and any script that never starts the API behave as before; the shipped `.env.example`
# turns it on. The demo role always sees it, and its WRITES stay fenced to showcase rows either way.
VISIBLE_TO_ALL = False


def sees_showcase(user: Mapping | None) -> bool:
    """Whether this caller's READS include the showcase plant."""
    return VISIBLE_TO_ALL or is_demo_user(user)


def is_demo_id(value: str | None) -> bool:
    return bool(value) and value.startswith(DEMO_PREFIX)


def is_demo_site(site_id: str | None) -> bool:
    return site_id in DEMO_SITES


def asset_group(value: str | None) -> str | None:
    """`demo` for a showcase id, `public` for a real plant's public record, None for the customer's own."""
    if is_demo_id(value):
        return "demo"
    return "public" if value and value.startswith(PUBLIC_PREFIX) else None


def site_group(site_id: str | None) -> str | None:
    if is_demo_site(site_id):
        return "demo"
    return "public" if site_id in PUBLIC_SITES else None


def feeds_statistics(user: Mapping | None, asset_id: str | None = None) -> bool:
    """Whether an action may feed a statistic that real mode reads (the circuit breaker's overrides,
    the model gate's validation corpus). A showcase action, by the demo role or on a showcase asset,
    must not: the action still succeeds, it just leaves the real statistics alone."""
    return not (is_demo_user(user) or asset_group(asset_id))


# --- what the demo role may write ------------------------------------------------------------
# The demo role is not an admin: a role gate that names `engineer` or `reliability` admits it, one
# that names only `admin` does not (the model gate and provider probes spend quota and write
# statistics, so they stay closed). Every write it does make must land on a showcase row, which the
# guards below check, and a route that is not in DEMO_WRITE_ALLOWED is refused before its handler
# runs (`dependencies.demo_write_fence`). `tests/test_tenant_isolation.py` fails when an allowed
# route has no guard in its handler.

DEMO_ACTS_AS = frozenset({"engineer", "reliability"})

DEMO_DENIED = "The demo account can only change the showcase plant."
PUBLIC_DENIED = "This is a real plant's public record. It can be read and asked about, not changed."


def has_role(user: Mapping | None, *roles: str) -> bool:
    """`user.role in roles`, and also true for the demo role when `roles` names engineer or reliability."""
    role = (user or {}).get("role")
    return role in roles or (role == "demo" and bool(DEMO_ACTS_AS & set(roles)))


def _deny(detail: str = DEMO_DENIED) -> None:
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def guard_asset(user: Mapping | None, asset_id: str | None) -> None:
    """A demo write that names an asset must name a showcase one (and must name one). Nobody writes to a
    public record: an invented work order against a real refinery would be a false statement about it."""
    if asset_group(asset_id) == "public":
        _deny(PUBLIC_DENIED)
    if is_demo_user(user) and not is_demo_id(asset_id):
        _deny()


def guard_site(user: Mapping | None, site_id: str | None) -> None:
    if site_group(site_id) == "public":
        _deny(PUBLIC_DENIED)
    if is_demo_user(user) and not is_demo_site(site_id):
        _deny()


def guard_recipient(user: Mapping | None, recipient_id: str | None) -> None:
    """A demo event may address a brief only to the caller or to a showcase person, never to a real
    account: a demo brief to a real operator lands in their inbox and spends their hourly budget."""
    if is_demo_user(user) and recipient_id and not is_demo_id(recipient_id) and recipient_id != user.get("user_id"):
        _deny()


def own_brief(user: Mapping | None, event: dict) -> dict:
    """The event, with the demo account as the person its brief goes to when it names nobody. Unaddressed,
    a visitor's brief went to the whole showcase site, which every real account also reads."""
    if not is_demo_user(user) or event.get("assigned_technician_id"):
        return event
    return event | {"assigned_technician_id": user.get("user_id")}


def own_event_id(user: Mapping | None, event) -> None:
    """A demo event always gets a server-made id. The caller's choice would be the primary key, so a
    visitor could file an event under the id a plant system is about to send, which then gets a 409."""
    if is_demo_user(user):
        event.event_id = str(uuid.uuid4())


async def guard_work_order(db, user: Mapping | None, work_order_id: str | None) -> None:
    """A demo action may name only a showcase work order. A real work-order id on a showcase asset
    made the real id resolve to the showcase (`work_order_asset`) and, through elicitation, took over
    the real technician's micro-interview. An id nobody has used yet must carry the DEMO mark
    (`WO-DEMO-0042`): the plant may still issue an unmarked one."""
    if not (is_demo_user(user) and work_order_id):
        return

    def assets() -> list:
        events = (
            db.table("operational_events").select("asset_id")
            .filter("payload->>work_order_id", "eq", work_order_id).limit(50).execute()
        )
        sessions = (
            db.table("elicitation_sessions").select("asset_id")
            .eq("work_order_id", work_order_id).limit(50).execute()
        )
        return [r.get("asset_id") for r in (events.data or []) + (sessions.data or [])]

    found = await asyncio.to_thread(assets)
    if any(not is_demo_id(a) for a in found):
        _deny()
    if not found and not (is_demo_id(work_order_id) or f"-{DEMO_PREFIX}" in work_order_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A new work order from the demo account needs DEMO in its id, for example WO-DEMO-0042.",
        )


def guard_document(user: Mapping | None, row: Mapping | None) -> None:
    if document_group(row) == "public":
        _deny(PUBLIC_DENIED)
    if is_demo_user(user) and not is_demo_document(row):
        _deny()


# A showcase quarantine item with no equipment of its own (an off-boarding answer, an ad-hoc note)
# hangs off this placeholder showcase asset, so it is recognised as showcase by its asset id. The
# loader creates the asset. Without it the item would carry a NULL asset, which means "real".
DEMO_GENERAL_ASSET = f"{DEMO_PREFIX}GENERAL"


def guard_person(user: Mapping | None, personnel_id: str | None) -> None:
    """A demo off-boarding programme must be about a showcase person."""
    if is_demo_user(user) and not is_demo_id(personnel_id):
        _deny()


async def work_order_asset(db, work_order_id: str, writer: Mapping | None = None, pinned: str | None = None) -> str | None:
    """The asset a work-order id or tag resolves to (work-order event, then asset id, then confirmed alias).
    With the `writer` of a note, a showcase alias does not capture a real tag (`takes_real_tag`), and with the site
    the writer is `pinned` to, a work order of another plant with the same number does not count."""
    tag = (work_order_id or "").strip()

    def lookup() -> str | None:
        wo = (
            # The work order's first event decides: with no order, two screens resolved one
            # work order to different assets. First by our clock, because the sender writes the other.
            pin_site(db.table("operational_events").select("asset_id"), writer, pinned)
            .filter("payload->>work_order_id", "eq", tag).order("received_at").limit(1).execute()
        )
        if wo.data and wo.data[0].get("asset_id"):
            return wo.data[0]["asset_id"]
        direct = db.table("assets").select("asset_id").eq("asset_id", tag).limit(1).execute()
        if direct.data:
            return direct.data[0]["asset_id"]
        alias = (
            db.table("asset_alias_map").select("canonical_asset_id")
            .eq("alias", tag).eq("confirmed", True).limit(1).execute()
        )
        target = alias.data[0]["canonical_asset_id"] if alias.data else None
        return None if writer is not None and takes_real_tag(writer, tag, target) else target

    return await asyncio.to_thread(lookup)


# table -> (key column, marker column). The marker is the column a showcase row is recognised by:
# an asset or person id with the `DEMO-` prefix, or (events) a showcase site id.
_ROW_MARKERS = {
    "operational_events": ("event_id", "site_id"),
    "briefs": ("brief_id", "asset_id"),
    "knowledge_conflicts": ("conflict_id", "asset_id"),
    "quarantine_items": ("item_id", "asset_id"),
    "moc_items": ("moc_id", "asset_id"),
    "elicitation_sessions": ("session_id", "asset_id"),
    "offboarding_sessions": ("id", "personnel_id"),
    "documents": ("document_id", None),
}


async def row_group(db, table: str, key) -> str | None:
    """The stored row's group (`asset_group`), or `missing` when there is no such row. A row with a NULL
    marker is real by definition."""
    key_col, marker = _ROW_MARKERS[table]
    columns = "access_tags" if table == "documents" else marker
    result = await asyncio.to_thread(
        lambda: db.table(table).select(columns).eq(key_col, key).limit(1).execute()
    )
    row = (result.data or [None])[0]
    if row is None:
        # An approved field note is read by the id it is cited under (`services/field_notes.py`).
        if table == "documents" and str(key).startswith("PROMOTED-"):
            try:
                item_id = str(uuid.UUID(str(key).removeprefix("PROMOTED-")))
            except ValueError:  # the column is a uuid, and would answer anything else with an error
                return "missing"
            return await row_group(db, "quarantine_items", item_id)
        return "missing"
    if table == "documents":
        return document_group(row)
    if marker == "site_id":
        return site_group(row.get(marker))
    return asset_group(row.get(marker))


async def guard_row(db, user: Mapping | None, table: str, key, *, public_ok: bool = False) -> None:
    """A demo action on an existing row must be on a showcase row, and nobody acts on a public record. A
    missing row passes: the handler answers 404 as it always did.

    `public_ok` is for a held scan: judging whether it was read well is part of loading it, and changes nothing."""
    group = await row_group(db, table, key)
    if group == "public" and not public_ok:
        _deny(PUBLIC_DENIED)
    if is_demo_user(user) and group not in ("demo", "missing"):
        _deny()


# By-id reads: the path parameter that names a record, and where to look it up. A real account asking
# for a showcase record gets the 404 a missing record gets (`dependencies.showcase_read_fence`).
READ_BY_ID_TABLE = {
    "document_id": "documents", "brief_id": "briefs", "conflict_id": "knowledge_conflicts", "moc_id": "moc_items",
    "event_id": "operational_events", "session_id": "offboarding_sessions", "item_id": "quarantine_items",
}


async def names_showcase_record(db, path_params: Mapping) -> bool:
    """True when any path parameter of the request names a showcase record or a public one."""
    for name, value in path_params.items():
        if name == "asset_id" and asset_group(value):
            return True
        if name == "site_id" and site_group(value):
            return True
        if name == "work_order_id" and asset_group(await work_order_asset(db, value)):
            return True
        if name in READ_BY_ID_TABLE and await row_group(db, READ_BY_ID_TABLE[name], value) in ("demo", "public"):
            return True
    return False


# Routes the demo role may call with a write method. Each handler guards its own target
# (`guard_*`), except the ones in DEMO_UNGUARDED: they only append to the audit log, or hand out a link
# to the caller's own holding folder (the upload that follows is guarded), or turn alerts on for the caller's
# own browser.
DEMO_UNGUARDED = frozenset({
    ("POST", "/auth/logout"),
    ("POST", "/auth/refresh"),
    ("POST", "/search/synthesize"),
    ("POST", "/search/synthesize/stream"),
    ("POST", "/search/feedback"),
    ("POST", "/search/rca-pack"),
    ("POST", "/audit-log/export"),
    ("POST", "/documents/{document_id}/redacted"),
    ("POST", "/documents/upload-link"),
    ("POST", "/elicitation/upload-link"),
    ("POST", "/alerts/device"),
})
DEMO_GUARDED = frozenset({
    ("POST", "/annotations/"),
    ("POST", "/assets/"),
    ("POST", "/assets/bulk"),
    ("POST", "/assets/{asset_id}/aliases/{alias:path}/confirm"),
    ("POST", "/assets/{asset_id}/aliases/{alias:path}/reject"),
    ("POST", "/briefs/{brief_id}/ack"),
    ("POST", "/briefs/{brief_id}/countersign"),
    ("POST", "/briefs/{brief_id}/feedback"),
    ("POST", "/elicitation/trigger"),
    ("POST", "/elicitation/{work_order_id}/responses"),
    ("POST", "/elicitation/{work_order_id}/voice"),
    ("POST", "/elicitation/info-requests/{item_id}/answer"),
    ("POST", "/elicitation/offboarding/{session_id}/responses"),
    ("POST", "/governance/conflicts/{conflict_id}/resolve"),
    ("POST", "/governance/quarantine/{item_id}/promote"),
    ("POST", "/governance/quarantine/{item_id}/dispute"),
    ("POST", "/governance/quarantine/{item_id}/request-info"),
    ("POST", "/governance/quarantine/{item_id}/settle-recheck"),
    ("POST", "/governance/moc/{moc_id}/approve"),
    ("POST", "/governance/moc/{moc_id}/reject"),
    ("POST", "/governance/moc/{moc_id}/draft"),
    ("POST", "/events/work-order"),
    ("POST", "/events/ptw"),
    ("POST", "/events/shift-handover"),
    ("POST", "/events/alarm"),
    ("POST", "/events/tag-out"),
    ("POST", "/events/inspection-complete"),
    ("POST", "/events/deviation-flag"),
    ("POST", "/events/deviation-flag/{item_id}/photo"),
    ("POST", "/events/deviation-flag/{item_id}/resolve"),
    ("POST", "/events/plant-state"),
    ("POST", "/events/{event_id}/ack"),
    ("POST", "/documents/ingest"),
    ("POST", "/documents/{document_id}/extract-form"),
    ("POST", "/documents/{document_id}/ocr-review/release"),
    ("POST", "/documents/{document_id}/ocr-review/reject"),
    ("POST", "/documents/{document_id}/topology/verify"),
    ("POST", "/documents/{document_id}/supersede"),
})
DEMO_WRITE_ALLOWED = DEMO_UNGUARDED | DEMO_GUARDED


# --- The query builder -------------------------------------------------------------------

def scope(query, user: Mapping | None, column: str, *, nullable: bool = False):
    """Hide showcase rows and public records from a real caller on a `DEMO-`/`PUB-` prefixed text column.

    `nullable=True` keeps rows whose column is NULL (a quarantine item with no asset is real by
    definition: showcase rows always carry a showcase asset). Without it PostgREST's
    `not.like` would drop NULLs.
    """
    if sees_showcase(user):
        return query
    for like in _LIKES:
        query = query.or_(f"{column}.is.null,{column}.not.like.{like}") if nullable else query.not_.like(column, like)
    return query


def same_group(query, asset_id: str | None, column: str = "asset_id"):
    """Keep only rows on equipment of `asset_id`'s own group: a real asset is never reasoned about from the
    showcase plant's pumps or from a public record, even for an account that may read all three."""
    group = asset_group(asset_id)
    if group:
        return query.like(column, f"{DEMO_PREFIX if group == 'demo' else PUBLIC_PREFIX}*")
    for like in _LIKES:
        query = query.not_.like(column, like)
    return query


def scope_site(query, user: Mapping | None, column: str = "site_id", *, nullable: bool = False):
    """Hide showcase sites from a real caller. Same shape as `scope`, for a site column."""
    if sees_showcase(user):
        return query
    if nullable:
        return query.or_(f"{column}.is.null,{column}.not.in.{_SITES_IN}")
    return query.not_.in_(column, list(GUEST_SITES))


def scope_document_site(query, user: Mapping | None, pinned: str | None = None):
    """Hide showcase documents (`access_tags.site_id`) from a real caller, and another plant's from one `pinned` to a site."""
    if pinned:
        sites = ",".join([pinned, *(GUEST_SITES if sees_showcase(user) else ())])
        query = query.or_(f"access_tags->>site_id.is.null,access_tags->>site_id.in.({sites})")
    if sees_showcase(user):
        return query
    col = "access_tags->>site_id"
    return query.or_(f"{col}.is.null,{col}.not.in.{_SITES_IN}")


# --- Neo4j ----------------------------------------------------------------------------------

# Cypher guard for a query that binds assets as `a`. Parameterised (not inlined per caller) so one
# constant serves both audiences, and a caller that forgets to pass `hide_demo` fails loudly with
# "expected parameter" instead of silently showing showcase assets to a real account.
_GUEST_CYPHER = f"(a.asset_id STARTS WITH '{DEMO_PREFIX}' OR a.asset_id STARTS WITH '{PUBLIC_PREFIX}')"
DEMO_VISIBLE_CYPHER = f"($hide_demo = false OR NOT {_GUEST_CYPHER})"

# The site pin for a query that binds assets as `a` and takes `$site_id` (None: every site). A caller
# pinned to a site reads that site, plus the showcase plant when the caller may see it (`$hide_demo`
# false); it never reads another real site.
SITE_PIN_CYPHER = (
    f"($site_id IS NULL OR a.site_id = $site_id OR ($hide_demo = false AND {_GUEST_CYPHER}))"
)


def on_visible_site(user: Mapping | None, row_site: str | None, pinned: str | None) -> bool:
    """Whether a row on `row_site` is readable by a caller whose `site_scope` answer is `pinned`.

    `pinned` None means every site (admin, demo). Otherwise the caller's own site, plus showcase sites
    for a caller that sees the showcase plant.
    """
    return pinned is None or row_site == pinned or (sees_showcase(user) and site_group(row_site) is not None)


def pin_site(query, user: Mapping | None, pinned: str | None, column: str = "site_id"):
    """PostgREST twin of `on_visible_site`: narrow `query` to the caller's site (and the showcase sites)."""
    if not pinned:
        return query
    if sees_showcase(user):
        return query.or_(f"{column}.eq.{pinned},{column}.in.{_SITES_IN}")
    return query.eq(column, pinned)


# Records without a site column of their own: the by-id parameter that names one, and its table.
SITED_BY_LINK = {k: READ_BY_ID_TABLE[k] for k in ("document_id", "conflict_id", "moc_id", "item_id")}
_LINKED_DOCUMENT = {"quarantine_items": "session_context", "moc_items": "conflicting_sources"}
# The same document, for a filter. Only the change that replaces a document has no equipment, and it names the old one.
# A part of a drawing names its drawing as `source_document_id`.
_LINKED_DOCUMENT_ID = {"quarantine_items": ("session_context->>document_id", "session_context->>source_document_id"),
                       "moc_items": ("conflicting_sources->0->>old",)}


def _document_behind(table: str, row: Mapping) -> str | None:
    """The document a review item or a change without equipment is about."""
    held = row.get(_LINKED_DOCUMENT[table])
    if table == "moc_items":
        held = held[0] if isinstance(held, list) and held else None
    return (held.get("document_id") or held.get("source_document_id") or held.get("old")) if isinstance(held, dict) else None


async def record_site(db, table: str, key) -> str | None:
    """The site a record belongs to: its equipment's, else the one a review item names, else its document's. None when there is no such record, or
    nothing on it names a site."""
    def first(name: str, columns: str, column: str, value) -> dict | None:
        return (db.table(name).select(columns).eq(column, value).limit(1).execute().data or [None])[0]

    def lookup(table: str, key) -> str | None:
        if table == "documents" and str(key).startswith("PROMOTED-"):
            table, key = "quarantine_items", str(key).removeprefix("PROMOTED-")
        if table == "documents":
            row = first(table, "access_tags", "document_id", key)
            if not row or (site := (row.get("access_tags") or {}).get("site_id")):
                return row and site
            # Filed by an account with no site: the plant of the equipment it is about, when that is one plant.
            linked = [r["asset_id"] for r in db.table("document_asset_links").select("asset_id").eq("document_id", key).execute().data or []]
            sites = {r["site_id"] for r in db.table("assets").select("site_id").in_("asset_id", linked).execute().data or []} if linked else set()
            return sites.pop() if len(sites) == 1 else None
        if table != "moc_items":
            try:
                uuid.UUID(str(key))
            except ValueError:  # the column is a uuid, and would answer anything else with an error
                return None
        extra = _LINKED_DOCUMENT.get(table)
        row = first(table, f"asset_id, {extra}" if extra else "asset_id", _ROW_MARKERS[table][0], key)
        if not row:
            return None
        if row.get("asset_id"):
            return (first("assets", "site_id", "asset_id", row["asset_id"]) or {}).get("site_id")
        if table == "quarantine_items" and (site := (row["session_context"] or {}).get("site_id")):
            return site
        document_id = _document_behind(table, row) if extra else None
        return lookup("documents", document_id) if document_id else None

    return await asyncio.to_thread(lookup, table, key)


def pin_records(query, user: Mapping | None, pinned: str | None, table: str, *, guests: bool = True):
    """`pin_site` for a table without a site column: leaves out what belongs to another plant's equipment or document.
    A row that names neither stays, as it does by id (`record_site`). Without `guests` the showcase goes too: what is
    told about one plant counts only its own."""
    if not pinned:
        return query
    sites = "(" + ",".join(json.dumps(s, ensure_ascii=False) for s in (pinned, *(GUEST_SITES if guests and sees_showcase(user) else ()))) + ")"
    query = query.not_.filter("asset_id", "asset_elsewhere", sites)
    for path in _LINKED_DOCUMENT_ID.get(table, ()):
        query = query.or_(f"asset_id.not.is.null,{path}.not.document_elsewhere.{sites}")
    if table == "quarantine_items":
        path = "session_context->>site_id"
        query = query.or_(f"asset_id.not.is.null,{path}.is.null,{path}.in.{sites}")
    return query


def present_asset(row: dict) -> dict:
    """The row as the UI should show it: the `DEMO-GENERAL` placeholder asset (it exists only so an item
    with no equipment still carries a showcase marker) is shown as no asset at all."""
    if row.get("asset_id") == DEMO_GENERAL_ASSET:
        row["asset_id"] = None
    return row


def link_allowed(group: str | None, asset_id: str | None) -> bool:
    """Whether the ingest pipeline may link a document of `group` to a resolved asset: only to equipment of the
    same group, so a showcase page can never pile edges onto a real asset (the extractor does name assets a page
    does not). An unresolved tag (None) is left to the caller, as before."""
    return not asset_id or asset_group(asset_id) == group


def takes_real_tag(user: Mapping | None, tag: str, asset_id: str | None) -> bool:
    """Whether a tag reached a showcase asset only through an alias, for a caller who is not the demo role.

    The showcase plant has its own aliases ("P-1101A" for DEMO-P-1101A), and the demo role can confirm
    more, so a real event or note carrying that tag was filed on the showcase asset and lost to its own."""
    return asset_id != tag and is_demo_id(asset_id) and not is_demo_user(user) or (
        asset_id != tag and asset_group(asset_id) == "public"
    )


def hides_demo(user: Mapping | None) -> bool:
    """Value for the `hide_demo` Cypher parameter: true unless this caller's reads include the showcase."""
    return not sees_showcase(user)


# --- Elasticsearch / Qdrant -----------------------------------------------------------------
# Showcase documents and assets are indexed into a sibling collection or index named `<base>_demo`,
# in the same Qdrant cluster and Elasticsearch. Real callers never query it; the demo role queries it
# as well as the real one. Creating the Qdrant collection is a cloud write, so it is done by the
# loader (`scripts/load_showcase.py`) and never at startup: nothing here adds it to
# `ensure_collections`.

# Public records of real plants live the same way in `<base>_public`.

DEMO_STORE_SUFFIX = "_demo"


def demo_store(base: str) -> str:
    """Name of the showcase sibling of a collection or index."""
    return store_for(base, "demo")


def store_for(base: str, group: str | None) -> str:
    """Where a write goes: the group's own sibling, or the base for the customer's own data."""
    return base if group is None else base + (DEMO_STORE_SUFFIX if group == "demo" else "_public")


def every_store(base: str) -> str:
    """The index names to look a record up in by its id, which is unique across the three."""
    return ",".join(store_for(base, group) for group in (None, "demo", "public"))


def is_demo_document(row: Mapping | None) -> bool:
    """A `documents` row (or pipeline metadata) that belongs to the showcase."""
    return document_group(row) == "demo"


def document_group(row: Mapping | None) -> str | None:
    """The group (`asset_group`) of a `documents` row or of pipeline metadata.

    Marked by `access_tags.site_id`, which the upload route stamps from the uploader's site; the
    pipeline metadata carries `site_id` directly, and a showcase asset is a second signal.
    """
    row = row or {}
    tags = row.get("access_tags") or {}
    return site_group(tags.get("site_id")) or site_group(row.get("site_id")) or asset_group(row.get("asset_id"))


# --- audit_log ------------------------------------------------------------------------------
# An audit row has no asset or site column, so it is marked three ways: the actor is the demo
# identity, the entity is a showcase id, or the row says so in `details.tenant` (system rows, such
# as an SLA escalation of a showcase conflict, that no demo user performed).

_DEMO_IDS_TTL = 600.0
# Fetched-at starts at -inf, not 0.0: `time.monotonic()` is the machine's uptime, so on a host booted less
# than ten minutes ago "now minus 0" is under the TTL and the first call would return the empty list.
_demo_ids: tuple[float, list[str]] = (float("-inf"), [])


async def demo_user_ids(db) -> list[str]:
    """Auth user ids whose `app_metadata.role` is `demo`, cached for ten minutes.

    ponytail: one `list_users` call (the project has a handful of accounts) instead of a column
    on every audit insert. Add `details.tenant` at the insert sites if the account list grows.
    """
    global _demo_ids
    if time.monotonic() - _demo_ids[0] < _DEMO_IDS_TTL:
        return _demo_ids[1]
    from api.dependencies import auth_metadata

    try:
        users = await asyncio.to_thread(lambda: db.auth.list_users())
        ids = [u.id for u in users if auth_metadata(u).get("role") == "demo"]
    except Exception as exc:  # noqa: BLE001
        # Keeps the last good list. Before any lookup has succeeded that list is empty, so the demo
        # identity's own rows show to a real caller until one does (the entity and `details.tenant`
        # filters in `scope_audit` still apply). Deliberate: a failed lookup never fails the read
        # (tests/test_tenant_isolation.py). Nothing is cached, so the next read tries again. Only
        # reachable with SHOWCASE_VISIBLE_TO_ALL off.
        log.warning("tenant.demo_users_lookup_failed", error=str(exc), have_last_good=bool(_demo_ids[1]))
        return _demo_ids[1]
    _demo_ids = (time.monotonic(), ids)
    return ids


def audit_marker(asset_id: str | None) -> dict:
    """Extra `audit_log.details` for a system row about showcase data, so `scope_audit` can hide it."""
    return tenant_tag(asset_group(asset_id))


def tenant_tag(group: str | None) -> dict:
    return {"tenant": group} if group else {}


async def scope_actor(query, user: Mapping | None, db, column: str):
    """Hide rows performed by the demo identity (`column` holds an auth user id) from a real caller."""
    if sees_showcase(user):
        return query
    ids = await demo_user_ids(db)
    return query.not_.in_(column, ids) if ids else query


async def scope_audit(query, user: Mapping | None, db):
    """Hide showcase audit rows from a real caller."""
    if sees_showcase(user):
        return query
    query = await scope_actor(query, user, db, "performed_by")
    query = scope(query, user, "entity_id", nullable=True)
    return query.or_("details->>tenant.is.null,details->>tenant.not.in.(demo,public)")
