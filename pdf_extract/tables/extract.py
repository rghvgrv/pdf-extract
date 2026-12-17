"""Every table of the PDF."""
import json
import re

import pymupdf
from docling_core.types.doc import DocItemLabel, PictureItem, TableItem

from pdf_extract.config import MERGE_MULTIPAGE_TABLES, TABLE_REGION_MARGIN
from pdf_extract.runlog import plural
from pdf_extract.text import normalize_text
from pdf_extract.geometry import item_rect, overlap_share, walk
from pdf_extract.cleanup import CAPTION_START_RE
from pdf_extract.tables.lines import _components, collect_segments, page_fills
from pdf_extract.tables.read import read_table
from pdf_extract.tables.form import read_form
from pdf_extract.tables.output import clean_table, docling_table, table_to_markdown
from pdf_extract.tables.merge import continues_on, merge_tables, page_part
from pdf_extract.tables.recover import (include_header_above, side_by_side, table_footnotes, text_tables)


def texts_in(doc, page_no, rect):
    """Docling's text items on the page whose centre lies in rect (not pictures, not tables)."""
    out = []
    for it, _ in walk(doc, traverse_pictures=False):
        p, r = item_rect(it, doc)
        if p == page_no and r is not None and not isinstance(it, (PictureItem, TableItem)) \
                and rect.contains(pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)):
            out.append(it)
    return out


