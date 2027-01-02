"""What a file is, and that no part of it is left out without a word.

A plant sends whatever its tools save. A file is read, or refused with a sentence that says what to do, and a part that
was seen and not read is named on the document's page.

Service-free: files are built here. No stack, no secrets, no network.
"""

import io
import zipfile

import openpyxl
import pytest
from openpyxl.comments import Comment

from api.services import ocr
from api.services.ocr import OCRService, _decode_text, ocr_review_reason
from api.utils.files import is_locked, real_type, why_not_read

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ODS = "application/vnd.oasis.opendocument.spreadsheet"


def archive(**files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(name.replace("__", "/"), data)
    return out.getvalue()


def pdf(draw, **save):
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    draw(doc, page)
    return doc.tobytes(**save)


async def read(data, mime):
    return await OCRService().extract_text(data, mime)


# --- what a file is ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "declared", "data", "kind"), [
    ("scan.txt", "text/plain", b"%PDF-1.7 ...", "application/pdf"), ("manual.pdf", "application/pdf", b"\x89PNG\r\n\x1a\n...", "image/png"),
    ("limits", "", b"P-101 max 16.2 bar", "text/plain"), ("export.dat", "application/octet-stream", b"P-101;16.2", "text/plain"), ("x.json", "application/json", b'{"tag": "P-101"}', "text/plain"),
    ("mail.eml", "application/octet-stream", b"Subject: seal\n\nleak", "message/rfc822"), ("l.csv", "application/vnd.ms-excel", "ü,1".encode("utf-16"), "text/csv"),
    ("page.html", "text/html", b"<html>", None), ("run.ps1", "text/plain ", b"Remove-Item", None), ("x.bin", "", b"\x01\x02\x03", None), ("empty.txt", "text/plain", b"  \n", None),
])
def test_a_file_is_what_its_bytes_say(name, declared, data, kind):
    assert real_type(data, name, declared) == kind


@pytest.mark.parametrize(("name", "data", "says"), [
    ("empty.pdf", b"", "empty"), ("log.xls", b"\xd0\xcf\x11\xe0" + b"\0" * 600, ".xlsx"), ("mail.msg", b"\xd0\xcf\x11\xe0", ".eml"), ("old.doc", b"\xd0\xcf\x11\xe0", "PDF"),
    ("log.xlsx", b"\xd0\xcf\x11\xe0" + "EncryptedPackage".encode("utf-16-le"), "password"), ("report.docx", archive(word__document="x"), "PDF"),
    ("all.zip", archive(a="x"), "one by one"), ("m.xlsm", archive(xl__vbaProject_bin="x", **{"xl__vbaProject.bin": "x"}), "macro"), ("IMG_1.heic", b"\0\0\0\x18ftypheic", "JPEG"),
    ("page.html", b"<html>", "PDF"), ("x.dwg", b"AC1032\0\0", "Use PDF"), ("bad.xlsx", b"PK\x03\x04broken", "damaged"),
])
def test_a_file_that_is_not_read_gets_a_sentence_that_helps(name, data, says):
    assert real_type(data, name, "") is None and says in why_not_read(data, name)


