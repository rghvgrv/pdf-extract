"""Layer 2: drawn lines - borders, rules and the edges of shaded areas."""
import re

import pymupdf

from pdf_extract.config import VECTOR_JOIN, VECTOR_MAX_THICK, VECTOR_MIN_LEN, VECTOR_SNAP


# ======================================================================
# TABLES - one layered pipeline for every kind of table
# ======================================================================
# A table can have full borders, rules only, shading only or nothing; a
# watermark or not; a normal header, a title bar, multi-level headers, a field
# list, wrapped or merged cells; text or a scan. These vary independently, so
# instead of a rule per kind of table, every table goes through the same
# layers, each handling one of them:
#
#   1. clean    watermark letters never reach a table (left out of the words)
#   2. locate   Docling says where each table is; ruled tables it missed are
#               found from their lines
#   3. words    every word in the box with its exact position and style
#               (PDF text, or the OCR layer on scanned pages)
#   4. grid     rows and columns - from drawn lines (borders, rules, shading
#               edges) where there are any, from white space and text lines
#               where there are none; merged cells from where lines stop or
#               text runs across a column gap
#   5. meaning  title rows, header rows, field list, wrapped lines - from the
#               styling (bold, shading) and the cells; where that leaves doubt,
#               the vision model answers these few questions about the grid
#   6. verify   every value is PDF text; doubtful tables are flagged
#
# Docling's own reading of a table is only used when no grid can be built.

BOLD_FONT_RE = re.compile(r"bold|black|heavy|semibold|demi", re.I)
CONTINUED_RE = re.compile(r"^\(?\s*(?:continued|cont(?:inued|\.|')?(?:\s+(?:on|to)\s+(?:next|the next|following)?\s*"
                          r"page(?:\s*\d+)?)?|continued from (?:previous|the previous|prior) page|suite|fortsetzung|"
                          r"continua|continuación|vervolg)\s*\)?[.:]*\s*$", re.I)


# "... (continued)" in a caption or heading, in the languages of CONTINUED_RE and a few more
_CONT = (r"cont(?:inued|'d|d|\.)|fortsetzung|forts\.|suite(?!\s+\d)|continua(?:tion|ción|cion|ção|zione)?|segue|seguito|"
         r"vervolg|продолжение|ciąg dalszy|devamı|续表?|續表?|続き")
PAGE_WORDS = r"page|p\.|seite|s\.|blatt|página|pagina|strona|страниц\w*|стр\.|sayfa\w*"
# what may follow it: a number, or words up to the table or page meant ("suite du tableau 2"), so that
# "Suite A", "Suite of products" and "Continued growth in sales" are text
_CONT_OF = (rf"(?:\s+\d+|[\s,:]+(?:\S+\s+){{0,3}}(?:{PAGE_WORDS}|table|tab\.|tabelle|tableau|tabla|tabela|tabella|tabel|"
            r"таблиц\w*|tablo\w*|previous|next|overleaf)(?!\w)[^()]{0,20})?\W*")
CONTINUATION_RE = re.compile(rf"\(\s*(?:{_CONT}){_CONT_OF}\)|[-–—:,]\s*(?:{_CONT})\W*$|\bcont(?:inued|'d|d|\.)\W*$|"
                             rf"^(?:{_CONT}){_CONT_OF}$|(?:续表|續表|続き)", re.I)


# ----------------------------------------------------------------------
# Drawn lines: borders, rules and the edges of shaded areas
# ----------------------------------------------------------------------

def _is_white(color):
    return color is not None and all(v >= 0.95 for v in color)


def _stripes(rects):
    """Indexes of tall thin areas that share their top and bottom with many
    others: a striped page background, not cells or rules."""
    rows = {}
    for k, r in enumerate(rects):
        if r.height >= 3 * r.width and r.height >= 100 and r.width < 60:
            rows.setdefault((round(r.y0), round(r.y1)), []).append(k)
    return {k for ks in rows.values() if len(ks) >= 6 for k in ks}


