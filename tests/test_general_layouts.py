"""Layouts the three test PDFs do not have: tables with few rules, figures beside text, scans turned
round. Each page is made here; no model is loaded."""
import numpy as np
import pymupdf
import pytest
from docling_core.types.doc import BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size

from pdf_extract.charts import vector_charts
from pdf_extract.cleanup import column_order, formulas_as_text
from pdf_extract.facts import needs_ocr
from pdf_extract.rebuild import _fit
from pdf_extract.scans import best_rotation, ocr_lines
from pdf_extract.tables.grid import build_grid
from pdf_extract.tables.lines import collect_segments
from pdf_extract.tables.recover import text_tables
from pdf_extract.tables.words import table_words


def page():
    return pymupdf.open().new_page()


def put(p, x, y, text, size=9, right=False):
    p.insert_text((x - pymupdf.get_text_length(text, fontsize=size) if right else x, y), text, fontsize=size)


def grid_rows(p, box):
    box = pymupdf.Rect(box)
    g = build_grid(box, table_words(p, box), collect_segments(p))
    out = [[""] * g.n_cols for _ in range(g.n_rows)]
    for c in g.cells:
        for r in range(c.row, c.row + c.rowspan):
            out[r][c.col] = c.text
    return out


def test_number_columns_beside_a_drawn_line():
    p = page()
    p.draw_line((120, 95), (120, 175))
    for x, t in ((60, "model"), (130, "top-1 err."), (174, "top-5 err.")):
        put(p, x, 105, t, 8)
    for k, (a, b) in enumerate((("28.07", "9.33"), ("24.27", "7.38"), ("22.85", "6.71"), ("21.43", "5.71"))):
        put(p, 60, 120 + 14 * k, f"net-{k}")
        put(p, 160, 120 + 14 * k, a, right=True)
        put(p, 200, 120 + 14 * k, b, right=True)
    rows = grid_rows(p, (55, 93, 215, 178))
    assert rows[0] == ["model", "top-1 err.", "top-5 err."]
    assert rows[1] == ["net-0", "28.07", "9.33"]


def test_grouped_thousands_stay_one_number():
    p = page()
    p.draw_line((120, 95), (120, 175))
    for k, v in enumerate(("1 234 567", "2 345 678", "3 456 789", "4 567 890")):
        put(p, 60, 105 + 14 * k, f"row {k}")
        put(p, 200, 105 + 14 * k, v, right=True)
    assert [r[1] for r in grid_rows(p, (55, 93, 215, 178))] == ["1 234 567", "2 345 678", "3 456 789", "4 567 890"]


def test_currency_sign_stays_with_its_number():
    p = page()
    for k, (a, b) in enumerate((("69,958", "67,184"), ("24,972", "22,314"), ("94,930", "89,498"), ("44,566", "42,586"))):
        y = 105 + 14 * k
        put(p, 60, y, f"Line {k}")
        put(p, 200, y, "$")
        put(p, 260, y, a, right=True)
        put(p, 272, y, "$")
        put(p, 340, y, b, right=True)
    assert grid_rows(p, (55, 93, 345, 155))[0] == ["Line 0", "$ 69,958", "$ 67,184"]


def test_label_centred_beside_its_rows():
    p = page()
    for y in (95, 110, 156, 188):
        p.draw_line((55, y), (300, y))
    for x, t in ((60, "set"), (150, "PPL"), (250, "BLEU")):
        put(p, x, 106, t)
    for k, (a, b) in enumerate((("5.29", "24.9"), ("5.00", "25.5"), ("4.91", "25.8"), ("5.01", "25.4"))):
        put(p, 150, 120 + 11 * k, a)
        put(p, 250, 120 + 11 * k, b)
    put(p, 60, 136.5, "(A)")
    for k, (a, b) in enumerate((("5.16", "25.1"), ("5.02", "25.3"))):
        put(p, 60, 170 + 12 * k, "(B)")
        put(p, 150, 170 + 12 * k, a)
        put(p, 250, 170 + 12 * k, b)
    rows = grid_rows(p, (55, 94, 300, 189))
    assert [r[0] for r in rows] == ["set"] + ["(A)"] * 4 + ["(B)"] * 2
    assert [r[1] for r in rows[1:5]] == ["5.29", "5.00", "4.91", "5.01"]


def test_authors_and_columns_of_text_are_no_tables():
    p = page()
    for x, (a, b, c) in zip((60, 220, 380), (("Ann Lee", "Some Lab", "ann@lab.org"), ("Bo Chan", "Some Lab", "bo@lab.org"),
                                             ("Cy Dale", "Other Lab", "cy@lab.org"))):
        for k, t in enumerate((a, b, c)):
            put(p, x, 100 + 12 * k, t)
    for k in range(8):
        for x in (60, 220, 380):
            put(p, x, 300 + 12 * k, "words of a text that runs on", 9)
    assert text_tables(p, None, []) == []


def test_labels_in_a_figure_are_no_table():
    p = page()
    for k in range(5):
        for x in (100, 200, 300):
            put(p, x, 100 + 14 * k, str(k * x))
    assert len(text_tables(p, None, [])) == 1
    assert text_tables(p, None, [], figures=[pymupdf.Rect(90, 80, 340, 170)]) == []


