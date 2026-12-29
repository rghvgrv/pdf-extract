"""Text next to a table or repeated in the page margins is not lost from document.md. The PDF is drawn
here and Docling's document built by hand, no model is loaded."""
import pytest
from docling_core.types.doc import ContentLayer, DocItemLabel

from pdf_extract.cleanup import headers_and_footers
from tests.test_page_breaks import HEAD, Both, prov, rows_of

BEFORE, AFTER = "Prices are valid until the end of March.", "Late deliveries are refunded within thirty days."


def flat(rows):
    return " ".join(c for r in rows for c in r)


@pytest.mark.parametrize("before, after", [("", AFTER), (BEFORE, ""), (BEFORE, AFTER)])
def test_text_run_together_with_a_table_stays(before, after):
    """Docling read a table without lines as one paragraph with the sentence above or below it."""
    d, rows = Both(1), [HEAD] + rows_of("Widget", 8)
    box = d.rows(1, 200, rows).bbox
    top, bottom = box.t, box.b
    if before:
        d.pdf[0].insert_text((72, 172), before, fontsize=9)
        top = 163
    if after:
        d.pdf[0].insert_text((72, 356), after, fontsize=9)
        bottom = 359
    d.doc.add_text(label=DocItemLabel.TEXT, text=" ".join([before, flat(rows), after]).strip(),
                   prov=prov(1, 70, top, 440, bottom))
    table, = d.extract()
    assert table["columns"] == HEAD and table["rows"] == rows[1:]
    md = d.markdown(1)
    assert md.count("Widget A") == 1                    # in the table only
    found = [md.index(s) for s in (before, "| Widget A", after) if s]
    assert found == sorted(found) and all(md.count(s) == 1 for s in (before, after) if s), md


def test_text_above_a_table_read_as_two_items_stays_above():
    """The second item reaches above the table: its sentence goes before the table, not into its middle."""
    d, rows = Both(1), [HEAD] + rows_of("Widget", 8)
    d.rows(1, 200, rows)
    d.pdf[0].insert_text((72, 172), BEFORE, fontsize=9)
    d.doc.add_text(label=DocItemLabel.TEXT, text=flat([r[:1] for r in rows]), prov=prov(1, 70, 191, 190, 331))
    d.doc.add_text(label=DocItemLabel.TEXT, text=f"{BEFORE} {flat([r[1:] for r in rows])}", prov=prov(1, 70, 163, 440, 331))
    d.extract()
    md = d.markdown(1)
    assert md.count(BEFORE) == 1 and md.index(BEFORE) < md.index("| Widget A"), md


def test_a_paragraph_going_on_on_the_next_page_stays():
    d, rows = Both(2), [HEAD] + rows_of("Widget", 8)
    item = d.doc.add_text(label=DocItemLabel.TEXT, text=flat(rows) + " " + AFTER, prov=d.rows(1, 600, rows))
    d.pdf[1].insert_text((72, 60), AFTER, fontsize=9)
    item.prov.append(prov(2, 72, 51, 500, 63))
    d.extract()
    assert AFTER in d.markdown(2) and AFTER not in d.markdown(1)


def test_text_reaching_out_of_a_grown_frame_stays():
    """Docling's box holds the first rows of a ruled table; the rest is text, with the sentence below it."""
    d, rows = Both(1), [HEAD] + rows_of("Widget", 8)
    page = d.pdf[0]
    d.rows(1, 200, rows)
    for i in range(len(rows) + 1):
        page.draw_line((68, 189 + 16 * i), (460, 189 + 16 * i))
    for x in (68, 196, 296, 396, 460):
        page.draw_line((x, 189), (x, 189 + 16 * len(rows)))
    page.insert_text((72, 350), AFTER, fontsize=9)
    d.table(rows[:6], prov(1, 68, 189, 460, 285))
    d.doc.add_text(label=DocItemLabel.TEXT, text=flat(rows[6:]) + " " + AFTER, prov=prov(1, 68, 286, 460, 353))
    table, = d.extract()
    assert table["rows"] == rows[1:]
    md = d.markdown(1)
    assert md.count(AFTER) == 1 and md.count("Widget H") == 1, md


def margins(label, text, y):
    d = Both(3)
    for n in (1, 2, 3):
        d.text(n, 300, f"Body text of page {n}.")
        item = d.text(n, y, text, label)
        if label != DocItemLabel.TEXT:
            item.content_layer = ContentLayer.FURNITURE
    headers_and_footers(d.doc, 3)
    return [n for n in (1, 2, 3) if text in d.doc.export_to_markdown(page_no=n)]


@pytest.mark.parametrize("text, y, label, pages", [
    ("Total due: 1,250.00", 810, DocItemLabel.TEXT, [3]), ("Total due: 1,250.00", 810, DocItemLabel.PAGE_FOOTER, [3]),
    ("Amount due 480.00", 30, DocItemLabel.TEXT, [1]), ("Amount due 480.00", 30, DocItemLabel.PAGE_HEADER, [1]),
    ("Gesamtbetrag 1.250,00 €", 810, DocItemLabel.TEXT, [3]), ("Total à payer 480,00", 810, DocItemLabel.TEXT, [3]),
    ("Handbook Rev. 1.20", 810, DocItemLabel.TEXT, []), ("Handbook v1.20", 810, DocItemLabel.TEXT, []),
    ("As of 31.12.2026", 810, DocItemLabel.PAGE_FOOTER, []), ("Acme Ltd, Main Street 12", 810, DocItemLabel.TEXT, [])])
def test_one_line_of_a_repeated_amount_stays(text, y, label, pages):
    assert margins(label, text, y) == pages


def test_a_repeated_total_does_not_split_a_table_over_pages():
    d = Both(2)
    for n, name in ((1, "Widget"), (2, "Gadget")):
        rows = [HEAD] + rows_of(name, 8)
        d.table(rows, d.rows(n, 500 if n == 1 else 60, rows))
        d.text(n, 810, "Total due: 1,250.00", DocItemLabel.PAGE_FOOTER).content_layer = ContentLayer.FURNITURE
    headers_and_footers(d.doc, 2)
    assert [len(t["rows"]) for t in d.extract()] == [16]
