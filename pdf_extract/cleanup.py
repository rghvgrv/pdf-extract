"""Clean-up of Docling's text: hyphens, headers / footers, split paragraphs, captions."""
import math
import re

import pymupdf
from docling_core.types.doc import (BoundingBox, ContentLayer, CoordOrigin, DocItemLabel, PictureItem,
                                    ProvenanceItem, TableItem, TextItem)

from pdf_extract.config import HEADER_REPEAT_SHARE, JOIN_MIN_CHARS, PAGE_BAND_SHARE, PAGE_NUMBER_RE
from pdf_extract.text import fix_chars, fix_spacing, normalize_text, tokenize
from pdf_extract.geometry import item_rect, page_of, walk
from pdf_extract.tables.words import phrases, table_words, text_lines


# ======================================================================
# TEXT CLEAN-UP ON DOCLING'S DOCUMENT
# ======================================================================

def hyphen_facts(pdf):
    """compounds: hyphenated words written on one line ("well-known");
    breaks: (left, right) pairs hyphenated at a line end."""
    compounds, breaks = set(), set()
    for page in pdf:
        lines = [ln.strip() for ln in fix_chars(page.get_text()).splitlines()]
        for i, ln in enumerate(lines):
            for m in re.finditer(r"([^\W\d_]+)-([^\W\d_]+)", ln):
                compounds.add(f"{m.group(1)}-{m.group(2)}".lower())
            m = re.search(r"([^\W\d_]+)-$", ln)
            if m and i + 1 < len(lines):
                n = re.match(r"([^\W\d_]+)", lines[i + 1])
                if n:
                    breaks.add((m.group(1), n.group(1)))
    restore = [(re.compile(r"(?<!\w)" + re.escape(a + b) + r"(?!\w)"), f"{a}-{b}")
               for a, b in breaks if f"{a}-{b}".lower() in compounds]
    return compounds, restore


def restore_hyphens(text, restore):
    """Docling drops the hyphen at a line break: right for "algo-/rithm",
    wrong for "well-/known". Put it back where the PDF uses the compound."""
    for pattern, hyphenated in restore:
        text = pattern.sub(hyphenated, text)
    return text


def clean_docling_text(doc, restore):
    """Odd characters, spacing and broken compounds fixed in every text item
    and table cell. Returns how many items changed."""
    changed = 0
    for item, _ in walk(doc):
        if isinstance(item, TableItem):
            for cell in item.data.table_cells:
                if cell.text:
                    new = restore_hyphens(fix_spacing(
                        fix_chars(cell.text), letter_spacing=False), restore)
                    if new != cell.text:
                        cell.text, changed = new, changed + 1
        elif isinstance(item, TextItem) and item.text:
            new = fix_chars(item.text)
            if item.label not in (DocItemLabel.CODE, DocItemLabel.FORMULA):
                new = restore_hyphens(fix_spacing(new), restore)
            if new != item.text:
                item.text, changed = new, changed + 1
    return changed


def formulas_as_text(doc):
    """Docling finds formulas but leaves them out of the markdown ("formula-not-decoded"): their
    PDF characters are put in as plain text. Returns {page: how many}."""
    pages = {}
    for item in list(doc.texts):
        if item.label != DocItemLabel.FORMULA or item.text or not (item.orig or "").strip():
            continue
        doc.insert_text(sibling=item, label=DocItemLabel.TEXT, text=fix_chars(item.orig).strip(),
                        prov=item.prov[0] if item.prov else None)
        pages[page_of(item)] = pages.get(page_of(item), 0) + 1
        doc.delete_items(node_items=[item])
    return pages


