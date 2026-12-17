"""A borderless table going on over the page is one table, also when a column is empty on the
second page or the second page repeats the header."""
import json
from pathlib import Path

import pymupdf
import pytest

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


def two_pages(path, repeat_header):
    """20 rows on page 1 (a value in every column), 15 on page 2 with Note empty in every row."""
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
    for n, p in enumerate(doc, 1):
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

