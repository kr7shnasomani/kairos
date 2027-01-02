import re

# Failure mode families — same family = genuine recurrence, not coincidence.
# Shared by the attribution worker and the events router recurrence check.
FAILURE_FAMILIES: dict[str, str] = {
    # Mechanical
    "VIBE-HIGH": "mechanical", "VIBE-LOW": "mechanical",
    "BEARING-FAIL": "mechanical", "IMBALANCE": "mechanical",
    "MISALIGN": "mechanical", "CAVITATION": "mechanical",
    "VIBRATION": "mechanical",
    # Seal / leak
    "SEAL-FAIL": "seal", "LEAK-MECH": "seal", "LEAK-PROCESS": "seal",
    # Electrical
    "MOTOR-FAIL": "electrical", "OVERLOAD": "electrical", "INSULATION": "electrical",
    # Process
    "LOW-FLOW": "process", "HIGH-TEMP": "process", "PRESSURE-LOSS": "process",
}


# What a maintenance system writes when nobody chose a code, and the kinds of order (SAP's PM01, "preventive"). None names a fault.
_NO_CODE_RE = re.compile(r"[\W_0]*|UNKNOWN|UNK|NONE|NULL|NIL|N\W?A\W?|NOT[\W_](?:APPLICABLE|KNOWN|SPECIFIED|SET|AVAILABLE|DEFINED)|OTHERS?|MISC\w*|GENERAL|DEFAULT|UNDEFINED|UNSPECIFIED|TB[CDA]|TEST|"
                         r"(?:PM|CM|ZM|YM)[\W_]?\d{0,2}|PREVENTIVE|CORRECTIVE|ROUTINE|PLANNED|MAINTENANCE", re.IGNORECASE)


def known_code(code: str | None) -> str:
    """The failure code, or "" when the work order names none."""
    code = (code or "").strip()
    return "" if _NO_CODE_RE.fullmatch(code) else code


def failure_family(code: str | None) -> str:
    """Family of a failure code, case-folded. An unknown code is its own family; one that names no fault is ``""``."""
    code = re.sub(r"[\W_]+", "-", known_code(code).upper()).strip("-")  # "Seal_Fail" and "seal fail" are one kind
    return FAILURE_FAMILIES.get(code, code)
