"""
Equipment names in text, whatever style a plant uses: `P-101`, `P-5A`, `GTG4`, `81-HE-101`, `H-P3D`.

The plant's own register decides first (`names_in`). The shape below is only for a tag the register does
not hold: one the safety gate must still notice, or one the extractor must send to review.
"""

import functools
import itertools
import re
import unicodedata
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


def spelled(text: str) -> str:
    """"P-1101A/B" as both of its names, "P-1101A P-1101B". After a space the letters can be something else
    ("HE-301 w/o insulation"), so the plain tag stays too."""
    return re.sub(r"(?<![\w-])(\w[\w-]*\d)(\s?)(?!N\s?/)([A-Z](?:\s?/\s?[A-Z])+)(?![\w-])",
                  lambda m: " ".join([m[1]] * bool(m[2]) + [m[1] + letter for letter in re.findall("[A-Z]", m[3])]), text)


def mentions(upper: str, name: str) -> bool:
    """Whether `upper` (text in capitals) holds `name` as a whole phrase. The plain test first: a register has
    thousands of names, and a question holds one or two."""
    return name in upper and re.search(rf"(?<![\w-]){re.escape(name)}(?!\w|-\d)", upper) is not None


def other_prints(tag: str) -> list[str]:
    """ "XV 203", "XV203" and "XV-203" for each other."""
    m = re.fullmatch(r"(.*?[A-Za-z])[\s\u2010-\u2015-]*(\d.*)", tag.strip().upper())
    return [f"{m[1]}{gap}{m[2]}" for gap in ("-", "", " ")] if m else []


# --- a label on a drawing ---
# A plant prints one tag in many ways: "XV 203", "12-XV-203", "XV-201/2/3", "XV-201 to -205", "XVs 201 and 203", "XV-203A-D".
# The label is taken apart (letters, then each number of a list with its own letters). Patterns for whole spellings missed the next one.
_APART = r"[\W_]{0,3}"
_SIGN = r"(?:[/,;&+|~>→–—-]|\.\.++|\b(?:AND|OR|TO|BIS|THRU|THROUGH|UNTIL|UP\s?TO)\b)"
_SIGNS = rf"\s*(?P<sign>{_SIGN}(?:\s*{_SIGN})*)\s*"
_AMOUNT = r"(?!\s?(?:[#%°]|[\"″”](?![A-Z]))|\s?/\s?\d{1,2}\s?[\"″”]|\s?(?:BAR|PSI|KG|KPA|MPA|MM|CM|M3|INCH|IN|NB|DEG|LBS?|KW|MW|HP|RPM|KV|HZ)[A-Z]?(?![A-Z]))"  # "XV-203 - 600 psi" is no range of valves
_LETTERS_RE = re.compile(r"(?:(?P<gap>[\W_])(?=[A-Z](?![\W_]{0,3}\d))|)(?P<letters>[A-Z]{1,6})(?![A-Z0-9])")  # the V of "P-101 V-5" is no letter of the pump
_LETTER_ITEM_RE = re.compile(rf"{_SIGNS}(?P<letter>[A-Z])(?![A-Z0-9])")


@functools.lru_cache(maxsize=4096)
def _name_parts(name: str) -> tuple[str, re.Pattern[str], re.Pattern[str] | None, str, str] | None:
    """(the area number in front, what starts this name on a label, a further number of its list, its number as written, its letter)."""
    name = unicodedata.normalize("NFKC", name).upper()
    area = re.match(r"(\d+)[\W_]+(?=[A-Z])", name)
    parts = re.findall(r"[^\W\d_]+|\d+", name[area.end():] if area else name)
    if len(parts) < 2 or not any(p.isdigit() for p in parts):
        return None
    letter = parts.pop() if len(parts[-1]) == 1 and parts[-1].isalpha() and len(parts) > 2 else ""

    def joined(some: list[str]) -> str:
        return some[0] + "".join((r"[\W_]{1,3}" if x.isdigit() and y.isdigit() else _APART) + y for x, y in itertools.pairwise(some))

    edge = r"(?<![A-Z\d])" if parts[0].isdigit() else "(?<![A-Z])"
    if not parts[-1].isdigit() or len(parts) < 2 or len(parts[-1]) > 9:  # "TK-5-NORTH": no list of numbers
        return area[1] if area else "", re.compile(edge + joined(parts) + _APART + letter + "(?![A-Z0-9])"), None, "", letter
    head = joined(parts[:-1]) + (r"[\W_]{1,3}" if parts[-2].isdigit() else _APART)
    return area[1] if area else "", re.compile(rf"{edge}{head}(?P<number>\d{{1,9}})(?!\d)"), re.compile(rf"{_SIGNS}(?P<head>{head})?(?P<number>\d{{1,9}})(?!\d|-[A-Z]+-?\d){_AMOUNT}"), parts[-1], letter


