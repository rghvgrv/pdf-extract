"""Layouts the three test PDFs do not have: tables with few rules, figures beside text, scans turned
round. Each page is made here; no model is loaded."""
import math

import numpy as np
import pymupdf
import pytest
from docling_core.types.doc import BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size

from pdf_extract.charts import chart_table, vector_charts
from pdf_extract.cleanup import column_order, formulas_as_text, split_over_columns
from pdf_extract.config import Settings
from pdf_extract.facts import needs_ocr, no_letter_map
from pdf_extract.pipeline import repaired_copy, sideways
from pdf_extract.rebuild import _fit
from pdf_extract.runlog import Run
from pdf_extract.scans import best_rotation, clean_page, ocr_lines
from pdf_extract.tables.extract import extract_tables
from pdf_extract.tables.grid import build_grid
from pdf_extract.tables.lines import collect_segments
from pdf_extract.tables.meaning import check_meaning, decide_meaning
from pdf_extract.tables.recover import text_tables
from pdf_extract.tables.words import TWord, table_words
from pdf_extract.text import fix_chars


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


def test_heading_of_a_part_over_both_columns():
    """A short heading at the left edge, the text over both columns next under it: it goes with that text."""
    H, T = DocItemLabel.SECTION_HEADER, DocItemLabel.TEXT
    doc = docling([(T, "a " * 120, (50, 50, 290, 200)), (T, "b " * 120, (310, 50, 550, 200)),
                   (H, "Summary", (50, 225, 110, 237)), (T, "wide " * 60, (50, 245, 550, 300)),
                   (T, "c " * 120, (50, 320, 290, 500)), (T, "d " * 120, (310, 320, 550, 500))])
    column_order(doc)
    assert [r.resolve(doc).text.split()[0] for r in doc.body.children] == ["a", "b", "Summary", "wide", "c", "d"]


@pytest.mark.parametrize("scanned, texts", [({1}, 2), ((), 1)])
def test_text_run_over_two_columns_on_a_scan(scanned, texts):
    """A heading of the next column read into a paragraph is cut out again; a sentence with a blank is not."""
    p = page()
    put(p, 50, 100, "Several members asked for a clearer breakdown of")
    put(p, 310, 103, "References")
    put(p, 50, 112, "the travel budget.")
    put(p, 50, 300, "This agreement is made between the owner and")
    put(p, 310, 300, "the tenant.")
    T, blank = DocItemLabel.TEXT, "This agreement is made between the owner and ____ the tenant."
    doc = docling([(T, "Several members asked for a clearer breakdown of References the travel budget.", (50, 90, 370, 115)),
                   (T, blank, (50, 290, 370, 303))])
    assert split_over_columns(doc, p.parent, scanned) == texts - 1
    found = [r.resolve(doc).text for r in doc.body.children]
    assert found[-1] == blank and len(found) == texts + 1
    if scanned:
        assert found[:2] == ["Several members asked for a clearer breakdown of the travel budget.", "References"]


def test_a_row_line_close_to_a_word_and_an_underline():
    """OCR boxes are tall: the line under the header touches their margin. An underline there is no row line."""
    rows = [["No", "Note", "Fee", "Flag"]] + [[str(i), f"Note {i}", f"{i}.10" if i > 1 else "", "x"] for i in range(1, 9)]
    words = [TWord(t, pymupdf.Rect(x, 62 + 18 * i, x + 7 * len(t), (78 if i else 80) + 18 * i), 16, False)
             for i, row in enumerate(rows) for x, t in zip((64, 114, 324, 414), row) if t]
    segs = {"h": [(60 + 18 * i, 60, 520) for i in range(10)], "v": [(x, 60, 222) for x in (60, 110, 320, 410, 520)]}
    g = build_grid(pymupdf.Rect(60, 60, 520, 222), words, segs)
    assert (g.n_rows, [c.text for c in g.cells if c.row == 0]) == (9, rows[0])
    q = page()
    for y in (90, 130, 150, 170):
        q.draw_line((60, y), (400, y))
    for y, row in ((102, ("Item", "Notes", "Price")), (120, ("", "(on page 3)", "")), (144, ("Bolt", "new", "2.10")), (164, ("Nut", "old", "1.20"))):
        for x, t in zip((65, 180, 330), row):
            if t:
                put(q, x, y, t, 11)
    q.draw_line((180, 121), (240, 121))
    assert [r[1] for r in grid_rows(q, (60, 90, 400, 170))][-2:] == ["new", "old"] and len(grid_rows(q, (60, 90, 400, 170))) == 3


def test_a_character_without_a_letter_is_dropped():
    """A symbol font without its letters gives NUL: a CSV file cannot hold it, and it once cost the whole PDF."""
    assert fix_chars("Bolt\x00 fine\x08\n\tnext") == "Bolt fine\n\tnext"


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

    def __call__(self, image, use_cls=True, **switches):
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


