"""Charts: vision-model chart JSON as a table, and charts read from vector drawings."""
import math
import re
from collections import Counter

import pymupdf

from pdf_extract.text import make_unique
from pdf_extract.geometry import overlap_share
from pdf_extract.cleanup import CAPTION_START_RE
from pdf_extract.tables.lines import _is_white


def chart_table(chart):
    if not isinstance(chart, dict):
        return None
    series = [s for s in chart.get("series") or [] if isinstance(s, dict)]
    categories = [str(c) for c in chart.get("categories") or []]
    if not series:
        return None

    def value(v):
        return v.get("y", v.get("value")) if isinstance(v, dict) else v

    if not categories and isinstance((series[0].get("values") or [None])[0], dict):
        categories = [str(p.get("x", ""))
                      for p in series[0]["values"] if isinstance(p, dict)]
    count = max([len(categories)] + [len(s.get("values") or [])
                for s in series])
    if not count:
        return None
    columns = make_unique([chart.get("xAxis") or "Category"] +
                          [s.get("name") or f"Series {i}" for i, s in enumerate(series, 1)])
    rows = []
    for i in range(count):
        row = [categories[i] if i < len(categories) else str(i + 1)]
        for s in series:
            values = s.get("values") or []
            v = value(values[i]) if i < len(values) else None
            row.append("" if v is None else str(v))
        rows.append(row)
    if len(series) > 1 and count > 2 and len({tuple(r[k] for r in rows) for k in range(1, len(columns))}) == 1:
        return None             # the same values for every series: made up, not read
    return columns, rows


# ----------------------------------------------------------------------
# Charts drawn as vectors: the data is in the drawing itself
# ----------------------------------------------------------------------

CHART_NUMBER_RE = re.compile(r"[−–-]?\d+(?:[.,]\d+)*(?:[eE][−+-]?\d+)?%?")


def _chart_number(text):
    t = text.replace("−", "-").replace("–", "-").replace(",", "").rstrip("%")
    try:
        return float(t)
    except ValueError:
        return None


def _axis_fit(points):
    """value = a * position + b through the tick labels [(position, value)];
    on a log axis (values x10 each step) on log10 of the value. None when the
    labels don't lie on a straight scale."""
    def fit(pv):
        n = len(pv)
        mx, my = sum(p for p, _ in pv) / n, sum(v for _, v in pv) / n
        sxx = sum((p - mx) ** 2 for p, _ in pv)
        if sxx == 0:
            return None
        a = sum((p - mx) * (v - my) for p, v in pv) / sxx
        b = my - a * mx
        spread = max(v for _, v in pv) - min(v for _, v in pv)
        if a == 0 or not spread or max(abs(a * p + b - v) for p, v in pv) > 0.02 * spread:
            return None
        return a, b
    line = fit(points)
    if line:
        return line + (False,)
    if all(v > 0 for _, v in points):
        log = fit([(p, math.log10(v)) for p, v in points])
        if log:
            return log + (True,)
    return None


def _colour(c):
    return tuple(round(v, 2) for v in c) if c else None


def _chart_phrases(words):
    """Words of a chart joined into labels: one line, gaps of a space."""
    out = []
    for r, t in sorted(words, key=lambda w: (round((w[0].y0 + w[0].y1) / 2), w[0].x0)):
        last = out[-1] if out else None
        if last and abs((r.y0 + r.y1) / 2 - (last[0].y0 + last[0].y1) / 2) <= 2 and 0 <= r.x0 - last[0].x1 <= 4:
            out[-1] = (last[0] | r, last[1] + " " + t)
        else:
            out.append((pymupdf.Rect(r), t))
    return out


def _legend_name(drawings, col, labels, inside):
    """The legend label of a series: text just right of a small sample of its
    colour that is not part of the chart itself (inside: the plot or the pie)."""
    for d in drawings:
        r = d["rect"]
        if _colour(d.get("fill") or d.get("color")) != col or r.width > 16 or r.height > 16 or inside.contains(r):
            continue
        name = [t for q, t in labels if 0 <= q.x0 - r.x1 <= 12 and abs((q.y0 + q.y1) / 2 - (r.y0 + r.y1) / 2) <= 4]
        if name:
            return name[0]
    return ""


