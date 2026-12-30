"""Checkboxes (drawn squares and form fields) and the values of fillable fields: a tick is read in
a table cell, and every value stands beside its own label. The last test runs real Docling."""
import csv
from pathlib import Path

import pymupdf
import pytest
from docling_core.types.doc import BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size

from pdf_extract.checkboxes import blank_lines, check_boxes, form_fields, page_lines, place_fields, scan_marks
from pdf_extract.config import Settings
from pdf_extract.facts import form_fields_markdown
from pdf_extract.models import Models
from pdf_extract.pipeline import process_pdf
from pdf_extract.tables.grid import build_grid
from pdf_extract.tables.lines import collect_segments
from pdf_extract.tables.words import table_words


def page():
    return pymupdf.open().new_page()


def put(p, x, y, text, **kw):
    p.insert_text((x, y), text, fontsize=10, **kw)


def square(p, x, y, mark="", **kw):
    r = pymupdf.Rect(x, y - 9, x + 10, y + 1)
    p.draw_rect(r, width=0.8, **kw)
    if mark == "x":
        p.draw_line(r.tl, r.br)
        p.draw_line(r.tr, r.bl)
    elif mark == "tick":
        p.draw_line((x + 2, y - 4), (x + 4, y - 1))
        p.draw_line((x + 4, y - 1), (x + 9, y - 8))
    elif mark == "square":
        p.draw_rect(r + (2.5, 2.5, -2.5, -2.5), color=None, fill=(0, 0, 0))
    elif mark:
        put(p, x + 2, y, mark)


def field(p, kind, name, rect, value):
    w = pymupdf.Widget()
    w.field_type, w.field_name, w.field_value, w.rect = kind, name, value, pymupdf.Rect(rect)
    w.border_width, w.border_color = 1, (0, 0, 0)
    p.add_widget(w)


def tick(p, name, x, y, on):
    field(p, pymupdf.PDF_WIDGET_TYPE_CHECKBOX, name, (x, y - 9, x + 10, y + 1), on)


def typed(p, name, x, y, value, width=130):
    field(p, pymupdf.PDF_WIDGET_TYPE_TEXT, name, (x, y - 12, x + width, y + 4), value)


def lines(p, xs, ys):
    for x in xs:
        p.draw_line((x, ys[0]), (x, ys[-1]))
    for y in ys:
        p.draw_line((xs[0], y), (xs[-1], y))


@pytest.mark.parametrize("mark, state", [("", "☐"), ("x", "☑"), ("tick", "☑"), ("square", "☑"), ("X", "☑")])
def test_a_drawn_square_is_a_checkbox(mark, state):
    p = page()
    square(p, 60, 100, mark)
    put(p, 80, 100, "Newsletter")
    assert [s for _, s in check_boxes(p)] == [state]


def test_round_corners_and_a_white_filling():
    p = page()
    p.draw_rect(pymupdf.Rect(60, 91, 70, 101), radius=0.2)
    square(p, 60, 130, fill=(1, 1, 1))
    square(p, 60, 160, "x", fill=(1, 1, 1))
    assert sorted((round(r.y0), s) for r, s in check_boxes(p)) == [(91, "☐"), (121, "☐"), (151, "☑")]


def test_other_squares_are_not_checkboxes():
    p = page()
    for i, c in enumerate("4110"):                      # one letter per box, the last ones empty
        square(p, 60 + 10 * i, 100, c)
    square(p, 100, 100)
    square(p, 110, 100)
    square(p, 60, 140, fill=(0.2, 0.5, 0.8))            # a legend's colour
    square(p, 60, 170, "7")                             # a number in a frame
    p.draw_rect(pymupdf.Rect(60, 200, 72, 212))         # a narrow cell beside a wide one
    p.draw_rect(pymupdf.Rect(72, 200, 200, 212))
    p.draw_rect(pymupdf.Rect(60, 240, 160, 260))        # a frame
    assert check_boxes(p) == []


def test_form_fields_are_no_table_borders():
    p = page()
    lines(p, (60, 200, 280), (90, 114))
    typed(p, "note", 205, 107, "from May", 70)
    square(p, 100, 107)
    segs = page_lines(p, check_boxes(p))
    assert len(collect_segments(p)["h"]) > 2
    assert [round(y) for y, _, _ in segs["h"]] == [90, 114] and [round(x) for x, _, _ in segs["v"]] == [60, 200, 280]