def test_a_locked_pdf_is_told_from_one_that_only_forbids_printing():
    import fitz

    def page(_doc, p):
        p.insert_text((72, 72), "V-247")
    assert is_locked(pdf(page, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y"))
    assert not is_locked(pdf(page, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="y")) and not is_locked(pdf(page))


# --- other alphabets --------------------------------------------------------------------------------


@pytest.mark.parametrize("said", ["Druck \u00dcberpr\u00fcfung 85 \u00b0C \u00b1 2", "D\u00e9bit maximal, \u00e0 v\u00e9rifier", "5 \u00b5m \u2013 \u00bd inch"])
def test_western_text_from_windows_is_read(said):
    assert _decode_text(said.encode("cp1252")) == (said, True)


@pytest.mark.parametrize(("said", "code"), [
    ("\u0414\u0430\u0432\u043b\u0435\u043d\u0438\u0435 P-101", "cp1251"), ("\u03a0\u03af\u03b5\u03c3\u03b7 P-101", "cp1253"),
    ("\u538b\u529b P-101", "gb18030"), ("\u0627\u0644\u0636\u063a\u0637 P-101", "cp1256"), ("\u5727\u529b P-101", "shift_jis")])
async def test_another_alphabet_is_held_and_never_stored_as_nonsense(said, code):
    result = await read(said.encode(code), "text/plain")
    assert ocr_review_reason(result) == "low_ocr_confidence" and "UTF-8" in result["error"]
    assert (await read(said.encode(), "text/plain"))["text"] == said


# --- spreadsheets -----------------------------------------------------------------------------------


async def test_a_workbook_is_read_as_it_is_shown_with_its_comments():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Level", 0.85, 16.2, 40, "=B1*2", None, "end"])
    sheet["B1"].number_format, sheet["C1"].number_format, sheet["D1"].number_format = "0%", '0.0" bar"', '"max "0\\ \\C'
    sheet["C1"].comment = Comment("Derated to 12 bar", "Ann")
    out = io.BytesIO()
    book.save(out)
    result = await read(out.getvalue(), XLSX)
    assert "Level\t85 %\t16.2 bar\tmax 40 C\t\t\tend" in result["text"] and "Derated to 12 bar" in result["text"]
    assert any("1 cell has a formula without a saved result" in s for s in result["not_read"])


def ods(rows):
    return archive(**{"content.xml": '<d xmlns:table="urn:t" xmlns:text="urn:x" xmlns:office="urn:o"><table:table table:name="Limits">' + rows + "</table:table></d>"})


async def test_an_opendocument_workbook_is_read():
    """It is on the list of files the site says it reads, and every one of them was held as unreadable."""
    result = await read(ods(
        '<table:table-row><table:table-cell><text:p>P-101</text:p></table:table-cell><table:table-cell table:number-columns-repeated="2"/>'
        '<table:table-cell office:value="16.2"><office:annotation><text:p>check</text:p></office:annotation><text:p>16.2 bar</text:p></table:table-cell><table:table-cell table:number-columns-repeated="16000"/></table:table-row>'
        '<table:table-row table:number-rows-repeated="1048000"><table:table-cell table:number-columns-repeated="16384"/></table:table-row>'), ODS)
    assert "# Sheet: Limits\nP-101\t\t\t16.2 bar" in result["text"] and "[Comment: check]" in result["text"]
    for broken in (ods(""), b"PK\x03\x04", ods('<table:table-row table:number-rows-repeated="99999999"><table:table-cell><text:p>x</text:p></table:table-cell></table:table-row>')):
        assert (await read(broken, ODS))["text"] == ""


async def test_a_damaged_comment_or_a_repeated_long_cell_does_not_cost_the_workbook_or_the_worker():
    book = openpyxl.Workbook()
    book.active.append(["P-101", "16.2 bar"])
    out = io.BytesIO()
    book.save(out)
    with zipfile.ZipFile(out, "a") as z:
        z.writestr("xl/comments1.xml", "<comments><comment>")
    result = await read(out.getvalue(), XLSX)
    assert "P-101\t16.2 bar" in result["text"] and result["not_read"] == ["The comments in this workbook could not be read."]
    long = "<table:table-cell{}><text:p>" + "A" * 100_000 + "</text:p></table:table-cell>"
    for bomb in ('<table:table-row table:number-rows-repeated="50000">' + long.format("") + "</table:table-row>",
                 "<table:table-row>" + long.format(' table:number-columns-repeated="250"') + "</table:table-row>"):
        assert (await read(ods(bomb), ODS))["text"] == ""
    # A row that stands there minus a million times made room for a million more, and only one part of the file was measured.
    row = '<table:table-row table:number-rows-repeated="{}"><table:table-cell><text:p>x</text:p></table:table-cell></table:table-row>'
    assert (await read(ods(row.format(-1_000_000) + row.format(1_000_000)), ODS))["text"] == ""
    out = io.BytesIO(ods(row.format(1)))
    with zipfile.ZipFile(out, "a", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/a.xml", b"0" * (ocr.MAX_SPREADSHEET_UNZIPPED_BYTES + 1))
    assert (await read(out.getvalue(), ODS))["text"] == ""
    book = openpyxl.Workbook()
    for _ in range(700):
        book.active.append(["B" * 32_000])
    out = io.BytesIO()
    book.save(out)
    assert (await read(out.getvalue(), XLSX))["text"] == ""


@pytest.mark.parametrize(("value", "shown", "words"), [
    (85, "0\\%", "85%"), (0.85, "0%", "85 %"), (16200, '0.0,"k"', "16.2 k"), (101, '"P-"000', "P-101"), (7, '"P-"000', "P-007"), (40, '"max "0\\ \\C', "max 40 C"),
    (16.2, '0.0" bar"', "16.2 bar"), (16.2, '0.0"bar"', "16.2 bar"), (16.2, "General", "16.2"), (1234.5, "#,##0.00", "1234.5"), (-5, '0" bar"', "-5 bar"), (16.2, '[Red]0.0_)', "16.2"), (9, '_(* #,##0_)', "9")])
def test_a_figure_is_read_the_way_its_cell_shows_it(value, shown, words):
    from types import SimpleNamespace
    assert ocr._cell_words(SimpleNamespace(value=value, number_format=shown)) == words


def workbook(sheet="", **parts):
    """A workbook as a program other than Excel writes it."""
    book, out = openpyxl.Workbook(), io.BytesIO()
    book.active["A1"] = "x"
    book.save(out)
    new = io.BytesIO()
    with zipfile.ZipFile(out) as old, zipfile.ZipFile(new, "w", zipfile.ZIP_DEFLATED) as z:
        for name in old.namelist():
            z.writestr(name, '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">' + sheet + "</worksheet>" if sheet and name == "xl/worksheets/sheet1.xml" else old.read(name))
        for name, data in parts.items():
            z.writestr(name.replace("__", "/") + ".xml", data)
    return new.getvalue()


async def test_rows_past_a_wrong_size_an_empty_result_and_a_text_box():
    rows = "".join(f'<row r="{n}"><c r="A{n}" t="inlineStr"><is><t>P-{n}</t></is></c></row>' for n in range(1, 6))
    result = await read(workbook(f'<dimension ref="A1"/><sheetData>{rows}<row r="6"><c r="A6" t="str"><f>IF(1,"","")</f><v></v></c></row></sheetData>',
                                 xl__drawings__drawing1="<x><a:p><a:r><a:t>Derated to </a:t></a:r><a:r><a:t>12 bar</a:t></a:r></a:p></x>"), XLSX)
    assert "P-1\nP-2\nP-3\nP-4\nP-5" in result["text"] and "[Text box: Derated to 12 bar]" in result["text"] and result["not_read"] == []


async def test_what_is_crossed_out_in_a_sheet_is_said():
    from openpyxl.styles import Font
    book, out = openpyxl.Workbook(), io.BytesIO()
    book.active.append(["18.5 bar", "16.2 bar"])
    book.active["A1"].font = Font(strike=True)
    book.save(out)
    result = await read(out.getvalue(), XLSX)
    assert "18.5 bar (crossed out)\t16.2 bar" in result["text"] and "crossed out" in result["not_read"][0]
    listed = ods('<table:table-row><table:table-cell><text:list><text:list-item><text:p>Close XV-1</text:p></text:list-item></text:list></table:table-cell></table:table-row>')
    assert "Close XV-1" in (await read(listed, ODS))["text"]


@pytest.mark.parametrize(("text", "alphabet", "sure"), [
    ("Descrição da válvula, pressão máxima", "cp1252", True), ("Créé par l'équipe, été", "cp1252", True), ("Heißölpumpe, Übergröße", "cp1252", True), ("Jäähdytys, hyväksyä", "cp1252", True),
    ("Den højeste værdi på anlægget", "cp1252", True), ("Presión máxima, señal nº 5, 85 °C", "cp1252", True), ("Приказ по насосу", "cp1251", False), ("Basınç ölçümü, şartname", "cp1254", False),
    ("Instalaţia admisă la presiunea maximă", "cp1250", False), ("A nyomás mérő hőmérséklet", "cp1250", False), ("Slėgis neturi viršyti leidžiamų ribų", "cp1257", False), ("Zawór główny, ciśnienie łączne", "cp1250", False),
    ("Kühlwasser 85 °C Rücklauf", "cp850", False), ("ポンプ点検", "cp932", False)])
def test_a_text_file_in_another_alphabet_is_held_and_a_western_one_is_not(text, alphabet, sure):
    try:
        data = text.encode(alphabet)
    except UnicodeEncodeError:
        data = text.encode(alphabet, "ignore")
    assert ocr._decode_text(data)[1] is sure


async def test_no_small_file_keeps_the_reader_busy():
    """One 2 KB workbook stopped everyone's documents: the time grew with the square of a repeated piece."""
    import time
    mail = b"Subject: x\nContent-Type: multipart/alternative; boundary=b\n\n--b\nContent-Type: text/plain\n\n" + b"seen today\n" * 40_000 + b"\n--b\nContent-Type: text/html\n\n" + b"".join(b"<p>line %d of it</p>" % n for n in range(40_000)) + b"\n--b--\n"
    for data, mime in (
        (workbook(xl__worksheets__old="<c " * 300_000), XLSX), (workbook(xl__worksheets__old="<c><f>" * 200_000), XLSX), (workbook(xl__drawings__d="<a:t>" * 200_000), XLSX),
        (ods('<table:table-row>' + '<table:table-cell table:number-columns-repeated="250"/>' * 50_000 + "</table:table-row>"), ODS), (mail, "message/rfc822"), (b"\xe8" + b"a" * 400_000, "text/plain"), (b"\xe8a" * 200_000, "text/plain"),
    ):
        began = time.perf_counter()
        await read(data, mime)
        assert time.perf_counter() - began < 3, mime


def test_coded_text_is_refused_and_a_pdf_behind_a_printer_header_is_not():
    """An RTF was stored as its codes, where 16.2 bar reads "1{\\b 6.2} bar"."""
    for data, name in ((b"{\\rtf1\\ansi Max pressure 1{\\b 6.2} bar}", "limits.rtf"), (b"{\\rtf1 x}", "limits.doc"), (b"%!PS-Adobe-3.0\n(16.2 bar) show", "drawing.txt"), (b"MIME-Version: 1.0\n\nPGh0", "report.mht")):
        assert real_type(data, name, "text/plain") is None and "PDF" in why_not_read(data, name)
    assert real_type(b"\x1b%-12345X@PJL JOB\n%PDF-1.7\n", "scan.pdf", "") == "application/pdf"


async def test_struck_through_words_in_a_pdf_and_an_email_are_said():
    import fitz
    doc = fitz.open()
    page = doc.new_page()
    for y, text in ((72, "The maximum pressure is 18.5 bar"), (100, "The maximum pressure is 16.2 bar")):
        page.insert_text((72, y), text)
    box = page.search_for("18.5 bar")[0]
    page.draw_line((box.x0, (box.y0 + box.y1) / 2 + 1), (box.x1, (box.y0 + box.y1) / 2 + 1), width=0.7)
    assert "“18.5 bar” on page 1" in (await read(doc.tobytes(), "application/pdf"))["not_read"][0]
    mail = b"Subject: x\nContent-Type: text/html\n\n<p>Max <s>18.5 bar</s> 16.2 bar</p>"
    assert "18.5 bar (crossed out) 16.2 bar" in (await read(mail, "message/rfc822"))["text"]


def test_a_large_photo_is_read_smaller_and_never_refused():
    from PIL import Image

    from api.services.image_utils import clean_photo, shrink_image_for_nim
    out = io.BytesIO()
    Image.linear_gradient("L").resize((6000, 4000)).convert("RGB").save(out, "JPEG", quality=60)
    assert shrink_image_for_nim(out.getvalue()) and Image.open(io.BytesIO(clean_photo(out.getvalue()))).width > 3000
    out = io.BytesIO()
    Image.new("1", (4960, 7016), 1).save(out, "TIFF", compression="group4")
    assert shrink_image_for_nim(out.getvalue())


# --- PDF and email ----------------------------------------------------------------------------------


async def test_what_stands_beside_the_text_of_a_pdf_is_read_or_named():
    import fitz

    def draw(doc, page):
        page.insert_text((72, 72), "Design pressure of V-247 is 18.5 bar. " * 2)
        page.insert_text((72, 120), "Old limit 20 bar")
        page.add_text_annot((300, 300), "Derated to 12 bar in 2025")
        page.add_strikeout_annot(page.search_for("Old limit 20 bar"))
        box = fitz.Widget()
        box.field_name, box.field_type, box.rect, box.field_value = "Inspector", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(72, 200, 200, 220), "Priya"
        page.add_widget(box)
        picture = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 50, 50))
        page.insert_image(fitz.Rect(72, 400, 400, 700), pixmap=picture)
        doc.embfile_add("limits.xlsx", b"x")
    result = await read(pdf(draw), "application/pdf")
    assert "Derated to 12 bar in 2025" in result["text"] and "Priya" in result["text"]
    told = " ".join(result["not_read"])
    assert "The pictures on page 1 were not read" in told and "Old limit 20 bar" in told and "1 file attached inside this PDF" in told
    assert (await read(pdf(lambda _d, p: p.insert_text((72, 72), "V-247")), "application/pdf"))["not_read"] == []


async def test_an_emails_formatted_copy_is_read_where_it_says_more():
    mail = (b'Subject: limits\nContent-Type: multipart/alternative; boundary="b"\n\n--b\nContent-Type: text/plain\n\nSee the table.\n'
            b"--b\nContent-Type: text/html\n\n<p>See the table.</p><table><tr><td>V-247</td><td>18.5 bar</td></tr></table>\n--b--\n")
    text = (await read(mail, "message/rfc822"))["text"]
    assert "18.5 bar" in text and text.count("See the table.") == 1
    mail = (b'Subject: x\nContent-Type: multipart/alternative; boundary="b"\n\n--b\nContent-Type: text/plain\n\nNothing at 160 \xb0C in Gr\xfc\xdfau.\n'
            b"--b\nContent-Type: text/html\n\n<table><tr><td>No</td></tr><tr><td>16</td></tr><tr><td>-5 bar</td></tr></table>\n--b--\n")
    text = (await read(mail, "message/rfc822"))["text"]
    assert all(line in text.splitlines() for line in ("No", "16", "-5 bar")) and "160 °C in Grüßau" in text


# --- round 12: what the page shows is what is read ---

def _pdf_with_raised(before, raised, after):
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    x = 72 + fitz.get_text_length(before, fontsize=12)
    page.insert_text((72, 100), before, fontsize=12)
    page.insert_text((x, 95), raised, fontsize=7)
    page.insert_text((x + 5, 100), after, fontsize=12)
    return doc.tobytes()


def _workbook(shared=None, cells=()):
    import openpyxl

    book = openpyxl.Workbook()
    for i, (value, form) in enumerate(cells, 1):
        book.active.cell(row=1, column=i, value=value).number_format = form
    if shared:
        book.active["A1"] = "@@"
    out = io.BytesIO()
    book.save(out)
    if not shared:
        return out.getvalue()
    new = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(out.getvalue())) as old, zipfile.ZipFile(new, "w") as z:
        for name in old.namelist():
            z.writestr(name, old.read(name).replace(b"<t>@@</t>", shared))
    return new.getvalue()


