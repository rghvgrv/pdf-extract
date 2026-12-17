"""Pages in two columns are read column by column, band by band: a title or heading across
both columns stays where it is, and a paragraph cut at the column break is joined again."""
import json
import re
from pathlib import Path

import pymupdf
import pytest

from pdf_extract.config import Settings
from pdf_extract.models import Models
from pdf_extract.pipeline import process_pdf

OFF = dict(llm=False, vision=False, table_llm="off")
W1 = ("The committee reviewed the annual figures and found that revenue grew in every region "
      "while costs stayed flat across the year. ")
W2 = ("Quarterly results improved because the northern plants ran longer shifts and the new "
      "warehouse cut delivery times for most customers. ")


def para(tag, n):
    return f"[{tag}] " + (W1 * n).strip() + f" End of {tag}."


def report(path):
    """2 pages; page 1 has a title across both columns; each page: heading, paragraphs and a
    list in the left column, more paragraphs and a second heading in the right one."""
    doc = pymupdf.open()
    for n in (1, 2):
        p = doc.new_page()
        if n == 1:
            p.insert_textbox(pymupdf.Rect(50, 40, 545, 80), "Annual Review of the Northern Division",
                             fontsize=18, fontname="hebo", align=1)
        top = 90 if n == 1 else 50
        p.insert_textbox(pymupdf.Rect(50, top, 290, 780), f"{n}.1 Overview\n\n" + para(f"P{n}A", 4) + "\n\n"
                         + para(f"P{n}B", 5) + "\n\nKey numbers:\n1. Revenue 4,210\n2. Costs 3,005\n3. Staff 118\n\n"
                         + para(f"P{n}C", 6), fontsize=9.5, align=3)
        p.insert_textbox(pymupdf.Rect(305, top, 545, 780), para(f"P{n}D", 6) + f"\n\n{n}.2 Outlook\n\n"
                         + para(f"P{n}E", 7) + "\n\n" + para(f"P{n}F", 5), fontsize=9.5, align=3)
        p.insert_text((285, 815), str(n), fontsize=8)
    doc.save(path)


def cut_page(path):
    """1 page: two columns whose left paragraph runs on into the right column mid-sentence,
    a heading across the page, then two more columns."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_textbox(pymupdf.Rect(50, 30, 545, 70), "Operations Report 2026", fontsize=18, fontname="hebo", align=1)
    words = ("[Q1] " + W2 * 7 + "This sentence is cut by the column break and must stay whole when read back.").split()
    cut = len(words) - 9
    p.insert_textbox(pymupdf.Rect(50, 80, 290, 380), " ".join(words[:cut]), fontsize=9.5, align=3)
    p.insert_textbox(pymupdf.Rect(305, 80, 545, 380), " ".join(words[cut:]) + "\n\n[Q2] " + (W2 * 4).strip(),
                     fontsize=9.5, align=3)
    p.insert_textbox(pymupdf.Rect(50, 395, 545, 420), "Section 2: Regional detail", fontsize=13, fontname="hebo")
    p.insert_textbox(pymupdf.Rect(50, 425, 290, 780), "[Q3] " + (W2 * 5).strip(), fontsize=9.5, align=0)
    p.insert_textbox(pymupdf.Rect(305, 425, 545, 780), "[Q4] " + (W2 * 5).strip(), fontsize=9.5, align=0)
    doc.save(path)


def lines(page, x, y, n, tag):
    """A paragraph of n lines at (x, y), one line every 11.5 pt."""
    words = (f"[{tag}] " + W1 * 12).split()
    for i in range(n):
        line, words = words[:8], words[8:]
        page.insert_text((x, y + 11.5 * i), " ".join(line) + ("." if i == n - 1 else ""), fontsize=9.5)


def subheading_page(path):
    """Two columns; a subheading in the left column lines up with a paragraph break in the right one."""
    doc = pymupdf.open()
    p = doc.new_page()
    lines(p, 50, 80, 20, "L1")
    p.insert_text((50, 316), "2.3 Costs", fontsize=11, fontname="hebo")
    lines(p, 50, 334, 20, "L2")
    lines(p, 305, 80, 20, "R1")                   # ends just above the subheading
    lines(p, 305, 330, 20, "R2")                  # starts just under it
    doc.save(path)


@pytest.fixture(scope="module")
def models():
    return Models(Settings(**OFF))


def run(models, tmp_path, make):
    pdf = tmp_path / "columns.pdf"
    make(pdf)
    out = Path(process_pdf(pdf, tmp_path / "out", Settings(**OFF), models)["output"])
    return (out / "document.md").read_text(encoding="utf-8"), \
        json.loads((out / "document.json").read_text(encoding="utf-8"))


def in_order(md, marks):
    at = [md.find(m) for m in marks]
    assert -1 not in at, [m for m, a in zip(marks, at) if a == -1]
    assert at == sorted(at), [m for _, m in sorted(zip(at, marks))]


def test_cut_paragraph_and_heading_across_columns(models, tmp_path):
    md, _ = run(models, tmp_path, cut_page)
    in_order(md, ["Operations Report 2026", "[Q1]", "[Q2]", "Section 2: Regional detail", "[Q3]", "[Q4]"])
    q1 = next(p for p in re.split(r"\n\s*\n", md) if "[Q1]" in p)
    assert q1.rstrip().endswith("This sentence is cut by the column break and must stay whole when read back.")


def test_two_column_report(models, tmp_path):
    md, _ = run(models, tmp_path, report)
    in_order(md, ["Annual Review of the Northern Division"] + [
        m for n in (1, 2) for m in (f"{n}.1 Overview", f"[P{n}A]", f"[P{n}B]", f"[P{n}C]", f"[P{n}D]",
                                    f"{n}.2 Outlook", f"[P{n}E]", f"[P{n}F]")])
    assert md.find("[P1B]") < md.find("Key numbers") < md.find("[P1C]")      # the list stays in place


def test_subheading_beside_a_paragraph_break_is_not_a_band(models, tmp_path):
    md, _ = run(models, tmp_path, subheading_page)
    in_order(md, ["[L1]", "2.3 Costs", "[L2]", "[R1]", "[R2]"])
