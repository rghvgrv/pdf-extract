"""Regression check against Doc/sample-tables.pdf (no Docling, no LLM: fast).

    .venv\\Scripts\\python.exe test_extract_pdfs.py
"""
import math
from pathlib import Path

import pymupdf
from docling_core.types.doc import BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size

from pdf_extract.analysis import group_pages
from pdf_extract.charts import vector_chart, vector_charts
from pdf_extract.cleanup import fix_table_captions
from pdf_extract.config import MAX_PROMPT_TOKENS
from pdf_extract.llm import close_cut_json, parse_json_reply
from pdf_extract.markdown import TEXT_CHUNK_CHARS, text_chunks
from pdf_extract.tables.lines import _components, collect_segments, page_fills
from pdf_extract.tables.merge import continues_on
from pdf_extract.tables.output import TABLE_CHUNK_CHARS, table_chunks
from pdf_extract.tables.read import read_table
from pdf_extract.tables.recover import include_header_above, table_footnotes
from pdf_extract.text import fit_tokens, token_estimate
from pdf_extract.watermarks import detect_watermarks, trim_residue

PDF = Path(__file__).parent / "Doc" / "sample-tables.pdf"


def ruled_tables(pdf):
    """{(page, n-th ruled table on the page): read_table result}, the way extract_tables reads them."""
    wm = detect_watermarks(pdf)
    out = {}
    for page in pdf:
        n = page.number + 1
        segs = collect_segments(page)
        info = {"segs": segs, "boxes": [], "fills": page_fills(page),
                "ruled": [c for c in _components(segs["h"], segs["v"]) if len(c[0]) >= 2 and len(c[1]) >= 2]}
        ctx = {"wm": wm, "run": None, "settings": None, "page": lambda _, i=info: i, "llm_down": False}
        boxes = list(pymupdf.Rect(min(x for x, *_ in v), min(y for y, *_ in h), max(x for x, *_ in v),
                                    max(y for y, *_ in h)) for h, v in info["ruled"])
        for k, box in enumerate(sorted(boxes, key=lambda r: r.y0)):
            out[(n, k)] = read_table(page, n, box + (-1, -1, 1, 1), ctx)
    return out


def test_tables():
    with pymupdf.open(PDF) as pdf:
        t = ruled_tables(pdf)

    # Table 2: one header row ("Expenditure" spans the two label columns), first data row kept,
    # superscript footnote references marked, the notes under the table found
    assert t[(1, 1)]["columns"][2:] == ["2009/10", "2010/11 [1]"], t[(1, 1)]["columns"]
    assert t[(1, 1)]["rows"][0] == ["Policy functions", "Financial", "22.5", "30.57"]
    assert t[(1, 1)]["rows"][1][1] == "Information [2]"
    with pymupdf.open(PDF) as pdf:
        notes = table_footnotes(pdf[0], t[(1, 1)]["grid"]["bbox"], None, page_fills(pdf[0]))
    assert notes == ["(1) Provisional total as of publication date.",
                     "(2) Costs associated with on-going information programmes.",
                     "(3) From the management accounts, net of recoveries, including interest charges."], notes
    # Table 3 (no notes under it, the next caption follows)
    with pymupdf.open(PDF) as pdf:
        assert table_footnotes(pdf[0], t[(1, 2)]["grid"]["bbox"], None, []) == []
    # Table 5: header row of years kept apart (short cell borders), section rows -> Group column
    assert t[(2, 1)]["columns"] == ["Group", "Column 1", "2010", "2009", "2008"], t[(2, 1)]["columns"]
    assert t[(2, 1)]["rows"][0][:2] == ["Non-current assets", "Property"]
    # Table 6: year rows ("2010" across the table) are group headings
    assert t[(2, 2)]["rows"][0][:2] == ["2010", "Average"], t[(2, 2)]["rows"][0]
    # Table 11: ActualText glitch ("TotalotalTotalincome") read from the glyphs, header row found
    assert ["Income", "Total income", "265,000", "230,000"] in t[(4, 1)]["rows"]
    assert t[(4, 1)]["columns"][2:] == ["2011", "2010 restated"]
    # Table 13: Wingdings ballot marks
    assert t[(5, 1)]["rows"][0] == ["Are you a UK citizen?", "☒", "✓", "☒"], t[(5, 1)]["rows"][0]
    # Table 14: the cell's own bottom border is not an underline -> one header row
    assert t[(5, 2)]["columns"] == ["Question", "Respondent A", "Respondent B", "Respondent C"]
    assert len(t[(5, 2)]["rows"]) == 3
    # Table 12: real two-level header still found
    assert t[(5, 0)]["columns"] == ["Name", "2008 / Yes", "2008 / No", "2009 / Yes", "2009 / No"]