async def test_a_footnotes_number_is_never_part_of_the_figure():
    from api.services.limits import _clean, _values

    read = (await OCRService().extract_text(_pdf_with_raised("The maximum operating pressure of P-101 is 16", "1", " bar."), "application/pdf"))["text"]
    assert "16\u00b9 bar" in read and "161" not in read
    rich = b'<r><t>max 12</t></r><r><rPr><vertAlign val="superscript"/></rPr><t>2</t></r><r><t xml:space="preserve"> bar</t></r>'
    sheet = (await OCRService().extract_text(_workbook(rich), XLSX))["text"]
    assert "max 12\u00b2 bar" in sheet
    struck = b'<r><rPr><strike/></rPr><t>16 bar</t></r><r><t xml:space="preserve"> 12 bar</t></r>'
    assert "16 bar (crossed out) " in (await OCRService().extract_text(_workbook(struck), XLSX))["text"]
    assert ocr._html_text("<p>is 16<sup>1</sup> bar, 1.6 x 10<sup>5</sup> Pa, 5 m<sup>3</sup>/h, H<sub>2</sub>S") == "is 16\u00b9 bar, 1.6 x 10\u2075 Pa, 5 m\u00b3/h, H2S"
    for text in ("is 16\u00b9 bar", "is 12\u00b2 bar", "is 120\u00b3 \u00b0C"):
        assert not {v.split()[0] for v in _values(_clean(text))} & {"161", "122", "1203"}


