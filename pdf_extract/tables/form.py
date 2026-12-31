"""Forms (payslips, statements): one ruled box cut by full-width rules into
sections - a title, blocks of "label : value" lines, and tables, maybe side by
side under one middle line. Each section is read on its own: a field block as
key-value fields, a table with the columns its own words line up in."""
import re

import pymupdf

from pdf_extract.tables.lines import _components
from pdf_extract.tables.meaning import _label_like, as_fields
from pdf_extract.tables.read import read_table
from pdf_extract.tables.words import phrases, table_words, text_lines

LABEL_COLON_RE = re.compile(r"^(.*?\S)\s*:\s*(.*)$")


def kv_pairs(line):
    """[[label, value, label x, value x]] of a line made only of "label : value"
    pairs, else None. The colon can end the label ("Name: Jo"), start the value
    ("Name  : Jo") or sit inside one phrase."""
    out, pend = [], None                      # pend: (label, colon seen, x)
    for x0, _, ws in phrases(line):
        text = " ".join(w.text for w in ws)
        if pend and pend[1]:                  # "Label:" then its value
            out.append([pend[0], text, pend[2], x0])
            pend = None
        elif pend:                            # "Label" then ": value"
            if not text.startswith(":"):
                return None
            out.append([pend[0], text[1:].strip(), pend[2], x0])
            pend = None
        elif (m := LABEL_COLON_RE.match(text)) and _label_like(m.group(1)):
            if m.group(2):
                out.append([m.group(1), m.group(2), x0, x0])
            else:
                pend = (m.group(1), True, x0)
        elif _label_like(text):
            pend = (text, False, x0)
        else:
            return None
    if pend and pend[1]:
        out.append([pend[0], "", pend[2], pend[2]])     # "Signature:" left blank
    elif pend:
        return None
    return out or None


def _piece(lines, bbox, how):
    """A field block as a table piece: Field | Value rows, the fields, and in colX the x of each
    label and value column of the widest line (pairs side by side, for a rebuild)."""
    rows = [[label, value] for line in lines for label, value, _, _ in line]
    widest = max(lines, key=len)
    return {"columns": ["Field", "Value"], "rows": rows, "title": "", "fields": as_fields(rows),
            "layout": {"layout": "key-value", "titleRows": 0, "headerRows": 0, "groupRows": 0,
                       "evidence": [how], "fields": as_fields(rows)},
            "method": "form section: label : value lines", "continues": False,
            "colX": [round(x, 1) for _, _, lx, vx in widest for x in (lx, vx)],
            "grid": {"rows": len(rows), "columns": 2, "mergedCells": 0, "wrappedLinesJoined": 0,
                     "bbox": [round(v, 1) for v in bbox]},
            "confidence": "high", "flags": [], "llm": {"status": "not needed"}, "notes": [],
            "spans": [], "gridHeaderRows": 0}


def fill_in_fields(page, wm, fills, hsegs, covered=(), boxes=()):
    """[(Rect, piece)] of fill-in forms printed as text: a short label, its value
    typed on a line drawn after it ("Type: ___Cat___", "Housebroken? ______").
    Such fields one under another in a column make a Field | Value table; a label
    seen again starts the next one (a second animal, a second person)."""
    words = table_words(page, page.rect, wm, fills, boxes)
    fields = []                                     # (label x, y, label, value, Rect, size, line x)
    for y, a, b in hsegs:
        if b - a < 20:
            continue
        on = [w for w in words if a <= (w.rect.x0 + w.rect.x1) / 2 <= b
              and w.rect.y1 - 0.45 * w.rect.height <= y <= w.rect.y1 + 3]
        row = [w for w in words if w not in on and w.rect.y0 < y < w.rect.y1 + 3]   # same baseline
        left = [w for w in row if w.rect.x1 <= a + 1]
        if not left or any(b - 1 < w.rect.x0 < b + 2 * w.size for w in row):
            continue                                # no label, or text runs on after the line
        x0, x1, ws = phrases(sorted(left, key=lambda w: w.rect.x0))[-1]
        label = " ".join(w.text for w in ws)
        if a - x1 > 2 * ws[-1].size or not label[0].isalnum() or not _label_like(label):
            continue
        value = " ".join(w.text for ln in text_lines(on) for w in ln)
        rect = pymupdf.Rect(x0, min(w.rect.y0 for w in ws + on), b, y + 1)
        if not any(pymupdf.Rect(c).contains(rect) for c in covered):
            fields.append((x0, y, label, value, rect, ws[-1].size, a))
    groups = []
    for f in sorted(fields, key=lambda f: f[1]):
        g = next((g for g in groups if abs(g[-1][0] - f[0]) <= 3 and 0 < f[1] - g[-1][1] <= 2.5 * f[5]
                  and f[2] not in {x[2] for x in g}), None)
        if g is None:
            groups.append([f])
        else:
            g.append(f)
    out = []
    for g in groups:
        if len(g) < 2:
            continue
        box = pymupdf.Rect(g[0][4])
        for f in g[1:]:
            box |= f[4]
        t = _piece([[[label, value, x0, vx]] for x0, _, label, value, _, _, vx in g], box,
                   "fill-in fields: a short label, its value on a line drawn after it")
        t["method"] = "fill-in fields (values on drawn lines)"
        out.append((box, t))
    return out