# Letters of other alphabets that look like ours: a model reads "P-101" and writes the Cyrillic one.
_LOOKALIKES = str.maketrans("АВЕКМНОРСТХУІЈЅΑΒΕΖΗΙΚΜΝΟΡΤΥΧ", "ABEKMHOPCTXYIJSABEZHIKMNOPTYX")


@functools.lru_cache(maxsize=4096)
def _label(text: str) -> str:
    """A label in one spelling: "XVs 201" and "XV No. 201" as "XV 201"."""
    text = re.sub(r"(?<![A-Za-z])([A-Z]{1,5})s(?=[\W_]{0,3}\d)", r"\1", unicodedata.normalize("NFKC", text)).upper().translate(_LOOKALIKES)
    return re.sub(r"\s+", " ", re.sub(r"\b(?:NOS?|NR|NUMBERS?)\b\.?(?=[\W_]*\d)", " ", text))


def _letters_at(label: str, pos: int, item: re.Pattern[str]) -> tuple[dict[str, bool], bool, int]:
    """The letters behind a number, {letter: whether it is surely there}, whether they stand apart from it, and where they end."""
    m = _LETTERS_RE.match(label, pos)
    if not m or len(m["letters"]) > 1 and (m["gap"] or m["letters"] not in "ABCDEF"):
        return {}, False, pos
    found, last, pos = dict.fromkeys(m["letters"], True), m["letters"][-1], m.end()
    while more := _LETTER_ITEM_RE.match(label, pos):
        if item.match(label, pos):
            break  # the P of "P-9A/P-9B"
        spans, letter = _is_range(more["sign"]), more["letter"]
        if spans:
            found |= {chr(c): False for c in range(ord(last) + 1, ord(letter))}
        found[letter] = "-" not in more["sign"]
        last, pos = letter, more.end()
    return found, bool(m["gap"]), pos


def _is_range(sign: str) -> bool:
    return bool(re.search(r"\.\.|TO|BIS|THR|UNTIL|[~>→]", sign) or re.fullmatch(r"[\s–—-]+", sign))


# A tag printed beside the unit it belongs to: "U20 P-101", "P-101 (UNIT 20)", "TRAIN B P-101" may be another unit's P-101.
_UNITS = "UNIT|AREA|PLANT|TRAIN|TRN|SECTION|SITE|BLOCK|PHASE|ZONE"
_ROMAN = r"[IVX]{1,5}(?![A-Z]|[\W_]{0,3}\d)"  # the XV of "SUCTION XV-203" is a valve
_COUNTED = "ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN"
_UNIT_RE = re.compile(rf"(?<![A-Z\d-])(?:(?:U|{_UNITS})[\W_]{{0,3}}(?:\d+(?![A-Z\d])|[A-Z](?![A-Z\d])|{_ROMAN}|(?:{_COUNTED})(?![A-Z]))"
                      rf"|TR[\W_]{{1,3}}[A-Z](?![A-Z]|[\W_]{{0,3}}\d)|(?:\d{{1,2}}(?:ST|ND|RD|TH)|FIRST|SECOND|THIRD|FOURTH|FIFTH)[\W_]{{1,3}}(?:{_UNITS})(?![A-Z]))")