def test_caption_split_across_pages():
    doc = DoclingDocument(name="t")
    for n in (1, 2):
        doc.add_page(page_no=n, size=Size(width=600, height=800))

    def prov(page, cs):
        return ProvenanceItem(page_no=page, charspan=cs,
                              bbox=BoundingBox(l=90, t=700, r=400, b=690, coord_origin=CoordOrigin.BOTTOMLEFT))
    a, b = "Table 6: first table", "Table 7: second table"
    item = doc.add_text(DocItemLabel.TEXT, f"{a} {b}", prov=prov(1, (0, len(a))))
    item.prov.append(prov(2, (len(a) + 1, len(a) + 1 + len(b))))
    fix_table_captions(doc, [])
    texts = [(i.text, [p.page_no for p in i.prov]) for i in doc.texts]
    assert texts == [(a, [1]), (b, [2])], texts


def test_continuation_needs_same_caption():
    base = {"followsId": 1, "itemId": 1, "layout": {"layout": "grid", "headerRows": 1}, "columns": ["a", "b"]}
    assert not continues_on({**base, "caption": "Table 15: x"}, {**base, "caption": "Table 16: y"})
    assert continues_on({**base, "caption": "Table 15: x"}, {**base, "caption": "Table 15: x (continued)"})
    assert continues_on({**base, "caption": "Table 15: x"}, {**base, "caption": ""})


def test_table_chunks():
    big = {"page": 3, "pageEnd": 4, "caption": "Table 9: rainfall", "columns": ["Year", "mm"],
           "rows": [[str(1900 + i), "x" * 50] for i in range(100)], "footnotes": ["(1) estimated"],
           "confidence": "high"}
    chunks = table_chunks([big], "a.pdf")
    assert len(chunks) > 1
    assert all(len(c["text"]) <= TABLE_CHUNK_CHARS for c in chunks), [len(c["text"]) for c in chunks]
    assert sum(c["metadata"]["rows"] for c in chunks) == 100
    for c in chunks:      # every part stands alone: caption, source, header, notes
        assert c["text"].startswith("Table 9: rainfall\n(table from a.pdf, page 3-4) - part ")
        assert "| Year | mm |" in c["text"] and c["text"].endswith("Notes:\n(1) estimated")
    small = table_chunks([{**big, "rows": big["rows"][:3], "footnotes": []}], "a.pdf")
    assert [c["id"] for c in small] == ["a.pdf#table-1"] and "part" not in small[0]["text"]



def test_text_chunks():
    long_par = " ".join(f"word{i}" for i in range(700))         # one paragraph past the chunk size
    pages = {1: "<!-- image -->\n\n## Intro\n\nHello world.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
                "## Part B\n\n### S5\n\nBody five.",
             2: f"Still S5 on page 2.\n\n{long_par}\n\n## End\n\n- one\n- two"}
    chunks = text_chunks(pages, "a.pdf")
    assert all(len(c["text"]) <= TEXT_CHUNK_CHARS for c in chunks), [len(c["text"]) for c in chunks]
    assert not any("|" in c["text"] or "<!--" in c["text"] for c in chunks)     # tables have their own chunks
    assert chunks[0]["text"] == "Intro\n(text from a.pdf, page 1)\n\nHello world."
    # a heading with nothing under it joins the next; a section goes on over the page break
    assert chunks[1]["metadata"]["section"] == "Part B / S5" and chunks[1]["metadata"]["pages"] == "1-2"
    assert [c["metadata"]["section"] for c in chunks[2:]] == ["Part B / S5"] * (len(chunks) - 3) + ["End"]
    assert chunks[-1]["text"].endswith("- one\n- two") and chunks[-1]["id"] == f"a.pdf#text-{len(chunks)}"
    body = " ".join(c["text"].split("\n\n", 1)[1] for c in chunks).split()
    assert body == ["Hello", "world.", "Body", "five.", "Still", "S5", "on", "page", "2.",
                    *long_par.split(), "-", "one", "-", "two"]                   # every word, once, in order