def fill_empty_pages(doc, pdf, wm, scanned, run):
    """A page with a text layer for which Docling returned nothing in the body
    would be lost: its words go in as text items, in reading order after the
    pages before - one item per table-like line (words far apart: the table
    step can still read them as a table), prose lines joined into paragraphs
    where the gap between lines is small. Returns the pages filled."""
    on_page = {}
    for item, _ in walk(doc, traverse_pictures=False):
        if item.prov:
            on_page.setdefault(item.prov[0].page_no, []).append(item)
    filled = []
    for n in range(1, len(pdf) + 1):
        if n in scanned or on_page.get(n) or n not in doc.pages:
            continue
        lines = text_lines(table_words(pdf[n - 1], pdf[n - 1].rect, wm))
        if not lines:
            continue
        blocks = []                     # [[line, ...]]: one text item each
        for ln in lines:
            last = blocks[-1][-1] if blocks else None
            prose = len(phrases(ln)) == 1
            if last and prose and len(phrases(last)) == 1 and \
                    min(w.rect.y0 for w in ln) - max(w.rect.y1 for w in last) <= 0.8 * max(w.size for w in ln):
                blocks[-1].append(ln)
            else:
                blocks.append([ln])
        # after the last body item of the pages before (a direct child of the body), else first
        before = [it for it, _ in walk(doc, traverse_pictures=False)
                  if it.prov and it.prov[0].page_no < n and it.parent and it.parent.cref == "#/body"]
        first = [it for it, _ in walk(doc, traverse_pictures=False) if it.parent and it.parent.cref == "#/body"]
        sibling, after = (before[-1], True) if before else (first[0], False) if first else (None, True)
        for block in blocks:
            text = " ".join(" ".join(w.text for w in ln) for ln in block)
            box = pymupdf.Rect(block[0][0].rect)
            for w in (w for ln in block for w in ln):
                box |= w.rect
            prov = ProvenanceItem(page_no=n, charspan=(0, len(text)), bbox=BoundingBox(
                l=box.x0, t=box.y0, r=box.x1, b=box.y1, coord_origin=CoordOrigin.TOPLEFT))
            sibling = doc.insert_text(sibling=sibling, label=DocItemLabel.TEXT, text=text, prov=prov,
                                      after=after) if sibling is not None else \
                doc.add_text(label=DocItemLabel.TEXT, text=text, prov=prov)
            after = True
        filled.append(n)
        run.warn(f"page {n}: Docling returned nothing for this page - its text was added from the PDF's text layer")
    return filled


# 1,250.00  1,25,000.00  1.250,00  1 250,00  1'250.00  500.00  500,00
AMOUNT_RE = re.compile(r"\d{1,3}(?:,\d{2,3})*,\d{3}(?:\.\d+)?|\d{1,3}(?:[.'’ \u00a0\u202f]\d{3})+,\d{2}\b|"
                       r"\d{1,3}(?:['’ \u00a0\u202f]\d{3})+\.\d{2}\b|\d+[.,]\d{2}\b")
VERSION_RE = re.compile(r"(?:\b(?:v|ver|version|rev|revision|form|formular|section|edition|ausgabe|stand)(?:\b\.?|(?=\d))|§)"
                        r"[\s:]*\d+(?:[.,]\d+)+", re.I)      # "Rev. 1.20", "v1.20": not an amount


def page_like(items):
    """Do the numbers that differ between these (page, text) lines count pages?
    Each such number is its page's number plus the same offset on every line
    ("Report | 12" on page 1, "Report | 13" on page 2); numbers that do not
    differ ("of 10", "2024") are fine. Amounts that differ freely ("Closing
    balance 1,234" / "2,050.10") are each page's own text."""
    nums = [(p, [int(x) for x in re.findall(r"\d+", t)]) for p, t in items]
    return all(len({ns[k] for _, ns in nums}) == 1 or len({ns[k] - p for p, ns in nums}) == 1
               for k in range(len(nums[0][1])))