_AREA_RE = re.compile(r"(?:(?<![A-Z])(?P<word>[A-Z]+)[\W_]{0,3})?(?<!\d)(?P<area>\d+)[\W_]{1,3}$")
# What a number behind these counts is no equipment.
_COUNTS = _NOT_EQUIPMENT | {"LINE", "LOOP", "SIZE", "STAGE", "MODEL", "CLASS", "RATING", "SHEET", "SHT", "DWG", "REV", "PN", "DN", "NB", "EL", "LEVEL", "SERIAL", "QTY"}
_JOINS = frozenset(("AND", "OR", "TO", "BIS", "UND", "ET", "THRU", "THROUGH", "UNTIL", "FROM", "WITH"))
# Any word with a small number right beside the tag can be its unit too: "BOILER 2 P-101", "P-101 (LINE 2)", "GT-2 P-101".
_BESIDE = rf"(?<![A-Z\d-])(?P<word>[A-Z]{{2,}})(?:[\W_]{{0,3}}\d{{1,2}}(?!\d){_AMOUNT}|[\W_]{{1,3}}{_ROMAN})"
_BEFORE_RE, _BEHIND_RE = re.compile(rf"{_BESIDE}[\W_]{{0,3}}$"), re.compile(rf"[\W_]{{0,3}}{_BESIDE}")

# --- what nobody took apart ---
_LISTED_RE = re.compile(r"[\s/,;&+|()\[\]]*(?:AND|OR|UND|ET|Y|E|OG|OCH|EN)?[\s/,;&+|()\[\]]*")
_DASH_RE = re.compile(r"[\s–—-]+")
_NUMBER_RE = re.compile(rf"(?:(?<![A-Z])(?P<word>[A-Z]+)(?P<gap>[\W_]{{0,3}}))?(?<!\d)(?P<number>\d{{1,9}})(?!\d){_AMOUNT}(?P<own>[A-Z]*)(?P<cut>\.(?=[A-Z]))?")
_LONE_LETTER_RE = re.compile(rf"(?<![A-Z\d])[A-Z](?![A-Z]|[\W_]{{0,3}}\d+(?!\d){_AMOUNT})")
_TWO_LETTERS_RE = re.compile(r"(?<![A-Z])(?P<a>[A-Z])(?![A-Z])(?=(?P<sign>[^A-Z\d]{0,4}(?:[A-Z]{1,6}[^A-Z\d]{0,4}){0,2}?)\d{0,9}(?P<b>[A-Z])(?![A-Z\d]))")


def _misread(label: str) -> str:
    """The label with the letters that a reader takes for digits ("XV-2O1"), and "20(1/3)" as 201 and 203."""
    for letters, digit in (("OQ", "0"), ("IL", "1"), ("S", "5"), ("B", "8")):
        label = re.sub(rf"(?<=\d)[{letters}](?=\d)", digit, label)
    label = re.sub(r"(?<=\d)O(?![A-Z])|(?<![A-Z])O(?=\d)", "0", label)
    return re.sub(r"(\d{1,8})\((\d(?:\s?[/,&]\s?\d){1,9})\)", lambda m: ", ".join(m[1] + d for d in re.findall(r"\d", m[2])), label)


# A figure that the reader of a drawing could not make out: "XV-2733?", "XV-643?82", "XV-98989…", "P-10X".
_SMUDGED_RE = re.compile(r"(?<![A-Z\d?*#…])(?P<kind>[A-Z]{1,6})[\W_]{0,3}?(?P<number>(?=[?*#…X_]*\d)[\d?*#…X_]*[?*#…X_][\d?*#…X_]*)(?![A-Z\d])")


def _smudged(label: str, kind: str, number: str) -> bool:
    """Whether `label` prints these letters with a number that is only partly readable and may be this one."""
    label = re.sub(r"[\[(]\s*([?*]+)\s*[\])]", r"\1", label).replace("...", "…")
    for m in _SMUDGED_RE.finditer(label):
        # Behind the last figure it may also be no figure at all: a letter, or a mark of the pen.
        read = re.sub(r"(?:\\d)$", r"\\d?", "".join(c if c.isdigit() else r"\d*" if c == "…" else r"\d" for c in m["number"]))
        if m["kind"] in (kind, f"{kind}S") and re.fullmatch(read, number):
            return True
    return False


def _may_name(label: str, name: str) -> bool:
    """Whether a label that gave no answer leaves room for `name`. A no needs a reason: its letters are not there, its
    number belongs to other letters, or the list it would be in is spelled out. Every list of ways to print a tag
    ("XVS 201A-C", "HV-201 UND 203", "201 THRU 205", "XV-2O1") missed the next one, so what is not understood is a maybe."""
    name = unicodedata.normalize("NFKC", name).upper()
    if not (m := re.search(r"([A-Z]+)[\W_]*(\d+)[\W_]*([A-Z]{0,3})$", name)):
        return False
    area = re.match(r"\d+(?=[\W_]+[A-Z])", name)
    return _smudged(label, m[1], m[2]) or any(_leaves_room(text, m[1], int(m[2]), m[3], area and area.group()) for text in dict.fromkeys((label, _misread(label))))