def test_embedded_page():
    """Doc/embedded-images-tables.pdf: a vector chart's data, a picture of a chart
    left alone, and a table whose minus signs and "cm²" are glyphs of their own."""
    page = pymupdf.open(PDF.parent / "embedded-images-tables.pdf")[0]
    c = vector_chart(page, pymupdf.Rect(105, 478, 355, 616))            # Fig. 5
    assert c["columns"] == ["Concentration (g)", "C/0"], c["columns"]
    assert c["rows"] == [["2.00", "2.78"], ["4.00", "4.75"], ["6.00", "6.84"], ["8.00", "8.77"],
                         ["10.00", "10.56"]], c["rows"]
    assert vector_chart(page, pymupdf.Rect(111, 67, 351, 228)) is None   # Fig. 4 is a raster image
    segs = collect_segments(page)
    info = {"segs": segs, "boxes": [], "fills": page_fills(page), "ruled": []}
    ctx = {"wm": None, "run": None, "settings": None, "page": lambda _: info, "llm_down": False}
    t = read_table(page, 1, pymupdf.Rect(40, 280, 440, 375), ctx)
    assert t["columns"][4] == "icorr (A/cm²)" and len(t["columns"]) == 7, t["columns"]
    assert [r[3] for r in t["rows"]][:2] == ["−0.9393", "−0.8276"], t["rows"]


# ---- a page of vector charts with known data, drawn the way chart tools export them
GREY, BLUE, ORANGE, GREEN, RED = (0.3, 0.3, 0.3), (0.27, 0.45, 0.77), (0.93, 0.49, 0.19), (0.44, 0.68, 0.28), (0.8, 0.2, 0.2)


def text(page, x, y, s, size=8, align="left"):
    w = pymupdf.get_text_length(s, fontsize=size)
    x = x - w / 2 if align == "center" else x - w if align == "right" else x
    page.insert_text((x, y), s, fontsize=size)


def legend(page, x, y, items):
    for name, col in items:
        page.draw_rect(pymupdf.Rect(x, y - 6, x + 6, y), color=None, fill=col)
        text(page, x + 9, y, name)
        y += 12


def vbar(page, x0, y0, cats, series, vmax, step, stacked=False, title=""):
    """Vertical bars: plot from x0,y0 (top-left) 220 x 120."""
    w, h = 220, 120
    base = y0 + h
    for k in range(0, vmax + 1, step):                       # value axis + grid
        y = base - h * k / vmax
        page.draw_line((x0, y), (x0 + w, y), color=(0.85, 0.85, 0.85), width=0.4)
        text(page, x0 - 4, y + 3, str(k), align="right")
    page.draw_line((x0, base), (x0 + w, base), color=GREY, width=0.8)
    slot = w / len(cats)
    for i, c in enumerate(cats):
        cx = x0 + slot * (i + 0.5)
        text(page, cx, base + 11, c, align="center")
        bottom = base
        for j, (name, col, vals) in enumerate(series):
            bh = h * vals[i] / vmax
            if stacked:
                r = pymupdf.Rect(cx - 12, bottom - bh, cx + 12, bottom)
                bottom -= bh
            else:
                bw = 0.7 * slot / len(series)
                bx = cx - 0.35 * slot + j * bw
                r = pymupdf.Rect(bx, base - bh, bx + bw - 1, base)
            page.draw_rect(r, color=None, fill=col)
    text(page, x0 + w / 2, base + 24, title, align="center")
    legend(page, x0 + w + 12, y0 + 20, [(n, c) for n, c, _ in series])