def headers_and_footers(doc, n_pages):
    """Running headers, footers and page numbers out of the body: the ones
    Docling labelled, plus text it left in the body that repeats in the top
    or bottom band of many pages. Numbers may differ only as page numbers do
    ("Page 3" = "Page 4", page_like); a line with other changing numbers or an
    amount on one page is kept as text, also when Docling labelled it. Of a line
    repeating the same amount ("Total due: 1,250.00") one stays: the last footer,
    the first header (not between the parts of a table running over the pages).
    Returns ({pageHeaders, pageFooters}, {page: [Rect]})."""
    found = {"pageHeaders": {}, "pageFooters": {}}
    rects = {}

    def record(kind, item, source):
        page_no, rect = item_rect(item, doc)
        if rect is not None:
            rects.setdefault(page_no, []).append(rect)
        key = re.sub(r"\d+", "#", normalize_text(item.text))
        e = found[kind].setdefault(
            key, {"text": item.text.strip(), "pages": set(), "source": source})
        e["pages"].add(page_no)

    # Docling's own headers and footers, except a line whose numbers differ from page to page
    # without counting pages ("Closing balance 1,234.00" at the foot of each page of a bank
    # statement), or an amount on one page only: that is the page's own text and goes back
    def kept_amount(kind, page_no, item, pages):
        """Is this the one line of a repeated amount (not a date, "31.12.2026", or a version) that stays?"""
        amount = re.search(rf"(?<![\d.,])(?:{AMOUNT_RE.pattern})(?![.,]?\d)", VERSION_RE.sub("", item.text))
        return amount is not None and page_no == (min if kind == "pageHeaders" else max)(pages)

    docling = []
    for item, _ in walk(doc, layers={ContentLayer.FURNITURE}):
        if isinstance(item, TextItem) and (item.text or "").strip():
            page_no, rect = item_rect(item, doc)
            docling.append((re.sub(r"\d+", "#", normalize_text(item.text)), page_no, rect, item))
    lines_of = {}
    for key, page_no, _, item in docling:
        lines_of.setdefault(key, []).append((page_no, normalize_text(item.text)))
    for key, page_no, rect, item in docling:
        lines = lines_of[key]
        if (len(lines) >= 2 and not page_like(lines)) or (len(lines) == 1 and AMOUNT_RE.search(item.text)):
            item.content_layer = ContentLayer.BODY
            continue
        top = rect is not None and rect.y1 <= doc.pages[page_no].size.height / 2
        kind = "pageHeaders" if item.label == DocItemLabel.PAGE_HEADER or \
            (item.label != DocItemLabel.PAGE_FOOTER and top) else "pageFooters"
        if kept_amount(kind, page_no, item, [p for p, _ in lines]):
            item.content_layer = ContentLayer.BODY
            continue
        record(kind, item, "docling")

    band_items, pages_of, texts_of = [], {}, {}
    for item, _ in walk(doc, traverse_pictures=False):
        if not isinstance(item, TextItem) or not (item.text or "").strip() or len(item.text) > 200:
            continue
        page_no, rect = item_rect(item, doc)
        if rect is None:
            continue
        height = doc.pages[page_no].size.height
        zone = "pageHeaders" if rect.y1 <= height * PAGE_BAND_SHARE else \
            "pageFooters" if rect.y0 >= height * \
            (1 - PAGE_BAND_SHARE) else None
        if zone:
            # "Page 3" = "Page 4" for running text, but headings must match exactly:
            # "Section 1" and "Section 2" at the top of their pages are real headings
            heading = item.label in (
                DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE)
            text = normalize_text(item.text)
            key = (zone, text if heading else re.sub(r"\d+", "#", text))
            band_items.append((key, item))
            texts_of.setdefault(key, []).append((page_no, text))
            pages_of.setdefault(key, set()).add(page_no)
    need = max(2, math.ceil(n_pages * HEADER_REPEAT_SHARE))
    moved = 0
    for key, item in band_items:
        if (n_pages >= 2 and len(pages_of[key]) >= need and page_like(texts_of[key])) \
                or PAGE_NUMBER_RE.match(item.text):
            if not PAGE_NUMBER_RE.match(item.text) and kept_amount(key[0], item_rect(item, doc)[0], item, pages_of[key]):
                continue
            item.content_layer = ContentLayer.FURNITURE
            record(key[0], item, "repeated in the page margin")
            moved += 1
    result = {k: [{"text": e["text"], "pages": sorted(p for p in e["pages"] if p), "source": e["source"]}
                  for e in v.values()] for k, v in found.items()}
    return result, rects, moved


def split_over_columns(doc, pdf, scanned):
    """On a scan Docling can miss a heading and run it into the paragraph beside it, in the other
    column ("a clearer breakdown of References the travel budget"). Such a text is cut at the white
    space between its OCR lines. Returns the number of texts cut."""
    cut = 0
    for item, _ in list(walk(doc, traverse_pictures=False)):
        n, r = item_rect(item, doc)
        if n not in scanned or r is None or not isinstance(item, TextItem) or len(item.prov) != 1 \
                or re.search("[☐☑☒]|____", item.text):       # (a sentence goes on after its blank)
            continue
        parts = []                                  # [rect, texts], left to right
        for box, text in sorted(((pymupdf.Rect(ln["bbox"]), "".join(s["text"] for s in ln["spans"]))
                                 for b in pdf[n - 1].get_text("dict", clip=r + (-2, -2, 2, 2))["blocks"]
                                 for ln in b.get("lines", [])), key=lambda ln: ln[0].x0):
            if parts and box.x0 <= parts[-1][0].x1 + 10:
                parts[-1][0] |= box
                parts[-1][1].append((box.y0, text))
            else:
                parts.append([box, [(box.y0, text)]])
        # one side is running text (not the labels of a form), and no word is lost
        texts = [" ".join(t.strip() for _, t in sorted(ts)) for _, ts in parts]
        if len(parts) < 2 or max(len(t) for _, ts in parts for _, t in ts) < 40 \
                or sorted(tokenize(" ".join(texts))) != sorted(tokenize(item.text)):
            continue
        last = item
        for k, ((box, _), text) in enumerate(zip(parts, texts)):
            prov = ProvenanceItem(page_no=n, charspan=(0, len(text)), bbox=BoundingBox(
                l=box.x0, t=box.y0, r=box.x1, b=box.y1, coord_origin=CoordOrigin.TOPLEFT))
            if k:
                last = doc.insert_text(sibling=last, label=DocItemLabel.TEXT, text=text, prov=prov, after=True)
            else:
                item.text, item.prov = text, [prov]
        cut += 1
    return cut


