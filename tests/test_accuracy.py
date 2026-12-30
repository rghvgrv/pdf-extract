"""Accuracy check (pdf_extract/accuracy.py) on small PDFs made here: no Docling, no models."""
import pymupdf
import pytest

from pdf_extract.accuracy import accuracy_report
from pdf_extract.config import PAGE_CHECK_RETENTION


def report(pages, pages_md, facts=(), picture_md=None):
    pdf = pymupdf.open()
    for text in pages:
        pdf.new_page().insert_text((50, 100), text, fontsize=10)
    analysis = {"keyFacts": [{"field": "f", "value": v} for v in facts]}
    r = accuracy_report(pdf, pages_md, {}, None, [], [], [], analysis, "\n\n".join(pages_md.values()), set(), None,
                        picture_md)
    return r, [f["foundInText"] for f in analysis["keyFacts"]]


def test_a_lost_word_is_not_found_in_the_page_before():
    line = "Total amount due on this invoice"
    r, _ = report([line, line], {1: line, 2: ""})
    assert [p["retention"] for p in r["pages"]] == [100.0, 0.0]
    assert r["textRetention"] == 50.0
    assert [c["what"] for c in r["toCheck"]] == ["page 2"]


def test_a_paragraph_joined_onto_the_page_before_is_kept():
    pages = ["The rent of the flat rises", "every year by the rate\nThe rent ends", "by the end of the year"]
    r, _ = report(pages, {1: "The rent of the flat rises every year by the rate",
                          2: "The rent ends by the end of the year", 3: ""})
    assert [p["retention"] for p in r["pages"]] == [100.0, 100.0, 100.0]


def test_a_picture_description_does_not_stand_in_for_a_lost_word():
    block = "**[Image: photo]** (images/image_1.png)\n\nA red car on a wet road"
    r, _ = report(["Some text", "The red car"], {1: f"Some text\n\n{block}", 2: "The"}, picture_md={1: block})
    assert [p["retention"] for p in r["pages"]] == [100.0, 33.33]


def test_the_threshold_is_stored():
    assert report(["Some text"], {1: "Some text"})[0]["pageCheckRetention"] == PAGE_CHECK_RETENTION


@pytest.mark.parametrize("value, text", [
    ("123", "paid on 2026-01-23"), ("123", "total $1,234"), ("123", "total $5,123"), ("123", "on 2026-12-3"),
    ("123", "no. 41234"), ("12.5", "rate 125"), ("125", "rate 12.5"), ("1234", "1,234.56"), ("art", "the party"),
    ("10, 123", "10 pieces on 2026-01-23"), ("12,5", "Menge 125 Stück"), ("99,9 %", "Quote 999 %"),
    ("1.250,00", "Summe 125000"), ("35", "35,000 pieces"), ("50%", "page 50"), ("12.5%", "rate 12.5"),
    ("12.5", "rooms 12-5"), ("12.5", "on 12/5"), ("1.000", "1 piece"), ("12.50", "rate 125"),
    ("$12.00", "rate -$12.00"), ("-$12.00", "rate $12.00")])
def test_a_part_of_another_value_is_not_found(value, text):
    assert report(["x"], {1: text}, [value])[1] == [False]


@pytest.mark.parametrize("value, text", [
    ("123", "room 123."), ("$1,234.50", "total 1234.50 USD"), ("1234567", "₹12,34,567"), ("1234567", "1 234 567 €"),
    ("-$3,226.40", "(3,226.40)"), ("INV-001", "Invoice INV 001"), ("INV001", "INV-001"), ("35", "35.00"),
    ("12.5%", "12.50 %"), ("2026-01-23", "2026/01/23"), ("2026", "2026-01-23"), ("9876543210", "+91 98765-43210"),
    ("Jane Q. Sample", "jane q sample"), ("100 kg", "100kg"), ("500", "Rs500"), ("北京", "在北京市"),
    ("4,812.07, 300", "| 300 | 4,812.07 |"), ("1.250,00 €", "Summe 1.250,00 €"), ("1.250,00", "Summe 1250,00"),
    ("1.250,00", "Total 1 250,00 €"), ("12,5", "12,50 kg"), ("35", "Summe 35,00 €"), ("1'250.00", "CHF 1'250.00"),
    ("₹1,25,000.00", "कुल 1,25,000.00"), ("31.12.2026", "am 31.12.2026"),
    ("31.12.2026", "on 31/12/2026"), ("12.50", "rate 12.5"), ("1.000,50", "1000.5"), ("100,00", "100 €"),
    ("1,250.00", "total 1,250"), ("50%", "50 percent"), ("12.50 %", "12.5%")])
def test_a_value_written_another_way_is_found(value, text):
    assert report(["x"], {1: text}, [value])[1] == [True]
