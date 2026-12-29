"""Tables at a page break, without Docling's models: the PDF is drawn here and Docling's document
(items, boxes, pages) built by hand."""
import pymupdf
import pytest
from docling_core.types.doc import (BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size,
                                    TableCell, TableData)

from pdf_extract.runlog import Run
from pdf_extract.tables.extract import extract_tables
from pdf_extract.tables.lines import CONTINUATION_RE

X = [72, 200, 300, 400]
HEAD = ["Item", "Qty", "Price", "Note"]


def rows_of(name, n):
    return [[f"{name} {chr(65 + i)}", str(10 + i), f"{4 + i}.50", "urgent" if i % 2 else "late"] for i in range(n)]


def prov(page, l, t, r, b):
    return ProvenanceItem(page_no=page, charspan=(0, 1),
                          bbox=BoundingBox(l=l, t=t, r=r, b=b, coord_origin=CoordOrigin.TOPLEFT))


class Both:
    """A PDF and Docling's document of it, drawn together."""

    def __init__(self, pages):
        self.pdf, self.doc = pymupdf.open(), DoclingDocument(name="t")
        for n in range(1, pages + 1):
            self.pdf.new_page(width=595, height=842)
            self.doc.add_page(page_no=n, size=Size(width=595, height=842))
        self.warnings = []

    def rows(self, page, y, rows):
        """Rows drawn from y on, 16 pt each; their box."""
        for i, r in enumerate(rows):
            for x, c in zip(X, r):
                self.pdf[page - 1].insert_text((x, y + 16 * i), c, fontsize=9)
        return prov(page, 70, y - 9, 440, y + 16 * (len(rows) - 1) + 3)

    def table(self, rows, *provs):
        cells = [TableCell(text=c, start_row_offset_idx=i, end_row_offset_idx=i + 1,
                           start_col_offset_idx=j, end_col_offset_idx=j + 1, column_header=i == 0)
                 for i, r in enumerate(rows) for j, c in enumerate(r)]
        item = self.doc.add_table(TableData(table_cells=cells, num_rows=len(rows), num_cols=4), prov=provs[0])
        item.prov = list(provs)
        return item

    def text(self, page, y, text, label=DocItemLabel.TEXT, draw=True):
        if draw:
            self.pdf[page - 1].insert_text((72, y), text, fontsize=9)
        return self.doc.add_text(label=label, text=text, prov=prov(page, 72, y - 9, 500, y + 3))

    def extract(self, follows=None):
        run = Run("t")
        run.warn = self.warnings.append
        items = list(self.doc.tables)
        tables, self.replacements = extract_tables(self.pdf, self.doc, items,
                                                   follows or {}, None, run)
        return tables

    def markdown(self, page):
        md = self.doc.export_to_markdown(page_no=page)
        for old, new, _ in self.replacements:
            md = md.replace(old, new)
        return md


def two_tables(below=(), above=(), marker=""):
    """The same header on two pages, not linked by Docling. below / above: (text, label) between them."""
    d = Both(2)
    a, b = rows_of("Widget", 8), rows_of("Gadget", 8)
    d.text(1, 60, "Orders", DocItemLabel.SECTION_HEADER)
    box = d.rows(1, 500, [HEAD] + a)
    if marker:                          # inside Docling's box, as it reads it
        d.pdf[0].insert_text((72, 644), marker, fontsize=9)
        box = prov(1, 70, 491, 440, 647)
    d.table([HEAD] + a, box)
    for i, (text, label) in enumerate(below):
        d.text(1, (665 if marker else 650) + 12 * i, text, label)
    for i, (text, label) in enumerate(above):
        d.text(2, 60 + 20 * i, text, label)
    d.table([HEAD] + b, d.rows(2, 120, [HEAD] + b))
    d.text(2, 700, "Text after the tables.")
    return [len(t["rows"]) for t in d.extract()]


T, H = DocItemLabel.TEXT, DocItemLabel.SECTION_HEADER


@pytest.mark.parametrize("between", [
    dict(below=[("The orders of the spring end here; those of the summer follow.", T)]),
    dict(above=[("The orders of the summer were placed by another buyer.", T)]),
    dict(above=[("Invoice 1002", H)]),
    dict(below=[("Work continued through the summer.", T)]),
    dict(below=[("3. Summer orders", H)]),
    dict(marker="Continued on next page", above=[("The orders of the summer were placed by another buyer.", T)]),
    # a word of the table's note, by chance
    dict(below=[("(1) All prices in USD and exclude applicable taxes.", T), ("Prices", T)]),
    dict(below=[("(1) All prices in USD and exclude applicable taxes.", T)], above=[("in", T)]),
])
def test_text_between_keeps_tables_apart(between):
    assert two_tables(**between) == [8, 8]