def hbar(page, x0, y0, cats, vals, vmax, step, col):
    w, h = 220, 100
    slot = h / len(cats)
    for k in range(0, vmax + 1, step):
        x = x0 + w * k / vmax
        page.draw_line((x, y0), (x, y0 + h), color=(0.85, 0.85, 0.85), width=0.4)
        text(page, x, y0 + h + 11, str(k), align="center")
    page.draw_line((x0, y0), (x0, y0 + h), color=GREY, width=0.8)
    for i, (c, v) in enumerate(zip(cats, vals)):
        cy = y0 + slot * (i + 0.5)
        text(page, x0 - 4, cy + 3, c, align="right")
        page.draw_rect(pymupdf.Rect(x0, cy - 0.3 * slot, x0 + w * v / vmax, cy + 0.3 * slot), color=None, fill=col)


def wedge(page, cx, cy, r, a0, a1, col):
    """A pie slice from screen angle a0 to a1 (degrees, clockwise), as chart tools draw it:
    a line from the centre, Bezier arcs of at most 90 degrees, a line back."""
    pt = lambda a: pymupdf.Point(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))
    sh = page.new_shape()
    sh.draw_line((cx, cy), pt(a0))
    a = a0
    while a < a1 - 1e-9:
        b = min(a + 90, a1)
        k = 4 / 3 * math.tan(math.radians(b - a) / 4) * r
        p0, p3 = pt(a), pt(b)
        ra, rb = math.radians(a), math.radians(b)
        sh.draw_bezier(p0, p0 + (-k * math.sin(ra), k * math.cos(ra)), p3 - (-k * math.sin(rb), k * math.cos(rb)), p3)
        a = b
    sh.draw_line(pt(a1), (cx, cy))
    sh.finish(color=(1, 1, 1), fill=col, width=0.8, closePath=True)
    sh.commit()


def pie(page, cx, cy, r, parts, labels_inside=True, legend_at=None):
    total = sum(v for _, _, v in parts)
    angle = -90.0                                   # 12 o'clock, then clockwise
    for name, col, v in parts:
        sweep = 360 * v / total
        wedge(page, cx, cy, r, angle, angle + sweep, col)
        mid = math.radians(angle + sweep / 2)
        if labels_inside:
            text(page, cx + 0.6 * r * math.cos(mid), cy + 0.6 * r * math.sin(mid) + 3, f"{100 * v / total:.0f}%",
                 align="center")
        else:                                       # name labels outside
            text(page, cx + 1.3 * r * math.cos(mid), cy + 1.3 * r * math.sin(mid) + 3, name, align="center")
        angle += sweep
    if legend_at:
        legend(page, *legend_at, [(n, c) for n, c, _ in parts])


def build():
    doc = pymupdf.open()
    page = doc.new_page()
    text(page, 40, 40, "Figure 1. Revenue by quarter", 10)
    vbar(page, 70, 60, ["Q1", "Q2", "Q3", "Q4"],
         [("North", BLUE, [40, 55, 70, 65]), ("South", ORANGE, [30, 45, 35, 80])], 100, 20, title="Quarter")
    text(page, 40, 250, "Figure 2. Units by product (stacked)", 10)
    vbar(page, 70, 270, ["Alpha", "Beta", "Gamma"],
         [("Online", GREEN, [20, 35, 15]), ("Retail", BLUE, [30, 10, 25])], 60, 10, stacked=True)
    text(page, 40, 460, "Figure 3. Tickets by team", 10)
    hbar(page, 120, 475, ["Support", "Billing", "Sales", "Ops"], [120, 75, 40, 95], 150, 25, RED)
    text(page, 360, 460, "Figure 4. Market share", 10)
    pie(page, 430, 540, 50, [("Acme", BLUE, 45), ("Globex", ORANGE, 30), ("Initech", GREEN, 15), ("Other", RED, 10)],
        legend_at=(500, 510))
    text(page, 360, 650, "Figure 5. Waste stream", 10)
    pie(page, 440, 720, 40, [("Landfill", GREY, 50), ("Recycling", GREEN, 35), ("Compost", ORANGE, 15)],
        labels_inside=False)
    return doc


