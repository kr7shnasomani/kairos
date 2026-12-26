"""
Equipment names in text, whatever style a plant uses: `P-101`, `P-5A`, `GTG4`, `81-HE-101`, `H-P3D`.

The plant's own register decides first (`names_in`). The shape below is only for a tag the register does
not hold: one the safety gate must still notice, or one the extractor must send to review.
"""

import re
from collections.abc import Container, Iterator

# Name a standard or a document, not equipment ("OISD-117", "SOP-114"). What follows the prefix may still
# be a tag: SOP-HE-301-04 is a procedure for HE-301.
DOCUMENT_PREFIXES = frozenset({
    "OISD", "PESO", "API", "ASME", "ISO", "IEC", "ASTM", "AISI", "ANSI", "NFPA", "NACE", "OSHA", "DIN", "UNS",
    "SOP", "WO", "PTW", "MOC", "NCR", "CAPA", "INSP", "REV", "DS", "OEM", "TEST", "FAIL",
})
# Short words that take a number without being equipment. Equipment really called "ZONE-1" is in the register.
_NOT_EQUIPMENT = frozenset({
    "TYPE", "ZONE", "STEP", "PART", "ITEM", "PAGE", "FIG", "PLAN", "SIL", "CAT", "TIER", "DAY", "WEEK", "SCH", "NPS", "UTF",
})
_MONTH = "(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEPT?|OCT|NOV|DEC)"
_DATE_RE = re.compile(rf"\d{{1,2}}-{_MONTH}-\d{{2,4}}|{_MONTH}-?(?:19|20)\d\d")  # SEP-101 is a separator

_DASHED = (
    r"(?:\d{1,3}-)?[A-Z]{1,4}(?:-[A-Z]{1,4})?"  # 81-HE, DEMO-P, H
    r"-[A-Z]{0,3}\d{1,5}[A-Z]?"                 # -101, -P3D, -5A
    r"(?:-[A-Z]{0,2}\d{1,4}[A-Z]?)?"            # HA-23-0012A, Z-89-V3
)
# No dash: GTG4, 81TC4293. Two letters and a number are left out, they are chemistry and grades (CO2, SS316).
_JOINED = r"(?:\d{2}[A-Z]{2,4}\d{3,7}|[A-Z]{3,4}\d{1,5})[A-Z]?"
_END = r"(?!\w|-\d)"
_DASHED_RE = re.compile(rf"(?<!\w){_DASHED}{_END}")
_ANY_RE = re.compile(rf"(?<!\w)(?:{_DASHED}|{_JOINED}){_END}")
_HEAD_RE = re.compile(r"\d*-?([A-Z]+)")
_WORD_RE = re.compile(r"\w+(?:-\w+)*")
_LONGEST = 100  # cutting the ending off a word takes the square of its length, and no name is longer


def shaped_tags(text: str, *, joined: bool = False) -> Iterator[tuple[str, int]]:
    """Every tag-shaped string in `text` and where it starts, in capitals. `joined` also takes tags with no dash."""
    upper, pattern, pos, in_document = text.upper(), _ANY_RE if joined else _DASHED_RE, 0, False
    if len(upper) != len(text):  # a letter whose capital is longer ("ß") would move every position after it
        upper = "".join(c.upper() if len(c.upper()) == 1 else c for c in text)
    while m := pattern.search(upper, pos):
        tag, start = m.group(), m.start()
        head = _HEAD_RE.match(tag)
        if head.group(1) in DOCUMENT_PREFIXES:
            pos, in_document = start + head.end(), True
            continue
        if in_document and pos and start <= pos + 1:  # SOP-HE-301-04: the 04 numbers the procedure
            tag = re.sub(r"(?<=\d)-\d{1,2}$", "", tag)
        pos, in_document = m.end(), False
        if _NOT_EQUIPMENT.isdisjoint(re.findall("[A-Z]+", tag)) and not _DATE_RE.fullmatch(tag):
            yield tag, start


def mentions(upper: str, name: str) -> bool:
    """Whether `upper` (text in capitals) holds `name` as a whole phrase. The plain test first: a register has
    thousands of names, and a question holds one or two."""
    return name in upper and re.search(rf"(?<![\w-]){re.escape(name)}(?!\w|-\d)", upper) is not None


def names_in(text: str, names: Container[str]) -> Iterator[tuple[str, int]]:
    """Every registered name found in `text`, as whole words. `names` holds them in capitals.

    A name needs a letter and a digit: a plant that calls a pump "A" would otherwise match every sentence.
    One lookup a word, so a 100-page report against a full register costs milliseconds.
    shortcut: a name with a space or a slash in it is not found here, until a plant's register has them.
    """
    for m in _WORD_RE.finditer(text):
        word = m.group().upper()
        if word not in names and len(word) <= _LONGEST:
            word = re.sub(r"(?:-[^\W\d]+)+$", "", word)  # "the P-101-related work"
        if word in names and any(c.isdigit() for c in word) and any(c.isalpha() for c in word):
            yield word, m.start()
