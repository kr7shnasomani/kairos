"""
Registering equipment (Layer 1): the plant's own spelling of a tag, parents, and lists where some rows are odd.

A plant's list is stored row by row and what could not be used is reported by row, never dropped: a list in which 50 of
60 pumps were lost answered "already registered" when it was sent again.
"""

import asyncio
import re
import unicodedata
from collections.abc import Iterable
from typing import Any

import structlog

from api.dsql import every_row
from api.services import tenant
from api.services.graph import GraphService

log = structlog.get_logger(__name__)

_AT_ONCE = 50


def safe_id(spelling: str) -> str | None:
    """The id of equipment that the plant spells this way. An id is part of links and keys, so "P-101 A/B" becomes
    P-101_A_B. None when letters or digits would be lost: two Hindi tags would both become "101"."""
    text = unicodedata.normalize("NFKC", spelling).strip()
    if any(c.isalnum() and not c.isascii() for c in text):
        return None
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._-")[:64] or None


def alike(tag: str) -> tuple[str, ...]:
    """What is left of a tag without signs, case and leading zeros: X-H1, x_h01 and XH1 are alike, P-10-1 and P-101 are not."""
    text = re.sub(r"(?<=[^\W\d_])[\W_]+(?=[^\W\d_])", "", unicodedata.normalize("NFKC", tag).upper())
    return tuple(part.lstrip("0") or "0" for part in re.findall(r"\d+|[^\W\d_]+", text))


async def targets(db, names: Iterable[str]) -> dict[str, str]:
    """`{name: asset id}` for the names that are a confirmed other name of an asset."""
    found: dict[str, str] = {}
    names = sorted(set(names))
    for i in range(0, len(names), 100):  # the names travel in the request
        rows = await asyncio.to_thread(
            lambda part=names[i:i + 100]: db.table("asset_alias_map").select("alias, canonical_asset_id").in_("alias", part).eq("confirmed", True).execute()
        )
        found |= {r["alias"]: r["canonical_asset_id"] for r in rows.data or []}
    return found


def own_names(db, asset_ids: Iterable[str]) -> dict[str, set[str]]:
    """`{asset id: every name it goes by at its plant}`: its id, its confirmed other names, and the plant's tag for it.
    The tag counts by itself: a name can mean one asset only, and the plant that came second still prints its own P-101."""
    names, ids = {a: {a} for a in asset_ids}, sorted(set(asset_ids))
    for i in range(0, len(ids), 200):  # the ids travel in the request
        part = ids[i:i + 200]
        for r in db.table("asset_alias_map").select("alias, canonical_asset_id, confirmed").in_("canonical_asset_id", part).execute().data or []:
            if r["confirmed"]:
                names[r["canonical_asset_id"]].add(r["alias"])
        for r in db.table("assets").select("asset_id, tag_number").in_("asset_id", part).execute().data or []:
            if r.get("tag_number"):
                names[r["asset_id"]].add(r["tag_number"])
    return names


def carriers(db, names: Iterable[str]) -> dict[str, dict[str, str | None]]:
    """`{name: {asset id: site}}`, everything a name can mean: the equipment with this id, the one with this confirmed
    other name, and every one that carries it as its tag. Two units of one plant both have a P-101."""
    names, meant, sites = sorted(set(names)), {}, {}
    for i in range(0, len(names), 100):  # the names travel in the request
        part = names[i:i + 100]
        for r in db.table("asset_alias_map").select("alias, canonical_asset_id").in_("alias", part).eq("confirmed", True).execute().data or []:
            meant.setdefault(r["alias"], set()).add(r["canonical_asset_id"])
        for r in db.table("assets").select("asset_id, site_id, tag_number").in_("tag_number", part).execute().data or []:
            meant.setdefault(r["tag_number"], set()).add(r["asset_id"])
            sites[r["asset_id"]] = r.get("site_id")
    ids = sorted({*names, *(a for found in meant.values() for a in found)} - sites.keys())
    for i in range(0, len(ids), 100):
        sites |= {r["asset_id"]: r.get("site_id") for r in db.table("assets").select("asset_id, site_id").in_("asset_id", ids[i:i + 100]).execute().data or []}
    return {n: {a: sites[a] for a in sorted({n, *meant.get(n, ())}) if a in sites} for n in names}


def shared_names(db, names: dict[str, set[str]]) -> dict[str, dict[str, list[str]]]:
    """Of `{asset id: its names}`, the names that other equipment of the same plant goes by too: `{asset id: {name: the others}}`.
    Such a name on a drawing or a flag says nothing about which of them is meant."""
    known = carriers(db, {n for own in names.values() for n in own})
    sites = {a: s for found in known.values() for a, s in found.items()}
    return {a: {n: others for n in own if (others := [o for o, site in known[n].items() if o != a and site == sites.get(a)])} for a, own in names.items()}