@pytest.mark.parametrize("value, form, shown", [
    (5, '[<1]0.00" mbar";0.00" bar"', "5 bar"), (0.5, '[<1]0.00" mbar";0.00" bar"', "0.5 mbar"), (25, '[<10]0.0" bar";0.0" psi"', "25 psi"), (50, "[<1]0;[>=10]0.0\\ \\k;0", "50 k"),
    (0, '0.0" bar";-0.0" bar";"closed"', "closed"), (-5, '0.0" bar";-0.0" bar"', "-5 bar"), (-5, '0.0" bar";[Red]\\-0.0" bar"', "-5 bar"), (7, '0.0" bar";;', "7 bar"),
    (12005, '"P-"00-000', "P-12-005"), (162, "0\\.0", "16.2"), (16.200000000000003, '0.0" bar"', "16.2 bar"), (16.2, "General", "16.2"), (0, "General", "0"), (7, '"P-"000', "P-007"), (0.85, "0%", "85 %")])
async def test_a_cell_reads_as_the_sheet_shows_it(value, form, shown):
    text = (await OCRService().extract_text(_workbook(cells=[(value, form), ("x", "General")]), XLSX))["text"]
    assert text.splitlines()[1].split("\t")[0] == shown


def test_a_less_than_sign_in_a_mail_is_no_tag():
    assert ocr._html_text("<p>max 1<b>6</b>.2 bar, <span>at</span> 85 &deg;C</p>") == "max 16.2 bar, at 85 \u00b0C"
    assert ocr._html_text("<p>run at P < 16 bar and flow > 5 m3/h only</p>") == "run at P < 16 bar and flow > 5 m3/h only"
    assert ocr._html_text("<p>level <80 % and temperature >20 C, <b>P <Pmax and T> 20</b></p>") == "level <80 % and temperature >20 C, P <Pmax and T> 20"
    assert ocr._html_text('<td nowrap>a</td><o:p>b</o:p><br/><img src="x"><!-- c -->d').split() == ["a", "b", "d"]
    assert ocr._html_text('<p>is <span style="color:red;text-decoration:line-through">16 bar</span> 12 bar</p>') == "is 16 bar (crossed out) 12 bar"