def _pie_chart(drawings, words):
    """Shares of a pie drawn as filled slices around one centre: each slice's
    area of the whole, named from the legend or the label beside it, with the
    value printed on it if there is one."""
    def bez(p0, p1, p2, p3, t):
        u = 1 - t
        return (u ** 3 * p0.x + 3 * u * u * t * p1.x + 3 * u * t * t * p2.x + t ** 3 * p3.x,
                u ** 3 * p0.y + 3 * u * u * t * p1.y + 3 * u * t * t * p2.y + t ** 3 * p3.y)
    slices = []
    for d in drawings:
        fill = d.get("fill")
        if not fill or _is_white(fill) or not any(it[0] == "c" for it in d["items"]):
            continue
        pts = []
        for it in d["items"]:
            if it[0] == "l":
                pts += [(it[1].x, it[1].y), (it[2].x, it[2].y)]
            elif it[0] == "c":
                pts += [bez(*it[1:5], k / 32) for k in range(33)]
        # (each piece's own area seen from the centre is summed below: an outline's pieces can be
        # listed in any direction)
        slices.append((_colour(fill), pts, [[(it[1].x, it[1].y), (it[2].x, it[2].y)] if it[0] == "l" else
                                            [bez(*it[1:5], k / 32) for k in range(33)]
                                            for it in d["items"] if it[0] in ("l", "c")]))
    if len(slices) < 2:
        return None
    centre, n = Counter(q for _, pts, _ in slices for q in {(round(x), round(y)) for x, y in pts}).most_common(1)[0]
    slices = [s_ for s_ in slices if centre in {(round(x), round(y)) for x, y in s_[1]}]
    if n < 2 or len(slices) < 2:
        return None
    mid = [(x, y) for _, pts, _ in slices for x, y in pts if (round(x), round(y)) == centre]
    cx, cy = sum(x for x, _ in mid) / len(mid), sum(y for _, y in mid) / len(mid)
    radius = max(math.hypot(x - cx, y - cy) for _, pts, _ in slices for x, y in pts)
    if radius < 15:
        return None                              # round markers, not a pie
    areas = [abs(sum((x0 - cx) * (y1 - cy) - (x1 - cx) * (y0 - cy) for piece in pieces
                     for (x0, y0), (x1, y1) in zip(piece, piece[1:]))) / 2 for _, _, pieces in slices]
    if not 0.9 <= sum(areas) / (math.pi * radius ** 2) <= 1.1:
        return None                              # not a whole circle cut into slices
    labels = _chart_phrases([(r, t) for r, t in words])
    names_, printed = [], []
    circle = pymupdf.Rect(cx - radius, cy - radius, cx + radius, cy + radius)
    for (col, pts, _), share in zip(slices, areas):
        rim = [(x, y) for x, y in pts if math.hypot(x - cx, y - cy) > 0.9 * radius]
        ux, uy = sum(x - cx for x, _ in rim), sum(y - cy for _, y in rim)
        norm = math.hypot(ux, uy) or 1
        ux, uy = ux / norm, uy / norm                    # towards the middle of the slice

        def near(k, numeric):
            px, py = cx + k * radius * ux, cy + k * radius * uy
            cands = [(math.hypot((q.x0 + q.x1) / 2 - px, (q.y0 + q.y1) / 2 - py), t) for q, t in labels
                     if bool(CHART_NUMBER_RE.fullmatch(t)) == numeric]
            best = min(cands, default=None)
            return best[1] if best and best[0] <= 0.45 * radius + 10 else ""
        names_.append(_legend_name(drawings, col, labels, circle) or near(1.3, False) or near(0.6, False))
        printed.append(near(0.6, True) or near(1.3, True))
    total = sum(areas)
    columns = ["Category", "Share (%)"] + (["Printed value"] if any(printed) else [])
    rows_ = [[n or f"Slice {i}", f"{100 * a / total:.1f}"] + ([v] if any(printed) else [])
             for i, (n, a, v) in enumerate(zip(names_, areas, printed), 1)]
    return {"chartType": "pie", "xAxis": "", "yAxis": "", "unit": "%", "estimated": False,
            "source": "vector", "columns": make_unique(columns), "rows": rows_}


