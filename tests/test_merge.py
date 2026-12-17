"""A borderless table going on over the page is one table, also when a column is empty on the
second page or the second page repeats the header; and a line at the foot of every page whose
numbers are not page numbers is text, not a running footer."""
import json
from pathlib import Path

import pymupdf
import pytest
from docling_core.types.doc import (BoundingBox, ContentLayer, CoordOrigin, DocItemLabel, DoclingDocument,
                                    ProvenanceItem, Size)

from pdf_extract.cleanup import headers_and_footers

from pdf_extract.config import Settings
from pdf_extract.models import Models
from pdf_extract.pipeline import process_pdf

OFF = dict(llm=False, vision=False, table_llm="off")
X = [72, 200, 300, 400]
HEAD = ["Item", "Qty", "Price", "Note"]


def row(page, y, cells, font="helv"):
    for x, c in zip(X, cells):
        if c:
            page.insert_text((x, y), c, fontsize=9, fontname=font)


def two_pages(path, repeat_header, margins=True):
    """20 rows on page 1 (a value in every column), 15 on page 2 with Note empty in every row.
    Without the margin lines Docling returns nothing at all for page 2."""
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 60), "Orders placed in the spring", fontsize=13, fontname="hebo")
    p1.insert_text((72, 84), "Every order of the season, with its quantity and price.", fontsize=10)
    row(p1, 120, HEAD, "hebo")
    for i in range(20):
        row(p1, 138 + 16 * i, [f"Widget {chr(65 + i)}", str(10 + i), f"{4 + i}.50", "urgent" if i % 2 else "late"])
    p2 = doc.new_page()
    y = 60
    if repeat_header:
        row(p2, y, HEAD, "hebo")
        y += 18
    for i in range(15):
        row(p2, y + 16 * i, [f"Gadget {chr(65 + i)}", str(30 + i), f"{7 + i}.25", ""])
    for n, p in enumerate(doc if margins else [], 1):
        p.insert_text((480, 30), f"Page {n} of 2", fontsize=8)
        p.insert_text((72, 800), f"Closing balance {1000 + 237 * n:,}.00", fontsize=8)
    doc.save(path)


@pytest.fixture(scope="module")
def models():
    return Models(Settings(**OFF))


@pytest.mark.parametrize("repeat_header", [False, True])
def test_table_over_two_pages_is_one(models, tmp_path, repeat_header):
    pdf = tmp_path / "orders.pdf"
    two_pages(pdf, repeat_header)
    out = Path(process_pdf(pdf, tmp_path / "out", Settings(**OFF), models)["output"])
    doc = json.loads((out / "document.json").read_text(encoding="utf-8"))
    assert len(doc["tables"]) == 1, [(t["pages"], t["columns"]) for t in doc["tables"]]
    t = doc["tables"][0]
    data = json.loads((out / t["json"]).read_text(encoding="utf-8"))
    assert data["columns"] == HEAD
    rows = [[r[c] for c in HEAD] for r in data["data"]]
    assert len(rows) == 35 and HEAD not in rows             # the repeated header is not a row
    assert rows[0] == ["Widget A", "10", "4.50", "late"]
    assert rows[20] == ["Gadget A", "30", "7.25", ""] and rows[-1] == ["Gadget O", "44", "21.25", ""]

    # document.md shows page 2's part with the same 4 columns
    md = (out / "document.md").read_text(encoding="utf-8")
    assert "| Gadget A | 30 | 7.25 |  |" in md
    # each page's own closing balance stays in the text; "Page n of 2" is a running header
    assert "Closing balance 1,237.00" in md and "Closing balance 1,474.00" in md
    assert "Page 1 of 2" not in md


def test_page_docling_left_empty_is_not_lost(models, tmp_path):
    """Docling returns no items for page 2 of this PDF: its words are taken from the text layer,
    so the table on it is still read and joined to page 1's."""
    pdf = tmp_path / "bare.pdf"
    two_pages(pdf, False, margins=False)
    out = Path(process_pdf(pdf, tmp_path / "out", Settings(**OFF), models)["output"])
    doc = json.loads((out / "document.json").read_text(encoding="utf-8"))
    assert any("page 2: Docling returned nothing" in i["message"] for i in doc["issues"])
    assert doc["quality"]["pages"][1]["retention"] >= 99
    assert [(t["pages"], t["rows"]) for t in doc["tables"]] == [("1-2", 35)]
    assert "| Gadget O | 44 | 21.25 |  |" in (out / "document.md").read_text(encoding="utf-8")


def test_offset_page_numbers_are_a_footer_amounts_are_not():
    """Lines in the foot band of every page, as Docling's body text and as its own footer
    labels: pages printed 12, 13, 14 (or 41, 42, 43) and "Page n of 3" are running footers; an
    exact repeat too; amounts that differ from page to page are each page's own text."""
    doc = DoclingDocument(name="excerpt")
    lines = {"Annual Report | {}": lambda n: 11 + n, "Page {} of 3": lambda n: n, "Confidential": None,
             "Closing balance {}": lambda n: ["1,234.00", "2,050.10", "3,117.45"][n - 1]}
    for n in (1, 2, 3):
        doc.add_page(page_no=n, size=Size(width=595, height=842))
        doc.add_text(label=DocItemLabel.TEXT, text=f"Body text of page {n}.",
                     prov=ProvenanceItem(page_no=n, charspan=(0, 10),
                                         bbox=BoundingBox(l=72, t=100, r=300, b=112, coord_origin=CoordOrigin.TOPLEFT)))
        for i, (text, value) in enumerate(lines.items()):
            text = text.format(value(n)) if value else text
            doc.add_text(label=DocItemLabel.TEXT, text=text, prov=ProvenanceItem(
                page_no=n, charspan=(0, len(text)),
                bbox=BoundingBox(l=72, t=770 + 14 * i, r=300, b=780 + 14 * i, coord_origin=CoordOrigin.TOPLEFT)))
        # the same, as Docling's own footer labels
        for i, text in enumerate([f"Statement total {['10.00', '25.50', '7.75'][n - 1]}", f"Folio {40 + n}"]):
            doc.add_text(label=DocItemLabel.PAGE_FOOTER, text=text, content_layer=ContentLayer.FURNITURE,
                         prov=ProvenanceItem(page_no=n, charspan=(0, len(text)), bbox=BoundingBox(
                             l=320, t=770 + 14 * i, r=500, b=780 + 14 * i, coord_origin=CoordOrigin.TOPLEFT)))
    headers_and_footers(doc, 3)
    body = sorted(it.text for it in doc.texts if it.content_layer == ContentLayer.BODY)
    assert body == sorted(x for n in (1, 2, 3) for x in (
        f"Body text of page {n}.", f"Closing balance {lines['Closing balance {}'](n)}",
        f"Statement total {['10.00', '25.50', '7.75'][n - 1]}"))