@pytest.mark.parametrize("text", [
    "10 kg/cm\u00b2g", "kg/cm\u00b2a, W/m\u00b2K, kJ/m\u00b3K, 5 m\u00b3STP/h, mm\u00b2s", "1\u00bd\u201dNPT, \u00bd\u201dNB", "N\u00baP-101", "Diam\u00e8tre \u00f8 50 mm",
    "Pi\u00e8ce \u00f850", "\u00f8 50 mm, pi\u00f9", "\u00e6\u00f8\u00e5", "as condi\u00e7\u00f5\nes", "\u00dcberpr\u00fcfung bei 85 \u00b0C \u00b1 2"])
def test_an_ordinary_western_text_file_is_not_held(text):
    assert ocr._decode_text(text.encode("cp1252")) == (text, True)


@pytest.mark.parametrize("text, page", [("Zaw\u00f3r bezpiecze\u0144stwa m\u0142yn", "cp1250"), ("Bas\u0131n\u00e7 \u015fartlar\u0131 de\u011fi\u015fti", "cp1254"), ("Max 85 \u00b0C", "cp437")])
def test_another_alphabet_is_still_held(text, page):
    assert ocr._decode_text(text.encode(page))[1] is False


async def test_a_note_on_a_page_is_never_lost():
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 100), "The maximum operating pressure of P-101 is 160 bar, see the relief valve data.")
    page.add_text_annot((300, 300), "60 bar")
    assert "[Note on the page: 60 bar]" in (await OCRService().extract_text(doc.tobytes(), "application/pdf"))["text"]


