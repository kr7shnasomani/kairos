"""
What a brief says about equipment, worked out from stored rows: its failures, its isolation points, the devices of
a permit and the permits before it. No look-ups and no model: `brief_engine` reads the rows and this words them.
"""

import asyncio
import functools
import json
import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from api.dsql import every_row
from api.services import tenant
from api.services.asset_register import own_names
from api.services.field_notes import KINDS, note_date, note_text
from api.services.tags import mentions, prints, shaped_tags
from api.services.timeline import as_utc
from api.utils.failure_families import failure_family, known_code

# How long after an earlier permit an event on its equipment still counts as what came of it.
OUTCOME_DAYS = 14
# Two reports of one alarm come within this; the event intake joins them over the same time.
_SAME_ALARM = timedelta(minutes=10)

# --- words ---------------------------------------------------------------------------------------

_URGENCY = {
    "critical": "critical", "emergency": "critical", "high": "high", "urgent": "high", "major": "high",
    "normal": "normal", "medium": "normal", "moderate": "normal", "warning": "normal", "routine": "normal", "standard": "normal", "planned": "normal",
    "low": "low", "minor": "low", "info": "low", "information": "low",
    "kritisch": "critical", "hoch": "high", "mittel": "normal", "niedrig": "low", "alta": "high", "media": "normal", "baja": "low", "haute": "high", "moyenne": "normal", "basse": "low",
}


def urgency(word: str | None) -> str:
    """critical, high, normal or low for a source system's own word. One nobody knows ("1", "sehr hoch") is high: a
    person looks. The event list called HIGH and Critical normal, because it knew only small letters."""
    word = " ".join(str(word or "").split()).lower()
    if not word or word in _URGENCY:
        return _URGENCY.get(word, "normal")
    # "4-Low", "3 (medium)". "Not critical" and "1" are for a person.
    known = [] if re.search(r"\b(?:no|non|not|nicht)\b", word) else [_URGENCY[w] for w in re.findall(r"[^\W\d_]+", word) if w in _URGENCY]
    return next((level for level in ("critical", "high", "normal", "low") if level in known), "high")


def also_sent(event: dict[str, Any]) -> list[str]:
    """One line with what the source system sent that Kairos has no field for."""
    extra = event.get("extra") or {}
    words = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str) for k, v in list(extra.items())[:12]}
    said = [f"{k.replace('_', ' ')}: {clip(v, 600)}" + (f" ({len(v) - 600} letters more in the source system)" if len(v) > 600 else "") for k, v in words.items()]
    more = f"; and {len(extra) - 12} more" if len(extra) > 12 else ""
    return [f"\nAlso sent, not checked by Kairos: {'; '.join(said)}{more}"] if said else []



def sent_status(payload: dict[str, Any]) -> str:
    """`, sent with the status “closed”`. Kairos has no field for it, and "nobody reports it closed" stood beside it."""
    said = next((str(v) for k, v in (payload.get("extra") or {}).items() if re.search(r"stat(?:us|e)$", k, re.IGNORECASE) and isinstance(v, str | int) and str(v).strip()), "")
    return f", sent with the status “{clip(said, 40)}”" if said else ""


def at(row: dict[str, Any]) -> datetime:
    found = datetime.fromisoformat(row["occurred_at"].replace("Z", "+00:00"))
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def when(ts: Any) -> str:
    """'8 Oct 2026, 11:56 UTC' for an ISO string or datetime; anything unparseable is returned as is."""
    try:
        dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return str(ts)
    zone = ""
    if dt.tzinfo is not None:  # without an offset no zone is claimed
        dt, zone = dt.astimezone(UTC), " UTC"
    return f"{dt.day} {dt:%b %Y, %H:%M}{zone}"


def day(ts: Any) -> str:
    return when(ts).split(",")[0]


PERMIT_WORK = {
    "isolation": "isolation work",
    "hot_work": "hot work",
    "confined_space": "confined-space entry",
    "high_pressure_line": "high-pressure line work",
}


def _key(code: str | None) -> str:
    return (code or "").replace("-", "_").strip().lower()


def permit_type(code: str | None) -> str:
    """The permit type as an operator says it: `high_pressure_line` -> "high-pressure line work"."""
    key = _key(code)
    return PERMIT_WORK.get(key) or (f"{key.replace('_', ' ')} work" if key else "work")


def clip(text: str, limit: int = 80) -> str:
    """Shorten a clause for a brief line, marked as shortened: a bare cut read "includin"."""
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def count(n: int, noun: str, plural: str | None = None) -> str:
    """`3 alarms`, `1 alarm`: a headline counts in words, never `alarm(s)`."""
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def list_heading(label: str, total: int, shown: int, noun: str | None = None) -> str:
    """`Open work orders, 10 (showing 5):`. A capped list said "(10):" and then listed five."""
    return f"{label}, {count(total, noun) if noun else total}" + (f" (showing {shown})" if total > shown else "") + ":"


# --- work orders ---------------------------------------------------------------------------------


@dataclass
class Job:
    """One work order. It is reported when it opens and again when it closes, and only the second report has notes."""

    number: str
    asset_id: str
    opened: datetime
    code: str = ""
    description: str = ""
    notes: str = ""
    closed: datetime | None = None


def jobs(rows: list[dict[str, Any]], skip: str | None = None) -> list[Job]:
    """The work orders reported in `rows`, each once, newest first. `skip` is the one the brief is about."""
    found: dict[tuple[str, str], Job] = {}  # two plants can give the same number
    for row in sorted((r for r in rows if r["event_type"] == "work_order_created"), key=at):
        body = row.get("payload") or {}
        number = body.get("work_order_id") or row["event_id"]
        if number == skip:
            continue
        job = found.setdefault((row["asset_id"], number), Job(number, row["asset_id"], at(row)))
        job.code = known_code(body.get("failure_code")) or job.code
        job.description = body.get("description") or job.description
        if notes := (body.get("close_notes") or "").strip():
            job.notes, job.closed = notes, at(row)
        elif job.closed and at(row) > job.closed:  # opened again since
            job.closed = None
    return sorted(found.values(), key=lambda j: j.opened, reverse=True)