def extract_tables(pdf, doc, docling_items, follows, wm, run, settings=None, scanned=()):
    """Every table: Docling's tables read through the layers, ruled tables
    Docling missed added, tables running over a page break merged. Returns
    (tables, markdown replacements [(Docling's markdown, ours, which table)])."""
    cache = {}

    def page_info(n):
        if n not in cache:
            p = pdf[n - 1]
            segs = collect_segments(p)
            cache[n] = {"segs": segs, "fills": page_fills(p),
                        "ruled": [c for c in _components(segs["h"], segs["v"])
                                  if len(c[0]) >= 2 and len(c[1]) >= 2]}
        return cache[n]

    ctx = {"wm": wm, "run": run, "settings": settings, "page": page_info, "llm_down": False}
    pieces, replacements, covered = [], [], {}

    def ruled_box(comp):
        h, v = comp
        return pymupdf.Rect(min(x for x, *_ in v), min(y for y, *_ in h),
                            max(x for x, *_ in v), max(y for y, *_ in h))

    for number, item in run.each(docling_items, "tables"):
        page_no, rect = item_rect(item, doc)
        try:
            try:
                d_cols, d_rows = docling_table(item, doc)
            except Exception:
                d_cols, d_rows = [], []
            if not d_cols and not d_rows:           # no grid: Docling's other export
                df = item.export_to_dataframe(doc=doc)
                d_cols, d_rows = list(df.columns), df.values.tolist()
            d_cols, d_rows = clean_table(d_cols, d_rows)
        except Exception as ex:
            run.error(f"table {number} (page {page_no}): Docling export failed: {ex}")
            d_cols, d_rows = [], []
        t = form = None
        title_kept = False
        if rect is not None and page_no and 1 <= page_no <= len(pdf):
            page = pdf[page_no - 1]
            m = TABLE_REGION_MARGIN
            box = pymupdf.Rect(rect.x0 - m, rect.y0 - m, rect.x1 + m, rect.y1 + m)
            # Docling's box can cut a ruled table short: take the whole ruled area
            for comp in page_info(page_no)["ruled"]:
                rb = ruled_box(comp)
                if overlap_share(rb, box) >= 0.5 and rb.get_area() <= 4 * max(box.get_area(), 1.0):
                    box |= rb + (-1, -1, 1, 1)
            box, header_lines = include_header_above(page, box, wm, page_info(page_no)["fills"])
            covered.setdefault(page_no, []).append(box)
            try:
                form = read_form(page, page_no, box, ctx)       # a payslip: field blocks and tables
                if form:
                    found = [(pymupdf.Rect(x["grid"]["bbox"]), x) for x in form]
                    # Docling's own reading of the form's sections (field blocks it read as text
                    # beside its table) goes: the sections replace it
                    gone = {id(it): it for x in form for it in texts_in(doc, page_no, pymupdf.Rect(x["grid"]["bbox"]))}
                    if gone:
                        doc.delete_items(node_items=list(gone.values()))
                    title_kept = bool(texts_in(doc, page_no, box))     # the form's name, still as text
                else:
                    boxes = side_by_side(page, box, wm, page_info(page_no)["fills"],
                                         page_info(page_no)["segs"]["h"])
                    found = [(b, read_table(page, page_no, b, ctx)) for b in boxes]
                beside = [(b, x) for b, x in found[1:] if x is not None]   # a table next to the first
                t = found[0][1] if found[0][1] is not None else (beside.pop(0)[1] if beside else None)
                if t is not None and header_lines:
                    t["layout"]["evidence"].insert(0, f"{plural(header_lines, 'line')} right above Docling's "
                                                      "box taken in (header row)")
            except Exception as ex:
                run.error(f"table {number} (page {page_no}): could not be read from the PDF: {ex}")
                beside = []
        else:
            beside = []
        if t is not None:
            t.update(source="pdf", note="")
            if (d_cols, d_rows) != (t["columns"], t["rows"]) or beside:
                try:
                    # Docling's table markdown starts with the caption: keep it
                    cap = item.caption_text(doc) or ""
                    if t["title"] and t["title"] not in cap and not title_kept:   # a title row read off the table
                        cap = (cap + "\n\n" if cap else "") + t["title"]
                    replacements.append((item.export_to_markdown(doc=doc),
                                         (cap + "\n\n" if cap else "")
                                         + "\n\n".join(table_to_markdown(x["columns"], x["rows"])
                                                       + "".join("\n\n" + n for n in x["notes"])
                                                       for x in [t] + [x for _, x in beside])
                                         # Docling's table footnotes: left out of its table markdown
                                         + "".join("\n\n" + f.resolve(doc).text for f in item.footnotes),
                                         f"Docling's table {number} (page {page_no})"))
                except Exception:
                    pass
        elif d_cols:
            t = {"columns": d_cols, "rows": d_rows, "title": "", "fields": None,
                 "layout": {"layout": "grid", "titleRows": 0, "headerRows": 1, "evidence": []},
                 "method": "Docling's own reading", "grid": {}, "confidence": "low",
                 "flags": ["no grid could be built from the PDF's words and lines - Docling's reading kept"],
                 "llm": {"status": "not needed"}, "source": "docling", "note": "", "continues": False, "colX": [],
                 "spans": None, "gridHeaderRows": None}
        if t is None:
            continue
        try:
            caption = item.caption_text(doc) or ""
        except Exception:
            caption = ""
        if not caption and rect is not None:
            # "Table 27: ..." read as a heading or text right above the table
            above = [(rect.y0 - r.y1, tx.text) for tx in doc.texts
                     if re.match(r"(?:table|tab\.)\s*\d+", tx.text or "", re.I)
                     for p, r in [item_rect(tx, doc)] if p == page_no and r is not None
                     and -2 <= rect.y0 - r.y1 <= 40]
            caption = min(above)[1] if above else ""
        if caption and rect is not None:
            # a caption's second line Docling read as a heading of its own
            # ("Table 19: Human Development Index (HDI)" / "trends, 1980 to 2010 ...")
            for tx in doc.texts:
                p, r = item_rect(tx, doc)
                text = (tx.text or "").strip()
                if p == page_no and r is not None and -2 <= rect.y0 - r.y1 <= 25 and r.x0 < rect.x1 \
                        and text and len(text) <= 200 and text not in caption and not CAPTION_START_RE.match(text):
                    caption += " " + text
        t.update(page=page_no, pageEnd=item.prov[-1].page_no if item.prov else page_no,
                 top=(t["grid"]["bbox"][1] if form else rect.y0) if rect is not None else 0, caption=caption or t["title"],
                 mergedParts=1, itemId=id(item),
                 followsId=id(follows[id(item)]) if follows.get(id(item)) else None)
        pieces.append(t)
        for b, x in beside:
            x.update(source="pdf", note="a section of the same form" if form else
                     "a separate table beside the one before, in the same Docling box",
                     page=page_no, pageEnd=page_no, top=b.y0 + 0.01, caption=t["caption"], mergedParts=1,
                     itemId=None, followsId=None)
            pieces.append(x)

    # ruled tables Docling missed (often drawn over a background image)
    for page_no in range(1, len(pdf) + 1):
        page = pdf[page_no - 1]
        page_area = page.rect.get_area()
        for comp in page_info(page_no)["ruled"]:
            rb = ruled_box(comp)
            if rb.width < 20 or rb.height < 10 or rb.get_area() > 0.7 * page_area:
                continue                       # a rule or a page frame, not a table
            if any(overlap_share(rb, c) >= 0.3 for c in covered.get(page_no, [])):
                continue
            try:
                t = read_table(page, page_no, rb + (-1, -1, 1, 1), ctx)
            except Exception as ex:
                run.warn(f"page {page_no}: ruled area could not be read: {ex}")
                continue
            if t is None:
                continue
            covered.setdefault(page_no, []).append(rb)
            t.update(source="pdf-recovered", note="missed by Docling, found from its lines", page=page_no,
                     pageEnd=page_no, top=rb.y0, caption=t["title"], mergedParts=1, itemId=None, followsId=None)
            pieces.append(t)

    # tables without a full grid Docling read as text or as a picture: the
    # table is put where its first piece of text was, the text taken out
    marker = 0
    for page_no in range(1, len(pdf) + 1):
        if page_no in scanned:
            continue
        page = pdf[page_no - 1]
        for rb in text_tables(page, wm, page_info(page_no)["fills"], covered.get(page_no, [])):
            if any(overlap_share(rb, c) >= 0.3 for c in covered.get(page_no, [])):
                continue
            try:
                t = read_table(page, page_no, rb, ctx)
            except Exception as ex:
                run.warn(f"page {page_no}: table-like text could not be read: {ex}")
                continue
            if t is None or len(t["columns"]) < 3 or len(t["rows"]) < 2:
                continue
            inside, picture = [], None
            for item, _ in walk(doc):
                p, r = item_rect(item, doc)
                if p != page_no or r is None:
                    continue
                if isinstance(item, PictureItem) and overlap_share(r, rb) >= 0.8:
                    picture = picture or item
                elif not isinstance(item, (PictureItem, TableItem)) and rb.contains(
                        pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)):
                    inside.append(item)
            sibling = inside[0] if inside else picture
            if sibling is None:
                continue
            marker += 1
            key = f"RECOVEREDTABLE{marker}X"
            doc.insert_text(sibling=sibling, label=DocItemLabel.TEXT, text=key, after=sibling is picture,
                            prov=sibling.prov[0] if sibling.prov else None)
            if inside:
                doc.delete_items(node_items=inside)
            covered.setdefault(page_no, []).append(rb)
            replacements.append((key, (t["title"] + "\n\n" if t["title"] else "")
                                 + table_to_markdown(t["columns"], t["rows"])
                                 + "".join("\n\n" + n for n in t["notes"]),
                                 f"the table read from text on page {page_no}"))
            t.update(source="pdf-text", note="laid out as a table but not read as one by Docling", page=page_no,
                     pageEnd=page_no, top=rb.y0, caption=t["title"], mergedParts=1, itemId=None, followsId=None)
            pieces.append(t)

    for t in pieces:
        bbox = t["grid"].get("bbox")
        t["footnotes"] = t.pop("notes", []) + \
            (table_footnotes(pdf[t["page"] - 1], bbox, wm, page_info(t["page"])["fills"]) if bbox else [])
        t["parts"] = [page_part(t)]
    pieces.sort(key=lambda t: (t["page"] or 0, t["top"]))
    tables = []
    for piece in pieces:
        prev = tables[-1] if tables else None
        if MERGE_MULTIPAGE_TABLES and prev and prev["pageEnd"] and piece["page"] == prev["pageEnd"] + 1 \
                and continues_on(prev, piece):
            if merge_tables(prev, piece):
                continue
            run.warn(f"the table on page {piece['page']} seems to continue the one on page "
                     f"{prev['page']} but has a different number of columns - kept apart")
        tables.append(piece)

    unique, seen = [], {}
    for t in tables:
        # the same table printed again; under another caption it is a table of its own
        key = json.dumps([normalize_text(t["caption"] or ""), [normalize_text(c) for c in t["columns"]],
                          [[normalize_text(c) for c in r] for r in t["rows"]]])
        if key in seen:
            seen[key].setdefault("alsoOnPages", []).append(t["page"])
            continue
        seen[key] = t
        unique.append(t)
    return unique, replacements