def collect_segments(page, clip=None):
    """{'h': [(y, x0, x1)], 'v': [(x, y0, y1)]} of every visible line: stroked
    lines, thin filled rectangles (a common way to draw borders) and the four
    edges of boxes and shaded areas."""
    h, v = [], []

    def add_line(p, q):
        if abs(p.y - q.y) <= 1.0 and abs(p.x - q.x) >= VECTOR_MIN_LEN:
            h.append(((p.y + q.y) / 2, min(p.x, q.x), max(p.x, q.x)))
        elif abs(p.x - q.x) <= 1.0 and abs(p.y - q.y) >= VECTOR_MIN_LEN:
            v.append(((p.x + q.x) / 2, min(p.y, q.y), max(p.y, q.y)))

    def add_rect(r):
        r = pymupdf.Rect(r).normalize()
        if r.height <= VECTOR_MAX_THICK and r.width >= VECTOR_MIN_LEN:
            h.append(((r.y0 + r.y1) / 2, r.x0, r.x1))
        elif r.width <= VECTOR_MAX_THICK and r.height >= VECTOR_MIN_LEN:
            v.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
        else:                                   # a box or a shaded area: its 4 edges
            h.extend([(r.y0, r.x0, r.x1), (r.y1, r.x0, r.x1)])
            v.extend([(r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)])

    shaded = []                                 # (Rect, colour) of plain filled areas
    paths = page.get_drawings()
    plain = [pymupdf.Rect(it[1]).normalize() for path in paths
             if "f" in (path.get("type") or "") and "s" not in (path.get("type") or "")
             for it in path["items"] if it[0] == "re"]
    bg = {(round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)) for k, r in enumerate(plain)
          if k in _stripes(plain)}
    for path in paths:
        kind = path.get("type") or ""
        stroked = "s" in kind and path.get("color") is not None and not _is_white(path.get("color"))
        filled = "f" in kind and path.get("fill") is not None and not _is_white(path.get("fill"))
        if not (stroked or filled):
            continue                            # invisible: white, or not painted
        for item in path["items"]:
            op = item[0]
            if op == "l":
                add_line(item[1], item[2])
            elif op in ("re", "qu"):
                r = pymupdf.Rect(item[1] if op == "re" else item[1].rect).normalize()
                if (round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)) in bg:
                    continue                    # a stripe of a striped background
                if filled and not stroked and r.width > VECTOR_MAX_THICK and r.height > VECTOR_MAX_THICK:
                    shaded.append((r, path["fill"]))
                else:
                    add_rect(r)
    # A shaded area: its edges are lines - except where it touches another
    # area of nearly the same colour (a gradient drawn as many slices)
    def similar(a, b):
        return all(abs(x - y) <= 0.12 for x, y in zip(a, b))

    by_x0, by_x1, by_y0, by_y1 = {}, {}, {}, {}
    for k, (r, c) in enumerate(shaded):
        by_x0.setdefault(round(r.x0), []).append(k)
        by_x1.setdefault(round(r.x1), []).append(k)
        by_y0.setdefault(round(r.y0), []).append(k)
        by_y1.setdefault(round(r.y1), []).append(k)

    def touching(index, pos, me, lo, hi, axis):
        for key in (round(pos) - 1, round(pos), round(pos) + 1):
            for k in index.get(key, []):
                if k == me:
                    continue
                q, qc = shaded[k]
                a, b = (q.y0, q.y1) if axis == "v" else (q.x0, q.x1)
                if similar(qc, shaded[me][1]) and min(b, hi) - max(a, lo) >= 0.9 * (hi - lo):
                    return True
        return False

    for k, (r, _) in enumerate(shaded):
        if not touching(by_x1, r.x0, k, r.y0, r.y1, "v"):
            v.append((r.x0, r.y0, r.y1))
        if not touching(by_x0, r.x1, k, r.y0, r.y1, "v"):
            v.append((r.x1, r.y0, r.y1))
        if not touching(by_y1, r.y0, k, r.x0, r.x1, "h"):
            h.append((r.y0, r.x0, r.x1))
        if not touching(by_y0, r.y1, k, r.x0, r.x1, "h"):
            h.append((r.y1, r.x0, r.x1))

    if clip is not None:
        c = pymupdf.Rect(clip) + (-VECTOR_SNAP, -VECTOR_SNAP, VECTOR_SNAP, VECTOR_SNAP)
        h = [(y, max(a, c.x0), min(b, c.x1)) for y, a, b in h
             if c.y0 <= y <= c.y1 and min(b, c.x1) - max(a, c.x0) >= VECTOR_MIN_LEN]
        v = [(x, max(a, c.y0), min(b, c.y1)) for x, a, b in v
             if c.x0 <= x <= c.x1 and min(b, c.y1) - max(a, c.y0) >= VECTOR_MIN_LEN]
    return {"h": merge_segments(h), "v": merge_segments(v)}