async def keep_names(db, asset_id: str, names: Iterable[str | None], by: str) -> list[str]:
    """Files the plant's own spellings as confirmed names of the asset, so events, documents and drawings that use them
    find it. Returns those that already mean another asset."""
    names = {n.strip() for n in names if n and n.strip() and n.strip() != asset_id}
    if tenant.asset_group(asset_id) == "demo":  # a showcase asset never takes a real plant's tag
        names = {n for n in names if n.startswith(tenant.DEMO_PREFIX)}
    taken = sorted(await _table_rows(db, names))  # the name is an asset of its own
    for name in sorted(names.difference(taken)):
        held = (await asyncio.to_thread(
            lambda n=name: db.table("asset_alias_map").select("canonical_asset_id, confirmed").eq("alias", n).limit(1).execute()
        )).data
        own = {"canonical_asset_id": asset_id, "alias_source": "register", "confidence": 1.0, "confirmed": True, "confirmed_by": by}
        if held and held[0]["confirmed"]:
            if held[0]["canonical_asset_id"] != asset_id:
                taken.append(name)
        elif held:  # a guess of the pipeline gives way to the register
            await asyncio.to_thread(lambda n=name: db.table("asset_alias_map").update(own).eq("alias", n).eq("confirmed", False).execute())
        else:
            await asyncio.to_thread(lambda n=name: db.table("asset_alias_map").insert({"alias": n, **own}).execute())
    return taken


async def looks_like(db, asset_ids: Iterable[str], site_id: str | None) -> dict[str, list[str]]:
    """`{asset id: other assets of the same plant written almost the same}`: often one machine registered twice."""
    rows = await asyncio.to_thread(every_row, db.table("assets").select("asset_id, tag_number, site_id").order("asset_id"))
    groups: dict[tuple, set[str]] = {}
    for r in rows:
        if site_id is None or r["site_id"] == site_id:
            for name in {r["asset_id"], r["tag_number"]}:
                groups.setdefault((r["site_id"], alike(name)), set()).add(r["asset_id"])
    wanted = set(asset_ids)
    out: dict[str, set[str]] = {}
    for same in groups.values():
        for asset_id in same & wanted:
            if len(same) > 1:
                out.setdefault(asset_id, set()).update(same - {asset_id})
    return {a: sorted(others) for a, others in out.items()}