def _leaves_room(label: str, kind: str, number: int, letters: str, area: str | None) -> bool:
    plural = "(?:['’]?S)?" if len(kind) > 1 else ""  # "PS 101" is a pressure switch, and no two pumps
    for first in re.finditer(rf"(?<![A-Z]){kind}{plural}(?![A-Z])", label):
        before = re.search(r"(?<![A-Z\d])(?<![A-Z][\W_])\d+(?:[\W_]{1,3}\d+)*[\W_]{1,3}$", label[max(first.start() - 24, 0):first.start()])
        if not area or not before or area in re.findall(r"\d+", before[0]):
            break
    else:
        return False
    # "XV/ZS-202", "XV (ZS) 202": more letters before one number.
    shared = re.match(r"(?:\s{0,2}[/&,+(]{1,2}\s?[A-Z]{1,8}\)?){0,4}(?=[\W_]{0,3}\d)", label[first.end():first.end() + 60])
    mine, last, found = {kind, kind + "S", *re.findall("[A-Z]+", shared[0] if shared else "")}, None, []
    strip = re.compile(rf"(?<![A-Z]){kind}{plural}[\W_]{{0,3}}$")
    for m in _NUMBER_RE.finditer(label, first.start()):
        word, said = m["word"] or "", m["number"]
        # "HV-203" is another valve's number, "UND 203" may be a word nobody here knows.
        if word and word not in mine and (word in _COUNTS or not re.search(r"\s", m["gap"])) or m["own"] in ("ST", "ND", "RD", "TH"):
            continue
        part = (of := re.search(r"(\d+)-$", label[:m.start("number")][-12:])) and len(of[1]) > len(said)  # the 2 of "V-247-2" is no V-2
        whole = last["number"][:-len(said)] + said if last and len(said) < len(last["number"]) and not part and not re.match(r"\s[A-Z]{2,}", label[m.end("number"):]) else said
        if int(whole) == number and not part or whole != said and int(said) == number:
            found.append(m["own"] + (m["cut"] or ""))
        elif last and int(last["number"]) < number < int(whole):
            sign = strip.sub("", label[last.end("number"):m.start("number")].removeprefix(last["own"]))
            if len(sign) <= 16 and not _LISTED_RE.fullmatch(sign) and int(whole) - int(last["number"]) <= (100 if _DASH_RE.fullmatch(sign) else 1000):
                found.append("")
        last = m
    if not letters:
        return any(not own or own not in "ABCDEF" and len(own) > 1 for own in found)  # "XV-201N.C."
    if not found:
        return False
    # "VS 101 AND 102A, B": the letters may be meant for both numbers.
    rest = label[first.end():]
    shown = {c for own in (found if any(found) else [m["own"] for m in _NUMBER_RE.finditer(rest)]) for c in own if own in "ABCDEF" or len(own) == 1} | set(_LONE_LETTER_RE.findall(rest))
    between = [(m["a"], m["b"]) for m in _TWO_LETTERS_RE.finditer(rest) if not _LISTED_RE.fullmatch(m["sign"])]
    return all(c in shown or any(a < c < b for a, b in between) for c in letters)


def unit_beside(label: str, start: int, end: int) -> bool:
    """Whether the tag at `label[start:end]` stands beside a unit ("UNIT 20 P-101"), and may be the one of that unit."""
    beside = (_BEFORE_RE.search(label[max(start - 30, 0):start]), _BEHIND_RE.match(label[end:end + 30]))
    return bool(_UNIT_RE.search(f"{label[max(start - 200, 0):start]} | {label[end:end + 200]}") or any(m and (m["word"] == "LINE" or m["word"] not in _COUNTS | _JOINS) for m in beside))


