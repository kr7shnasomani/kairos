"""Changing `quarantine_items.session_context` without losing somebody else's change.

The column is one JSON value, written whole. A reviewer's question, the sender's answer, a second report and a
promotion can all land on one item at the same moment, so each write counts up `rev` and applies only to the
version it was read from.
"""

from typing import Any

from fastapi import HTTPException, status


def changed(context: dict | None, **values: Any) -> dict[str, Any]:
    context = context or {}
    return {**context, **values, "rev": int(context.get("rev") or 0) + 1}


def still(query, context: dict | None):
    """Narrow an update to the version `context` was read from. It then finds no row if anyone wrote since."""
    rev = (context or {}).get("rev")
    return query.is_("session_context->rev", "null") if rev is None else query.eq("session_context->>rev", str(rev))


def refuse_unseen(context: dict | None, seen: int | None) -> None:
    """An answer or a report that arrived after the reviewer opened the item is not approved unread."""
    if (context or {}).get("rev") != seen:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This item changed after you opened it. Read it again before you decide.",
        )