def boxed_fields(page, wm, fills, segs, covered=(), boxes=()):
    """[(Rect, piece)] of forms with a label over a box that holds its value (drawn, or a fillable
    field). Docling reads label and value as texts of their own, and the labels of two empty boxes
    as one. Fields under one another make a Field | Value table for each column; boxes that share no
    columns ("City", "State", "Pin code" under a wide "Street") one table, row by row."""
    frames = [pymupdf.Rect(v[0][0], h[0][0], v[1][0], h[1][0]) for h, v in _components(segs["h"], segs["v"])
              if len(h) == 2 and len(v) == 2]
    frames = [r.normalize() for r in frames] + [w.rect for w in page.widgets() if w.field_type in (
        pymupdf.PDF_WIDGET_TYPE_TEXT, pymupdf.PDF_WIDGET_TYPE_COMBOBOX)]
    # a border around a whole section holds boxes, not a value
    frames = [r for r in frames if not any(r.contains(o) and o.get_area() < r.get_area() / 2 for o in frames)]
    words = table_words(page, page.rect, wm, fills, boxes)

    def within(rect):
        return [w for w in words if rect.contains(pymupdf.Point((w.rect.x0 + w.rect.x1) / 2, (w.rect.y0 + w.rect.y1) / 2))]
    held = {id(w) for r in frames for w in within(r)}
    free = [w for w in words if id(w) not in held]
    fields, labels = [], set()                      # (Rect of label and box, label, value, words, label's end)
    for r in frames:
        above = [w for w in free if r.x0 - 6 <= w.rect.x0 and w.rect.x1 <= r.x1 + 2 and -2 <= r.y0 - w.rect.y1 <= 1.2 * w.size]
        if r.width < 40 or not above:
            continue
        line = text_lines(above)[-1]
        label, size, value = " ".join(w.text for w in line), line[-1].size, text_lines(within(r))
        if len(phrases(line)) > 1 or line[0].rect.x0 > r.x0 + 6 or len(label) > 60 or not label[0].isalnum() \
                or not _label_like(label) or r.height > 4 * size or len(value) > 2 \
                or any(0 <= r.x0 - w.rect.x1 <= 2 * w.size and r.y0 < (w.rect.y0 + w.rect.y1) / 2 < r.y1 for w in free):
            continue                                # (the last: a label left of the box is its label)
        rect = pymupdf.Rect(r.x0, min(w.rect.y0 for w in line), r.x1, r.y1)
        if id(line[0]) in labels:
            continue                                # a fillable field and the border drawn around it
        labels.add(id(line[0]))
        if not any(pymupdf.Rect(c).intersects(rect) for c in covered):
            fields.append((rect, label, " ".join(w.text for ln in value for w in ln), line + within(r), line[-1].rect.x1 + size))
    groups = []                                     # fields with no wide gap between them, top to bottom
    for f in sorted(fields, key=lambda f: (round(f[0].y0), f[0].x0)):
        if groups and f[0].y0 - max(g[0].y1 for g in groups[-1]) <= 1.5 * f[0].height:
            groups[-1].append(f)
        else:
            groups.append([f])
    out = []
    for g in groups:
        if len(g) < 3:
            continue
        columns = []
        for f in sorted(g, key=lambda f: f[0].x0):
            if columns and f[0].x0 - columns[-1][0][0].x0 <= 3:
                columns[-1].append(f)
            else:
                columns.append([f])
        apart = all(max(f[0].x1 for f in a) <= b[0][0].x0 for a, b in zip(columns, columns[1:]))
        for part in [sorted(c, key=lambda f: f[0].y0) for c in columns] if apart and min(map(len, columns)) > 1 else [g]:
            box = pymupdf.Rect(part[0][0])
            for f in part[1:]:
                box |= f[0]
            if {id(w) for w in within(box)} - {id(w) for f in part for w in f[3]}:
                continue                            # words that no field holds would be lost
            t = _piece([[[label, value, rect.x0, x]] for rect, label, value, _, x in part], box,
                       "boxed fields: a short label over a box with its value")
            t["method"] = "boxed fields (labels over their boxes)"
            out.append((box, t))
    return out