def _bar_rects(drawings, labels):
    """[(colour, Rect)] of the filled rectangles that can be bars."""
    bars = []
    for d in drawings:
        fill = d.get("fill")
        if not fill or _is_white(fill):
            continue
        for it in d["items"]:
            if it[0] != "re":
                continue
            r = pymupdf.Rect(it[1]).normalize()
            if min(r.width, r.height) < 2 or max(r.width, r.height) < 4:
                continue
            if max(r.width, r.height) <= 16 and any(0 <= q.x0 - r.x1 <= 12 and abs(
                    (q.y0 + q.y1) / 2 - (r.y0 + r.y1) / 2) <= 4 for q, _ in labels):
                continue                         # a legend sample
            bars.append((_colour(fill), r))
    return bars


def _bar_chart(drawings, words, xl, yl, xs, ys):
    """Bars drawn as filled rectangles on a value axis: each bar's value from
    its ends (a stacked piece: top minus bottom), its category from the label
    under (or beside) it, its series from its colour."""
    labels = _chart_phrases(words)
    bars = _bar_rects(drawings, labels)
    if len(bars) < 2:
        return None

    def value(fit, pos):
        a, b, log = fit
        return 10 ** (a * pos + b) if log else a * pos + b

    def position(fit, v):
        a, b, _ = fit
        return (v - b) / a

    def anchored(lo, hi, base, other):
        return abs(lo - base) <= 1.5 or abs(hi - base) <= 1.5 or any(
            abs(lo - o_hi) <= 1 or abs(hi - o_lo) <= 1 for o_lo, o_hi in other)
    best = None
    for vertical, fit, axis in ((True, ys, yl), (False, xs, xl)):
        if not fit or fit[2]:
            continue
        vals = [v for _, v in axis]
        base = position(fit, 0 if min(vals) <= 0 <= max(vals) else min(vals))
        spans = [(r.y0, r.y1) if vertical else (r.x0, r.x1) for _, r in bars]
        # an axis that does not print its 0 ("2, 4, 6..."): the edge most bars stand on, if that is 0
        foot, on = Counter(round(hi if vertical else lo, 1) for lo, hi in spans).most_common(1)[0]
        if min(vals) > 0 and on >= 0.5 * len(bars) and abs(value(fit, foot)) <= 0.1 * abs(vals[1] - vals[0]):
            base = foot
        n = sum(anchored(lo, hi, base, spans[:k] + spans[k + 1:]) for k, (lo, hi) in enumerate(spans))
        if n >= 0.8 * len(bars) and (best is None or n > best[0]):
            best = (n, vertical, fit, base, axis)
    if best is None:
        return None
    _, vertical, fit, base, axis = best

    def bar_value(r):
        lo, hi = (r.y0, r.y1) if vertical else (r.x0, r.x1)
        far, near = (lo, hi) if vertical else (hi, lo)       # bars grow up, or to the right
        if abs(near - base) <= 1.5:
            return value(fit, far)
        if abs(far - base) <= 1.5:
            return value(fit, near)                          # below zero
        return abs(value(fit, far) - value(fit, near))       # a stacked piece
    stacked = any(not (abs(r.y1 - base) <= 1.5 or abs(r.y0 - base) <= 1.5) if vertical else
                  not (abs(r.x0 - base) <= 1.5 or abs(r.x1 - base) <= 1.5) for _, r in bars)
    # categories: labels on the first line under the bars (or in the column left of them)
    if vertical:
        cand = [(q, t) for q, t in labels if base - 1 <= q.y0 <= base + 20]
        if all(any(q == a for a, _ in axis) for q, _ in cand):      # bars below zero: the names stand under the axis' end
            low = max([r.y1 for _, r in bars] + [(q.y0 + q.y1) / 2 for q, _ in axis])
            cand = [(q, t) for q, t in labels if low - 1 <= q.y0 <= low + 20]
        first = min((q.y0 for q, _ in cand), default=0)
        cats = sorted([(q, t) for q, t in cand if q.y0 <= first + 2], key=lambda x: x[0].x0)
        centre = lambda q: (q.x0 + q.x1) / 2
        under = [(q, t) for q, t in labels if first + 8 <= q.y0 <= first + 25]
        cat_title = under[0][1] if under else ""
    else:
        names = [(q, t) for q, t in labels if not CHART_NUMBER_RE.fullmatch(t)]
        low = min([r.x0 for _, r in bars] + [(q.x0 + q.x1) / 2 for q, _ in axis])
        cand = [(q, t) for q, t in names if base - 60 <= q.x1 <= base + 1] or \
               [(q, t) for q, t in names if low - 60 <= q.x1 <= low + 1]
        cats = sorted(cand, key=lambda x: x[0].y0)
        centre = lambda q: (q.y0 + q.y1) / 2
        cat_title = ""
    # (a category label lies beside the bars, not past their ends: not a title)
    lo = min((r.x0 if vertical else r.y0) for _, r in bars) - 15
    hi = max((r.x1 if vertical else r.y1) for _, r in bars) + 15
    cats = [(q, t) for q, t in cats if not any(q == a for a, _ in axis) and lo <= centre(q) <= hi]
    if not cats:
        return None
    # a range set on two lines ("0.6-" over "0.7")
    cats = [(q, t + next((n for a, n in words if t[-1] in "-–—−" and abs(centre(a) - centre(q)) <= 6
                          and q.y1 - 4 <= a.y0 <= q.y1 + 10 and a.y0 > q.y0 + 2), "")) for q, t in cats]
    colours = list(dict.fromkeys(c for c, _ in bars))
    table = {}
    for col, r in bars:
        mid = (r.x0 + r.x1) / 2 if vertical else (r.y0 + r.y1) / 2
        k = min(range(len(cats)), key=lambda i: abs(centre(cats[i][0]) - mid))
        table.setdefault((k, col), 0.0)
        table[(k, col)] += bar_value(r)
    labels_axis = [t for q, t in words if any(q == a for a, _ in axis)]
    dec = max((len(t.split(".")[1]) if "." in t else 0) for t in labels_axis) + 1
    names = make_unique([_legend_name(drawings, c, labels, pymupdf.Rect()) or
                         ("Value" if len(colours) == 1 else f"Series {i}") for i, c in enumerate(colours, 1)])
    rows_ = [[t] + [f"{table[(k, c)]:.{dec}f}" if (k, c) in table else "" for c in colours]
             for k, (_, t) in enumerate(cats)]
    return {"chartType": ("stacked_bar" if stacked else "bar"), "xAxis": cat_title, "yAxis": "",
            "unit": "", "estimated": False, "source": "vector", "columns": [cat_title or "Category"] + names,
            "rows": rows_, "orientation": "vertical" if vertical else "horizontal"}


