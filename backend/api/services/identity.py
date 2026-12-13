"""Readable names for user ids stored on records (uploader, plant-state setter, reviewer)."""

import asyncio
import re

import structlog

from api.services.tenant import SITE_NAMES

log = structlog.get_logger(__name__)

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
# ponytail: process-lifetime cache — a user's display name effectively never changes mid-demo; restart
# the API to pick up a rename.
_name_cache: dict[str, str | None] = {}


async def display_names(supabase, user_ids) -> dict[str, str]:
    """`{user_id: name}` for the auth users among `user_ids`, for list views that show many rows.

    Only UUID-shaped ids are looked up: queues and logs also carry service names ("extraction_pipeline")
    and people named by a source system ("Suresh Yadav"), which already read correctly as they are.
    A site's shared brief queue (`site-<SITE_ID>`, a brief with no assigned technician) reads as
    "<site name> site queue", not as a person.
    """
    names: dict[str, str] = {
        u: f"{SITE_NAMES.get(u[5:], u[5:])} site queue" for u in user_ids if u and u.startswith("site-") and u[5:]
    }
    for uid in {u for u in user_ids if u and _UUID_RE.match(u)}:
        if uid not in _name_cache:
            _name_cache[uid] = await display_name(supabase, uid)
        if _name_cache[uid]:
            names[uid] = _name_cache[uid]
    return names


def readable_signer(names: dict[str, str], value: str | None) -> str | None:
    """The name to print for a stored signer: the looked-up name for an auth UUID, the value itself
    when it is already a person's name (showcase rows store "Prakash Menon"), else `None`. An
    unresolved UUID is never printed, and the caller never fills the gap with the viewer's identity."""
    if not value:
        return None
    return names.get(value) or (None if _UUID_RE.match(value) else value)


async def display_name(supabase, user_id: str | None) -> str | None:
    """Auth user's `name` from `app_metadata`, else the email local part; `None` when not an auth user.

    `user_metadata` is editable by the user (PUT /auth/v1/user), so a name read from it would let
    anyone appear as someone else on a PTW sign-off. `app_metadata` is service-role-only.

    Loaders and connectors write non-UUID ids ("demo-loader", "eam-sync-service"), so a failed lookup
    is normal and must never fail the read that asked for it.
    """
    if not user_id:
        return None
    try:
        user = await asyncio.to_thread(lambda: supabase.auth.admin.get_user_by_id(user_id).user)
    except Exception:  # noqa: BLE001 — display nicety only
        return None
    from api.dependencies import auth_metadata

    meta = auth_metadata(user)
    return meta.get("name") or (user.email or "").split("@")[0] or None