@pytest.mark.parametrize("between", [
    {},
    dict(marker="Continued on next page"),
    dict(above=[("(continued)", T)]),
    dict(above=[("Orders (continued)", H)]),
    dict(above=[("Orders", H)]),                                                 # printed again
    dict(below=[("(1) Prices without tax, as agreed.", T)]),                     # the table's own note
    dict(below=[("Prices in euros.", DocItemLabel.FOOTNOTE)]),
    dict(below=[("Table 3: Orders", DocItemLabel.CAPTION)]),
    dict(below=[("Thank you for your order", T)], above=[("Thank you for your order", T)]),
])
def test_table_goes_on_over_page_furniture(between):
    assert two_tables(**between) == [16]


@pytest.mark.parametrize("y, merged", [(800, [16]), (680, [8, 8])])
def test_amount_at_the_foot_of_each_page(y, merged):
    """"Closing balance 1,237.00" / "1,474.00" in the foot of every page is each page's own text, not
    text between the tables; a total in the page itself ends its table."""
    d = Both(2)
    for n, total in ((1, "1,237.00"), (2, "1,474.00")):
        rows = rows_of("Widget" if n == 1 else "Gadget", 8)
        d.table([HEAD] + rows, d.rows(n, 500 if n == 1 else 60, [HEAD] + rows))
        d.text(n, y, f"Closing balance {total}")
    assert [len(t["rows"]) for t in d.extract()] == merged


@pytest.mark.parametrize("foot, top, merged", [
    ("", ("Tabelle 2 (Fortsetzung)", T), [16]),
    ("", ("Fortsetzung Tabelle 2", H), [16]),
    ("", ("Tableau 2 (suite)", T), [16]),
    ("", ("Tabla 2 (continuación)", T), [16]),
    ("Carried forward 1,234.00", ("Brought forward 1,234.00", T), [16]),
    ("Zwischensumme Seite 1: 1.234,00 €", ("Übertrag 1.234,00 €", T), [16]),
    ("Sous-total 1 234,00", None, [16]),
    ("Bitte wenden", None, [16]),
    ("Vielen Dank für Ihren Auftrag, wir liefern in zehn Tagen.", None, [8, 8]),
    ("", ("Rechnung 4712", H), [8, 8]),
    ("", ("Suite 200 Main Street", T), [8, 8]),
    ("Zwischensumme 1.234,00", ("Rechnung 4712", H), [8, 8]),
    # headings and documents of their own that Docling labels as plain text
    ("Invoice 1002", None, [8, 8]),
    ("2. Summer Orders", None, [8, 8]),
    ("Part B", None, [8, 8]),
    ("", ("Invoice 1002 total: 500.00", T), [8, 8]),
    ("", ("Payment of 250.00 USD", T), [8, 8]),
    ("Page total 1,250.00", ("Payment of 250.00 USD", T), [8, 8]),
    ("", ("Suite B, Floor 2", T), [8, 8]),
])
def test_page_break_lines_in_other_languages(foot, top, merged):
    """What a running table's page break brings with it does not split it; other text does."""
    d = Both(2)
    a, b = rows_of("Widget", 8), rows_of("Gadget", 8)
    d.table([HEAD] + a, d.rows(1, 600, [HEAD] + a))
    if foot:
        d.text(1, 760, foot)       # nearer to the table, "2. ..." would be a note of it
    if top:
        d.text(2, 60, *top)
    d.table([HEAD] + b, d.rows(2, 120, [HEAD] + b))
    assert [len(t["rows"]) for t in d.extract()] == merged


def test_linked_parts_on_three_pages():
    """Each part follows the one before, not the first: joined in spite of the text between them."""
    d, items = Both(3), []
    for n, name in ((1, "Widget"), (2, "Gadget"), (3, "Gizmo")):
        if n > 1:
            d.text(n, 60, "The orders below were placed by another buyer.")
        rows = [HEAD] + rows_of(name, 8)
        items.append(d.table(rows, d.rows(n, 120, rows)))
    tables = d.extract({id(items[1]): items[0], id(items[2]): items[1]})
    assert [len(t["rows"]) for t in tables] == [24]


@pytest.mark.parametrize("text, found", [
    ("Suite", True), ("Suite du tableau 2", True), ("Suite de la page 3", True), ("Orders (suite)", True),
    ("Continued from page 3", True), ("Table 2 (cont'd)", True), ("(Forts. von S. 3)", True), ("Orders (continued 2)", True),
    ("Fortsetzung auf der nächsten Seite", True), ("Suite A", False), ("Suite B, Floor 2", False),
    ("Suite of products", False), ("Suite 200 Main Street", False), ("Acme Ltd (Suite 200)", False),
    ("Continued growth in sales", False)])
def test_continuation_words(text, found):
    assert bool(CONTINUATION_RE.search(text)) == found