async def test_a_note_on_a_scan_is_kept(monkeypatch):
    import fitz
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (600, 800), "grey").save(out, format="PNG")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_image(page.rect, stream=out.getvalue())
    page.add_text_annot((300, 300), "limit is 9 bar now")

    async def read(_self, *_a):
        return "Scanned words", [("Scanned words", 0.9)]

    monkeypatch.setattr(OCRService, "_nim_ocr", read)
    assert (await OCRService().extract_text(doc.tobytes(), "application/pdf"))["text"] == "Scanned words\n[Note on the page: limit is 9 bar now]"


def test_a_label_on_its_pipe_is_not_crossed_out():
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((200, 100), "XV-203", fontsize=12)
    page.draw_line((50, 96), (500, 96))
    page.insert_text((200, 200), "16 bar", fontsize=12)
    page.draw_line((200, 196), (200 + fitz.get_text_length("16 bar", fontsize=12), 196))
    lines = page.get_text("dict", flags=ocr._STYLES)["blocks"]
    assert ocr._pdf_notes(page, "", lines)[1] in ([], ["16 bar"])  # the library marks neither, or the second


def test_a_sentence_that_starts_with_from_opens_no_mail():
    from api.services.email_archive import read_email

    raw = (b"From a@b Sat Jan  3 01:05:34 2026\nSubject: one\n\nHello.\nFrom today the maximum operating pressure of P-101 is 12 bar.\n"
           b"\nFrom - Sun Jan  4 01:05:34 2026\nSubject: two\n\nBye.\n")
    text = read_email(raw, str).text
    assert "From today the maximum operating pressure of P-101 is 12 bar." in text and "Subject: two" in text


