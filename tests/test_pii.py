"""PII detection + redaction — DPDP export boundary (services/pii.py).

Pure logic, no services required.
"""

import pytest

from api.services.pii import PIIService

svc = PIIService()


def test_redacts_structured_identifiers():
    text = (
        "Inspector contact: ravi.kumar@refinery.co.in / +91 9876543210. "
        "Employee EMP-4471, shift SH-2205, Aadhaar 1234 5678 9012, PAN ABCDE1234F."
    )
    out = svc.redact(text)
    assert out["pii_found"]
    red = out["redacted_text"]
    for leaked in ("ravi.kumar@refinery.co.in", "9876543210", "EMP-4471", "SH-2205", "1234 5678 9012", "ABCDE1234F"):
        assert leaked not in red, f"{leaked} survived redaction"
    assert set(out["counts"]) == {"EMAIL", "PHONE", "EMPLOYEE_ID", "SHIFT_ID", "AADHAAR", "PAN"}


def test_person_names_masked_with_stable_pseudonym():
    text = "Ravi Kumar signed the closeout. Ravi Kumar also witnessed the hydrotest."
    out = svc.redact(text, person_names=["Ravi Kumar"])
    assert "Ravi Kumar" not in out["redacted_text"]
    # Same person -> same alias, so cross-references in the text survive.
    assert out["redacted_text"].count("[PERSON_1]") == 2


def test_equipment_tags_and_part_numbers_are_not_pii():
    """The redaction pass must not damage operational content."""
    text = "Pump EQ-101 seal replaced with P/N MS-4471-B per OISD-117 clause 4.1.1. Valve XV-203 isolated."
    out = svc.redact(text)
    assert out["redacted_text"] == text
    assert not out["pii_found"]


def test_clean_text_is_returned_unchanged():
    text = "Heat exchanger HE-301 inspected, no findings."
    out = svc.redact(text)
    assert out == {"redacted_text": text, "spans": [], "counts": {}, "pii_found": False}


def test_spans_reference_original_offsets():
    text = "Reach me at ops@plant.in today."
    out = svc.redact(text)
    span = out["spans"][0]
    assert text[span["start"] : span["end"]] == "ops@plant.in"


def test_detection_is_linear_on_a_crafted_document():
    """`\\b` let an email's local part start at every letter of "a.a.a…", each scan running to the
    end: 16 KB took 0.15 s, and 1 MB would have held the API for about ten minutes."""
    import time

    from api.services.pii import PIIService

    start = time.perf_counter()
    PIIService().detect("a." * 200_000)
    assert time.perf_counter() - start < 5  # about 90 s before; 0.6 s now, more on a busy machine
    assert PIIService().redact("mail ravi.k@plant.example now")["redacted_text"].count("plant.example") == 0


# ---------------------------------------------------------------------------
# Round 4 re-attack: spellings that still reached the export
# ---------------------------------------------------------------------------

KNOWN = ["Ravi Kumar", "Kumar Deshmukh", "Anil Deshmukh"]


@pytest.mark.parametrize("text, leak", [
    ("Ravi  Kumar signed", "Kumar"), ("Ravi\nKumar signed", "Kumar"), ("Ravi\xa0Kumar signed", "Kumar"),
    ("Kumar, Ravi", "Kumar"), ("R. Kumar did it", "Kumar"), ("_Ravi Kumar_", "Kumar"),
    ("İstanbul note by Ravi Kumar here", "Kumar"), ("Ravi Kumar Deshmukh", "Deshmukh"),
    ("Mr.Suresh Patil", "Patil"), ("MR. SURESH PATIL", "PATIL"), ("mr. suresh patil", "patil"),
    ("Approved by Suresh Patil", "Patil"), ("Approved by:\nSuresh Patil", "Patil"),
    ("Approved by | Suresh Patil", "Patil"), ("Checked by: suresh patil", "patil"),
    ("Permit holder: Suresh Patil", "Patil"), ("Name of worker: Suresh Patil", "Patil"),
    ("Dr José García", "Garc"), ("Mr. McDonald", "Donald"), ("Mr. D'Souza", "Souza"), ("Mr. रवि कुमार", "कुमार"),
    ("987-654-3210", "3210"), ("+91 9876 543 210", "210"), ("mob_9876543210", "9876543210"),
    ("022-2345 6789", "6789"), ("1234  5678  9012", "9012"), ("EMP#1234", "1234"),
    ("abcde1234f", "1234"), ("PAN: ABCDE 1234 F", "1234"), ("josé@x.com", "jos"),
])
def test_a_name_or_number_in_another_spelling_is_still_masked(text, leak):
    assert leak not in PIIService().redact(text, KNOWN)["redacted_text"]


@pytest.mark.parametrize("text", [
    "Pump EQ-101 seal P/N MS-4471-B per OISD-117. Engineer: signoff required. Valve XV-203, loop 1234-56.",
    "MS Plate 12 mm, MS PIPE", "650 800 1200 rpm", "contact 24 bolts 12 34",
    "Prepared by:\nReviewed by:\nDate:", "Prepared by | Checked by | Date", "Prepared by | Signature | Date", "Approved by\nDate Signed",
])
def test_plant_text_without_a_person_stays_readable(text):
    assert PIIService().redact(text, KNOWN)["redacted_text"] == text


def test_one_person_gets_one_pseudonym_however_the_name_is_spaced():
    assert PIIService().redact("Ravi  Kumar met Ravi\nKumar", KNOWN)["redacted_text"] == "[PERSON_1] met [PERSON_1]"


def test_many_people_sharing_a_first_name_do_not_stall_the_export():
    import time

    start = time.perf_counter()
    PIIService().detect("Ravi " * 20_000, [f"Ravi Person{i}" for i in range(5_000)])
    assert time.perf_counter() - start < 5  # 19.5 s before


def test_a_long_run_of_spaces_after_a_label_is_read_once():
    """Two optional runs of spaces side by side tried every split: 16,000 spaces took 2.7 seconds."""
    import time

    start = time.perf_counter()
    found = PIIService().detect("Prepared by" + " " * 60_000 + "x")
    assert found == [] and time.perf_counter() - start < 1
    assert PIIService().detect("Prepared by" + "\n" * 60_000 + "x") == [] and time.perf_counter() - start < 2


def test_a_name_on_the_line_under_its_label_is_masked_with_or_without_a_colon():
    for text in ("Prepared by\nRavi Kumar", "Prepared by  \nRavi Kumar", "Prepared by :  \n  Ravi Kumar", "Prepared by" + " " * 200 + "\nRavi Kumar",
                 "Approved by\n\nRavi Kumar", "Approved by:\r\n \r\n\r\n  Ravi Kumar"):
        assert "Ravi" not in PIIService().redact(text)["redacted_text"], text


def test_names_that_overlap_in_a_chain_are_masked_as_one():
    out = PIIService().detect("Ravi Kumar Ravi", ["Ravi Kumar", "Kumar Ravi"])
    assert [(s["text"], s["start"], s["end"]) for s in out] == [("Ravi Kumar Ravi", 0, 15)]
