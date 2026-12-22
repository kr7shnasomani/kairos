"""
PII detection and redaction — DPDP Act 2023 boundary control.

Redaction runs at *export* boundaries only, never at ingestion. Operational
knowledge legitimately contains personnel names — "which technician signed off
the EQ-101 seal repair" is a real maintenance question the vault must answer.
Stripping names on the way in would destroy that; stripping them on the way out
is what the DPDP obligation actually requires.

Detection is regex for structured identifiers (no model needed, no false negatives
on format) plus caller-supplied PERSON names, which come from the existing NER
service rather than a second name model, plus context patterns for names the model never saw.
"""

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

import structlog

log = structlog.get_logger(__name__)

# Structured identifier patterns. Overlapping matches are merged, so order does not matter.
# ponytail: over-redaction is the safe direction for a privacy control — a false
# positive costs one masked token, a false negative is a DPDP breach. Tighten only
# with a test that pins the value that was wrongly masked.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # The local part starts only where a run of its characters starts: `\b` let it start at every
    # letter of "a.a.a…", each scanning to the end, which is quadratic on one crafted document.
    ("EMAIL", re.compile(r"(?<![\w.%+-])[\w.%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("PAN", re.compile(r"\b[A-Za-z]{5}\d{4}[A-Za-z]\b")),
    # Aadhaar is printed as 1234 5678 9012, 1234-5678-9012 or unspaced.
    ("AADHAAR", re.compile(r"\b\d{4}[-\s]{0,3}\d{4}[-\s]{0,3}\d{4}\b")),
    ("EMPLOYEE_ID", re.compile(r"\bEMP[-/ #_]?\d{3,6}\b", re.IGNORECASE)),
    ("SHIFT_ID", re.compile(r"\b(?:SHIFT|SH)[-/ ]?(?:ID[-/ ]?)?\d{2,6}\b", re.IGNORECASE)),
    # Indian mobile: optional +91 / (+91) / 91 / 0 prefix, then 10 digits starting 6-9, optionally
    # split 5+5 ("+91 98765 43210"). Guarded on both sides so equipment tags and part numbers
    # (EQ-101, MS-4471-B) never match.
    ("PHONE", re.compile(r"(?<![\w-])(?:\(?\+91\)?[-\s]?|91[-\s]?|0)?[6-9]\d{4}[-\s]?\d{5}(?![\w-])")),
    # Split 3-3-4 or 4-3-3. With hyphens or full stops only: three spaced numbers are a table row.
    ("PHONE", re.compile(r"(?<![\w-])[6-9]\d{2}(?:([-.])\d{3}\1\d{4}|\d([-.])\d{3}\2\d{3})(?![\w-])")),
    # Any other country code ("+1 415 555 0100"), and an STD landline ("0265-2345678", "022-2345 6789").
    ("PHONE", re.compile(r"(?<![\w-])\+\d{1,3}(?:[-\s]?\d){7,12}(?![\w-])")),
    ("PHONE", re.compile(r"(?<![\w-])0\d{2,4}(?:[-\s]\d{6,8}|-\d{3,4}[- ]\d{4})(?![\w-])")),
]
# After its own label a number is taken in any grouping ("mob_9876543210", "Phone: 9876 543 210").
_LABELLED = [
    ("PHONE", re.compile(
        r"\b(?i:ph|phone|mob|mobile|tel|telephone|cell|contact|whatsapp)(?:[ \t]*(?i:no|number)\b)?[ \t.:#_-]{0,4}"
        r"(?P<id>\+?\d(?:[-. ()]{0,2}\d){7,13})(?!\d)"
    )),
    ("PAN", re.compile(r"\bPAN\b(?:[ \t]*(?i:no|number)\b)?[ \t.:#-]{0,4}(?P<id>[A-Za-z]{5}[ -]?\d{4}[ -]?[A-Za-z])\b")),
    # An employee number written with its label ("Employee ID: E-4521"); the bare "EMP-1234" form is above.
    ("EMPLOYEE_ID", re.compile(
        r"\b(?i:employee|emp\.?|staff)[ \t]*(?i:id|no\.?|number|code)[ \t]*[:#-]?[ \t]*(?P<id>[A-Za-z0-9][A-Za-z0-9/-]{1,})"
    )),
]

# Names that no model saw. NER reads only the first part of a document, so a person first named
# deeper in the text is not in the caller's list. These catch the shapes plant paperwork uses: an
# honorific, or a sign-off label. The name is the capture group, so the label stays readable.
# A word starts with a capital; an initial is one letter on its own, so the first letter of a surname is
# never taken as an initial ("Ravi Kumar" once masked to "[PERSON_1]umar"). `re` has no "any upper-case
# letter" class and A-Z stopped at the first accent ("José" to "[PERSON_1]é"), so the classes are built.
_CASED = [chr(c) for r in (range(0x41, 0x250), range(0x370, 0x530), range(0x1E00, 0x1F00)) for c in r]
_UPPER = "".join(c for c in _CASED if c.isupper())
_MARKS = "̀-ͯ"  # accents written as separate characters
# Scripts without case (Devanagari to Malayalam, Arabic), with their vowel signs, which `\w` leaves out.
_UNCASED = "ऀ-ॣॱ-෿ء-ٟٮ-ۓ"
_ANY = "".join(c for c in _CASED if c.isalpha()) + _MARKS + _UNCASED
_S = r"[ \t\xa0  ]"  # spaces within a line, so a match never runs onto the next one
_WORD = rf"(?:[{_UPPER}]['’]?[{_ANY}]+(?:['’-][{_ANY}]+)*|[{_UNCASED}]+)"
_INITIAL = rf"[{_UPPER}](?![{_ANY}'’])\.?"

_BY = (rf"(?:Prepared|Reviewed|Approved|Signed|Witnessed|Issued|Authorised|Authorized|Performed|Checked|Verified|Reported"
       rf"|Inspected|Tested|Submitted|Requested|Completed|Recorded|Certified|Supervised|Accepted|Received|Raised|Logged|Done){_S}+by")
_ROLE = (rf"Operator|Technician|Engineer|Supervisor|Inspector|Fitter|Contractor|Permit{_S}+(?:holder|issuer)"
         rf"|Shift{_S}+in[- ]?charge")
_NAME_LABEL = (rf"Name(?:{_S}+of{_S}+(?:the{_S}+)?(?:worker|operator|technician|employee|person|contractor|supervisor|engineer"
               rf"|inspector|witness|applicant|holder|issuer))?")
# A name stops where the next label starts: "Prepared by: A B Reviewed by: C D" took "A B Reviewed by"
# as one name, which hid the second label and left C D in the export.
_NEXT = rf"{_S}+(?!(?i:{_BY}|(?:{_ROLE}|{_NAME_LABEL}){_S}*[:|]))"
_PART = rf"(?:{_WORD}|{_INITIAL})"
_NAME = rf"(?:{_INITIAL}{_S}*){{0,4}}{_WORD}(?:{_NEXT}{_PART}){{0,3}}"
_FULL_NAME = rf"(?:(?:{_INITIAL}{_S}*){{1,4}}{_WORD}|{_WORD}{_NEXT}{_PART})(?:{_NEXT}{_PART}){{0,2}}"
# The next column or line of a blank form, not a name.
_HEADING = rf"(?i:(?:{_BY}|Date|Time|Sign|Signature|Name|Designation|Department|Remarks|Status|Shift)\b)"
# After a sign-off label and a colon the name may be in any case ("Approved by: ravi kumar"). After
# a role word it must look like a name, so "Engineer: signoff required" stays readable.
_ANY_CASE_WORD = rf"[{_ANY}][{_ANY}.'’-]*"
_NAME_CONTEXT = re.compile(
    rf"\b(?:Mr|Mrs|Ms|Miss|Dr|Shri|Smt|Sri|Er|MR|MRS|DR|SHRI|SMT)(?:\.{_S}*|{_S}+)(?P<name>{_NAME})"
    rf"|\b(?i:mr|mrs|shri|smt)(?:\.{_S}*|{_S}+)(?P<name1>{_ANY_CASE_WORD}(?:{_NEXT}{_ANY_CASE_WORD})?)"
    rf"|\b(?i:{_BY}|{_NAME_LABEL}){_S}*:{_S}*(?P<name2>{_ANY_CASE_WORD}(?:{_NEXT}{_ANY_CASE_WORD}){{0,3}})"
    rf"|\b(?i:{_BY}|{_NAME_LABEL}|{_ROLE})(?:{_S}*:{_S}*|{_S}+[-–—]{_S}+)(?P<name3>{_NAME})"
    # A table cell, a value under its label (room for a signature may be left between), or no separator at all ("Approved by Ravi Kumar").
    rf"|\b(?i:{_BY})(?:{_S}*\|{_S}*(?!{_HEADING})(?P<name4>{_NAME})|(?:{_S}*(?::{_S}*)?(?:\r?\n{_S}*){{1,4}}|{_S}+)(?!{_HEADING})(?P<name5>{_FULL_NAME}))"
)

# One word of a known name, vowel signs and accents included; an underscore separates words.
_TOKEN = re.compile(rf"(?:[^\W_]|[{_MARKS}{_UNCASED}])+")
# What may stand between two words of one name: spaces, a line break, "Ravi-Kumar", "Kumar, Ravi".
_GAP = re.compile(r"[\s_.,'’*-]{1,12}")
_TITLES = {"mr", "mrs", "ms", "miss", "dr", "shri", "smt", "sri", "er"}
_MAX_NAME_WORDS = 8


def _fold(word: str) -> str:
    """A word as names are compared: no case, no accents."""
    if word.isascii():
        return word.lower()
    return "".join(c for c in unicodedata.normalize("NFKD", word.casefold()) if not unicodedata.combining(c))


def name_index(person_names: Iterable[str]) -> dict[str, dict]:
    """Known names as a tree of their words. Build it once for a batch of strings and pass it to
    `detect` in place of the names. "Ravi Kumar" is also found as "Kumar, Ravi" and "R. Kumar"."""
    root: dict[str, dict] = {}
    for name in person_names:
        words = [_fold(w) for w in _TOKEN.findall(name or "")][:_MAX_NAME_WORDS]
        while len(words) > 1 and words[0] in _TITLES:
            words = words[1:]
        if sum(map(len, words)) <= 2:
            continue
        forms = [words]
        if len(words) > 1:
            forms += [[words[-1], *words[:-1]], [words[0][0], *words[1:]]]
        for form in forms:
            node = root
            for word in form:
                node = node.setdefault(word, {})
            node[""] = {}  # a name ends here
    return root


def _known_name_spans(text: str, person_names: Iterable[str] | dict[str, dict]) -> list[dict[str, Any]]:
    """Whole-word matches of known names, found by one pass over the words. One regex per name per
    string froze the event loop on the audit export (5,000 rows by thousands of graph Person names),
    and a lookup by first word alone took 20 s on a text repeating a first name that many people share."""
    root = person_names if isinstance(person_names, dict) else name_index(person_names)
    if not root:
        return []
    words = [(_fold(m.group(0)), m.start(), m.end()) for m in _TOKEN.finditer(text)]
    spans = []
    for i, (_, start, _) in enumerate(words):
        node, end = root, None
        for j in range(i, min(i + _MAX_NAME_WORDS, len(words))):
            if j > i and not _GAP.fullmatch(text, words[j - 1][2], words[j][1]):
                break
            node = node.get(words[j][0])
            if node is None:
                break
            if "" in node:
                end = words[j][2]
        if end is not None:
            spans.append({"text": text[start:end], "pii_type": "PERSON", "start": start, "end": end})
    return spans


def alias_key(span: dict[str, Any]) -> tuple[str, str]:
    """What makes two spans the same identifier, so both get one pseudonym."""
    return span["pii_type"], " ".join(_fold(w) for w in _TOKEN.findall(span["text"]))


class PIIService:
    """Detects and masks personal identifiers in free text."""

    def detect(self, text: str, person_names: Iterable[str] | dict[str, dict] = ()) -> list[dict[str, Any]]:
        """
        Returns non-overlapping PII spans, ordered by position.
        `person_names` are treated as PERSON matches (whole-word, in any case).
        """
        if not text:
            return []

        spans: list[dict[str, Any]] = []

        spans.extend(_known_name_spans(text, person_names))

        for pii_type, pattern in _PATTERNS:
            for m in pattern.finditer(text):
                spans.append({"text": m.group(0), "pii_type": pii_type, "start": m.start(), "end": m.end()})

        for m in _NAME_CONTEXT.finditer(text):
            group = m.lastgroup
            spans.append({"text": m.group(group), "pii_type": "PERSON", "start": m.start(group), "end": m.end(group)})

        for pii_type, pattern in _LABELLED:
            for m in pattern.finditer(text):
                spans.append({"text": m.group("id"), "pii_type": pii_type, "start": m.start("id"), "end": m.end("id")})

        # Overlaps are joined, not dropped: dropping the later one left the part of it that stuck out.
        # The first span's type names the result.
        spans.sort(key=lambda s: (s["start"], -(s["end"] - s["start"])))
        merged: list[dict[str, Any]] = []
        for s in spans:
            if merged and s["start"] < merged[-1]["end"]:
                merged[-1]["end"] = max(merged[-1]["end"], s["end"])
            else:
                merged.append(s)
        for s in merged:  # once, at the end: re-cutting a growing span per overlap was quadratic
            s["text"] = text[s["start"] : s["end"]]
        return merged

    def redact(self, text: str, person_names: Iterable[str] = ()) -> dict[str, Any]:
        """
        Masks every detected identifier with a stable pseudonym (`[PERSON_1]`).

        Pseudonyms are consistent within a document, so "Ravi Kumar" is always
        `[PERSON_1]` — cross-references in the text survive redaction, which a
        blanket `[REDACTED]` would destroy.
        """
        spans = self.detect(text, person_names)
        if not spans:
            return {"redacted_text": text, "spans": [], "counts": {}, "pii_found": False}

        aliases: dict[tuple[str, str], str] = {}
        counters: dict[str, int] = {}
        out: list[str] = []
        cursor = 0

        for s in spans:
            key = alias_key(s)
            if key not in aliases:
                counters[s["pii_type"]] = counters.get(s["pii_type"], 0) + 1
                aliases[key] = f"[{s['pii_type']}_{counters[s['pii_type']]}]"
            out.append(text[cursor : s["start"]])
            out.append(aliases[key])
            cursor = s["end"]
        out.append(text[cursor:])

        counts: dict[str, int] = {}
        for s in spans:
            counts[s["pii_type"]] = counts.get(s["pii_type"], 0) + 1

        log.info("pii.redacted", span_count=len(spans), types=sorted(counts))
        return {
            "redacted_text": "".join(out),
            # Offsets refer to the ORIGINAL text; the masked output has different lengths.
            "spans": [{"pii_type": s["pii_type"], "start": s["start"], "end": s["end"]} for s in spans],
            "counts": counts,
            "pii_found": True,
        }