def merge_segments(segs):
    """Snap positions within VECTOR_SNAP to one, join pieces with gaps up to VECTOR_JOIN."""
    out, cluster = [], []

    def flush():
        if not cluster:
            return
        pos = sum(s[0] for s in cluster) / len(cluster)
        spans = sorted((a, b) for _, a, b in cluster)
        a0, b0 = spans[0]
        for a, b in spans[1:]:
            if a <= b0 + VECTOR_JOIN:
                b0 = max(b0, b)
            else:
                out.append((pos, a0, b0))
                a0, b0 = a, b
        out.append((pos, a0, b0))

    for s in sorted(segs):
        if cluster and s[0] - cluster[-1][0] > VECTOR_SNAP:
            flush()
            cluster = []
        cluster.append(s)
    flush()
    return [s for s in out if s[2] - s[1] >= VECTOR_MIN_LEN]


def _components(h, v):
    """Groups of horizontal and vertical lines that touch: one ruled table each."""
    parent = list(range(len(h) + len(v)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (y, x0, x1) in enumerate(h):
        for j, (x, y0, y1) in enumerate(v):
            if x0 - VECTOR_SNAP <= x <= x1 + VECTOR_SNAP and y0 - VECTOR_SNAP <= y <= y1 + VECTOR_SNAP:
                parent[find(i)] = find(len(h) + j)
    groups = {}
    for i in range(len(h)):
        groups.setdefault(find(i), ([], []))[0].append(h[i])
    for j in range(len(v)):
        groups.setdefault(find(len(h) + j), ([], []))[1].append(v[j])
    return list(groups.values())


def _coverage(segs, pos, lo, hi):
    """Share of [lo, hi] covered by the segments lying at pos."""
    if hi <= lo:
        return 1.0
    spans = sorted((max(a, lo), min(b, hi)) for p, a, b in segs
                   if abs(p - pos) <= VECTOR_SNAP and b > lo and a < hi)
    total, end = 0.0, lo
    for a, b in spans:
        if b > end:
            total += b - max(a, end)
            end = b
    return total / (hi - lo)


def _centre_in(r, box):
    cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
    return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]


def page_fills(page):
    """[(Rect, colour)] of every filled, non-white area (cell shading, title
    bars) - each rectangle of a drawing on its own; line-thin ones (borders)
    are not areas."""
    out = []
    for path in page.get_drawings():
        fill = path.get("fill")
        if "f" not in (path.get("type") or "") or fill is None or all(v >= 0.98 for v in fill):
            continue
        colour = tuple(round(v, 2) for v in fill)
        rects = [pymupdf.Rect(it[1] if it[0] == "re" else it[1].rect) for it in path["items"] if it[0] in ("re", "qu")]
        if len(rects) != len(path["items"]):
            rects = [pymupdf.Rect(path["rect"])]          # a curved or free shape: its outline
        out += [(r, colour) for r in rects if r.width > VECTOR_MAX_THICK and r.height > VECTOR_MAX_THICK]
    bg = _stripes([r for r, _ in out])
    return [x for k, x in enumerate(out) if k not in bg]
