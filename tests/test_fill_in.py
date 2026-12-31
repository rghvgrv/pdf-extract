"""A fill-in form (a short label, its value typed on a line drawn after it) in two
columns gives one Field | Value table per block, a repeated label starting the next;
a line in small print right under a cell ("Email ID: ...") belongs to that cell. A label may
also stand over a box with its value. The last test runs real Docling."""
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest
from docling_core.types.doc import BoundingBox, CoordOrigin, DoclingDocument, ProvenanceItem, Size
from docling_core.types.doc.document import GraphData

from pdf_extract.config import Settings
from pdf_extract.models import Models
from pdf_extract.pipeline import process_pdf
from pdf_extract.tables.form import boxed_fields, fill_in_fields
from pdf_extract.tables.grid import build_grid
from pdf_extract.tables.lines import collect_segments, page_fills
from pdf_extract.tables.words import table_words

LABELS = ["Animal's name:", "Type:", "Breed:", "Housebroken?"]


def field(page, x, y, label, value="", end=None):
    page.insert_text((x, y), label, fontsize=8)
    a = x + pymupdf.get_text_length(label + " ", fontsize=8)
    page.draw_line((a, y + 1.5), (end or x + 240, y + 1.5), width=0.5)
    if value:
        page.insert_text((a + 6, y), value, fontsize=8, fontname="cobo")


def test_fill_in_blocks_in_two_columns():
    doc = pymupdf.open()
    p = doc.new_page()
    for i, (label, value) in enumerate(zip(LABELS, ["Jethro", "Cat", "Domestic", ""])):
        field(p, 52, 100 + 12 * i, label, value)
    for block in (0, 1):                          # two blank animals in the right column
        for i, label in enumerate(LABELS):
            field(p, 328, 100 + 52 * block + 12 * i, label)
    field(p, 52, 300, "Owner's name:", "Oak Meadow LLC")     # one field alone: text
    p.insert_text((40, 340), "4. Animal Deposit. You must pay a one-time animal deposit of $", fontsize=8)
    field(p, 40 + pymupdf.get_text_length("4. Animal Deposit. You must pay a one-time animal deposit of", fontsize=8),
          340, "$", "0.00", end=330)
    found = fill_in_fields(p, None, page_fills(p), collect_segments(p)["h"])
    rows = sorted((round(r.x0), t["rows"]) for r, t in found)
    assert rows == [(52, [["Animal's name:", "Jethro"], ["Type:", "Cat"], ["Breed:", "Domestic"],
                          ["Housebroken?", ""]]),
                    (328, [[label, ""] for label in LABELS]),
                    (328, [[label, ""] for label in LABELS])]


def test_small_print_joins_its_cell():
    doc = pymupdf.open()
    p = doc.new_page()
    for x, h in zip([40, 200, 300], ["Signee", "Role", "Date"]):
        p.insert_text((x, 106), h, fontsize=10, fontname="hebo")
    for y, name in [(130, "Dana Brooks"), (170, "Lee Brooks")]:
        p.insert_text((40, y), name, fontsize=11)
        p.insert_text((40, y + 12), "Email ID: someone@example.com", fontsize=6)
        p.insert_text((200, y), "Resident", fontsize=8)
        p.insert_text((300, y), "05/30/2023", fontsize=10)
    box = pymupdf.Rect(30, 90, 400, 190)
    grid = build_grid(box, table_words(p, box), collect_segments(p))
    assert grid.n_rows == 3


LEFT = [("First name", "Asha"), ("City", "Pune"), ("Email", "asha@example.com"), ("Blood group", "")]
RIGHT = [("Father's name", "Mohan"), ("State", "Goa"), ("Pin code", "411001"), ("Income", "52,000")]


def boxed(page, x, y, label, value="", width=220):
    """A label with its value in a box under it."""
    page.insert_text((x, y), label, fontsize=8)
    page.draw_rect(pymupdf.Rect(x, y + 4, x + width, y + 24), width=0.5)
    if value:
        page.insert_text((x + 5, y + 18), value, fontsize=10)


def boxed_rows(page):
    return [t["rows"] for _, t in boxed_fields(page, None, page_fills(page), collect_segments(page))]


def test_label_over_its_box_in_two_columns():
    p = pymupdf.open().new_page()
    for x, side in ((50, LEFT), (320, RIGHT)):
        for i, (label, value) in enumerate(side):
            boxed(p, x, 100 + 48 * i, label, value)
    assert boxed_rows(p) == [[list(f) for f in LEFT], [list(f) for f in RIGHT]]


@pytest.mark.parametrize("drawn, border, inset", [(True, False, 0), (True, False, 3), (False, True, 0), (True, True, 2)])
def test_a_fillable_field_with_a_border_is_one_field(drawn, border, inset):
    """The drawn border and the field itself are two boxes under the same label."""
    def rows(fields):
        pdf = pymupdf.open()
        p = pdf.new_page()
        for i, (label, value) in enumerate(fields):
            y = 100 + 48 * i
            p.insert_text((50, y), label, fontsize=8)
            box = pymupdf.Rect(50, y + 4, 270, y + 24)
            if drawn:
                p.draw_rect(box, width=0.5)
            w = pymupdf.Widget()
            w.field_type, w.field_name, w.field_value = pymupdf.PDF_WIDGET_TYPE_TEXT, label, value
            w.rect = box + (inset, inset, -inset, -inset)
            if border:
                w.border_color, w.border_width = (0, 0, 0), 1
            p.add_widget(w)
        return boxed_rows(pymupdf.open("pdf", pdf.tobytes())[0])
    assert rows(LEFT) == [[list(f) for f in LEFT]]
    assert rows(LEFT[:2]) == []                   # two fields are too few, bordered or not