def column_order(doc):
    """Docling can read a two-column page down the whole left column, past a heading
    across both columns, then the right one. On a page that has two columns of
    prose (items on both sides of a gap near the middle that no narrow item
    crosses, each side with a paragraph), the top-level body items are put in
    reading order: the page cut into bands at the items across the gap (titles,
    headings, wide tables and pictures); in each band the left column top to
    bottom, then the right one. A list or other group moves as a whole. Other
    pages are left as they are. Returns the pages reordered."""
    children = list(doc.body.children)
    nodes = {}                                    # page -> [(slot, node, rect, chars)]
    for slot, ref in enumerate(children):
        node = ref.resolve(doc)
        if getattr(node, "content_layer", ContentLayer.BODY) != ContentLayer.BODY:
            continue
        parts = [(it, *item_rect(it, doc)) for it, _ in doc.iterate_items(root=node, traverse_pictures=False)]
        parts = [(it, p, r) for it, p, r in parts if r is not None]
        if not parts:
            continue
        page = parts[0][1]
        rect = pymupdf.Rect(parts[0][2])
        for _, p, r in parts[1:]:
            if p == page:
                rect |= r
        chars = sum(len(getattr(it, "text", "") or "") for it, p, _ in parts if p == page)
        nodes.setdefault(page, []).append((slot, node, rect, chars, max(
            len(getattr(it, "text", "") or "") for it, _, _ in parts)))
    done = []
    for page, on in nodes.items():
        width = doc.pages[page].size.width

        def column_gaps(rects):
            reach, gaps = None, []
            for r in sorted(rects, key=lambda r: r.x0):
                if reach is not None and r.x0 > reach + 4:
                    gaps.append((r.x0 - reach, (reach + r.x0) / 2))
                reach = r.x1 if reach is None else max(reach, r.x1)
            return [g for g in gaps if 0.3 * width < g[1] < 0.7 * width]
        # the gap between the columns, from the narrow items that are not headings (a centred
        # title over both columns crosses it, in a band of its own); if there is none, from the
        # paragraphs alone (a paper's authors are centred over both columns too)
        narrow = [(r, longest) for _, node, r, _, longest in on if r.width < 0.55 * width and
                  getattr(node, "label", None) not in (DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE)]
        gaps = column_gaps([r for r, _ in narrow]) or column_gaps([r for r, longest in narrow if longest >= 80])
        if not gaps:
            continue
        g = max(gaps)[1]
        left = [n for n in on if n[2].x1 <= g]
        right = [n for n in on if n[2].x0 >= g]
        # three and more columns: every gap that leaves prose on both of its sides
        edges = [0] + sorted(x for _, x in gaps) + [width]
        columns = [[n for n in on if a <= n[2].x0 and n[2].x1 <= b] for a, b in zip(edges, edges[1:])]
        if len(gaps) >= 2 and all(sum(n[3] for n in c) >= 200 and max((n[4] for n in c), default=0) >= 80 for c in columns):
            g, left, right = edges[1], columns[0], [n for c in columns[1:] for n in c]
        else:
            columns = None
        if any(sum(n[3] for n in side) < 200 or max(n[4] for n in side) < 80 for side in (left, right) if side) \
                or not left or not right:
            continue                              # no two columns of prose: not a column layout
        # a heading over both columns, also when it is short: starts at the left column's edge,
        # with right-column items above and below it, and the right column clear one heading
        # height above and below it (a section break; a paragraph break leaves less space) and
        # starting again within 3 heading heights under it (both columns go on below it)
        # or the same with an item over both columns next under it: the heading is that item's
        x_left = min(n[2].x0 for n in left)
        wide = [n for n in on if any(n[2].x0 < x < n[2].x1 for x in (edges[1:-1] if columns else [g]))]

        def heads_band(n):
            r = n[2]
            h = r.height
            below = [m[2].y0 for m in right + wide if m[2].y0 >= r.y1]
            return getattr(n[1], "label", None) in (DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE) \
                and abs(r.x0 - x_left) <= 3 and below and min(below) - r.y1 <= 3 * h \
                and any(m[2].y1 <= r.y0 for m in right) \
                and not any(m[2].y0 < r.y1 + h and m[2].y1 > r.y0 - h for m in right)
        across = sorted((n for n in on if n in wide or (n in left and heads_band(n))),
                        key=lambda n: n[2].y0)
        left = [n for n in left if n not in across]
        order, top = [], float("-inf")
        for cut in across + [None]:
            bottom = cut[2].y0 if cut else float("inf")
            for side in ([left] + columns[1:] if columns else (left, right)):
                order += sorted((n for n in side if top <= n[2].y0 < bottom), key=lambda n: n[2].y0)
            if cut:
                order.append(cut)
                top = cut[2].y0
        slots = sorted(n[0] for n in on)
        if [n[0] for n in order] == slots:
            continue
        for slot, n in zip(slots, order):
            children[slot] = n[1].get_ref()
        done.append(page)
    if done:
        doc.body.children = children
    return sorted(done)