def pdf_table(p, x, y, rows, widths, lines=True):
    for r, row in enumerate(rows):
        for k, c in enumerate(row):
            p.insert_text((x + sum(widths[:k]) + 3, y + 18 * r + 12), c, fontsize=9, fontname="hebo" if r == 0 else "helv")
    if lines:
        for r in range(len(rows) + 1):
            p.draw_line((x, y + 18 * r), (x + sum(widths), y + 18 * r))
        for k in range(len(widths) + 1):
            p.draw_line((x + sum(widths[:k]), y), (x + sum(widths[:k]), y + 18 * len(rows)))


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_page_set_sideways_is_turned_upright(turn):
    flat = pymupdf.open()
    p = flat.new_page(width=842, height=595)
    for k in range(6):
        put(p, 60, 60 + 14 * k, f"line {k} of a page printed sideways")
    turned = pymupdf.open()
    q = turned.new_page(width=842 if turn == 180 else 595, height=595 if turn == 180 else 842)
    q.show_pdf_page(q.rect, flat, 0, rotate=turn)
    q.set_rotation(sideways(q))
    q.remove_rotation()
    assert sideways(q) == 0 and sideways(p) == 0
    assert {ln["dir"] for b in q.get_text("dict")["blocks"] for ln in b["lines"]} == {(1, 0)}


def test_short_codes_as_column_names():
    p = page()
    rows = [["C1", "C2", "C3"], ["101", "102", "103"], ["201", "202", "203"], ["301", "302", "303"]]
    pdf_table(p, 60, 90, rows, (40, 40, 40))
    box = pymupdf.Rect(58, 88, 182, 164)
    g = build_grid(box, table_words(p, box), collect_segments(p))
    assert decide_meaning(g, [])["headerRows"] == 1


def test_three_columns_of_text():
    T = DocItemLabel.TEXT
    doc = docling([(T, f"c{c}p{k} " + "text " * 40, (40 + 180 * c, 50 + 100 * k, 200 + 180 * c, 140 + 100 * k))
                   for k in range(4) for c in range(3)])
    column_order(doc)
    assert [r.resolve(doc).text[:4] for r in doc.body.children] == [f"c{c}p{k}" for c in range(3) for k in range(4)]


def test_pie_outlines_in_any_direction():
    p, shares = page(), {"Rent": 40, "Food": 30, "Travel": 20, "Other": 10}
    angle = -90.0
    for k, (name, v) in enumerate(shares.items()):
        colour = [(.1, .5, .7), (.8, .2, .2), (.2, .6, .2), (1, .5, 0)][k]
        a = math.radians(angle)
        p.draw_sector((260, 220), (260 + 90 * math.cos(a), 220 + 90 * math.sin(a)), -3.6 * v, color=(1, 1, 1), fill=colour)
        angle += 3.6 * v
        p.draw_rect((400, 150 + 16 * k, 410, 160 + 16 * k), color=None, fill=colour)
        put(p, 415, 159 + 16 * k, name)
    (c,) = vector_charts(p, (150, 110, 480, 330))
    assert c["chartType"] == "pie" and {r[0]: round(float(r[1])) for r in c["rows"]} == shares


def test_bars_below_zero():
    p = page()
    p.draw_line((100, 100), (100, 200))
    for v in (-20, -10, 0, 10, 20, 30):
        p.draw_line((96, 160 - 2 * v), (100, 160 - 2 * v))
        put(p, 92, 162 - 2 * v, str(v), 6, right=True)
    p.draw_line((100, 200), (260, 200))
    for k, v in enumerate((12, -8, 21, -15)):
        y = sorted((160, 160 - 2 * v))
        p.draw_rect((110 + 36 * k, y[0], 134 + 36 * k, y[1]), color=None, fill=(.1, .4, .7))
        put(p, 116 + 36 * k, 210, ("Jan", "Feb", "Mar", "Apr")[k], 6)
    (c,) = vector_charts(p, (70, 90, 270, 215))
    assert [(r[0], round(float(r[1]))) for r in c["rows"]] == [("Jan", 12), ("Feb", -8), ("Mar", 21), ("Apr", -15)]


def test_dots_of_a_legend_in_the_plot_are_no_points():
    p = page()
    line_chart(p, 100, [], [], False)
    for k, (name, colour, values) in enumerate((("Alpha", (1, 0, 0), (5, 12, 9, 20)), ("Beta", (0, 0, 1), (20, 14, 15, 3)))):
        for i, v in enumerate(values):
            p.draw_circle((100 + 30 * i, 190 - 3 * v), 2, color=None, fill=colour)
        p.draw_circle((145, 105 + 8 * k), 2, color=None, fill=colour)
        put(p, 151, 107 + 8 * k, name, 6)
    (c,) = vector_charts(p, (70, 90, 230, 205))
    assert c["columns"][1:] == ["Alpha", "Beta"] and [round(float(r[1])) for r in c["rows"]] == [5, 12, 9, 20]


