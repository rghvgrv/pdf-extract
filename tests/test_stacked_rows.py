"""A row with a blank first cell (a second transaction on the same date) is a row
of its own when it puts a number or date under one of the row above: never joined
to it as wrapped text - not by the grid, the page-break merge or the LLM."""
import pymupdf

from pdf_extract.tables.grid import build_grid
from pdf_extract.tables.lines import collect_segments, page_fills
from pdf_extract.tables.meaning import assemble, check_meaning, decide_meaning, stacked_number_cells
from pdf_extract.tables.merge import merge_tables
from pdf_extract.tables.words import table_words

X = [60, 140, 360, 460]
ROWS = [("Date", "Description", "Debit", "Balance"),
        ("01/03", "Opening balance", "", "1,000.00"),
        ("02/03", "Coffee shop", "4.50", "995.50"),
        ("", "Bookstore", "12.00", "983.50"),
        ("", "Grocery", "30.25", "953.25"),
        ("03/03", "Fuel", "40.00", "913.25"),
        ("04/03", "Payment to Northwind", "88.00", "825.25"),
        ("", "Traders Ltd", "", "")]               # wrapped description: still joined


def statement():
    doc = pymupdf.open()
    p = doc.new_page()
    for i, r in enumerate(ROWS):
        for x, c in zip(X, r):
            if c:
                p.insert_text((x, 100 + 16 * i), c, fontsize=9, fontname="hebo" if i == 0 else "helv")
    box = pymupdf.Rect(50, 85, 540, 100 + 16 * len(ROWS))
    segs, fills = collect_segments(p), page_fills(p)
    grid = build_grid(box, table_words(p, box, None, fills), segs)
    return grid, decide_meaning(grid, fills, segs["h"])


def test_grid_keeps_same_date_rows_apart():
    grid, d = statement()
    cols, body, _, _ = assemble(grid, d["titleRows"], d["headerRows"], d["layout"], set(d["continuations"]),
                                d.get("groups", {}))
    assert cols == list(ROWS[0])
    assert body == [list(r) for r in ROWS[1:6]] + [["04/03", "Payment to Northwind Traders Ltd", "88.00", "825.25"]]


def test_llm_continuation_under_a_number_is_rejected():
    grid, d = statement()
    reply = {"titleRows": 0, "headerRows": 1, "layout": "grid", "continuationRows": [4]}   # R4: Bookstore
    answer, why = check_meaning(reply, grid, d)
    assert answer is None and "row of its own" in why


def part(rows, page):
    return {"columns": list(ROWS[0]), "rows": rows, "page": page, "pageEnd": page, "grid": {}, "spans": None,
            "gridHeaderRows": 1, "layout": {"layout": "grid"}, "mergedParts": 1, "itemId": None,
            "confidence": "high", "flags": [], "footnotes": []}


def test_page_break_merge_keeps_same_date_row_apart():
    prev = part([list(r) for r in ROWS[1:3]], 1)
    nxt = part([list(ROWS[3])], 2)
    assert merge_tables(prev, nxt)
    assert prev["rows"] == [list(r) for r in ROWS[1:4]]


def test_merged_amounts_are_flagged():
    merged = [["02/03", "Coffee shop Bookstore", "4.50 12.00", "995.50 983.50"],
              ["03/03", "Fuel", "40.00", "913.25"], ["04/03", "Rent", "800.00", "113.25"]]
    assert stacked_number_cells(merged) == 2
    assert stacked_number_cells([list(r) for r in ROWS[1:6]]) == 0
    shares = [["North", "1,234 (5%)"], ["South", "2,050 (9%)"], ["East", "980 (4%)"]]
    assert stacked_number_cells(shares) == 0           # every cell is "value (share)": not merged rows