def test_a_frame_around_the_section_is_no_field():
    for frames in ([(40, 80, 550, 300)], [(40, 80, 290, 300), (310, 80, 560, 300)], [(30, 70, 570, 310), (40, 80, 550, 300)]):
        p = pymupdf.open().new_page()
        for f in frames:
            p.draw_rect(pymupdf.Rect(f), width=0.5)
        for x, side in ((50, LEFT), (320, RIGHT)):
            for i, (label, value) in enumerate(side):
                boxed(p, x, 100 + 48 * i, label, value)
        assert boxed_rows(p) == [[list(f) for f in LEFT], [list(f) for f in RIGHT]], frames


def test_boxes_of_different_widths_are_read_row_by_row():
    p = pymupdf.open().new_page()
    boxed(p, 50, 100, "Street", "4 Elm Road", 490)
    for x, label, value in ((50, "City", "Pune"), (220, "State", ""), (390, "Pin code", "411001")):
        boxed(p, x, 148, label, value, 150)
    assert boxed_rows(p) == [[["Street", "4 Elm Road"], ["City", "Pune"], ["State", ""], ["Pin code", "411001"]]]


def test_other_boxes_are_no_fields():
    p = pymupdf.open().new_page()
    for i in range(3):                            # the label stands left of its box
        p.insert_text((50, 100 + 26 * i), LEFT[i][0], fontsize=8)
        p.draw_rect(pymupdf.Rect(130, 90 + 26 * i, 300, 106 + 26 * i), width=0.5)
        p.insert_text((135, 101 + 26 * i), LEFT[i][1], fontsize=8)
    for i in range(3):                            # notes: a heading over a box of running text
        boxed(p, 50, 300 + 90 * i, "Note")
        p.draw_rect(pymupdf.Rect(320, 304 + 90 * i, 540, 374 + 90 * i), width=0.5)
        p.insert_text((320, 300 + 90 * i), "Remember", fontsize=8)
        for k in range(5):
            p.insert_text((325, 316 + 90 * i + 12 * k), "some words of running text here", fontsize=8)
    boxed(p, 50, 620, "Only one", "x")
    assert all("Remember" not in str(rows) and "First name" not in str(rows) for rows in boxed_rows(p))


def test_words_no_field_holds_keep_the_boxes_as_text():
    p = pymupdf.open().new_page()
    for i, (label, value) in enumerate(LEFT):
        boxed(p, 50, 100 + 60 * i, label, value)
    p.insert_text((50, 138), "Write in capital letters", fontsize=8)     # between two fields, under a box
    assert boxed_rows(p) == []


def test_an_item_without_text_over_a_form(tmp_path):
    """Docling's key-value regions have a place on the page but no text: one over a form once stopped the run."""
    def convert(path, do_ocr, run):
        doc = DoclingDocument(name="x")
        doc.add_page(page_no=1, size=Size(width=595, height=842))
        doc.add_key_values(graph=GraphData(cells=[], links=[]), prov=ProvenanceItem(page_no=1, charspan=(0, 0), bbox=BoundingBox(
            l=0, t=0, r=595, b=842, coord_origin=CoordOrigin.TOPLEFT)))
        return SimpleNamespace(status="SUCCESS", document=doc)
    pdf = pymupdf.open()
    p = pdf.new_page()
    for i, (label, value) in enumerate(LEFT):
        boxed(p, 50, 100 + 48 * i, label, value)
    pdf.save(tmp_path / "in.pdf")
    process_pdf(tmp_path / "in.pdf", tmp_path / "out", Settings(llm=False, vision=False, ocr=False, table_llm="off"),
                SimpleNamespace(convert=convert, classifier_ok=True, ocr_unavailable=True))


def test_both_columns_become_tables(tmp_path):
    """Docling reads the right column as one text run, or two labels as one text ("Blood group Father's name")."""
    doc = pymupdf.open()
    for title, draw, step in (("Lines", field, 18), ("Boxes", boxed, 48), ("Framed", boxed, 48)):
        p = doc.new_page()
        if title == "Framed":                     # a border around the whole section
            p.draw_rect(pymupdf.Rect(40, 85, 555, 300), width=0.5)
        p.insert_text((50, 60), title, fontsize=16, fontname="hebo")
        for x, side in ((50, LEFT), (320, RIGHT)):
            for i, (label, value) in enumerate(side):
                draw(p, x, 110 + step * i, label + ":" * (draw is field), value)
    doc.save(tmp_path / "form.pdf")
    out = Path(process_pdf(tmp_path / "form.pdf", tmp_path / "out", Settings(llm=False, vision=False, ocr=False, table_llm="off"),
                           Models())["output"])
    pages = (out / "document.md").read_text(encoding="utf-8").split("<!-- page ")[1:]
    for md, colon in zip(pages, (":", "", ""), strict=True):
        for label, value in LEFT + RIGHT:
            assert f"| {label}{colon} | {value} |" in md, md
            assert md.count(label) == 1, md
