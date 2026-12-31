"""Every table of the PDF."""
import json
import re
from collections import Counter

import pymupdf
from docling_core.types.doc import BoundingBox, CoordOrigin, DocItemLabel, PictureItem, ProvenanceItem, TableItem

from pdf_extract.config import MERGE_MULTIPAGE_TABLES, PAGE_BAND_SHARE, TABLE_REGION_MARGIN
from pdf_extract.runlog import plural
from pdf_extract.text import fix_spacing, normalize_text, tokenize
from pdf_extract.geometry import item_rect, overlap_share, walk
from pdf_extract.cleanup import AMOUNT_RE, CAPTION_START_RE
from pdf_extract.watermarks import region_text
from pdf_extract.figures import is_figure, is_table_picture
from pdf_extract.checkboxes import check_boxes, page_lines
from pdf_extract.tables.lines import CONTINUATION_RE, CONTINUED_RE, PAGE_WORDS, _components, page_fills
from pdf_extract.tables.read import read_table
from pdf_extract.tables.form import boxed_fields, fill_in_fields, read_form
from pdf_extract.tables.meaning import stacked_number_cells
from pdf_extract.tables.output import clean_table, docling_table, table_to_markdown
from pdf_extract.tables.merge import continues_on, may_continue, merge_tables, page_part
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


def keep_outside(doc, pdf, items, taken, wm, first=None):
    """Before Docling's text items [(item, rect of the table it was read into)] are deleted: an
    item can reach past the table (a paragraph run together with it, or going on in another
    column or page). Its words outside the areas `taken` by tables become text of their own,
    before or after the item. first: the item the table goes in front of - text above the table
    goes before that one."""
    for it, rb in items:
        last = it
        for k in range(len(it.prov)):
            n, r = item_rect(it, doc, k)
            if r is None or not 1 <= n <= len(pdf):
                continue
            # above, beside and below the table; a further box of the item as a whole
            parts = [(r, True)] if k else [(pymupdf.Rect(r.x0, r.y0, r.x1, min(r.y1, rb.y0)), False),
                                           (pymupdf.Rect(r.x0, max(r.y0, rb.y0), r.x1, min(r.y1, rb.y1)), True),
                                           (pymupdf.Rect(r.x0, max(r.y0, rb.y1), r.x1, r.y1), True)]
            for box, after in parts:
                if box.is_empty:
                    continue
                text = fix_spacing(" ".join(region_text(
                    pdf[n - 1], box, wm, taken if n == it.prov[0].page_no else ()).split()))
                if not re.search(r"[^\W_]", text):
                    continue
                new = doc.insert_text(sibling=last if after else first or it, label=DocItemLabel.TEXT, text=text, after=after,
                                      prov=ProvenanceItem(page_no=n, charspan=(0, len(text)), bbox=BoundingBox(
                                          l=box.x0, t=box.y0, r=box.x1, b=box.y1, coord_origin=CoordOrigin.TOPLEFT)))
                last = new if after else last