def test_vector_charts():
    """Bars (grouped, stacked, horizontal) and pies read from the drawing, exact."""
    page = build()[0]
    got = {c["title"]: (c["chartType"], c["columns"], c["rows"])
           for box in [(60, 50, 300, 200), (60, 260, 300, 400), (110, 470, 300, 560), (370, 480, 490, 600),
                       (390, 670, 490, 770)] for c in vector_charts(page, pymupdf.Rect(box))}
    assert got["Figure 1. Revenue by quarter"] == ("bar", ["Quarter", "North", "South"], [
        ["Q1", "40.0", "30.0"], ["Q2", "55.0", "45.0"], ["Q3", "70.0", "35.0"], ["Q4", "65.0", "80.0"]]), got
    assert got["Figure 2. Units by product (stacked)"] == ("stacked_bar", ["Category", "Online", "Retail"], [
        ["Alpha", "20.0", "30.0"], ["Beta", "35.0", "10.0"], ["Gamma", "15.0", "25.0"]])
    assert got["Figure 3. Tickets by team"][2] == [["Support", "120.0"], ["Billing", "75.0"], ["Sales", "40.0"],
                                                   ["Ops", "95.0"]]
    assert got["Figure 4. Market share"] == ("pie", ["Category", "Share (%)", "Printed value"], [
        ["Acme", "45.0", "45%"], ["Globex", "30.0", "30%"], ["Initech", "15.0", "15%"], ["Other", "10.0", "10%"]])
    assert got["Figure 5. Waste stream"][2] == [["Landfill", "50.0"], ["Recycling", "35.0"], ["Compost", "15.0"]]
    assert len(got) == 5


def test_cut_json():
    """A model answer cut at the token limit keeps its complete facts."""
    cut = '{"summary": "ok", "keyFacts": [{"field": "a", "value": "1"}, {"field": "b", "val'
    assert close_cut_json(cut) == {"summary": "ok", "keyFacts": [{"field": "a", "value": "1"}]}
    assert "raw" in parse_json_reply(cut)          # table layout answers: a cut one fails, nothing cached
    assert close_cut_json("not json") is None


def test_llm_cache():
    """An analysis answer is asked once: the re-run reads it from the cache and spends no tokens.
    An answer that is not JSON is not kept, so it is asked again."""
    import tempfile
    from types import SimpleNamespace

    import ollama
    from pdf_extract import llm
    from pdf_extract.runlog import Run

    replies, sent = ['{"summary": "ok"}', "not json"], []

    def chat(model, messages, **kwargs):
        sent.append(messages[0]["content"])
        return SimpleNamespace(message=SimpleNamespace(content=replies[0]), prompt_eval_count=100, eval_count=10)

    real_chat, real_cache = ollama.chat, llm.LLM_CACHE
    with tempfile.TemporaryDirectory() as tmp:
        ollama.chat, llm.LLM_CACHE = chat, Path(tmp)
        try:
            llm.LLM_USAGE.clear()
            run = Run("cache")
            assert llm.ask_llm_json("question", run, "m") == ({"summary": "ok"}, 100, 10)
            assert llm.ask_llm_json("question", run, "m") == ({"summary": "ok"}, 0, 0)
            assert len(sent) == 1 and llm.LLM_USAGE["analysis"] == {"calls": 1, "input": 100, "output": 10, "cached": 1}
            llm.ask_llm_json("question", run, "other model")            # the model is part of the key
            assert len(sent) == 2
            replies[0] = "not json"
            llm.ask_llm_json("bad", run, "m")
            llm.ask_llm_json("bad", run, "m")
            assert len(sent) == 4
        finally:
            ollama.chat, llm.LLM_CACHE = real_chat, real_cache
            llm.LLM_USAGE.clear()