def test_list_of_form_fields():
    fields = [{"name": n, "label": label, "type": t, "value": v} for n, label, t, v in (
        ("News", "", "CheckBox", True), ("Calls", "", "CheckBox", False), ("Name", "Full name", "Text", "Asha"),
        ("Number", "", "Text", ""), ("Plan", "", "RadioButton", False), ("Plan", "", "RadioButton", True),
        ("Days", "", "ListBox", ["Mon", "Tue"]),
        ("Print", "", "Button", None), ("form[0].f1[0]", "", "Text", ""), ("form[0].f2[0]", "", "Text", "x"))]
    assert form_fields_markdown(fields).split("\n") == [
        "- News: yes", "- Calls: no", "- Full name: Asha", "- Number: (empty)", "- Plan: yes", "- Days: Mon, Tue",
        "- form[0].f2[0]: x"]


class Log:
    def __init__(self):
        self.warnings = []

    def warn(self, text):
        self.warnings.append(text)

    def info(self, text):
        pass


def place(p, texts, scans=None):
    """The texts after place_fields, from what Docling read: [(text, box)]."""
    doc = DoclingDocument(name="form")
    doc.add_page(page_no=1, size=Size(width=p.rect.width, height=p.rect.height))
    for text, box in texts:
        doc.add_text(label=DocItemLabel.TEXT, text=text, prov=ProvenanceItem(
            page_no=1, charspan=(0, len(text)),
            bbox=BoundingBox(**dict(zip("ltrb", box)), coord_origin=CoordOrigin.TOPLEFT)))
    log = Log()
    place_fields(doc, p.parent, None, scans or {}, log)
    return [t.text for t in doc.texts], log


@pytest.mark.parametrize("label, texts, warnings", [("Full name:", ["Full name: Asha"], 0),
                                                    ("Full name: (as in your passport)", None, 1)])
def test_a_value_is_never_lost(label, texts, warnings):
    """A text that does not match the page stays as it is, and so does the value read apart from it."""
    p = page()
    put(p, 60, 100, "Full name:")
    typed(p, "name", 120, 100, "Asha")
    found, log = place(p, [(label, (60, 90, 112, 103)), ("Asha", (122, 90, 150, 103))])
    assert found == (texts or [label, "Asha"]) and len(log.warnings) == warnings


@pytest.mark.parametrize("x, text", [(150, "Full name: Jane Roe\nCity: Oslo"),
                                     (300, "Full name: City: Jane Roe Oslo")])
def test_a_field_far_from_its_label(x, text):
    """Two fields Docling read as one text; too far from a label, the text stays as it was."""
    p = page()
    for y, label, value in ((100, "Full name:", "Jane Roe"), (130, "City:", "Oslo")):
        put(p, 60, y, label)
        typed(p, label, x, y, value, 170)
    assert place(p, [("Full name: City: Jane Roe Oslo", (60, 90, x + 40, 133))])[0] == [text]


def test_blanks_drawn_as_lines():
    """A line to write on is a blank in its sentence; an underline, a table's border and a rule are not."""
    p = page()
    put(p, 60, 100, "I,")
    p.draw_line((72, 102), (180, 102))
    put(p, 184, 100, "of")
    p.draw_line((196, 102), (300, 102))
    put(p, 304, 100, "agree.")
    put(p, 60, 140, "Underlined words")
    p.draw_line((60, 142), (140, 142))
    p.draw_line((60, 180), (500, 180))
    lines(p, (60, 200), (300, 330, 360))
    assert [round(r.x0) for r, _ in blank_lines(p, page_lines(p, []))] == [72, 196, 60]
    assert place(p, [("I, of agree.", (60, 90, 335, 103)), ("Underlined words", (60, 130, 140, 143))])[0] == \
        ["I, ____ of ____ agree.", "Underlined words"]


def test_the_box_stands_before_its_own_option():
    p = page()
    put(p, 60, 100, "Gender:")
    square(p, 110, 100)
    put(p, 125, 100, "Male")
    square(p, 170, 100, "x")
    put(p, 185, 100, "Female")
    assert place(p, [("Gender: Male Female", (60, 90, 220, 103))])[0] == ["Gender: ☐ Male ☑ Female"]


def test_marks_of_a_scan():
    """Boxes and blanks come from the image; Docling's own OCR can have read a word differently."""
    p = page()
    put(p, 60, 60, "I,")
    put(p, 170, 60, "declare that the details are true")
    put(p, 60, 100, "Name:")
    put(p, 80, 140, "I agree")
    marks = scan_marks({"checkBoxes": [[60, 131, 70, 141, True]], "blankLines": [[72, 62, 165], [95, 102, 250]]})
    assert place(p, [("1, declare that the details are true", (60, 50, 325, 63)), ("Name:", (60, 90, 90, 103)),
                     ("I agree", (80, 130, 112, 143))], {1: marks})[0] == \
        ["I, ____ declare that the details are true", "Name: ____", "☑ I agree"]