def text_between(doc, pdf, prev, nxt):
    """The body text below prev (the last table on its page) and above nxt (the first on the
    next page). Not counted: captions, footnotes, prev's own notes, "Continued" lines, what
    is printed on both pages (a repeated title or letterhead, a line in the foot of every
    page whose amounts differ), and what a table's page break brings with it in any language:
    a short label with an amount (carried forward, page total) or a few words ("Please turn
    over") at the foot of the page, a short label with an amount of the page before above the
    table. A label with a number of its own ("Invoice 1002", "2. Orders") is text."""
    def body(t, above):
        """[(text, item)] of the page, and of its part above / below the table."""
        page = pdf[t["page"] - 1].rect
        box = t["grid"].get("bbox") or t.get("box")
        foot = page.y1 - PAGE_BAND_SHARE * page.height
        part = page if box is None else pymupdf.Rect(page.x0, page.y0, page.x1, box[1]) if above else \
            pymupdf.Rect(page.x0, box[3], page.x1, page.y1)

        def items(rect):
            return [(AMOUNT_RE.sub("#", text) if item_rect(it, doc)[1].y0 >= foot else text, it)
                    for it in texts_in(doc, t["page"], rect) for text in [normalize_text(getattr(it, "text", ""))]]
        return items(page), items(part) if box is not None else []
    (on_prev, below), (on_next, above) = body(prev, False), body(nxt, True)
    both = {text for text, _ in on_prev} & {text for text, _ in on_next}
    notes = [tokenize(n) for n in prev.get("footnotes", [])]
    notes_text = f" {' '.join(w for n in notes for w in n)} "
    before = normalize_text(pdf[prev["page"] - 1].get_text())
    caption = normalize_text(prev.get("caption") or "")

    def in_notes(text):
        words = tokenize(text)      # one note, or a piece long enough not to be there by chance
        return words in notes or (len(words) >= 4 and f" {' '.join(words)} " in notes_text)

    def page_break_line(text, it, is_below):
        page = pdf[(prev if is_below else nxt)["page"] - 1].rect
        if it.label == DocItemLabel.SECTION_HEADER or \
                (is_below and item_rect(it, doc)[1].y1 < page.y1 - 0.15 * page.height):     # the page goes on empty
            return False
        label = re.sub(rf"\b(?:{PAGE_WORDS})\s*\d+", "", AMOUNT_RE.sub("#", text))
        words = re.findall(r"[^\W\d_]+", label)
        if len(words) > 4 or re.search(r"\d", label):
            return False
        if re.search(r"#\W*(?:[^\W\d_]{1,3}\W*)?$", label):
            return is_below or all(re.search(rf"(?<![\d.,]){re.escape(a)}(?!\d)", before)
                                   for a in AMOUNT_RE.findall(text))
        return is_below and len(text) <= 40 and not re.search(r"[.!?。]$|\s[^\W\d_]$", text)     # "Part B"
    return [it.text for is_below, part in ((True, below), (False, above)) for text, it in part
            if re.search(r"[^\W_]", text) and text not in both
            and it.label not in (DocItemLabel.CAPTION, DocItemLabel.FOOTNOTE)
            and not re.match(r"(?:table|tab\.)\s*\d+", text)            # a caption: continues_on compares it
            and not CONTINUED_RE.match(text) and not CONTINUATION_RE.search(text)
            and text != caption and not page_break_line(text, it, is_below)
            and not (it.label != DocItemLabel.SECTION_HEADER and is_below and in_notes(text))]