def test_vision_skip():
    from pdf_extract.images import vision_not_needed
    e = {"chart": None, "kind": None, "codes": [], "ocrText": ""}
    assert vision_not_needed(e) is None                                     # a photo: asked
    assert vision_not_needed({**e, "chart": {"rows": []}}) == "chart read from the vector drawing"
    assert vision_not_needed({**e, "kind": "qr_code", "codes": [{"value": "x"}]}) == "code decoded"
    assert vision_not_needed({**e, "kind": "qr_code"}) is None              # not decoded: asked
    assert vision_not_needed({**e, "kind": "logo", "ocrText": "ACME"}) == "logo text read by OCR"
    assert vision_not_needed({**e, "kind": "logo", "ocrText": " "}) is None


def test_watermark_residue():
    """A tiled watermark's dashes and cut words go, real text and its dashes stay."""
    near = {"Do", "Not", "Pay", "Sample", "Sa", "S"}
    assert trim_residue("- - - - - Samp PART C - COMPLEX TABLES", near) == "PART C - COMPLEX TABLES"
    assert trim_residue("o - - - - - Sa", near) == ""
    assert trim_residue("Total due - see note", near) == "Total due - see note"
    assert trim_residue("Amount to Pay", near) == "Amount to Pay"     # whole word: strip_words decides


def test_llm_budget():
    """Number-heavy table text is split so no text-model call overflows the context."""
    rows = "\n".join(f"| {i} | {i * 1234.56:,.2f} | \u2713 |" for i in range(3000))
    parts = group_pages([(1, rows), (2, "word " * 5000), (3, "short page")], MAX_PROMPT_TOKENS)
    assert len(parts) > 3 and all(token_estimate(t) <= MAX_PROMPT_TOKENS for _, t in parts)
    assert token_estimate("12345") == 5
    assert token_estimate(fit_tokens(rows, 1000)) <= 1000


def test_invoice_lines_not_field_list():
    """A 4-column list of invoice lines stays a grid even when the vision model
    calls it a field list (it used to come out as Field | Value pairs)."""
    from pdf_extract.config import Settings
    from pdf_extract.tables import read as read_mod

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    y = 80

    def right(x, text):
        page.insert_text((x - pymupdf.get_text_length(text, fontname="helv", fontsize=9), y), text,
                         fontname="helv", fontsize=9)

    for x, t in ((460, "Quantity"), (534, "Unit Price"), (590, "Amount")):
        right(x, t)
    page.insert_text((40, y), "Description", fontname="helv", fontsize=9)
    y += 11
    for date in ("2026-02-23", "2026-02-25", "2026-02-27"):
        page.insert_text((40, y), "Waste/Recycling Overage 03/20", fontname="helv", fontsize=9)
        right(460, "1.0000")
        right(590, "$49.38")
        y += 11
        page.insert_text((40, y), f"Extra Yardage From {date}", fontname="helv", fontsize=9)
        y += 11
    page.insert_text((40, y), "Recycling Service 04/01-04/30", fontname="helv", fontsize=9)
    right(460, "632.0000")
    right(534, "$9.06")
    right(590, "$5,725.92")
    info = {"segs": collect_segments(page), "boxes": [], "fills": page_fills(page), "ruled": []}
    ask = read_mod.ask_table_meaning
    # the wrong layout, with the wrapped lines right (R3, R5, R7); headerRows 0 is what
    # the prompt asks for with a field list: the rules' header must stand then
    for header in (1, 0):
        read_mod.ask_table_meaning = lambda p, g, r, m=None: ({"titleRows": 0, "headerRows": header, "layout": "key-value",
                                                       "continuationRows": [3, 5, 7], "groupRows": []}, None)
        try:
            ctx = {"wm": {}, "run": None, "settings": Settings(table_llm="always"), "page": lambda n: info,
                   "llm_down": False}
            t = read_table(page, 1, pymupdf.Rect(36, 68, 596, y + 4), ctx)
        finally:
            read_mod.ask_table_meaning = ask
        assert t["layout"]["layout"] == "grid" and t["llm"].get("corrected"), t["llm"]
        assert t["columns"] == ["Description", "Quantity", "Unit Price", "Amount"], t["columns"]
        assert t["rows"][0] == ["Waste/Recycling Overage 03/20 Extra Yardage From 2026-02-23", "1.0000", "", "$49.38"]
        assert t["rows"][-1] == ["Recycling Service 04/01-04/30", "632.0000", "$9.06", "$5,725.92"], t["rows"]
    # a "title row" that holds the column names: the answer is refused, the rules' header stands
    read_mod.ask_table_meaning = lambda p, g, r, m=None: ({"titleRows": 1, "headerRows": 1, "layout": "grid",
                                                   "continuationRows": [], "groupRows": []}, None)
    try:
        t = read_table(page, 1, pymupdf.Rect(36, 68, 596, y + 4), ctx)
    finally:
        read_mod.ask_table_meaning = ask
    assert t["llm"]["status"] == "rejected" and "title row" in t["llm"]["reasons"][0], t["llm"]
    assert t["columns"] == ["Description", "Quantity", "Unit Price", "Amount"], t["columns"]