def _job_line(job: Job, *, asset: bool = False) -> str:
    # Nothing but a closing report says a job ended, so its absence is said as that and not as "still open".
    told = f"closed, “{clip(job.notes, 120)}”" + ("" if job.closed else ", and reported again since") if job.notes else f"{clip(job.description, 100) or 'no description'}. No closing notes on record"
    return f"  • {day(job.opened)}, {job.code or 'no failure code'}{f' on {job.asset_id}' if asset else ''}: {told}"


def same_kind(found: list[Job], code: str | None) -> list[Job]:
    """Those of the failure family of `code`; none when the code is blank."""
    family = failure_family(code)
    return [j for j in found if failure_family(j.code) == family] if family else []


def history_lines(found: list[Job], code: str | None) -> list[str]:
    if not found:
        return ["\nFailure history: no earlier work order on record."]
    same = same_kind(found, code)
    shown = sorted((same + [j for j in found if j not in same])[:5], key=lambda j: j.opened, reverse=True)
    lines = [f"\n{list_heading('Failure history', len(found), len(shown), 'earlier work order')}"]
    if same:
        lines.append(f"  {count(len(same), 'failure')} of the same kind as {known_code(code)}, the last on {day(same[0].opened)}.")
    return lines + [_job_line(j) for j in shown]


# --- what every brief about one asset carries ----------------------------------------------------


@dataclass
class Story:
    """An asset's background. A part that could not be read is None and is left out, never shown as "none"."""

    jobs: list[Job] | None
    conflicts: list[dict[str, Any]] | None
    changes: list[dict[str, Any]] | None
    notes: list[dict[str, Any]] | None
    similar: tuple[list[Job], int] | None = None  # (on this site, how many on other sites); None also when no code was given
    unchecked: list[str] = field(default_factory=list)

    def lines(self, code: str | None = None) -> list[str]:
        out = history_lines(self.jobs, code) if self.jobs is not None else []
        if self.similar is not None:
            out += similar_lines(*self.similar)
        if self.changes:
            out.append(f"\n{list_heading('Changes not approved yet', len(self.changes), 3)}")
            out += [f"  • {c.get('moc_id', '?')}, {str(c.get('status') or 'open').replace('_', ' ')}: {clip(c.get('description', ''), 120)}" for c in self.changes[:3]]
        return out + conflict_lines(self.conflicts or []) + note_lines(self.notes or [])


def similar_lines(here: list[Job], elsewhere: int) -> list[str]:
    if not here and not elsewhere:
        return ["\nThe same failure on similar equipment: none on record in the last 3 years."]
    lines = [f"\n{list_heading('The same failure on similar equipment', len(here) + elsewhere, min(len(here), 3) if here else elsewhere)}"]
    lines += [_job_line(j, asset=True) for j in here[:3]]
    # A pattern may cross a site, the words of a work order may not (see `cross_site`).
    return lines + ([f"  {count(elsewhere, 'work order')} at other sites."] if elsewhere else [])


def conflict_lines(conflicts: list[dict[str, Any]]) -> list[str]:
    names = sorted({f"{str(c['parameter']).replace('_', ' ').lower()} on {c['asset_id']}" for c in conflicts if c.get("parameter")})
    return [f"\n⚠ Open knowledge conflicts on: {', '.join(names)}. Resolve via governance before acting."] if names else []


