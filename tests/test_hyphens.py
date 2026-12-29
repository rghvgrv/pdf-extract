"""Fonts that give every hyphen the code of a soft hyphen (U+00AD): it is printed, so it stays."""
import pymupdf
import pytest

from pdf_extract.cleanup import hyphen_facts, restore_hyphens
from pdf_extract.tables.words import table_words
from pdf_extract.text import fix_chars


@pytest.mark.parametrize("text, fixed", [
    ("Part M\u00ad112", "Part M-112"), ("\u00ad500.00", "-500.00"), ("e\u00admail", "e-mail"),
    ("2026\u00ad 2027", "2026- 2027"), ("docu\u00ad ment", "document"), ("docu\u00ad\nment", "docu-\nment"),
    ("प्रति\u00ad 1", "प्रति- 1"), ("", ""), (None, None)])
def test_soft_hyphens(text, fixed):
    assert fix_chars(text) == fixed


def test_numbers_and_codes_keep_theirs_in_a_table():
    pdf = pymupdf.open()
    page = pdf.new_page()
    for i, word in enumerate(["M\u00ad112", "\u00ad500.00", "plain"]):
        page.insert_text((50 + 100 * i, 80), word, fontsize=10)
    words = table_words(page, page.rect)
    assert [w.text for w in words] == ["M-112", "-500.00", "plain"]


def test_a_compound_cut_at_its_hyphen_gets_it_back():
    pdf = pymupdf.open()
    page = pdf.new_page()
    for i, line in enumerate(["a well\u00adknown rule, and a well\u00ad", "known docu\u00ad", "ment"]):
        page.insert_text((50, 80 + 14 * i), line, fontsize=10)
    _, restore = hyphen_facts(pdf)
    text = fix_chars("a well\u00adknown rule, and a well\u00ad known docu\u00ad ment")
    assert restore_hyphens(text, restore) == "a well-known rule, and a well-known document"