def read_form(page, page_no, box, ctx):
    """The pieces of a form in reading order, or None when the box is not a
    form: it needs a field block and a table section between full-width rules."""
    info = ctx["page"](page_no)
    hs, vs = info["segs"]["h"], info["segs"]["v"]
    rules = sorted(y for y, a, b in hs if box.y0 + 2 < y < box.y1 - 2
                   and min(b, box.x1) - max(a, box.x0) >= 0.9 * box.width)
    if not rules:
        return None
    words = table_words(page, box, ctx["wm"], info["fills"], info["boxes"])
    edges = [box.y0] + rules + [box.y1]
    bands = []                                # (kind, y0, y1, lines)
    for y0, y1 in zip(edges, edges[1:]):
        ws = [w for w in words if y0 <= (w.rect.y0 + w.rect.y1) / 2 < y1]
        if not ws:
            continue
        lines = text_lines(ws)
        pairs = [kv_pairs(ln) for ln in lines]
        if len(lines) >= 2 and all(pairs):
            bands.append(("fields", y0, y1, pairs))
        elif all(len(phrases(ln)) == 1 for ln in lines):
            bands.append(("text", y0, y1, [" ".join(w.text for w in ln) for ln in lines]))
        else:
            bands.append(("table", y0, y1, lines))
    kinds = {b[0] for b in bands}
    if "fields" not in kinds or "table" not in kinds:
        return None
    pieces, title, k = [], "", 0
    while k < len(bands):
        kind, y0, y1, content = bands[k]
        if kind == "text":
            if not pieces:
                title = " ".join(filter(None, [title, *content]))    # the form's name over everything
            else:
                pieces[-1]["notes"] += content
            k += 1
        elif kind == "fields":
            pieces.append(_piece(content, (box.x0, y0, box.x1, y1), "a form's block of label : value lines"))
            k += 1
        else:                                 # neighbouring table bands: one region
            end = k
            while end + 1 < len(bands) and bands[end + 1][0] == "table":
                end += 1
            y1 = bands[end][2]
            k = end + 1
            # a line from the region's top to its bottom puts tables side by side
            cuts = sorted(x for x, a, b in vs if box.x0 + 5 < x < box.x1 - 5
                          and min(b, y1) - max(a, y0) >= 0.9 * (y1 - y0))
            xs = [box.x0] + cuts + [box.x1]
            for x0, x1 in zip(xs, xs[1:]):
                sub = pymupdf.Rect(x0, y0, x1, y1)
                t = read_table(page, page_no, sub, ctx)
                if t is None:
                    if table_words(page, sub, ctx["wm"], info["fills"], info["boxes"]):
                        return None           # words no table holds: the old reading keeps them
                    continue
                t["layout"]["evidence"].insert(0, "a table section of a form (cut at its full-width rules"
                                               + (" and a line down the middle)" if cuts else ")"))
                pieces.append(t)
    if not pieces:
        return None
    pieces[0]["title"] = title
    return pieces