def payslip_page():
    """A made-up payslip laid out like a real one: one ruled box cut by full-width rules into a
    title, a 4-column "label : value" block, Earnings and Deductions side by side under one
    middle line (header, rows, totals) and a net pay block. Returns (doc, page, box)."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)

    def put(x, y, s, right=False):
        page.insert_text((x - pymupdf.get_text_length(s, fontname="helv", fontsize=8) if right else x, y), s,
                         fontname="helv", fontsize=8)

    def rule(y, x0=42, x1=570):
        page.draw_line((x0, y), (x1, y), width=0.6)
    page.draw_rect(pymupdf.Rect(42, 10, 570, 330), width=1.2)
    put(250, 24, "Example Widgets Private Limited")
    put(230, 40, "Pay Slip for the Month of March 2031")
    rule(50)
    fields = [("EMP CODE", "A-1042", "Employee Name", "Jane Q Sample"), ("DOJ", "01/02/2029", "Designation", "Analyst"),
              ("Bank name", "First Test Bank", "Account no", "000123456789"), ("PAID DAYS", "31.00", "LOP DAYS", "0.00")]
    y = 62
    for a, av, b, bv in fields:
        put(45, y, a), put(160, y, f": {av}"), put(308, y, b), put(420, y, f": {bv}")
        y += 13
    rule(112)
    put(45, 124, "EARNINGS"), put(224, 124, "ACTUAL", True), put(303, 124, "EARNED", True)
    put(308, 124, "DEDUCTION"), put(567, 124, "AMOUNT", True)
    rule(130)
    page.draw_line((306, 112), (306, 290), width=0.6)
    earn = [("Basic Pay", "50,000.00", "50,000.00"), ("House Rent Allowance", "20,000.00", "20,000.00"),
            ("Special Allowance", "7,500.00", "7,500.00"), ("Travel Allowance", "0.00", "1,250.00")]
    ded = [("Income Tax", "6,100.00"), ("Provident Fund", "1,800.00"), ("Profession Tax", "200.00")]
    for k, (name, actual, earned) in enumerate(earn):
        put(45, 142 + 13 * k, name), put(224, 142 + 13 * k, actual, True), put(303, 142 + 13 * k, earned, True)
    for k, (name, amount) in enumerate(ded):
        put(308, 142 + 13 * k, name), put(567, 142 + 13 * k, amount, True)
    rule(270)
    put(45, 282, "GROSS EARNINGS"), put(224, 282, "77,500.00", True), put(303, 282, "78,750.00", True)
    put(308, 282, "GROSS DEDUCTION"), put(567, 282, "8,100.00", True)
    rule(290)
    put(45, 304, "NET PAY"), put(90, 304, ": 70,650.00")
    put(45, 318, "IN WORDS"), put(90, 318, ": Seventy Thousand Six Hundred Fifty Only")
    return doc, page, pymupdf.Rect(39, 7, 573, 333)


def test_payslip_form():
    """A payslip is a form, not one table: a field block, an Earnings table with its 3 columns, a
    Deductions table with its 2, and the net pay fields - no Group column, no merged columns."""
    from pdf_extract.tables.form import read_form

    doc, page, box = payslip_page()
    info = {"segs": collect_segments(page), "boxes": [], "fills": page_fills(page), "ruled": []}
    ctx = {"wm": None, "run": None, "settings": None, "page": lambda n: info, "llm_down": False}
    t = read_form(page, 1, box, ctx)
    assert t is not None and len(t) == 4, t
    head, earn, ded, net = t
    assert head["title"] == "Example Widgets Private Limited Pay Slip for the Month of March 2031", head["title"]
    assert head["layout"]["layout"] == "key-value" and head["columns"] == ["Field", "Value"]
    assert head["fields"]["EMP CODE"] == "A-1042" and head["fields"]["Employee Name"] == "Jane Q Sample"
    assert head["fields"]["LOP DAYS"] == "0.00" and len(head["fields"]) == 8, head["fields"]
    assert earn["columns"] == ["EARNINGS", "ACTUAL", "EARNED"], earn["columns"]
    assert earn["rows"][0] == ["Basic Pay", "50,000.00", "50,000.00"], earn["rows"]
    assert earn["rows"][-1] == ["GROSS EARNINGS", "77,500.00", "78,750.00"], earn["rows"]
    assert len(earn["rows"]) == 5 and earn["layout"]["layout"] == "grid"
    assert ded["columns"] == ["DEDUCTION", "AMOUNT"] and ded["rows"][-1] == ["GROSS DEDUCTION", "8,100.00"], ded
    assert len(ded["rows"]) == 4 and ded["layout"]["layout"] == "grid"
    assert net["fields"] == {"NET PAY": "70,650.00", "IN WORDS": "Seventy Thousand Six Hundred Fifty Only"}
    # an ordinary ruled table is not a form
    with pymupdf.open(PDF) as pdf:
        p = pdf[0]
        segs = collect_segments(p)
        info2 = {"segs": segs, "boxes": [], "fills": page_fills(p)}
        ctx2 = {"wm": None, "run": None, "settings": None, "page": lambda n: info2, "llm_down": False}
        for h, v in [c for c in _components(segs["h"], segs["v"]) if len(c[0]) >= 2 and len(c[1]) >= 2]:
            rb = pymupdf.Rect(min(x for x, *_ in v), min(y for y, *_ in h), max(x for x, *_ in v), max(y for y, *_ in h))
            assert read_form(p, 1, rb + (-1, -1, 1, 1), ctx2) is None


def test_cut_line_not_header():
    """A '--- Cut --- Cut Here ---' line right above a table (a rule through its
    middle) is a separator, not a header row taken in from above."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=300)
    for x, s in ((80, "Cut"), (300, "Cut"), (500, "Cut Here")):
        page.insert_text((x, 100), s)
    for a, b in ((20, 70), (110, 290), (330, 490)):
        page.draw_line((a, 97), (b, 97), dashes="[5 3] 0")
    for i, y in enumerate((120, 135)):
        for x, s in ((40, f"A{i}"), (250, f"B{i}"), (450, f"C{i}")):
            page.insert_text((x, y), s)
    box = pymupdf.Rect(30, 108, 560, 140)
    assert include_header_above(page, box, None)[1] == 1        # without the rule: taken in
    assert include_header_above(page, box, None, None, collect_segments(page)["h"])[1] == 0


if __name__ == "__main__":
    test_cut_json()
    test_llm_cache()
    test_vision_skip()
    test_watermark_residue()
    test_llm_budget()
    test_vector_charts()
    test_embedded_page()
    test_tables()
    test_table_chunks()
    test_text_chunks()
    test_caption_split_across_pages()
    test_continuation_needs_same_caption()
    test_invoice_lines_not_field_list()
    test_payslip_form()
    test_cut_line_not_header()
    print("all checks passed")
