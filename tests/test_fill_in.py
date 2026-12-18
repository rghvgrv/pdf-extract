"""A fill-in form (a short label, its value typed on a line drawn after it) in two
columns gives one Field | Value table per block, a repeated label starting the next;
a line in small print right under a cell ("Email ID: ...") belongs to that cell."""
import pymupdf

from pdf_extract.tables.form import fill_in_fields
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