def vector_charts(page, rect):
    """Every chart drawn as vectors in and around rect (Docling's picture box
    can cut a chart or hold two): the drawings touching the box are followed
    out to the whole figure, split into separate charts (drawings that touch
    each other), and each one read by vector_chart. [chart] with "bbox"."""
    rect = pymupdf.Rect(rect)
    if any(overlap_share(pymupdf.Rect(i["bbox"]), rect) >= 0.5 for i in page.get_image_info()):
        return []                                # a picture of a chart: for the vision model
    limit = 0.5 * page.rect.get_area()
    # white areas and clip boxes are not seen: they must not join two charts side by side
    every, backgrounds = [], []
    for d in page.get_drawings():
        if d["rect"].get_area() < limit:
            seen = any(c is not None and not _is_white(c) for c in (d.get("fill"), d.get("color")))
            every.append(d) if seen else backgrounds.append(pymupdf.Rect(d["rect"]))

    def join(a, b):                              # a | b, also for a line's rect (no area)
        return pymupdf.Rect(min(a.x0, b.x0), min(a.y0, b.y0), max(a.x1, b.x1), max(a.y1, b.y1))

    def touches(r, a, gap):
        return r.x0 <= a.x1 + gap and r.x1 >= a.x0 - gap and r.y0 <= a.y1 + gap and r.y1 >= a.y0 - gap
    region = pymupdf.Rect(rect)
    for _ in range(6):                           # follow the figure's lines out of the box
        grown = pymupdf.Rect(region)
        for d in every:
            if touches(d["rect"], region, 3):
                grown = join(grown, d["rect"])
        if grown == region:
            break
        region = grown
    inside = [d for d in every if touches(d["rect"], region, 0)]
    parts = []                                   # drawings that touch each other: one chart
    for d in sorted(inside, key=lambda d: -d["rect"].get_area()):
        hit = [g for g in parts if touches(d["rect"], g[0], 6)]
        if hit:
            g = hit[0]
            g[0] = join(g[0], d["rect"])
            g[1].append(d)
            for other in hit[1:]:
                g[0] = join(g[0], other[0])
                g[1] += other[1]
                parts.remove(other)
        else:
            parts.append([pymupdf.Rect(d["rect"]), [d]])
    charts = []

    def read(box):
        if box.width < 30 or box.height < 30:
            return False                         # a legend sample, a rule, a marker
        area = box + (-70, -30, 110, 40)          # room for axis labels, legend, the top tick
        for other, _ in parts:                    # but not into a chart beside it: its legend is its own
            if other.width < 30 or other.height < 30 or \
                    min(other.y1, box.y1) - max(other.y0, box.y0) < 0.3 * min(other.height, box.height):
                continue
            if other.x0 >= box.x1:
                area.x1 = min(area.x1, max(box.x1, other.x0 - 25))      # 25: the other's own axis labels
            elif other.x1 <= box.x0:
                area.x0 = max(area.x0, other.x1)
        # (Rect.contains is False for a line's rect, which has no area)
        chart = vector_chart(page, area, box=box, drawings=[d for d in every if touches(d["rect"], area, 0) and (
            (box.x0 <= d["rect"].x0 and d["rect"].x1 <= box.x1 and box.y0 <= d["rect"].y0 and d["rect"].y1 <= box.y1)
            or (d["rect"].width <= 16 and d["rect"].height <= 16))])
        if not chart:
            return False
        # its own title: a "Figure 3. ..." line right above it
        strip = pymupdf.Rect(page.rect.x0, box.y0 - 45, page.rect.x1, box.y0 + 1)
        above = [(box.y0 - r.y1, t) for r, t in _chart_phrases(
            [(pymupdf.Rect(w[:4]), w[4]) for w in page.get_text("words", clip=strip)])
            if r.y1 <= box.y0 + 1 and r.x0 < box.x1 and r.x1 > box.x0 and CAPTION_START_RE.match(t)]
        chart.update(bbox=[round(v, 1) for v in box], title=min(above)[1] if above else "")
        charts.append(chart)
        return True
    unread = [box for box, _ in parts if not read(box)]
    # parts that do not touch but lie on one invisible background (a line, a fan and their tick
    # marks): one chart, when none of them is a chart of its own
    for back in sorted(backgrounds, key=lambda r: r.get_area()):
        on = [b for b in unread if overlap_share(b + (-1, -1, 1, 1), back) >= 0.9 and b.width <= back.width + 2]
        if len(on) < 2 or any(overlap_share(c["bbox"], back) >= 0.5 for c in charts):
            continue
        whole = pymupdf.Rect(min(b.x0 for b in on), min(b.y0 for b in on), max(b.x1 for b in on), max(b.y1 for b in on))
        rest = [p for p in parts if not any(p[0] == b for b in on)]
        parts, before = rest + [[whole, []]], parts
        if read(whole):
            unread = [b for b in unread if b not in on]
        else:
            parts = before
    return sorted(charts, key=lambda c: (c["bbox"][1], c["bbox"][0]))