def line_chart(p, x, names, colour_values, white):
    """Axes 0-3 by 0-30, 90 x 90 pt at (x, 100), on a white area that reaches into the next chart."""
    if white:
        p.draw_rect((x - 25, 90, x + 125, 215), color=None, fill=(1, 1, 1))
    p.draw_line((x, 190), (x + 90, 190))
    p.draw_line((x, 100), (x, 190))
    for k in range(4):
        put(p, x + 30 * k - 1.5, 200, str(k), 6)
        put(p, x - 4, 192 - 30 * k, str(10 * k), 6, right=True)
    for k, (name, (colour, width, values)) in enumerate(zip(names, colour_values)):
        shape = p.new_shape()
        shape.draw_polyline([(x + 30 * i, 190 - 3 * v) for i, v in enumerate(values)])
        shape.finish(color=colour, width=width, closePath=False)
        shape.commit()
        p.draw_line((x + 40, 110 + 8 * k), (x + 52, 110 + 8 * k), color=colour, width=width)
        put(p, x + 55, 112 + 8 * k, name, 6)


@pytest.mark.parametrize("white", [False, True])
def test_two_line_charts_side_by_side(white):
    p = page()
    red, blue = (1, 0, 0), (0, 0, 1)
    line_chart(p, 100, ["plain-18", "plain-34"], [(red, 1, (5, 12, 12, 18)), (blue, 1, (2, 4, 9, 9))], white)
    line_chart(p, 240, ["res-18", "res-34"], [(red, 1, (20, 11, 7, 3)), (blue, 1, (25, 13, 8, 1))], white)
    a, b = vector_charts(p, (90, 95, 340, 205))
    assert a["columns"][1:] == ["plain-18", "plain-34"] and b["columns"][1:] == ["res-18", "res-34"]
    assert [round(float(r[1])) for r in a["rows"]] == [5, 12, 12, 18]        # its level part too
    assert [round(float(r[2])) for r in b["rows"]] == [25, 13, 8, 1]


def test_bars_on_an_axis_without_its_zero():
    p = page()
    p.draw_line((100, 200), (260, 200))
    for k in range(1, 6):
        p.draw_line((255, 200 - 20 * k), (260, 200 - 20 * k))
        put(p, 266, 202 - 20 * k, str(2 * k), 6)
    for k, v in enumerate((1, 8, 4)):
        p.draw_rect((110 + 45 * k, 200 - 10 * v, 140 + 45 * k, 200), color=(0, 0, 0), fill=(.6, .8, 1))
        put(p, 118 + 45 * k, 209, ("low", "mid", "high")[k], 6)
    (c,) = vector_charts(p, (95, 95, 275, 212))
    assert c["chartType"] == "bar" and [(r[0], float(r[1])) for r in c["rows"]] == [("low", 1), ("mid", 8), ("high", 4)]


def docling(items):
    doc = DoclingDocument(name="x")
    doc.add_page(page_no=1, size=Size(width=600, height=800))
    for label, text, (x0, y0, x1, y1) in items:
        doc.add_text(label=label, text=text, orig=text, prov=ProvenanceItem(page_no=1, charspan=(0, len(text)), bbox=BoundingBox(
            l=x0, t=y0, r=x1, b=y1, coord_origin=CoordOrigin.TOPLEFT)))
    return doc


def test_authors_centred_over_two_columns():
    T, H = DocItemLabel.TEXT, DocItemLabel.SECTION_HEADER
    doc = docling([(H, "A title", (150, 50, 450, 70)), (T, "Some Institute", (250, 80, 350, 90)),
                   (T, "right " * 60, (310, 120, 550, 700)), (H, "Abstract", (150, 110, 190, 120)),
                   (T, "left " * 60, (50, 130, 290, 700))])
    assert column_order(doc) == [1]
    assert [r.resolve(doc).text.split()[0] for r in doc.body.children] == ["A", "Some", "Abstract", "left", "right"]


def test_formula_is_kept_as_text():
    doc = docling([(DocItemLabel.TEXT, "Before", (50, 50, 200, 60)), (DocItemLabel.FORMULA, "", (50, 70, 200, 80))])
    doc.texts[1].orig = "y = F(x) + x (1)"
    assert formulas_as_text(doc) == {1: 1}
    assert "y = F(x) + x (1)" in doc.export_to_markdown() and "not-decoded" not in doc.export_to_markdown()


def test_what_needs_ocr():
    blank, short, scan = page(), page(), page()
    put(short, 72, 72, "Only one short line.")
    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 80), False)
    pix.clear_with(200)
    scan.insert_image(scan.rect, stream=pix.tobytes("png"))
    assert [needs_ocr(p, p.get_text()) for p in (blank, short, scan)] == [False, False, True]


class RapidLike:
    """Reads a page as RapidOCR does: turned lines come back in upright boxes, upside-down text with low scores."""
    text_rec = object()

    def __call__(self, image, use_cls=True):
        assert use_cls is False
        h, w = image.shape[:2]
        up = image[:h // 2].mean() < image[h // 2:].mean()              # the dark half is the top
        level = w < h
        box = [[10, 10], [200, 10], [200, 25], [10, 25]] if level else [[10, 10], [25, 10], [25, 200], [10, 200]]
        return type("R", (), {"txts": ("some words",) * 4, "scores": (.99 if up or not level else .3,) * 4,
                              "boxes": np.array([box] * 4)})()


@pytest.mark.parametrize("turns", [0, 1, 2, 3])
def test_a_turned_scan_is_set_upright(turns):
    upright = np.full((400, 300), 255, np.uint8)
    upright[:200] = 0
    found = best_rotation(RapidLike(), np.ascontiguousarray(np.rot90(upright, turns)))
    assert (turns + found) % 4 == 0
    assert ocr_lines(RapidLike(), upright)[0][:2] == ("some words", .99)


def test_rebuild_text_past_the_page_edge():
    p = page()
    _fit(p, pymupdf.Rect(700, 100, 760, 112), "outside", 9)
    _fit(p, pymupdf.Rect(60, 100, 160, 112), "inside", 9)
    assert "inside" in p.get_text()
