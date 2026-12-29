"""Watermarks go, real words near them stay: short codes, grey badges, words under a big
rotated watermark's box. Docling's items are made by hand, no model is loaded."""
import time

import pymupdf
import pytest
from docling_core.types.doc import (BoundingBox, ContentLayer, CoordOrigin, DocItemLabel, DoclingDocument,
                                    ProvenanceItem, Size, TableCell, TableData)

from pdf_extract.watermarks import detect_watermarks, remove_watermarks

GREY = (0.75, 0.75, 0.75)
LINE = "The parties agree that the goods are delivered within thirty days of the order."


def make_pdf(pages=1):
    pdf = pymupdf.open()
    for _ in range(pages):
        page = pdf.new_page()
        for i in range(12):
            page.insert_text((50, 60 + 16 * i), LINE, fontsize=10)
    return pdf


def rotated(page, at, text, size, angle):
    page.insert_text(at, text, fontsize=size, color=GREY, morph=(pymupdf.Point(at), pymupdf.Matrix(angle)))


def box(r):
    return BoundingBox(l=r.x0, t=r.y0, r=r.x1, b=r.y1, coord_origin=CoordOrigin.TOPLEFT)


def run(pdf, items):
    """{item text: what is left of it, None when hidden} after the watermarks are removed from
    Docling items [(text, Rect)] on page 1."""
    doc = DoclingDocument(name="x")
    doc.add_page(page_no=1, size=Size(width=595, height=842))
    made = [(text, doc.add_text(label=DocItemLabel.TEXT, text=text, prov=ProvenanceItem(
        page_no=1, charspan=(0, len(text)), bbox=box(r)))) for text, r in items]
    wm = detect_watermarks(pdf)
    remove_watermarks(doc, wm)
    return wm, {text: None if item.content_layer == ContentLayer.BACKGROUND else item.text for text, item in made}


@pytest.mark.parametrize("mark, size, at", [("DO NOT PAY", 80, (120, 600)), ("PAID", 150, (170, 560))])
def test_real_words_under_a_rotated_watermark_stay(mark, size, at):
    pdf = make_pdf()
    page, items = pdf[0], []
    for i, word in enumerate(["ID", "NO", "TO", "DO", "PA", "PAY", "PAID", "NOT", "AY"]):
        x, y = 130 + 110 * (i % 3), 320 + 60 * (i // 3)
        page.insert_text((x, y), word, fontsize=11)
        items.append((word, pymupdf.Rect(x, y - 11, x + pymupdf.get_text_length(word, fontsize=11), y + 3)))
    rotated(page, at, mark, size, 45)
    # Docling often reads rotated text letter by letter or in short pieces
    wm = detect_watermarks(pdf)
    letters = wm.chars[1]
    pieces = [letters[0], letters[-1]]
    items += [(f"{c} ", r) for r, c in pieces]
    _, left = run(pdf, items)
    assert {w: left[w] for w, _ in items[:9]} == {w: w for w, _ in items[:9]}
    assert [left[f"{c} "] for _, c in pieces] == [None, None]           # the watermark's own letters still go


def test_real_word_in_a_table_cell_stays():
    pdf = make_pdf()
    rotated(pdf[0], (170, 560), "PAID", 150, 45)
    mark = detect_watermarks(pdf).words[1][0][0]

    def cell(text, r, col):
        return TableCell(text=text, start_row_offset_idx=0, end_row_offset_idx=1, start_col_offset_idx=col,
                         end_col_offset_idx=col + 1, bbox=box(r))
    cells = [cell("PAID", pymupdf.Rect(320, 402, 346, 412), 0), cell("in full PAID", mark, 1)]
    doc = DoclingDocument(name="x")
    doc.add_page(page_no=1, size=Size(width=595, height=842))
    table = doc.add_table(TableData(num_rows=1, num_cols=2, table_cells=cells),
                          prov=ProvenanceItem(page_no=1, charspan=(0, 0), bbox=box(mark)))
    remove_watermarks(doc, detect_watermarks(pdf))
    assert [c.text for c in table.data.table_cells] == ["PAID", "in full"]


def test_whole_watermark_goes():
    pdf = make_pdf()
    rotated(pdf[0], (120, 600), "CONFIDENTIAL", 60, 45)
    box = detect_watermarks(pdf).words[1][0][0]
    _, left = run(pdf, [("CONFIDENTIAL", box), (LINE, pymupdf.Rect(50, 50, 420, 65))])
    assert left == {"CONFIDENTIAL": None, LINE: LINE}


@pytest.mark.parametrize("badge", ["PAID", "ORIGINAL", "INTERNAL"])
def test_grey_badge_stays_and_is_listed(badge):
    pdf = make_pdf()
    for y in (300, 400):                                    # twice on the page, listed once
        pdf[0].insert_text((450, y), badge, fontsize=12, color=GREY)
    wm, left = run(pdf, [(badge, pymupdf.Rect(450, 288, 520, 303))])
    assert left == {badge: badge} and not wm.found
    assert wm.doubtful == [(1, badge)]


def draw_rotated(pdf):
    rotated(pdf[0], (200, 500), "COPY", 12, 45)


def draw_large(pdf):
    pdf[0].insert_text((150, 500), "COPY", fontsize=60, color=GREY)


def draw_repeated(pdf):
    for page in pdf:
        page.insert_text((450, 300), "COPY", fontsize=12, color=GREY)


def draw_over_text(pdf):
    pdf[0].insert_text((150, 108), "COPY", fontsize=12, color=GREY)


def draw_phrase(pdf):
    pdf[0].insert_text((50, 500), "Do Not Pay - Sample  " * 5, fontsize=9, color=GREY)


@pytest.mark.parametrize("draw", [draw_rotated, draw_large, draw_repeated, draw_over_text, draw_phrase])
def test_real_watermarks_are_found(draw):
    pdf = make_pdf(3)
    draw(pdf)
    wm = detect_watermarks(pdf)
    assert len(wm.found) == 1, wm.found


def test_ocr_layer_of_a_scan_is_not_faint():
    """Its text is invisible (opacity 0): a line with "original", a word three times on the page or
    text along the margin was taken for a watermark."""
    pdf = pymupdf.open()
    page = pdf.new_page()
    for x, y, text, turn in [(50, 60, "The original contract copy", 0), (50, 90, "Approved", 0), (50, 110, "Approved", 0),
                             (50, 130, "Approved", 0), (580, 600, "Reference 2024 copy", 90)]:
        page.insert_text((x, y), text, fontsize=10, render_mode=3, rotate=turn)
    wm = detect_watermarks(pdf)
    assert not wm.found and not wm.doubtful


def test_dense_page_keeps_the_overlap_check():
    """More than 3000 text pieces on a page: a flat watermark over the text is still found, fast."""
    pdf = pymupdf.open()
    page = pdf.new_page()
    writer = pymupdf.TextWriter(page.rect)
    for i in range(3200):
        # (two sizes in turn, or a row of words comes out as one piece)
        writer.append((20 + 14 * (i % 40), 20 + 10 * (i // 40)), f"w{i}", fontsize=5 + i % 2 / 2)
    writer.write_text(page)
    assert sum(len(ln["spans"]) for b in page.get_text("dict")["blocks"] for ln in b["lines"]) > 3000
    page.insert_text((200, 300), "Property of Acme", fontsize=9, color=GREY)
    start = time.time()
    wm = detect_watermarks(pdf)
    assert [w["text"] for w in wm.found] == ["Property of Acme"]
    assert time.time() - start < 20