def join_split_paragraphs(doc, compounds):
    """A paragraph cut by a column or page break comes out as two items: the
    first ends without . ! ? : ; and the next starts in lower case. They are
    joined (captions, footnotes, pictures and tables may lie between)."""
    joins, prev = [], None
    for item, _ in walk(doc, traverse_pictures=False):
        if isinstance(item, (PictureItem, TableItem)) or \
                (isinstance(item, TextItem) and item.label in (DocItemLabel.CAPTION, DocItemLabel.FOOTNOTE)):
            continue
        if not (isinstance(item, TextItem) and item.label in (DocItemLabel.TEXT, DocItemLabel.PARAGRAPH)):
            prev = None
            continue
        a, b = (prev.text or "").rstrip(
        ) if prev else "", (item.text or "").lstrip()
        if prev is not None and len(a) >= JOIN_MIN_CHARS and b and b[0].islower() \
                and not re.search(r"[.!?:;…]['\")\]”’»]*$", a) and re.search(r"[\w,\-–(]$", a):
            m = re.search(r"([^\W\d_]+)-$", a)
            if m and a[-2:-1].isalpha():
                right = re.match(r"[^\W\d_]+", b)
                hyphen = right and f"{m.group(1)}-{right.group(0)}".lower() in compounds
                prev.text = (a + b) if hyphen else (a[:-1] + b)
            else:
                prev.text = a + " " + b
            item.content_layer = ContentLayer.BACKGROUND
            joins.append({"from": page_of(prev), "to": page_of(item)})
            continue                    # a paragraph may run over 3 pieces
        prev = item
    return joins


CAPTION_START_RE = re.compile(r"(?:table|tab\.|figure|fig\.|chart|exhibit)\s*\d+", re.I)


def fix_table_captions(doc, tables):
    """Docling joins text across a page break even when the part on the next
    page is a caption of its own ("Table 6: ... Table 7: ..."): such a part is
    split off again, as an item on its own page. And a caption Docling gave a
    table on another page goes to the first table without a caption below it
    on the caption's page. Returns how many were fixed."""
    moved = 0
    for item in list(doc.texts):
        text = item.text or ""
        for k in range(len(item.prov) - 1, 0, -1):          # from the end: pieces keep their order
            if item.prov[k].page_no == item.prov[k - 1].page_no:
                continue
            start = item.prov[k].charspan[0]
            m = CAPTION_START_RE.search(text, max(0, start - 10))
            if not m or m.start() > start + 10 or not text[:m.start()].strip():
                continue
            cut = m.start()
            prov = [p.model_copy(update={"charspan": (max(0, p.charspan[0] - cut), max(0, p.charspan[1] - cut))})
                    for p in item.prov[k:]]
            # a caption hangs under its table: the new piece goes after that table
            parent = item.parent.resolve(doc) if item.parent else None
            sibling = parent if isinstance(parent, (TableItem, PictureItem)) else item
            label = DocItemLabel.TEXT if sibling is not item else item.label
            new = doc.insert_text(sibling=sibling, label=label, text=text[cut:].strip(), prov=prov[0])
            new.prov = prov
            text, item.prov = text[:cut].rstrip(), item.prov[:k]
            item.text = item.orig = text
            moved += 1
    for t in tables:
        keep = []
        for ref in t.captions:
            cap = ref.resolve(doc)
            if page_of(cap) in (None, page_of(t)):
                keep.append(ref)
                continue
            cp, cr = item_rect(cap, doc)
            below = [(r.y0, o) for o in tables if o is not t and not o.captions
                     for p, r in [item_rect(o, doc)] if p == cp and r is not None and cr is not None
                     and r.y0 >= cr.y1 - 2]
            if below:
                min(below, key=lambda x: x[0])[1].captions.append(ref)
                moved += 1
            else:
                keep.append(ref)
        t.captions = keep
    return moved