def written_notes(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items a person wrote: the pipeline files its own doubts about a document in the same queue."""
    return [i for i in items if i.get("submitted_by") != tenant.PIPELINE_SUBMITTER and (i.get("input_type") in KINDS or i.get("input_type") == "deviation_flag")]


def note_lines(items: list[dict[str, Any]]) -> list[str]:
    notes = sorted(written_notes(items), key=lambda i: str(note_date(i) or ""), reverse=True)
    if not notes:
        return []
    lines = [f"\n⚠ {list_heading('Unverified, not yet reviewed by engineering', len(notes), min(len(notes), 5))}"]
    for i in notes[:5]:
        kind = KINDS.get(i["input_type"], "Drawing deviation")
        said = note_text(i) or (i.get("content") if i["input_type"] == "deviation_flag" else "") or "not transcribed yet"
        asset = tenant.present_asset({"asset_id": i.get("asset_id")})["asset_id"] or "No equipment"
        lines.append(f"  • {asset}, {kind.lower()}{f' of {day(d)}' if (d := note_date(i)) else ''}: “{clip(said, 160)}”")
    return lines


# --- the devices of a permit ---------------------------------------------------------------------


_NO_FAULT = frozenset({
    "passed", "pass", "conditional", "ok", "okay", "good", "satisfactory", "acceptable", "accepted", "no defects", "no findings", "bestanden",
})


def _inspections(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted((r for r in rows if r["event_type"] == "inspection_complete"), key=at, reverse=True)


def _result(row: dict[str, Any]) -> str:
    return str((row.get("payload") or {}).get("result") or "result not given").strip().lower()


def needs_a_look(result: str | None) -> bool:
    """Whether an inspection's result is anything but a word known to be good. Only the exact word "failed" counted, so
    "FAIL", "Not OK" and a word in another language were filed as normal."""
    return " ".join((result or "").split()).lower() not in _NO_FAULT


def device_lines(devices: list[str], rows: list[dict[str, Any]], unregistered: list[str]) -> list[str]:
    """One line for each device: its last inspection and its repairs. Those that need a look come first, so a
    long permit never cuts them off. `unregistered` are isolation points with no history to look up."""
    told = []
    for device in devices:
        own = [r for r in rows if r["asset_id"] == device]
        inspected, repairs = _inspections(own), jobs(own)
        unfinished = [j for j in repairs if not j.closed]
        line = "no inspection on record"
        if inspected:
            kind = str((inspected[0].get("payload") or {}).get("inspection_type") or "").replace("_", " ")
            line = f"last inspected {day(at(inspected[0]))}, {f'{kind} inspection ' if kind else ''}{_result(inspected[0])}"
        if repairs:
            line += f". {count(len(repairs), 'work order')}, the last {repairs[0].code or 'without a failure code'} on {day(repairs[0].opened)}"
        else:
            line += ". No work order on record"
        if unfinished:
            line += f". {count(len(unfinished), 'of them has', 'of them have')} no closing notes"
        told.append((not (unfinished or (inspected and needs_a_look(_result(inspected[0])))), f"  • {device}: {line}"))
    told.sort(key=lambda t: t[0])
    unknown = [f"  • Not in the equipment register, so their history is not known: {', '.join(unregistered)}"] if unregistered else []
    return [f"\n{list_heading('History of each device', len(told), min(len(told), 12))}", *(line for _, line in told[:12]), *unknown] if told or unknown else []


def failed_inspections(devices: list[str], rows: list[dict[str, Any]]) -> list[str]:
    out = []
    for device in devices:
        last = next(iter(_inspections([r for r in rows if r["asset_id"] == device])), None)
        if last and (needs_a_look(result := _result(last)) or result == "conditional"):  # passed, and something is still to do
            out.append(f"{device} failed its last inspection, on {day(at(last))}" if result in ("failed", "fail")
                       else f"The last inspection of {device}, on {day(at(last))}, says “{clip(result, 40)}”")
    return out


# --- isolation points ----------------------------------------------------------------------------


@dataclass
class Isolation:
    """What drawings an engineer verified say about isolating a permit's equipment."""

    points: list[dict[str, Any]] = field(default_factory=list)  # tag, type, normally_open, service, asset_id
    # The verified boundaries that name the equipment, each with its own points: {name, points, double_block}. With
    # none, `points` are all the verified valves of the drawing.
    boundaries: list[dict[str, Any]] = field(default_factory=list)
    uncovered: list[str] = field(default_factory=list)  # equipment of the permit that no verified boundary names
    others: list[str] = field(default_factory=list)  # verified on the same drawings and not listed: a boundary that does not name the equipment, a valve no boundary uses
    beside: list[str] = field(default_factory=list)  # all that the drawings say and nothing above tells: no word list decides that it is left out
    doubts: list[str] = field(default_factory=list)  # what a person has to check on the drawing, in words
    drawings: list[str] = field(default_factory=list)  # those the points come from
    shown_on: list[str] = field(default_factory=list)  # the other drawings that show the equipment: named in the brief, so a flag on their valves holds it
    missing: list[str] = field(default_factory=list)  # points of the boundary the permit leaves out


def point_words(point: dict[str, Any]) -> str:
    """`XV-203, gate valve, normally open, pump suction`: only what the drawing gives."""
    is_open = point.get("normally_open")
    position = "normally open" if is_open is True else "normally closed" if is_open is False else None
    parts = [point["tag"], str(point.get("type") or "").replace("_", " "), position, point.get("service")]
    return ", ".join(without_figures(str(p)) for p in parts if p)


def isolation_lines(isolation: Isolation) -> list[str]:
    lines = [] if isolation.points else ["\nIsolation points: no drawing verified by an engineer gives them for this equipment. Take them from the drawing by hand."]
    for b in isolation.boundaries:
        # The boundary's own words, so a reader sees at once when it is about something else.
        lines.append(f"\n{list_heading(f'Isolation points, from the verified drawing, {b['name']}', len(b['points']), len(b['points']))}")
        if b["double_block"]:
            lines.append("  The drawing asks for double block and bleed.")
        lines += [f"  • {point_words(p)}" for p in b["points"]]
    if isolation.boundaries and isolation.uncovered:
        lines.append(f"\n⚠ No verified boundary names {', '.join(isolation.uncovered)}. Take the isolation points from the drawing by hand.")
    elif isolation.points and not isolation.boundaries:
        shown = min(len(isolation.points), 12)
        lines.append(f"\n{list_heading('Isolation valves on the verified drawing', len(isolation.points), shown)}")
        lines.append("  No verified boundary names this equipment. Check by hand which of them isolate it.")
        lines += [f"  • {point_words(p)}" for p in isolation.points[:shown]]
    if isolation.others:  # a drawing can word a name in a way nothing here reads: "Discharge of V247"
        lines.append(f"\n{list_heading('Also verified on the same drawings', len(isolation.others), min(len(isolation.others), 12))}")
        lines.append("  Check whether one of them isolates this equipment too.")
        lines += [f"  • {other}" for other in isolation.others[:12]]
    if isolation.beside:
        lines.append(f"\n{list_heading('What else was read from the same drawings', len(isolation.beside), min(len(isolation.beside), 20))}")
        lines.append("  For reference. Nothing here was recognised as closing a line: that is in the warnings.")
        lines += [f"  • {said}" for said in isolation.beside[:20]]
    return lines


def disagreements(valves: list[dict[str, Any]]) -> list[str]:
    """Valves that verified drawings show in two positions."""
    shown: dict[str, dict[bool, str]] = {}
    for v in valves:
        if isinstance(v.get("normally_open"), bool):
            shown.setdefault(v["tag"].upper(), {}).setdefault(v["normally_open"], v["document_id"])
    return [f"{tag} is normally open on {on[True]} and normally closed on {on[False]}. Check which is right" if on[True] != on[False]
            else f"{tag} is drawn twice on {on[True]}, normally open and normally closed. Check which is right"
            for tag, on in sorted(shown.items()) if len(on) == 2]


# The type decides before the tag does: SV-31 is a relief valve, unless the drawing calls it a shutdown valve.
_CLOSING_TYPE_RE = re.compile(r"shut|stop|isolat|block|surface.?safety|gate|ball|globe|butterfly|knife|needle|plug|blind|spade|spectacle|(?:slip|blank\w*).?plate|blank|bleed|damper|\b(?:drain|vent|cock|manual)\b")
_MACHINE_RE = re.compile(r"vessel|drum|tank|separator|exchanger|pump|compressor|column|tower|reactor|filter|strainer|heater|cooler|boiler|motor|mill|mixer|agitator|turbine|blower|ejector|stack|skid|check|non.?return")


def is_isolating(element: Any) -> bool:
    """Whether something on a drawing can close a line, going by its type or its tag. "HV-", "ESDV-": letters before a V
    are a valve, "V-247" is a vessel, and so is PV-101 where the drawing says so. Only a relief valve closes nothing."""
    if not isinstance(element, dict):
        return False
    kind, tag = f"{element.get('type') or ''} {element.get('equipment_class') or ''}".lower().strip(), str(element.get("tag") or element.get("name") or "").upper()
    machine = _MACHINE_RE.search(kind) and not re.search(r"valve|blind|spade|spectacle|slip.?plate", kind)  # a "ball mill", a "drain drum"
    if _CLOSING_TYPE_RE.search(kind) and not machine:
        return True
    if re.search(r"relief|safety.?valve", kind) or _MACHINE_RE.search(kind) or re.search(r"(?:^|[-/ ])(?:PV|[PTVS])?[SR]V[- ]?\d", tag):
        return False
    return "valve" in kind or bool(re.search(r"(?:^|[-/ ])[A-Z]{1,4}V[- ]?\d", tag))


def drawn_parts(topology: Any, group: str) -> list[Any]:
    """The elements of one group of a drawing's record, also where the reader gave one element for the list."""
    found = topology.get(group) if isinstance(topology, dict) else None
    return found if isinstance(found, list) else [found] if found else []


_OPEN_WORDS = {"true": True, "1": True, "yes": True, "open": True, "normally open": True, "n.o.": True,
               "false": False, "0": False, "closed": False, "shut": False, "normally closed": False, "nc": False, "n.c.": False}


def read_position(part: dict[str, Any]) -> dict[str, Any]:
    """The part with `normally_open` as True, False or what the drawing's reader wrote. It writes 0, "false" or "closed"
    too, and sometimes that a valve is both. "No" stays as it is: it can be short for "normally open"."""
    said = {k: _OPEN_WORDS.get(" ".join(str(part[k]).split()).lower()) for k in ("normally_open", "normally_closed") if part.get(k) not in (None, "")}
    if not said or None in said.values():
        return part
    ways = {is_it if k == "normally_open" else not is_it for k, is_it in said.items()}
    if "closed" in str(part.get("normally_closed")).lower():  # {"normally_closed": "closed"}
        ways = {False} if "normally_open" not in said else {said["normally_open"], False}
    left = {k: v for k, v in part.items() if k != "normally_closed"}
    return left | ({"normally_open": ways.pop()} if len(ways) == 1 else {"normally_open": None, "drawn_as": "normally open and normally closed"})


def drawn_position(part: dict[str, Any]) -> dict[str, Any]:
    """The part with its position in the words the brief prints it in."""
    part = read_position(part)
    is_open = part.get("normally_open")
    return part | {"normally_open": None, "drawn": "normally open" if is_open else "normally closed"} if isinstance(is_open, bool) else part


def _instruments(value: Any) -> list[dict[str, Any]]:
    """The parts of a control loop: a list of tags, one text, or objects."""
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [part for v in value for part in _instruments(v)]
    return [{"tag": t} for t in re.split(r"\s*[,;]\s*", str(value or "")) if t]


_KNOWN_GROUPS = frozenset(("equipment_nodes", "instrumentation_loops", "isolation_valves", "isolation_boundaries"))
# FV-3047 steers a flow and is part of nearly every loop. It is told, and not warned of.
_CONTROLS_RE = re.compile(r"(?:^|[-/ ])(?:(?:[FLTPAS]|[PT]D)C?V|SOV)[- ]?\d", re.IGNORECASE)


def part_name(part: Any) -> str:
    said = (part.get("tag") or part.get("name") or part.get("loop_id") or part.get("id") or json.dumps(part, ensure_ascii=False)) if isinstance(part, dict) else part
    return " ".join(str(said).split())


def other_parts(topology: dict[str, Any]) -> Iterator[tuple[Any, bool]]:
    """What was read as equipment, in a control loop or in a group of its own, each with whether it can close a line."""
    def closes(part: Any) -> bool:
        kind = str(part.get("type") or "") if isinstance(part, dict) else ""
        return is_isolating(part) and not (_CONTROLS_RE.search(part_name(part)) and not _CLOSING_TYPE_RE.search(kind.lower()))

    for node in drawn_parts(topology, "equipment_nodes"):
        yield node, closes(node)
    for loop in drawn_parts(topology, "instrumentation_loops"):
        if isinstance(loop, dict):
            yield {k: v for k, v in loop.items() if k != "instruments"}, False
        for part in _instruments(loop.get("instruments")) if isinstance(loop, dict) else [loop]:
            yield part, closes(part)
    for group, found in topology.items():
        # What nobody asked the reader for, in whatever shape. A single word or number beside the groups is told by `extras`.
        if group in _KNOWN_GROUPS or not isinstance(found, dict | list):
            continue
        if isinstance(found, dict) and not {"tag", "name", "id"} & found.keys():  # {"L1": {"type": "spade"}}, {"flanges": ["blank at suction"]}
            found = [{"name": k, **v} if isinstance(v, dict) else {"name": k, "says": v} for k, v in found.items()]
        for part in found if isinstance(found, list) else [found]:
            words = part_name(part) if isinstance(part, str) else " ".join(_labels(part))
            yield part, bool(_CLOSES_RE.search(group)) or closes(part) or bool(_CLOSES_RE.search(words))


def part_words(part: Any) -> str:
    """`P-300 (pump, crude feed)`: what a part is and what it is there for, as the drawing gives it."""
    said = [without_figures(str(part[k])).replace("_", " ") for k in ("type", "service") if isinstance(part.get(k), str) and part[k].strip() and part[k] != part_name(part)] if isinstance(part, dict) else []
    return without_figures(part_name(part)) + (f" ({', '.join(said)})" if said else "")


def strays(topology: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Those parts in words: (what can close a line, the rest)."""
    closing, rest = [], []
    for part, closes in other_parts(topology):
        if part:
            (closing if closes else rest).append(part_words(part))
    return closing, rest


# What the reader of a drawing says about its own reading, and nothing about the plant.
_ABOUT_THE_READING = frozenset("id tag boundary_id document_id group element_type confidence score bbox box bounding_box coordinates x y page sheet grid "
                               "ptw_type requires_engineer_signoff verification_status".split())
# A name or a plain fact of a valve. It is a warning only when its words name a bleed, a blind or another valve.
_PLAIN_KEY_RE = re.compile(r"(?:^|_)(?:name|label|location|position|description|notes?|remarks?|comments?|function|purpose|size|line|rating|diameter|dn|nps|date|inspected|tested|actuator|"
                           r"fail\w*|type|method|level|count|symbol|lockable|upstream|downstream|pipe|equipment|verified|service|material|class|spec\w*|manufacturer|make|model|serial|pressure|temperature|normally|isolation_type|isolates|inspection|interval|set_?point|regulatory|ref|reference|standard|from|to|medium|fluid|drawing|pid|reason)(?:$|_)", re.IGNORECASE)
_CLOSES_RE = re.compile(r"bleed|blind|vent\b|vents\b|drain|spade|spectacle|spool|isolat|second|block|by-?\s?pass|plug|blank(?!et)|valve|(?<!inter)(?<!inter-)lock|slip.?plate|damper|\bshut", re.IGNORECASE)
_ANOTHER_RE = re.compile(r"bleed|\bdbb\b|skillet|figure.?8|\bpassing\b|do not use|blind|spectacle|\bvents?\b|drain|spade|spool|slip.?plate|\bblank|\bcap(?:s|ped)?\b|second(?:ary)?\b|double.?block|by-?\s?pass|\brack|breaker|lock.?out|\bloto\b|"
                         r"remov|abandon|demolish|dismantl|replaced|plugged|isolated\b|out.of.(?:service|order|use)|\bvalves\b|\bnot\s(?:yet\s)?(?:installed|fitted|in\suse)|(?<![A-Z])(?!(?:[FLTP]|[PT]D)C?V[\s–-]?\d)[A-Z]{1,4}V[\s–-]?\d", re.IGNORECASE)
_NOTHING_RE = re.compile(r"no|none|nil|n/?a|-|false|null|(?:none|not)\s(?:fitted|installed|required|shown|provided|needed|drawn)|", re.IGNORECASE)
# The model's reading of a figure, which nobody confirmed: it never reaches a brief.
_FIGURE_KEY_RE = re.compile(r"pressure|temp|set_?(?:point|at)?(?:$|_)|range|capacity|flow|level|(?:^|_)(?:mawp|mawt|mop|mdmt|pn|dp|dt)(?:$|_)|rating", re.IGNORECASE)
_UNIT = (r"(?:[mh]?bars?\s?\(?[agd]?\)?|at[mau]|psi[agd]?|[kmg]?pa\s?\(?[ag]?\)?|°\s?[cfk]?|celsius|fahrenheit|kelvin|degrees?|deg\.?\s?[cfk]|[cfk]|kgf?/cm[2²]\s?\(?[ag]?\)?|kgf?/sq\.?\s?cm|n/mm[2²]|mm\s?(?:wc|wg|hg|h2o)|in\.?\s?(?:wc|hg|h2o)|"
         r"#|lbs?|m/s|n?m[3³]/h|[kt]g?/h|gpm|l(?:pm|/min)|[mk]?w|hp|rpm)")
# "18.5 to 20 bar" is one figure, and so is "1 850 kPa".
_FIGURE_RE = re.compile(rf"(?<![A-Za-z])(?<![A-Za-z][-–_])[-+±<>=~≤≥]*(?<![\d.,])\s?(?<![\d.,])(?:\d[\d.,]*+\s?(?:to|and|bis|\.\.+|[-–/])\s?)?\d[\d.,·]*+(?:e[+-]?\d+)?[\s-]?\(?{_UNIT}\)?(?![a-z\d])"
                        r"|\b(?:(?:mawp|mawt|mop|mot|sp|set(?:\s?(?:point|at))?)\s?[=:]?\s?|[pt]\s?=\s?|(?:k|m)?(?:bar|psi|pa)[ag]?\s)\d[\d.,·]*+(?![a-z\d-])", re.IGNORECASE)
# What a machine or a loop is there for. "Closed drain", "vent condenser" and "bypass control" are ordinary, "isolated by gate at header" is not.
_PURPOSE_KEY_RE = re.compile(r"service|type|medium|fluid|function|purpose|(?:^|_)class$|^(?:name|title)$", re.IGNORECASE)
_SHUTS_RE = re.compile(r"isolat(?!ion[\s_-](?:transformer|amplifier|joint|kit|pad))|blind|spade|spectacle|\bblank(?!et)|plugged|locked|slip.?plate|double.?block|\bshut|\bclosed(?![\s_-](?:drain|loop|circuit|cool|system|vent|flash))|\bremoved|to.be.removed|removable|abandon|demolish|dismantl|"
                       r"(?<!knock.)out.of|skillet|figure.?8|\bdbb\b|\bnot\s|\bvalves\b|(?<![A-Z])(?!(?:[FLTP]|[PT]D)C?V[\s–-]?\d)[A-Z]{1,4}V[\s–-]?\d", re.IGNORECASE)


_TAG_BEFORE_RE = re.compile(r"(?:^|[^A-Za-z])[A-Z]{1,4}$")


def without_figures(text: str) -> str:
    text = re.sub(r"(?<![\w.,-])(\d{1,3}) (?=\d{3}(?!\d))", r"\1,", " ".join(text.replace("℃", "°C").replace("℉", "°F").split()))

    def hide(m: re.Match[str]) -> str:
        tag = re.search(r"\d [A-Za-z]$", m.group()) and _TAG_BEFORE_RE.search(text[: m.start()].rstrip())  # "TANK 101 C" is a name
        return m.group() if tag else " (figure not checked)"
    return " ".join(_FIGURE_RE.sub(hide, text).split())


def extras(part: dict[str, Any], told: Collection[str], known: Collection[str] = (), *, lines: Collection[str] = (), machine: bool = False) -> tuple[list[str], list[str]]:
    """What a part of a drawing says beside the keys in `told`, word for word: (what may be a bleed, a second isolation
    or a blind, the rest). The reader puts one wherever it likes, as a tag, in words, as a number or only as "yes".
    `known` are the tags that are no news, `lines` what the brief prints about this part already. A `machine`, a loop or
    the drawing itself can carry all of it too ("isolated by: header valves"). Nothing is left out because nobody thought
    of its key: only a bare figure is."""
    closing, rest, own, printed = [], [], {str(t).upper() for t in known}, " | ".join(lines).lower()
    for key, value in part.items():
        unread = key in ("normally_open", "normally_closed") and isinstance(value, str) and value.strip()  # a position in a word nobody here knows
        if key in told or key in _ABOUT_THE_READING or not unread and (value in (None, False, "", [], {}) or _NOTHING_RE.fullmatch(str(value).strip())):
            continue
        said = "yes" if value is True else value if isinstance(value, str) else ", ".join(value) if isinstance(value, list) and all(isinstance(v, str) for v in value) else json.dumps(value, ensure_ascii=False)
        said, words = " ".join(said.split()), str(key).replace("_", " ")
        # "bleed: open" is not told by "normally open".
        if printed and any(s.replace("_", " ").lower() in printed for s in (said, without_figures(said))) and not (machine and _SHUTS_RE.search(said)) and not _ANOTHER_RE.search(words) and (_PLAIN_KEY_RE.search(key) or not _CLOSES_RE.search(words)):
            continue
        bare = _FIGURE_RE.sub(" ", said)
        if bare != said and not re.search(r"[^\W\d_]{2,}", bare) or _FIGURE_KEY_RE.search(key) and re.fullmatch(r"[\W\d_]*\d[\W\d_]*(?:[^\W\d_]{1,4}[\W\d_]*){0,2}", said):
            continue
        said = without_figures(said)
        left = functools.reduce(lambda text, tag: re.sub(rf"(?<![\w-]){re.escape(tag)}(?![\w-])", "", text), own, said.upper())
        if machine and _PURPOSE_KEY_RE.search(key):
            if re.search(r"\w", left):
                (closing if _SHUTS_RE.search(left) else rest).append(f"“{words}: {said}”")
            continue
        plain = not machine and _PLAIN_KEY_RE.search(key)
        if not re.search(r"\w", left):  # "isolates: V-247" is no news, "blind at: V-247" is
            warns = not _PLAIN_KEY_RE.search(key) and _ANOTHER_RE.search(words)
        else:
            # A machine has many numbers that say nothing about its isolation.
            warns = _ANOTHER_RE.search(f"{words} {left}") or not plain and (not machine and re.search(r"\d", left) or _CLOSES_RE.search(f"{words} {left}"))
        if warns:
            closing.append(f"“{words}: {said}”")
        elif re.search(r"\w", left):
            rest.append(f"“{words}: {said}”")
    return closing, rest


def point_tags(value: Any, known: Collection[str]) -> tuple[list[str], bool]:
    """(the points of a boundary, whether every one could be read). `known` are the drawing's verified valves, in
    capitals. The reader of a drawing gives a list, one text or objects. An item that is not plainly a tag or a few
    tags is kept word for word, with the valves it names behind it: "XV-203 to XV-206" is more than two valves."""
    if isinstance(value, dict):
        tag = value.get("tag") or value.get("id")
        tags, whole = point_tags(tag, known)
        others = {k: v for k, v in value.items() if v != tag}
        rest = " ".join(f"{k} {v}" for k, v in others.items()).upper()
        also = [t for t in sorted(known) if mentions(rest, t) and t not in (own.upper() for own in tags)]
        # Our own "TOPO-" number and where the line goes ("to P-101") are no valve. Anything else that is numbered can be a second one.
        more = any(re.search(r"\d", str(v)) and (k == "id" and not str(v).upper().startswith("TOPO")
                   or k == "service" and re.search(r"bleed|vent|drain|bypass|valve|isolat|block|blind|[A-Z]V[\s–-]?\d", str(v), re.IGNORECASE)) for k, v in others.items())
        # "double block and bleed", "closed, bleed VV-31"
        more = more or bool(re.search(r"\d|\b(?:and|with|plus)\b|[&+]", str(value.get("type") or ""), re.IGNORECASE)) or not re.fullmatch(
            r"(?i)(?:none|(?:(?:normally|locked)[ _-])?(?:open|closed|shut)|yes|no|true|false|n\.?/?[oc]\.?|l\.?/?[oc]\.?|unknown|)", str(value.get("normally_open")).strip())
        return tags + also, whole and not also and not more and not extras(value, {"type", "normally_open", "service"}, tags)[0]
    if isinstance(value, list):
        read = [point_tags(v, known) for v in value]
        tags, whole = [t for found, _ in read for t in found], all(ok for _, ok in read)
    elif isinstance(value, str) and value.strip():
        said = " ".join(value.split())
        parts = [p for p in re.split(r"\s*[,;/&]\s*|\s+and\s+", said, flags=re.IGNORECASE) if p]
        whole = said.upper() in known or (bool(parts) and all(p.upper() in known or re.fullmatch(r"(?=.*[A-Za-z])(?=.*\d)[\w-]+", p) for p in parts))
        tags = [said] if said.upper() in known else parts if whole else [said, *(t for t, _ in shaped_tags(said) if t in known)]
    else:
        return [], False
    return list({t.upper(): t for t in reversed(tags)}.values())[::-1], whole and bool(tags)


# --- earlier permits -----------------------------------------------------------------------------


async def newer_permits(db, briefs: list[dict[str, Any]]) -> dict[str, str]:
    """Of these briefs, those whose permit was changed since, each with the newest brief of the same permit. A permit
    number belongs to one site, and the site is on the event a brief was written for."""
    permits = {b["ptw_id"] for b in briefs if b.get("ptw_id")}
    if not permits:
        return {}
    later = (await asyncio.to_thread(
        lambda: db.table("briefs").select("brief_id, ptw_id, trigger_event_id, created_at").in_("ptw_id", sorted(permits))
        .gte("created_at", min(b["created_at"] for b in briefs if b.get("ptw_id"))).order("created_at", desc=True).limit(1000).execute()
    )).data or []
    events = sorted({b["trigger_event_id"] for b in [*later, *briefs] if b.get("ptw_id") and b.get("trigger_event_id")})
    sites = {e["event_id"]: e["site_id"] for e in (await asyncio.to_thread(
        lambda: db.table("operational_events").select("event_id, site_id").in_("event_id", events).execute()
    )).data or []} if len(later) > 1 else {}

    def of(brief: dict[str, Any]) -> tuple:
        return brief["ptw_id"], sites.get(brief.get("trigger_event_id"))

    newest: dict[tuple, dict[str, Any]] = {}
    for brief in later:  # newest first
        newest.setdefault(of(brief), brief)
    return {
        b["brief_id"]: new["brief_id"] for b in briefs
        if b.get("ptw_id") and (new := newest.get(of(b))) and new["brief_id"] != b["brief_id"] and as_utc(new["created_at"]) > as_utc(b["created_at"])
    }


def replaced_drawings(db, brief: dict[str, Any]) -> list[str]:
    """The drawings this permit's brief took its isolation points from that are no longer in force."""
    if "sources" not in brief:
        brief = (_in_rows(db, "briefs", "sources", "brief_id", [brief["brief_id"]]) or [{}])[0]
    cited = {s.get("document_id") for s in brief.get("sources") or [] if s.get("document_type") == "pid_drawing"} - {None}
    return sorted(r["document_id"] for r in _in_rows(db, "documents", "document_id, status", "document_id", cited) if r.get("status") == "superseded")


async def permit_drawn_again(db, ptw_id: str, asset_id: str | None) -> bool:
    """Whether the newest brief of this permit rests on a drawing that was replaced: the same permit sent again is news then."""
    latest = (await asyncio.to_thread(lambda: db.table("briefs").select("brief_id, sources").eq("ptw_id", ptw_id).eq("asset_id", asset_id)
                                      .order("created_at", desc=True).limit(1).execute())).data
    return bool(latest and await asyncio.to_thread(replaced_drawings, db, latest[0]))


# --- which briefs a deviation flag holds -----------------------------------------------------------

_PERMIT_COLUMNS = "brief_id, asset_id, ptw_id, trigger_event_id, sources"


@dataclass
class _Scope:
    """What a permit's brief speaks about."""

    assets: set[str]  # on the permit
    sites: set[str]
    isolating: list[str]  # every label the drawings it cites isolate with. All of their valves: the brief asks to check those no boundary names
    other: list[str]  # the rest of what those drawings say


def _labels(value: Any) -> Iterator[str]:
    if isinstance(value, dict | list):
        for part in value.values() if isinstance(value, dict) else value:
            yield from _labels(part)
    elif value is not None and not isinstance(value, bool):
        yield str(value)


def _in_rows(db, table: str, columns: str, key: str, values: Collection[str]) -> list[dict[str, Any]]:
    wanted = sorted(values)
    return [r for i in range(0, len(wanted), 200) for r in db.table(table).select(columns).in_(key, wanted[i:i + 200]).execute().data or []]


def _scopes(db, permits: list[dict[str, Any]]) -> dict[str, _Scope]:
    """The brief's row holds only the first asset of the boundary: the rest are on the permit itself, and the valves
    that isolate it on the drawings the brief cites."""
    cited = {b["brief_id"]: {f"PID_TOPOLOGY_MANIFEST:{s.get('document_id')}" for s in b.get("sources") or [] if s.get("document_type") == "pid_drawing"} for b in permits}
    drawn = {}
    for m in _in_rows(db, "quarantine_items", "content, session_context", "content", set().union(*cited.values())):
        topology = (m.get("session_context") or {}).get("topology") or {}
        parts = [p for group in ("isolation_valves", "isolation_boundaries") for p in drawn_parts(topology, group)]
        beside = [{k: v for k, v in p.items() if k not in ("id", "boundary_id", "description", "service")} if isinstance(p, dict) else p for p in parts]
        drawn[m["content"]] = ([*_labels(beside), *strays(topology)[0]], list(_labels(topology)))
    events = {e["event_id"]: (e.get("payload") or {}).get("asset_ids") or [] for e in _in_rows(db, "operational_events", "event_id, payload", "event_id", {b["trigger_event_id"] for b in permits})}
    own = {b["brief_id"]: {a for a in (b["asset_id"], *events.get(b["trigger_event_id"], [])) if a} for b in permits}
    sites = {r["asset_id"]: r["site_id"] for r in _in_rows(db, "assets", "asset_id, site_id", "asset_id", set().union(*own.values()))}
    return {ident: _Scope(assets, {sites[a] for a in assets if sites.get(a)}, *([s for d in cited[ident] if d in drawn for s in drawn[d][n]] for n in (0, 1)))
            for ident, assets in own.items()}


def _flagged(db, scopes: dict[str, _Scope], flagged: set[str]) -> set[str]:
    """The briefs among `scopes` that speak about one of the `flagged` assets. On a drawing a valve is found the way
    a drawing prints it ("XV 203", "XV-203A/B") and under its confirmed aliases. Compared letter for letter, a flag on
    such a valve held nothing and the permit was signed."""
    names = own_names(db, flagged | set().union(*(s.assets for s in scopes.values())))
    register = {r["asset_id"]: r for r in _in_rows(db, "assets", "asset_id, site_id, equipment_class", "asset_id", flagged)}
    found = set()
    for asset in flagged:
        known_as = names[asset]
        printed = [n for n in known_as if any(c.isdigit() for c in n)]
        row = register.get(asset) or {}
        # A relief valve of the drawing too: the flag says that something about it is not as drawn.
        closes = "valve" in str(row.get("equipment_class")).lower() or any(is_isolating({"tag": n, "type": row.get("equipment_class")}) for n in printed)
        for ident, scope in scopes.items():
            elsewhere = scope.sites and row.get("site_id") and row["site_id"] not in scope.sites  # two plants both have an XV-204
            # Two machines of one plant carry the tag: the person who flagged it may have meant either.
            if asset in scope.assets or not elsewhere and any(known_as & names[a] for a in scope.assets) or not elsewhere and any(prints(said, n) for n in printed for said in (scope.other if closes else scope.isolating)):
                found.add(ident)
    return found


def _waiting_flags(db):
    return (db.table("quarantine_items").select("asset_id").eq("input_type", "deviation_flag").eq("review_status", "pending")
            .neq("submitted_by", tenant.PIPELINE_SUBMITTER))


def flagged_points(db, tags: list[str], site_id: str | None) -> list[str]:
    """Those of these isolation points that have a deviation flag nobody has looked at yet."""
    flagged = {r["asset_id"] for r in every_row(_waiting_flags(db).order("item_id")) if r["asset_id"]} if tags else set()
    return sorted(_flagged(db, {tag: _Scope({tag}, {site_id} if site_id else set(), [tag], [tag]) for tag in tags}, flagged)) if flagged else []


def raised_deviation_open(db, brief: dict[str, Any]) -> bool:
    """Whether a person's deviation flag on equipment this brief speaks about still waits for an engineer. While one
    does, the brief is held: those already out when it was raised, and any written after."""
    waiting = _waiting_flags(db)
    if not brief.get("ptw_id"):
        return bool(brief.get("asset_id") and waiting.eq("asset_id", brief["asset_id"]).limit(1).execute().data)
    flagged = {r["asset_id"] for r in every_row(waiting.order("item_id")) if r["asset_id"]}
    return bool(flagged and _flagged(db, _scopes(db, [brief if "sources" in brief else _in_rows(db, "briefs", _PERMIT_COLUMNS, "brief_id", [brief["brief_id"]])[0]]), flagged))


def briefs_about(db, asset_id: str, columns: str = "brief_id") -> list[dict[str, Any]]:
    """The briefs about this asset that nobody has finished with, also the permits that name it second or isolate with it."""
    def waiting(wanted: str):
        return db.table("briefs").select(wanted).is_("acknowledged_at", "null").order("brief_id")

    own = every_row(waiting(columns).eq("asset_id", asset_id))
    permits = every_row(waiting(_PERMIT_COLUMNS).eq("trigger_event_type", "ptw_generated"))
    about = sorted(_flagged(db, _scopes(db, permits), {asset_id}) - {b["brief_id"] for b in own})
    return own + [b for i in range(0, len(about), 200) for b in waiting(columns).in_("brief_id", about[i:i + 200]).execute().data or []]


# --- earlier permits like one ----------------------------------------------------------------------


def similar_permits(rows: list[dict[str, Any]], *, ptw_id: str, asset_ids: list[str], work_area: str, ptw_type: str, before: datetime) -> list[dict[str, Any]]:
    """Up to three earlier permits: on the same equipment first, then the same work in the same area."""
    mine, seen, found = set(asset_ids), {ptw_id}, []
    for row in sorted(rows, key=at, reverse=True):
        body = row.get("payload") or {}
        number = body.get("ptw_id") or row["event_id"]
        if number in seen or at(row) >= before:
            continue
        seen.add(number)
        shared, same_work = len(mine & set(body.get("asset_ids") or [])), _key(body.get("ptw_type")) == _key(ptw_type)
        if shared or (same_work and _key(body.get("work_area")) == _key(work_area)):
            found.append((-shared, not same_work, row))
    return [row for *_, row in sorted(found, key=lambda f: f[:2])[:3]]


def permit_lines(permits: list[dict[str, Any]], rows: list[dict[str, Any]], now: datetime) -> list[str]:
    """The earlier permits and what was reported on their equipment afterwards. No system reports how a permit ended."""
    if not permits:
        return ["\nEarlier permits like this one: none on record."]
    lines = [f"\nEarlier permits like this one, {len(permits)}:"]
    for row in permits:
        body, start = row.get("payload") or {}, at(row)
        end, covered = start + timedelta(days=OUTCOME_DAYS), set(body.get("asset_ids") or [])
        own = [r for r in rows if r["asset_id"] in covered]
        after = [f"{j.asset_id} job closed, “{clip(j.notes, 80)}”" for j in jobs(own) if j.closed and start < j.closed <= end]
        after += [f"{j.code or 'a work order'} on {j.asset_id}, {day(j.opened)}" for j in jobs(own) if start < j.opened <= end]
        after += [f"inspection of {r['asset_id']} {_result(r)}" for r in _inspections(own) if start < at(r) <= end and _result(r) != "passed"]
        span = f"In the {OUTCOME_DAYS} days after" if end <= now else "Since then"
        told = "; ".join(after[:3]) + (f"; and {len(after) - 3} more" if len(after) > 3 else "") if after else "nothing reported on its equipment"
        where = ", ".join(sorted(covered)[:5]) or body.get("work_area") or "area not given"
        lines.append(f"  • {body.get('ptw_id')}, {permit_type(body.get('ptw_type'))}, {day(start)}: {where}. {span}: {told}.")
    return lines


# --- alarms --------------------------------------------------------------------------------------


def alarm_repeats(rows: list[dict[str, Any]], *, alarm_id: str, tag: str, before: datetime) -> list[dict[str, Any]]:
    """Earlier times the same alarm was acknowledged, newest first. One alarm sent by two systems is one; a system
    that uses one number for an alarm every time it comes sends a new one each time."""
    counted, found = {alarm_id: before}, []
    for row in sorted(rows, key=at, reverse=True):
        body, number = row.get("payload") or {}, (row.get("payload") or {}).get("alarm_id")
        if body.get("alarm_tag") != tag or at(row) > before or (number in counted and counted[number] - at(row) <= _SAME_ALARM):
            continue
        counted[number] = at(row)
        found.append(row)
    return found