def named_on(label: str, name: str) -> bool | None:
    """Whether `label`, as a drawing prints it, names this equipment: True, False, or None where it may ("P-101" on
    "20-P-101" or inside "P-100 to P-105"). What isolates a machine is read only from a drawing that surely names it;
    a drawing that may do so is for a person to check, and a flag on what may be one of its valves holds the permit."""
    label = _label(label)
    if (parts := _name_parts(name)) is None:
        return mentions(label, _label(name))
    if label.strip() == _label(name).strip():
        return True
    found = _read_on(label, parts)
    if found and re.search(r"\d\s?[\[(]?[?_…]", label.replace("...", "…")) and (m := re.search(r"([A-Z]+)[\W_]*(\d+)", _label(name))) and _smudged(label, m[1], m[2]):
        return None  # "XV-45556_": a figure may be missing
    return None if found is False and _may_name(label, name) else found


def _read_on(label: str, parts: tuple[str, re.Pattern[str], re.Pattern[str] | None, str, str]) -> bool | None:
    """What a label says in the ways it is usually printed: it is taken apart number by number."""
    (area, start, item, written, letter), maybe, pos = parts, False, 0
    number = int(written or 0)

    def here(said: str, pos: int, sure: bool) -> tuple[bool | None, int]:
        letters, apart, end = _letters_at(label, pos, item)
        if int(said) != number:
            return False, end
        sure = sure and not re.match(r"-\d", label[end:end + 2]) and (said[0] != "0" or said == written)
        if letter:
            return (sure and letters[letter]) or None if letter in letters else False, end
        if not letters or apart:
            return sure and (not letters or label[pos] == " ") or None, end
        return None if len(letters) > 1 else False, end

    while m := start.search(label, pos):
        before = _AREA_RE.search(label[max(m.start() - 24, 0):m.start()])
        if before and (before["word"] or "UNIT") not in ("UNIT", "AREA", "PLANT", "TRAIN", "SECTION", "SITE", "BLOCK"):
            before = None  # the 5 of "V-5 P-101" is another tag's
        # "20 P-101" may be the P-101 of another unit, which has a name of its own.
        sure, pos = not before and not re.search(r"[\w-]$", label[max(m.start() - 1, 0):m.start()]), m.end()
        sure = sure and not unit_beside(label, m.start(), m.end())
        if area:
            if before and before["area"] != area:
                continue  # 20-XV-5 is not 10-XV-5
            sure = bool(before)
        if item is None:
            return sure or None
        last = m["number"]
        found, pos = here(last, pos, sure)
        if found:
            return True
        maybe = maybe or found is None
        while more := item.match(label, pos):
            said, spans, dashed = more["number"], _is_range(more["sign"]), bool(re.fullmatch(r"[\s–—-]+", more["sign"])) and not more["head"]
            whole = last[:-len(said)] + said if len(said) < min(len(last), 3) else said  # "XV-201/2" and "XV-201-5" leave out what the number repeats
            word = re.match(r"\s(?!AND\b|OR\b|TO\b)[A-Z]{2,}", label[more.end():more.end() + 6])
            if whole != said and not more["head"] and not (word and not re.search(r"[/–—-]", more["sign"])) and int(whole) == number:
                maybe = True
            if spans and (len(said) <= len(last) or not dashed or int(whole) - int(last) < 100) and int(last) < number < int(whole):
                maybe = True
            # "V-247-2" is no V-2, and "P-101, 150" need not be P-150.
            # The 2 of "K-101/2" is K-102, and hardly K-2.
            plain = more["head"] or whole == said and re.search(r"[/&]|AND|OR|TO|THR", more["sign"])
            # "K-1 / 2ND STAGE", "K-1 AND 2 SPARES" and "K-101 / 150 RF" count and rate. "P-101/102 FEED PUMPS" is two pumps.
            if not more["head"] and re.match(r"\s?[A-Z]{2,}", label[more.end():]) and not re.match(rf"\s?{_SIGN}|[A-F]{{2,6}}(?![A-Z])", label[more.end():]):
                plain = plain and len(said) > 1 and label[more.end()] == " " and 0 < int(whole) - int(last) <= 5
            found, pos = (False, more.end()) if dashed and int(whole) <= int(last) else here(said, more.end(), bool(plain))
            if found:
                return True
            maybe, last = maybe or found is None, whole
    return None if maybe else False


def prints(label: str, name: str) -> bool:
    """Whether `label` names this equipment or may: what decides which permits a deviation flag holds."""
    return named_on(label, name) is not False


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