async def _table_rows(db, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    ids, found = sorted(set(ids)), {}
    for i in range(0, len(ids), 100):
        rows = await asyncio.to_thread(
            lambda part=ids[i:i + 100]: db.table("assets").select("asset_id, site_id, tag_number, parent_asset_id").in_("asset_id", part).execute()
        )
        found |= {r["asset_id"]: r for r in rows.data or []}
    return found


async def by_tag(db, tags: Iterable[str]) -> dict[tuple[str, str], str]:
    """`{(site, tag number): asset id}` for the tags that are registered."""
    tags, found = sorted(set(tags)), {}
    for i in range(0, len(tags), 100):
        rows = await asyncio.to_thread(
            lambda part=tags[i:i + 100]: db.table("assets").select("asset_id, tag_number, site_id").in_("tag_number", part).execute()
        )
        found |= {(r["site_id"], r["tag_number"]): r["asset_id"] for r in rows.data or []}
    return found


async def standing(graph: GraphService, db, wanted: dict[str, str]) -> tuple[set[str], set[str]]:
    """For `{asset id: site}`: (registered already, used at another plant). One that a failed import left in the graph
    alone is neither: its page opened, and every event about it was refused. Two plants both have a P-101, and the
    second was told that its own was registered."""
    if not wanted:
        return set(), set()
    table, nodes, names = await asyncio.gather(_table_rows(db, wanted), graph.existing_assets(list(wanted)), targets(db, wanted))
    names = {n: t for n, t in names.items() if t != n and not tenant.asset_group(t)}
    owners = await _table_rows(db, names.values())
    here, elsewhere = set(), set()
    for asset_id, site in wanted.items():
        rows = [r["site_id"] for r in (table.get(asset_id), owners.get(names.get(asset_id, ""))) if r]
        if any(s != site for s in [*rows, *([nodes[asset_id]] if asset_id in nodes else [])]):
            elsewhere.add(asset_id)
        elif asset_id in names or (asset_id in table and asset_id in nodes):
            here.add(asset_id)
    return here, elsewhere


async def store(graph: GraphService, db, rows: list[tuple[int, str, Any]], by: str, now: str) -> tuple[list[tuple[int, str, Any]], list[dict], list[dict]]:
    """Stores `(row number, asset id, row)` without parents, so the order of the list does not matter.
    Returns (stored, failed, names that already mean another asset)."""
    held = await _table_rows(db, [asset_id for _, asset_id, _ in rows])

    async def one(idx: int, asset_id: str, row: Any):
        facts = {k: getattr(row, k) for k in ("tag_number", "name", "equipment_class", "criticality", "site_id", "facility_id", "eam_source")}
        try:
            # The table first: it lets one plant have an id, where the graph would keep whoever came first.
            if asset_id not in held:
                try:
                    await asyncio.to_thread(lambda: db.table("assets").insert({
                        "asset_id": asset_id, **facts, "identity_confirmed": True, "identity_confirmed_by": by, "identity_confirmed_at": now,
                    }).execute())
                except Exception:
                    # Two people sent the same list in the same moment: the other one stored this very machine.
                    there = (await _table_rows(db, [asset_id])).get(asset_id)
                    if not there or there["site_id"] != row.site_id or not row.tag_number == there.get("tag_number"):
                        raise
            await graph.create_asset_node({"asset_id": asset_id, **facts, "identity_confirmed": True})
        except Exception as exc:  # noqa: BLE001 - one row never stops the others, and it is reported
            log.warning("asset.bulk_row_failed", row=idx, asset_id=asset_id, error=str(exc))
            return "it could not be stored. Send the list again"
        try:
            return await keep_names(db, asset_id, (row.asset_id, row.tag_number), by)
        except Exception as exc:  # noqa: BLE001 - the asset is stored. Somebody else filed the name in the same moment
            log.warning("asset.bulk_names_failed", row=idx, asset_id=asset_id, error=str(exc))
            try:
                return await keep_names(db, asset_id, (row.asset_id, row.tag_number), by)
            except Exception:  # noqa: BLE001
                return [n for n in (row.asset_id, row.tag_number) if n and n != asset_id]

    stored, failed, taken = [], [], []
    for i in range(0, len(rows), _AT_ONCE):
        part = rows[i:i + _AT_ONCE]
        for (idx, asset_id, row), result in zip(part, await asyncio.gather(*(one(*r) for r in part)), strict=True):
            if isinstance(result, str):
                failed.append({"row": idx, "asset_id": asset_id, "error": result})
                continue
            stored.append((idx, asset_id, row))
            taken += [{"row": idx, "asset_id": asset_id, "tag": name} for name in result]
    return stored, failed, taken


async def link_parents(graph: GraphService, db, rows: list[tuple[int, str, str]], site_id: str | None) -> list[dict]:
    """Links `(row number, asset id, parent as the plant writes it)` after every row is stored. Returns the rows whose
    parent is not registered at this plant: they are stored without one. An asset that has a parent keeps it."""
    if not rows:
        return []
    names = {parent for *_, parent in rows}
    known = await asyncio.to_thread(carriers, db, names)
    held = await _table_rows(db, [*(safe_id(n) or n for n in names), *(a for found in known.values() for a in found), *(asset_id for _, asset_id, _ in rows)])
    limit, missing = asyncio.Semaphore(_AT_ONCE), []

    async def one(idx: int, asset_id: str, name: str) -> None:
        site = (held.get(asset_id) or {}).get("site_id")
        here = [a for a in known[name] or [safe_id(name) or name] if a in held and held[a]["site_id"] == site]
        parent = held[name] if name in here else held[here[0]] if len(here) == 1 else None  # on two machines the tag says nothing
        fits = (parent and parent["asset_id"] != asset_id and site_id in (None, parent["site_id"])
                and tenant.asset_group(parent["asset_id"]) == tenant.asset_group(asset_id))
        if not fits or asset_id not in held:
            missing.append({"row": idx, "asset_id": asset_id, "parent_asset_id": name})
            return
        if held[asset_id].get("parent_asset_id"):
            return
        async with limit:
            try:
                await graph.link_parent(parent["asset_id"], asset_id)
                await asyncio.to_thread(lambda: db.table("assets").update({"parent_asset_id": parent["asset_id"]}).eq("asset_id", asset_id).execute())
            except Exception as exc:  # noqa: BLE001 - the asset is stored; the link is reported and made when the list is sent again
                log.warning("asset.parent_link_failed", asset_id=asset_id, parent=parent["asset_id"], error=str(exc))
                missing.append({"row": idx, "asset_id": asset_id, "parent_asset_id": name})

    await asyncio.gather(*(one(*r) for r in rows))
    return sorted(missing, key=lambda m: m["row"])