def test_a_cut_off_file_keeps_its_readable_pages(tmp_path):
    doc = pymupdf.open()
    for n in range(3):
        p = doc.new_page()
        for k in range(20):
            put(p, 60, 60 + 14 * k, f"page {n + 1} line {k} {'x' * 40}")
    data = doc.tobytes(deflate=False)
    (tmp_path / "cut.pdf").write_bytes(data[:data.rindex(b"endobj", 0, int(len(data) * .8)) + 7])
    with pymupdf.open(tmp_path / "cut.pdf") as cut, pymupdf.open(repaired_copy(tmp_path / "cut.pdf", tmp_path / "r.pdf")) as out:
        assert [len(p.get_text()) for p in out] == [len(p.get_text()) for p in cut] and "page 1 line 0" in out[0].get_text()


def test_a_font_without_letter_map_is_read_by_ocr():
    assert no_letter_map("6WDWHPHQW\x03ZLWKRXW\x03D\x03OHWWHU\x03PDS\x03LQ\x03LWV\x03IRQW\x03\x14\x15\x16\x17")
    assert not no_letter_map("A normal page, one odd bullet \uf0b7 and a formula x\x01 = 3. " * 5)
    assert not no_letter_map("") and not no_letter_map("комитет 委員会 اللجنة ")


def test_the_same_values_for_every_series_are_made_up():
    def chart(*series):
        return {"categories": ["1", "2", "3"], "series": [{"name": str(k), "values": v} for k, v in enumerate(series)]}
    assert chart_table(chart([1, 2, 3], [1, 2, 3])) is None
    assert chart_table(chart([1, 2, 3], [1, 2, 4])) and chart_table(chart([1, 2, 3]))


def test_a_scan_in_letters_the_ocr_does_not_know_is_flagged():
    image = np.full((200, 800), 255, np.uint8)
    image[40:60, 50:700] = 0
    png = pymupdf.Pixmap(pymupdf.csGRAY, 800, 200, image.tobytes(), False).tobytes("png")
    for text, flagged in (("  .   .  ,", True), ("The committee reviewed the annual figures of", False), (None, True)):
        src, out = pymupdf.open(), pymupdf.open()
        src.new_page(width=400, height=100).insert_image((0, 0, 400, 100), stream=png)
        ocr = lambda img, **kw: None
        with pytest.MonkeyPatch.context() as m:
            m.setattr("pdf_extract.scans.ocr_lines", lambda o, i: [(text, .97, (50, 40, 700, 60))] * 3 if text else [])
            m.setattr("pdf_extract.scans.best_rotation", lambda o, i: 0)
            entry = clean_page(src[0], out, ocr, pymupdf.Font("cjk"), None)
        assert any("hardly any text" in w for w in entry.get("toCheck", [])) == flagged, text


def test_a_model_cannot_cut_a_header_the_pdf_draws():
    p = pymupdf.open("Doc/embedded-images-tables.pdf")[0]
    box = pymupdf.Rect(42, 275, 420, 366)
    segs = collect_segments(p)
    g = build_grid(box, table_words(p, box), segs)
    rules = decide_meaning(g, [], segs["h"])
    assert rules["headerRows"] == 2 and rules["headerDrawn"], rules
    answer, why = check_meaning({"titleRows": 0, "headerRows": 1, "layout": "grid", "continuationRows": []}, g, rules)
    assert not why and answer["headerRows"] == 2 and "overruled" in answer["corrected"]


@pytest.mark.parametrize("kind, found", [("table", 1), ("photograph", 0)])
def test_a_scanned_table_taken_for_a_picture_is_read(monkeypatch, kind, found):
    monkeypatch.setattr("pdf_extract.figures.picture_class", lambda item: (kind, .99))
    p = page()
    rows = [("Item", "Qty", "Total"), ("Bolt", "12", "3.50"), ("Nut", "40", "1.25"), ("Washer", "7", "0.80")]
    for k, row in enumerate(rows):
        for x, text in zip((60, 200, 300), row):
            put(p, x, 100 + 20 * k, text)
        for x, text in zip((60, 200, 300), ("Not", "in", "it")):       # aligned words outside the picture stay text
            put(p, x, 400 + 20 * k, text)
    doc = docling([(DocItemLabel.TEXT, "Item Qty Total", (55, 90, 330, 104))])
    doc.add_picture(prov=ProvenanceItem(page_no=1, charspan=(0, 0), bbox=BoundingBox(
        l=50, t=85, r=340, b=170, coord_origin=CoordOrigin.TOPLEFT)))
    tables, _ = extract_tables(p.parent, doc, [], {}, None, Run("x"), Settings(llm=False, vision=False, table_llm="off"), {1})
    assert len(tables) == found and all([t["columns"], *t["rows"]] == [list(r) for r in rows] for t in tables)


def test_a_wide_gap_before_the_last_column():
    """Its middle is moved off by a long column name: the table's edge once counted as a line in that gap."""
    p, rows = page(), [["Item", "Notes on page 3", "Price"]] + [["Bolt", "new", f"{i}.10"] for i in range(1, 5)]
    for i, row in enumerate(rows):
        p.draw_line((60, 90 + 15 * i), (400, 90 + 15 * i))
        for x, t in zip((65, 180, 330), row):
            put(p, x, 101 + 15 * i, t, 11)
    assert grid_rows(p, (60, 90, 400, 165)) == rows
