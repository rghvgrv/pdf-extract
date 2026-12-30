"""Footnotes, headers above the box, tables Docling missed, tables side by side."""
from collections import Counter

import pymupdf

from pdf_extract.cleanup import CAPTION_START_RE
from pdf_extract.tables.words import _line_box, phrases, table_words, text_lines
from pdf_extract.tables.merge import FOOTNOTE_RE


def table_footnotes(page, bbox, wm, fills):
    """The notes printed right under a table ("(1) Provisional total ...",
    "Source: ..."): a note line, or a line wrapped from one, close below the
    table and the line before; stops at anything else."""
    x0, y0, x1, y1 = bbox
    words = table_words(page, pymupdf.Rect(x0 - 10, y1, x1 + 10, min(page.rect.y1, y1 + 120)), wm, fills)
    notes, bottom, note_x = [], y1, None
    for ln in text_lines(words):
        top, low = _line_box(ln)
        text = " ".join(w.text for w in ln).strip()
        if top - bottom > max(1.5 * (low - top), 8) or CAPTION_START_RE.match(text):
            break
        if FOOTNOTE_RE.match(text):
            notes.append(text)
            note_x = ln[0].rect.x0
        elif notes and ln[0].rect.x0 > note_x + 2:      # a wrapped note line (hanging indent)
            notes[-1] += " " + text
        else:
            break
        bottom = low
    return notes


# ----------------------------------------------------------------------
# Every table of the PDF
# ----------------------------------------------------------------------

def include_header_above(page, box, wm, fills=None, hsegs=()):
    """Docling's box often starts one line too low, leaving the header row out.
    Up to 2 lines right above it are taken in when they have text in several
    places (column names do; a heading or a paragraph line doesn't)."""
    inside = table_words(page, box, wm, fills)
    if not inside:
        return box, 0
    top = min(w.rect.y0 for w in inside)
    first = [w for w in inside if w.rect.y0 <= top + 2]
    height = max(w.rect.height for w in first)
    margin = 0.1 * box.width
    above = pymupdf.Rect(box.x0 - margin, max(0, box.y0 - 4 * height), box.x1 + margin, box.y0 + 1)
    lines = [ln for ln in text_lines(table_words(page, above, wm, fills)) if _line_box(ln)[1] <= top + 1]
    added = 0
    for ln in sorted(lines, key=lambda ln: -_line_box(ln)[1]):
        y0, y1 = _line_box(ln)
        if top - y1 > max(1.2 * (y1 - y0), 8) or len(phrases(ln)) < 2:
            break
        # a rule at the line's mid-height ("---- Cut ---- Cut Here ----"): a separator
        x0, x1 = min(w.rect.x0 for w in ln), max(w.rect.x1 for w in ln)
        q = (y1 - y0) / 4
        if any(y0 + q < y < y1 - q and min(b, x1) > max(a, x0) for y, a, b in hsegs):
            break
        box = pymupdf.Rect(box.x0, min(box.y0, y0 - 1), box.x1, box.y1)
        top, added = y0, added + 1
        if added == 2:
            break
    return box, added



def not_tabular(block):
    """Lines in aligned pieces that are no table: running text set in columns, or the
    authors of a paper side by side (a line of e-mail addresses)."""
    pieces = [[" ".join(w.text for w in ws) for _, _, ws in phrases(ln)] for ln in block]
    if any(len(ps) >= 2 and all("@" in p for p in ps) for ps in pieces):
        return True
    counts = [len(p.split()) for ps in pieces for p in ps]
    return sum(counts) / len(counts) >= 4


def text_tables(page, wm, fills, covered=(), figures=()):
    """Areas of a page whose lines are laid out in aligned columns (3+ pieces
    of text a line, at the same places) - tables without a full grid that
    Docling took for text or a picture. Lines with one piece between them
    (wrapped cells, a group heading) belong to the table; a table already
    found (covered) ends one. Labels inside figures are not looked at. [Rect]"""
    lines = text_lines([w for w in table_words(page, page.rect, wm, fills) if not any(
        f.contains(pymupdf.Point((w.rect.x0 + w.rect.x1) / 2, (w.rect.y0 + w.rect.y1) / 2)) for f in figures)])
    blocks, cur, pending = [], [], []
    for ln in lines:
        y0, y1 = _line_box(ln)
        mid = pymupdf.Point((ln[0].rect.x0 + ln[-1].rect.x1) / 2, (y0 + y1) / 2)
        if any(pymupdf.Rect(c).contains(mid) for c in covered):
            if cur:
                blocks.append(cur)
            cur, pending = [], []
            continue
        tabular = len(phrases(ln)) >= 3
        last = (cur + pending)[-1] if cur else None
        if cur and y0 - _line_box(last)[1] > 1.5 * (y1 - y0):
            blocks.append(cur)
            cur, pending = [], []
        if tabular:
            cur += pending + [ln]
            pending = []
        elif cur:
            pending.append(ln)
            if len(pending) > 3:
                blocks.append(cur)
                cur, pending = [], []
    if cur:
        blocks.append(cur)
    out = []
    for b in blocks:
        rows = [ln for ln in b if len(phrases(ln)) >= 3]
        if len(rows) < 3 or not_tabular(b):
            continue
        # columns: places where a piece of text starts, ends or is centred in half the rows
        edges = Counter(k for ln in rows for k in {round(x / 4) for a, z, _ in phrases(ln) for x in (a, z, (a + z) / 2)})
        if sum(1 for n in edges.values() if n >= 0.5 * len(rows)) < 3:
            continue
        r = pymupdf.Rect(min(w.rect.x0 for ln in b for w in ln), _line_box(b[0])[0],
                         max(w.rect.x1 for ln in b for w in ln), _line_box(b[-1])[1])
        out.append(r + (-2, -2, 2, 2))
    return out


def side_by_side(page, box, wm, fills, hsegs):
    """Two tables next to each other in one box ("Container | Qty | Freq" beside
    "Month | Invoiced | ..."): split where a clear gap runs down the whole box,
    no rule crosses it, and each side has rules of its own. [box] if not."""
    words = table_words(page, box, wm, fills)
    hs = [(y, max(a, box.x0), min(b, box.x1)) for y, a, b in hsegs
          if box.y0 - 2 <= y <= box.y1 + 2 and min(b, box.x1) - max(a, box.x0) >= 20]
    if len(words) < 8 or len(hs) < 2:
        return [box]
    best, run = None, None
    x = box.x0 + 0.2 * box.width
    while x <= box.x1 - 0.2 * box.width + 1:
        clear = not any(w.rect.x0 - 1 < x < w.rect.x1 + 1 for w in words) and \
            not any(a < x - 2 and b > x + 2 for _, a, b in hs)
        if clear:
            run = (run[0], x) if run else (x, x)
            if run[1] - run[0] >= 12 and (best is None or run[1] - run[0] > best[1] - best[0]):
                best = run
        else:
            run = None
        x += 1
    if best is None:
        return [box]
    cut = (best[0] + best[1]) / 2
    sides = [pymupdf.Rect(box.x0, box.y0, cut, box.y1), pymupdf.Rect(cut, box.y0, box.x1, box.y1)]
    if all(any(r.x0 - 1 <= a and b <= r.x1 + 1 for _, a, b in hs) and
           len(text_lines([w for w in words if r.contains(w.rect)])) >= 3 for r in sides):
        return sides
    return [box]