def test_options_of_one_cell_stay_together():
    p = page()
    lines(p, (60, 200, 330, 480), (90, 114, 138, 162))
    for x, t in zip((60, 200, 330), ("Check", "Result", "Remarks")):
        put(p, x + 5, 106, t, fontname="hebo")
    for y, t, on in ((130, "Fire exits", 1), (154, "Signs", 0)):
        put(p, 65, y, t)
        for x, name, ticked in ((205, "Yes", on), (265, "No", not on)):
            square(p, x, y, "x" if ticked else "")
            put(p, x + 13, y, name)
    boxes = check_boxes(p)
    g = build_grid(pymupdf.Rect(60, 90, 480, 162), table_words(p, p.rect, boxes=boxes), page_lines(p, boxes))
    assert g.n_cols == 3 and [c.text for c in g.cells if c.col == 1] == ["Result", "☑ Yes ☐ No", "☐ Yes ☑ No"]


@pytest.fixture(scope="module")
def models():
    return Models()


def extract(p, tmp_path, models):
    pdf = tmp_path / "form.pdf"
    p.parent.save(pdf)
    out = Path(process_pdf(pdf, tmp_path / "out", Settings(llm=False, vision=False, ocr=False, table_llm="off"),
                           models)["output"])
    tables = [list(csv.reader(f.open(encoding="utf-8-sig"))) for f in sorted((out / "tables").glob("*.csv"))]
    text = (out / "document.md").read_text(encoding="utf-8")
    return [ln.strip() for ln in text.split("<!-- form fields -->")[0].splitlines() if ln.strip()], tables


def test_drawn_ticks_in_a_table(tmp_path, models):
    p = page()
    put(p, 60, 60, "Vehicle inspection")
    lines(p, (60, 200, 280, 360, 480), (90, 114, 138, 162, 186))
    for x, t in zip((60, 200, 280, 360), ("Item", "Yes", "No", "Remarks")):
        put(p, x + 5, 106, t, fontname="hebo")
    for y, t, on, note in ((130, "Brakes", 1, "Worn"), (154, "Lights", 0, ""), (178, "Horn", 1, "")):
        put(p, 65, y, t)
        square(p, 225, y, "x" if on else "")
        square(p, 305, y, "" if on else "x")
        put(p, 365, y, note)
    _, (table,) = extract(p, tmp_path, models)
    assert table == [["Item", "Yes", "No", "Remarks"], ["Brakes", "☑", "☐", "Worn"], ["Lights", "☐", "☑", ""],
                     ["Horn", "☑", "☐", ""]]


def test_fillable_form(tmp_path, models):
    p = page()
    p.insert_text((60, 60), "Membership form", fontsize=16)
    for i, (a, v, b, u) in enumerate((("First name", "Asha", "Last name", "Rao"), ("City", "Pune", "Phone", "98765"),
                                      ("Email", "", "Post code", "411001"))):
        y = 110 + 26 * i
        for x, name, value in ((60, a, v), (300, b, u)):
            put(p, x, y, name + ":")
            typed(p, name, x + 65, y, value)
    put(p, 60, 200, "Do you smoke?")
    for x, name, on in ((150, "Yes", False), (200, "No", True)):
        tick(p, name, x, 200, on)
        put(p, x + 15, 200, name)
    lines(p, (60, 200, 280, 360), (230, 254, 278, 302))
    for x, t in zip((60, 200, 280), ("Plan", "Chosen", "Notes")):
        put(p, x + 5, 246, t, fontname="hebo")
    for y, t, on, note in ((270, "Gold", True, "from May"), (294, "Silver", False, "")):
        put(p, 65, y, t)
        tick(p, t, 235, y, on)
        typed(p, t + " note", 285, y + 1, note, 70)
    square(p, 60, 370, "tick")
    put(p, 80, 370, "I agree to the terms")
    assert len(form_fields(p)) == 12
    text, (table,) = extract(p, tmp_path, models)
    assert table == [["Plan", "Chosen", "Notes"], ["Gold", "☑", "from May"], ["Silver", "☐", ""]]
    body = "\n".join(text)
    for part in ("First name: Asha", "Last name: Rao", "City: Pune", "Phone: 98765", "Post code: 411001",
                 "Do you smoke? ☐ Yes ☑ No"):
        assert part in body, body
    assert body.count("Rao") == body.count("Asha") == body.count("98765") == 1, body
    assert "☑ I agree to the terms" in text or "- [x] I agree to the terms" in text, body