@pytest.mark.parametrize("declared, actual", [("us-ascii", "cp1252"), ("utf-8", "cp1252"), ("iso-8859-1", "cp1252"), ("iso-8859-1", "utf-8")])
def test_a_mail_that_names_the_wrong_letters_keeps_its_signs(declared, actual):
    from api.services.email_archive import read_email

    raw = f"Subject: x\nContent-Type: text/plain; charset={declared}\nContent-Transfer-Encoding: 8bit\n\n".encode() + "85 \u00b0C \u00b12, 10\u201316".encode(actual)
    assert "85 \u00b0C \u00b12, 10\u201316" in read_email(raw, str).text


async def test_a_raised_figure_in_an_opendocument_workbook_is_read_as_one():
    sheet = ('<d xmlns:table="urn:t" xmlns:text="urn:x" xmlns:style="urn:s"><style:style style:name="T1"><style:text-properties style:text-position="super 58%"/></style:style>'
             '<table:table table:name="L"><table:table-row><table:table-cell><text:p>max 16<text:span text:style-name="T1">1</text:span> bar</text:p></table:table-cell></table:table-row></table:table></d>')
    assert "max 16\u00b9 bar" in (await read(archive(**{"content.xml": sheet}), ODS))["text"]


def test_a_page_that_never_closes_its_tags_is_read_in_time():
    """A crafted file of a quarter megabyte held a reader for 14 seconds, and a larger one for an hour."""
    from time import perf_counter
    start = perf_counter()
    for page in ("<p " + "line-through " * 20000, "<a " + "= " * 20000, "a" + " " * 60000 + "b"):
        ocr._html_text(page)
    ocr._RUN_RE.sub(b"", b"<r>" * 20000)
    assert perf_counter() - start < 2