def extract_tables(pdf, doc, docling_items, follows, wm, run, settings=None, scanned=(), scans=None):
    """Every table: Docling's tables read through the layers, ruled tables
    Docling missed added, tables running over a page break merged. Returns
    (tables, markdown replacements [(Docling's markdown, ours, which table)])."""
    cache = {}

    def page_info(n):
        if n not in cache:
            p = pdf[n - 1]
            if n in scanned and scans:
                boxes, _, segs = scans[n]         # seen in the image: the page itself has no drawing
            else:
                boxes = [] if n in scanned else check_boxes(p)
                segs = page_lines(p, boxes)
            cache[n] = {"segs": segs, "boxes": boxes, "fills": page_fills(p),
                        "ruled": [c for c in _components(segs["h"], segs["v"])
                                  if len(c[0]) >= 2 and len(c[1]) >= 2]}
        return cache[n]

    ctx = {"wm": wm, "run": run, "settings": settings, "page": page_info, "llm_down": False}
    pieces, replacements, covered = [], [], {}
    replaced = {}                       # Docling item id or table id -> its entry in replacements

    figures = {}                        # page -> charts and diagrams: their boxes and labels are no tables
    table_pictures = {}                 # page -> pictures of a table
    for item, _ in walk(doc):
        if isinstance(item, PictureItem):
            n, r = item_rect(item, doc)
            if r is not None and is_figure(item, doc):
                figures.setdefault(n, []).append(r + (-2, -2, 2, 2))
            elif r is not None and is_table_picture(item):
                table_pictures.setdefault(n, []).append(r + (-4, -4, 4, 4))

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
            frames = []
            for comp in page_info(page_no)["ruled"]:
                rb = ruled_box(comp)
                if overlap_share(rb, box) >= 0.5 and rb.get_area() <= 4 * max(box.get_area(), 1.0):
                    box |= rb + (-1, -1, 1, 1)
                    frames.append(rb)
            box, header_lines = include_header_above(page, box, wm, page_info(page_no)["fills"],
                                                     page_info(page_no)["segs"]["h"])
            covered.setdefault(page_no, []).append(box)
            try:
                form = read_form(page, page_no, box, ctx)       # a payslip: field blocks and tables
                if form:
                    found = [(pymupdf.Rect(x["grid"]["bbox"]), x) for x in form]
                    # Docling's own reading of the form's sections (field blocks it read as text
                    # beside its table) goes: the sections replace it
                    gone = {id(it): (it, b) for b, _ in found for it in texts_in(doc, page_no, b)}
                    if gone:
                        keep_outside(doc, pdf, gone.values(), [b for b, _ in found], wm)
                        doc.delete_items(node_items=[it for it, _ in gone.values()])
                    title_kept = bool(texts_in(doc, page_no, box))     # the form's name, still as text
                else:
                    boxes = side_by_side(page, box, wm, page_info(page_no)["fills"],
                                         page_info(page_no)["segs"]["h"])
                    found = [(b, read_table(page, page_no, b, ctx)) for b in boxes]
                beside = [(b, x) for b, x in found[1:] if x is not None]   # a table next to the first
                t = found[0][1] if found[0][1] is not None else (beside.pop(0)[1] if beside else None)
                if t is not None and not form and frames:
                    # Docling's text in the part of the frame its box left out: read into the table now
                    own = {id(it) for it in texts_in(doc, page_no, rect + (-m, -m, m, m))}
                    gone = {id(it): (it, rb) for rb in frames for it in texts_in(doc, page_no, rb + (-1, -1, 1, 1))
                            if id(it) not in own}
                    if gone:
                        keep_outside(doc, pdf, gone.values(), [box], wm)
                        doc.delete_items(node_items=[it for it, _ in gone.values()])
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
                    replaced[id(item)] = len(replacements)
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
                 "spans": None, "gridHeaderRows": None, "box": rect}
        if t is None:
            continue
        try:
            caption = item.caption_text(doc) or ""
        except Exception:
            caption = ""
        if (not caption or re.match(r"fig", caption, re.I)) and rect is not None:
            # "Table 27: ..." read as a heading or text right above the table, or right under it
            # (a figure's caption between the two can end up as the table's)
            near = [(gap, tx.text) for tx in doc.texts
                    if re.match(r"(?:table|tab\.)\s*\d+\s*[.:–—-]" if caption else r"(?:table|tab\.)\s*\d+",
                                tx.text or "", re.I)
                    for p, r in [item_rect(tx, doc)] if p == page_no and r is not None
                    for gap in [rect.y0 - r.y1] + ([r.y0 - rect.y1] if caption and r.x0 < rect.x1 and r.x1 > rect.x0
                                                   else [])
                    if -2 <= gap <= 40]
            caption = min(near)[1] if near else caption
        if caption and rect is not None:
            # a caption's second line Docling read as a heading of its own
            # ("Table 19: Human Development Index (HDI)" / "trends, 1980 to 2010 ...")
            for tx in doc.texts:
                p, r = item_rect(tx, doc)
                text = (tx.text or "").strip()
                if p == page_no and r is not None and -2 <= rect.y0 - r.y1 <= 25 and r.x0 < rect.x1 and r.x1 > rect.x0 \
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
                     page=page_no, pageEnd=page_no, top=max(b.y0, t["top"]) + 0.01, caption=t["caption"], mergedParts=1,
                     itemId=None, followsId=None)
            pieces.append(x)

    # tables Docling read as text or as a picture: the table is put where
    # its first piece of text was, the text taken out
    marker = 0

    def place(t, rb, page_no, note, what, source="pdf-text"):
        """t takes the place of Docling's text items inside rb (or of a picture over rb)."""
        nonlocal marker
        inside, picture, across = [], None, []
        need = Counter(tokenize(" ".join(c for r in t["rows"] for c in r)))
        for item, _ in walk(doc):
            p, r = item_rect(item, doc)
            if p != page_no or r is None:
                continue
            if isinstance(item, PictureItem) and overlap_share(r, rb) >= 0.8:
                picture = picture or item
            elif not isinstance(item, (PictureItem, TableItem)) and rb.contains(
                    pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)):
                inside.append(item)
            elif not isinstance(item, (PictureItem, TableItem)) and r.intersects(rb) and not need - Counter(tokenize(getattr(item, "text", ""))):
                across.append(item)
        if not inside and picture is None:      # two columns read as one text: its centre is in neither
            inside = across[:1]
        sibling = inside[0] if inside else picture
        if sibling is None and source != "pdf-recovered":
            return
        covered.setdefault(page_no, []).append(rb)
        t.update(source=source, note=note, page=page_no,
                 pageEnd=page_no, top=rb.y0, caption=t["title"], mergedParts=1, itemId=None, followsId=None)
        pieces.append(t)
        if sibling is None:                 # its lines are drawn: a table, wherever its text went
            return
        keep_outside(doc, pdf, [(it, rb) for it in inside], covered[page_no], wm, first=sibling)
        marker += 1
        key = f"RECOVEREDTABLE{marker}X"
        doc.insert_text(sibling=sibling, label=DocItemLabel.TEXT, text=key, after=sibling is picture,
                        prov=sibling.prov[0] if sibling.prov else None)
        if inside:
            doc.delete_items(node_items=inside)
        replaced[id(t)] = len(replacements)
        replacements.append((key, (t["title"] + "\n\n" if t["title"] else "")
                             + table_to_markdown(t["columns"], t["rows"])
                             + "".join("\n\n" + n for n in t["notes"]), what))

    def boxed(page_no):
        info = page_info(page_no)
        return [] if page_no in scanned else boxed_fields(
            pdf[page_no - 1], wm, info["fills"], info["segs"], covered.get(page_no, []) + figures.get(page_no, []), info["boxes"])

    # ruled tables Docling missed (often drawn over a background image)
    for page_no in range(1, len(pdf) + 1):
        page = pdf[page_no - 1]
        page_area = page.rect.get_area()
        forms = [b for b, _ in boxed(page_no)]
        for comp in page_info(page_no)["ruled"]:
            rb = ruled_box(comp)
            if rb.width < 20 or rb.height < 10 or rb.get_area() > 0.7 * page_area:
                continue                       # a rule or a page frame, not a table
            if len(comp[0]) == len(comp[1]) == 2 and any(rb.contains(b) for b in forms):
                continue                       # a border around a form's boxes: its fields are read below
            if len(comp[1]) == 2 and any(len(v) == 2 and abs(o.x0 - rb.x0) <= 1 and abs(o.x1 - rb.x1) <= 1
                                         and 0 < o.y0 - rb.y1 <= 1.5 * o.height
                                         for h, v in page_info(page_no)["ruled"] for o in [ruled_box((h, v))]):
                continue                       # the first stripes of a striped table: read whole, below
            if any(overlap_share(rb, c) >= 0.3 for c in covered.get(page_no, []) + figures.get(page_no, [])):
                continue
            try:
                t = read_table(page, page_no, rb + (-1, -1, 1, 1), ctx)
            except Exception as ex:
                run.warn(f"page {page_no}: ruled area could not be read: {ex}")
                continue
            if t is None:
                continue
            place(t, rb, page_no, "missed by Docling, found from its lines", f"the ruled table on page {page_no}",
                  "pdf-recovered")

    for page_no in range(1, len(pdf) + 1):
        # a scan's words are OCR: only where Docling took a table for a picture
        if page_no in scanned and page_no not in table_pictures:
            continue
        page = pdf[page_no - 1]
        info = page_info(page_no)
        for rb, t in [] if page_no in scanned else fill_in_fields(
                page, wm, info["fills"], info["segs"]["h"], covered.get(page_no, []) + figures.get(page_no, []),
                info["boxes"]):
            place(t, rb, page_no, "a fill-in form's fields", f"the fill-in fields on page {page_no}")
        for rb, t in boxed(page_no):
            place(t, rb, page_no, "a form's boxed fields", f"the boxed fields on page {page_no}")
        for rb in text_tables(page, wm, page_info(page_no)["fills"], covered.get(page_no, []),
                              figures.get(page_no, [])):
            if any(overlap_share(rb, c) >= 0.3 for c in covered.get(page_no, [])) or \
                    page_no in scanned and not any(c.contains(rb) for c in table_pictures[page_no]):
                continue
            try:
                t = read_table(page, page_no, rb, ctx)
            except Exception as ex:
                run.warn(f"page {page_no}: table-like text could not be read: {ex}")
                continue
            if t is None or len(t["columns"]) < 3 or len(t["rows"]) < 2:
                continue
            place(t, rb, page_no, "laid out as a table but not read as one by Docling",
                  f"the table read from text on page {page_no}")

    for t in pieces:
        bbox = t["grid"].get("bbox")
        t["footnotes"] = t.pop("notes", []) + \
            (table_footnotes(pdf[t["page"] - 1], bbox, wm, page_info(t["page"])["fills"]) if bbox else [])
        t["parts"] = [page_part(t)]
    pieces.sort(key=lambda t: (t["page"] or 0, t["top"]))

    def n_cols(t):                      # without the Group column added for group headings
        return len(t["columns"]) - (t["columns"][:1] == ["Group"])

    def read_on(prev, piece):
        """piece read again with prev's columns, if it is at the top of its page (no text
        above it); None if that does not give prev's columns."""
        page = pdf[piece["page"] - 1]
        bbox = piece["grid"].get("bbox")
        if not bbox or texts_in(doc, piece["page"], pymupdf.Rect(page.rect.x0, page.rect.y0, page.rect.x1, bbox[1])):
            return None
        xs = prev["colX"]
        box = pymupdf.Rect(min(bbox[0], xs[0]) - 1, bbox[1] - 1, bbox[2] + 1, bbox[3] + 1)
        try:
            again = read_table(page, piece["page"], box, ctx, cols=xs)
        except Exception:
            return None
        if again is None or n_cols(again) != n_cols(prev):
            return None
        keep = ("source", "note", "page", "pageEnd", "top", "caption", "mergedParts", "itemId", "followsId")
        again.update({k: piece[k] for k in keep})
        again["footnotes"] = again.pop("notes", []) + piece["footnotes"]
        again["parts"] = [page_part(again)]
        again["layout"]["evidence"].insert(0, f"columns from the table's part on page {prev['pageEnd']}")
        return again

    tables = []
    for last, piece in zip([None] + pieces, pieces):        # last: the last part joined to prev, or prev
        prev = tables[-1] if tables else None
        if MERGE_MULTIPAGE_TABLES and prev and prev["pageEnd"] and piece["page"] == prev["pageEnd"] + 1 \
                and ((piece["followsId"] is not None and piece["followsId"] == prev["itemId"])
                     or not text_between(doc, pdf, last, piece)):
            joins = continues_on(prev, piece)
            if joins and merge_tables(prev, piece):
                continue
            # the same table, but a column empty on this page or a header cell read as two:
            # read again with prev's columns, joined if that makes it fit
            again = read_on(prev, piece) if n_cols(prev) != n_cols(piece) \
                and may_continue(prev, piece) else None
            if again is not None and (joins or continues_on(prev, again)) and merge_tables(prev, again):
                # document.md shows this page's part as now read
                item = next((it for it in docling_items if id(it) == piece["itemId"]), None)
                cap = (item.caption_text(doc) or "") if item is not None else piece.get("title") or ""
                new = (cap + "\n\n" if cap else "") + table_to_markdown(again["columns"], again["rows"])
                which = f"the table on page {piece['page']}, continued from page {prev['page']}"
                k = replaced.get(piece["itemId"] if item is not None else id(piece))
                if k is not None:
                    replacements[k] = (replacements[k][0], new, which)
                elif item is not None:
                    replacements.append((item.export_to_markdown(doc=doc), new, which))
                continue
            if joins:
                run.warn(f"the table on page {piece['page']} seems to continue the one on page "
                         f"{prev['page']} but has a different number of columns - kept apart")
        tables.append(piece)

    unique, seen = [], {}
    for t in tables:
        # the same table printed again; under another caption it is a table of its own
        key = json.dumps([normalize_text(t["caption"] or ""), [normalize_text(c) for c in t["columns"]],
                          [[normalize_text(c) for c in r] for r in t["rows"]]])
        # one ruled frame round a whole form: every Docling box on it grows to that
        # frame, so the same grid (or a part of it) is read again - left out, here
        # and in document.md
        box = t["grid"].get("bbox")
        k = replaced.get(t["itemId"] if t["itemId"] is not None else id(t))
        if box and k is not None and t["page"] == t["pageEnd"] and any(
                u["page"] == t["page"] and u["grid"].get("bbox")
                and overlap_share(box, u["grid"]["bbox"]) >= 0.95
                and pymupdf.Rect(box).get_area() <= pymupdf.Rect(u["grid"]["bbox"]).get_area()
                for u in unique):
            replacements[k] = (replacements[k][0], "", replacements[k][2])
            continue
        if key in seen:
            seen[key].setdefault("alsoOnPages", []).append(t["page"])
            continue
        seen[key] = t
        unique.append(t)
    for t in unique:
        n = stacked_number_cells(t["rows"])
        if n:
            t["flags"].append(f"{plural(n, 'cell')} with several numbers in a column of single numbers"
                              " - rows may be merged")
            t["confidence"] = "low"
    return unique, replacements