def vector_chart(page, rect, drawings=None, box=None):
    """Data of a chart drawn as vectors in rect: a pie (shares of its slices),
    bars (on a value axis), or a line / scatter chart (both axes from their
    numeric tick labels, each series from its markers or else the corners of
    its line), series named from the legend. None if rect holds no such chart
    (a photo, a picture of a chart: those are for the vision model). box: the chart's own
    drawings, when others may stand beside it."""
    rect = pymupdf.Rect(rect)
    if any(overlap_share(pymupdf.Rect(i["bbox"]), rect) >= 0.5 for i in page.get_image_info()):
        return None                              # a picture of a chart: for the vision model
    area = rect + (-15, -15, 15, 15) if drawings is None else rect
    # (whole words: a clip would cut a title running out of the area into "gu e 3")
    words = [(pymupdf.Rect(w[:4]), w[4]) for w in page.get_text("words")
             if area.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))]
    nums = [(r, _chart_number(t)) for r, t in words if CHART_NUMBER_RE.fullmatch(t)]
    nums = [(r, v) for r, v in nums if v is not None]
    # (a straight line's rect has no area: Rect.intersects would leave it out)
    if drawings is None:
        drawings = [d for d in page.get_drawings() if d["rect"].x0 <= area.x1 and d["rect"].x1 >= area.x0
                    and d["rect"].y0 <= area.y1 and d["rect"].y1 >= area.y0]
    pie = _pie_chart(drawings, words)
    if pie:
        return pie

    # the tick labels of this chart, not of one beside it: under its box, or beside it
    in_x = [(r, v) for r, v in nums if box is None or box.x0 - 8 <= (r.x0 + r.x1) / 2 <= box.x1 + 8]
    in_y = [(r, v) for r, v in nums if box is None or box.y0 - 8 <= (r.y0 + r.y1) / 2 <= box.y1 + 8]

    def groups(nums, key, near):                # labels in one row (x axis) or one column (y axis)
        out = []
        for r, v in sorted(nums, key=lambda x: key(x[0])):
            if out and abs(key(r) - key(out[-1][-1][0])) <= near:
                out[-1].append((r, v))
            else:
                out.append([(r, v)])
        return [g for g in out if len({v for _, v in g}) >= 3]
    rows = groups(in_x, lambda r: (r.y0 + r.y1) / 2, 2)
    cols = groups(in_y, lambda r: r.x1, 2)            # y labels are right-aligned
    xl = max(rows, key=lambda g: (g[0][0].y0, len(g))) if rows else []    # the lowest row: the x axis
    # a label sits by its tick mark or grid line: the line is the exact position
    straight = [(it[1], it[2]) for d in drawings for it in d["items"] if it[0] == "l"]
    h_at = [a.y for a, b in straight if abs(a.y - b.y) < 0.3]
    v_at = [a.x for a, b in straight if abs(a.x - b.x) < 0.3]
    # labels with tick marks to their left stand inside the plot ("2024", "2025" naming the
    # panels of a figure): not a scale
    ticks_at = [(a.y, max(a.x, b.x)) for a, b in straight if abs(a.y - b.y) < 0.3 and 1 < abs(a.x - b.x) <= 15]
    cols = [g for g in cols if sum(1 for y, x in ticks_at if x <= min(r.x0 for r, _ in g) + 1
                                   and g[0][0].y0 - 2 <= y <= g[-1][0].y1 + 2) < 3]
    yl = min(cols, key=lambda g: (g[0][0].x1, -len(g))) if cols else []   # the leftmost column: the y axis

    def snap(pos, lines):
        near = [q for q in lines if abs(q - pos) <= 3]
        return min(near, key=lambda q: abs(q - pos)) if near else pos
    xs = _axis_fit([(snap((r.x0 + r.x1) / 2, v_at), v) for r, v in xl]) if xl else None
    ys = _axis_fit([(snap((r.y0 + r.y1) / 2, h_at), v) for r, v in yl]) if yl else None
    # the axes' tick labels, kept with the data (the loose labels are taken out of the text)
    ticks = {k: [t for r, t in sorted(words, key=lambda w: w[0].x0 if k == "x" else -w[0].y0)
                 if any(r == a for a, _ in g)] for k, g in (("x", xl), ("y", yl)) if g}
    bars = _bar_chart(drawings, words, xl, yl, xs, ys)
    if bars:
        return {**bars, "ticks": ticks}
    if not xs or not ys:
        return None
    feet = Counter(round(r.y1) for _, r in _bar_rects(drawings, _chart_phrases(words)))
    if feet and feet.most_common(1)[0][1] >= 2:
        return None                             # bars that could not be read: not a line chart
    px0, px1 = min((r.x0 + r.x1) / 2 for r, _ in xl), max((r.x0 + r.x1) / 2 for r, _ in xl)
    py0, py1 = min((r.y0 + r.y1) / 2 for r, _ in yl), max((r.y0 + r.y1) / 2 for r, _ in yl)
    # the axes go on past their last tick labels, by up to half a step
    x_line = [v for a, b in straight if abs(a.y - b.y) < 0.3 and abs(a.x - b.x) >= 0.5 * (px1 - px0) for v in (a.x, b.x)]
    y_line = [v for a, b in straight if abs(a.x - b.x) < 0.3 and abs(a.y - b.y) >= 0.5 * (py1 - py0) for v in (a.y, b.y)]
    dx, dy = (px1 - px0) / (len(xl) - 1) / 2, (py1 - py0) / (len(yl) - 1) / 2
    plot = pymupdf.Rect(max(px0 - dx, min(x_line + [px0])), max(py0 - dy, min(y_line + [py0])),
                        min(px1 + dx, max(x_line + [px1])), min(py1 + dy, max(y_line + [py1]))) + (-3, -3, 3, 3)
    texts = [(r, t) for r, t in words if not CHART_NUMBER_RE.fullmatch(t)]

    colour = _colour

    def legend_label(d):                        # the words right of a short level line: a legend sample
        r = d["rect"]
        if not (5 <= r.width <= 40 and r.height <= 1 and all(it[0] == "l" for it in d["items"])):
            return ""
        words_ = [(q, t) for q, t in texts if abs((q.y0 + q.y1) / 2 - r.y0) <= 4 and q.x0 >= r.x1]
        out, end = [], r.x1 + 12
        for q, t in sorted(words_, key=lambda w: w[0].x0):
            if q.x0 > end:
                break
            out.append(t)
            end = q.x1 + 4
        return " ".join(out)
    samples = [(d, name) for d in drawings for name in [legend_label(d)] if name]
    # dots of a legend inside the plot: one under the other, in several colours, a word right of each
    dots = {}
    for d in drawings:
        r = d["rect"]
        name = [t for q, t in sorted(texts, key=lambda w: w[0].x0) if 0 < q.x0 - r.x1 <= 15
                and abs((q.y0 + q.y1) / 2 - (r.y0 + r.y1) / 2) <= 4] if d.get("fill") and max(r.width, r.height) <= 8 else []
        if name:
            dots.setdefault(round((r.x0 + r.x1) / 2), []).append((d, " ".join(name)))
    for group in dots.values():
        if len({colour(d.get("fill")) for d, _ in group}) == len(group) >= 2:
            samples += group
    markers, segments, outside = {}, {}, 0
    for d in drawings:
        if any(d is s_ for s_, _ in samples):
            continue
        col = colour(d.get("fill") or d.get("color"))
        style = (col, round(d.get("width") or 0, 1), d.get("dashes") or "")    # a thin and a bold line: two series
        if col is None or (d.get("fill") and _is_white(d["fill"])):
            continue
        ls = [it for it in d["items"] if it[0] == "l"]
        # one line drawn on and on, not all level or upright: its level parts are data too
        curve = len(ls) >= 2 and all(abs(p[2].x - q[1].x) + abs(p[2].y - q[1].y) < 0.5 for p, q in zip(ls, ls[1:])) \
            and any(abs(p.x - q.x) >= 0.5 and abs(p.y - q.y) >= 0.5 for _, p, q in ls)
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if not (plot.contains(a) and plot.contains(b)):
                    continue
                if not curve and (abs(a.x - b.x) < 0.5 or abs(a.y - b.y) < 0.5):
                    # an axis, grid line or tick: straight across or a short stub
                    if abs(a.x - b.x) + abs(a.y - b.y) > 0.3 * min(plot.width, plot.height) or \
                            abs(a.x - b.x) + abs(a.y - b.y) < 4:
                        continue
                segments.setdefault(style, []).extend([(a.x, a.y), (b.x, b.y)])
            elif it[0] in ("re", "qu", "c"):
                r = pymupdf.Rect(it[1] if it[0] == "re" else it[1].rect if it[0] == "qu" else d["rect"])
                small = 0.5 <= r.width <= 8 and 0.5 <= r.height <= 8
                if small and box is not None and box.contains(r) and not plot.contains(r.tl + (r.br - r.tl) / 2) \
                        and it is d["items"][0] and r.y0 >= plot.y0 and r.y1 <= plot.y1:
                    outside += 1                # level with the axis, past its end ("Longer run")
                if small and plot.contains(r.tl + (r.br - r.tl) / 2):
                    # a marker drawn twice (fill + outline, one clipped at the axis): the whole one
                    same = [q for q in markers.get(col, []) if overlap_share(q, r) >= 0.5]
                    if not same:
                        markers.setdefault(col, []).append(r)
                    elif r.get_area() > same[0].get_area():
                        markers[col][markers[col].index(same[0])] = r

    def value(fit, pos):
        a, b, log = fit
        v = a * pos + b
        return 10 ** v if log else v

    def dedupe(points):
        out = []
        for q in sorted(points):
            if not out or abs(q[0] - out[-1][0]) > 1 or abs(q[1] - out[-1][1]) > 1:
                out.append(q)
        return out
    series = []
    for key in list(markers) + [c for c in segments if c[0] not in markers]:
        col = key if key in markers else key[0]
        points = dedupe([((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) for r in markers.get(col, [])]
                        or segments.get(key, []))
        if len(points) < 2 or (key not in markers and len({round(x) for x, _ in points}) == 1 or
                               key not in markers and len({round(x) for x, _ in points}) <= 2
                               and len({round(y) for _, y in points}) == 2 and len(points) >= 3):
            continue                            # (the corners of a frame: the legend's box)
        # the series' name: legend text just right of a sample of its colour outside
        # the points, else nothing
        same = {n for d, n in samples if colour(d.get("color") or d.get("fill")) == col}
        styled = {n for d, n in samples if (colour(d.get("color")), round(d.get("width") or 0, 1), d.get("dashes") or "") == key}
        name = min(styled or same) if len(styled or same) == 1 else ""
        for d in drawings if not name else ():
            if colour(d.get("fill") or d.get("color")) == col and area.contains(d["rect"]) \
                    and not plot.contains(d["rect"]):
                label = [t for r, t in texts if 0 <= r.x0 - d["rect"].x1 <= 12 and abs(
                    (r.y0 + r.y1) / 2 - (d["rect"].y0 + d["rect"].y1) / 2) <= 4]
                if label:
                    name = " ".join(label)
                    break
        series.append({"name": name, "points": [(value(xs, x), value(ys, y)) for x, y in points],
                       "markers": col in markers})
    if not series:
        return None
    below = [(r, t) for r, t in texts if max(r2.y1 for r2, _ in xl) - 1 <= r.y0 <= max(r2.y1 for r2, _ in xl) + 20
             and r.x0 < plot.x1 and r.x1 > plot.x0]
    below = [(r, t) for r, t in below if r.y0 <= min(r2.y0 for r2, _ in below) + 2]
    x_title = " ".join(t for _, t in below)     # the line under the labels
    if below and max(r.x1 for r, _ in below) - min(r.x0 for r, _ in below) > 0.8 * plot.width:
        x_title = ""                            # a heading or text line, not an axis title
    beside = [(r, t) for r, t in texts if r.x1 <= min(r2.x0 for r2, _ in yl) + 1
              and plot.y0 - 10 <= (r.y0 + r.y1) / 2 <= plot.y1 + 10]
    turned = sorted(((r, t) for r, t in beside if r.height > 1.2 * r.width and len(t) >= 3), key=lambda w: -w[0].y1)
    if min(r.x0 for r, _ in yl) > (plot.x0 + plot.x1) / 2:
        beside = []                             # the scale is on the right: these words are in the plot
    y_title = " ".join(t for _, t in turned or beside)      # words set upwards, else any beside the axis

    def decimals(labels):
        return max((len(t.split(".")[1]) if "." in t else 0) for t in labels)
    dx = decimals([t for r, t in words if any(r == r2 for r2, _ in xl)]) + 2
    dy = decimals([t for r, t in words if any(r == r2 for r2, _ in yl)]) + 2

    def fmt(v, k, log):
        return f"{v:.3g}" if log else f"{round(v, k):.{k}f}"
    names = make_unique([s_["name"] or (y_title if len(series) == 1 else "") or f"Series {i}"
                         for i, s_ in enumerate(series, 1)])
    shared = all(len(s_["points"]) == len(series[0]["points"]) and all(
        abs(a[0] - b[0]) <= abs(xs[0]) * 1.5 for a, b in zip(s_["points"], series[0]["points"])) for s_ in series)
    if shared:                                    # one x column, a column per series
        columns = [x_title or "x"] + names
        rows_ = [[fmt(p[0], dx, xs[2])] + [fmt(s_["points"][i][1], dy, ys[2]) for s_ in series]
                 for i, p in enumerate(series[0]["points"])]
    else:
        columns = ["Series", x_title or "x", y_title or "y"]
        rows_ = [[n, fmt(x, dx, xs[2]), fmt(y, dy, ys[2])] for n, s_ in zip(names, series) for x, y in s_["points"]]
    kind = "scatter" if all(s_["markers"] for s_ in series) and not segments else "line"
    return {"chartType": kind, "xAxis": x_title, "yAxis": y_title, "unit": "", "estimated": False,
            "source": "vector", "columns": columns, "rows": rows_, "ticks": ticks,
            **({"pointsNotRead": outside} if outside else {}),
            "axes": {"x": "log" if xs[2] else "linear", "y": "log" if ys[2] else "linear"}}
