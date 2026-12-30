"""Layer 4: the grid - rows and columns from lines or white space."""
import re
from collections import Counter
from dataclasses import dataclass

from pdf_extract.config import TABLE_COL_GAP, TABLE_GAP_NOISE, VECTOR_COVER
from pdf_extract.tables.lines import _coverage
from pdf_extract.tables.meaning import stacks_values
from pdf_extract.tables.words import _line_box, crosses, line_style, phrases, text_lines, words_text


# ----------------------------------------------------------------------
# Layer 4: the grid
# ----------------------------------------------------------------------

@dataclass
class GCell:
    row: int
    col: int
    rowspan: int
    colspan: int
    words: list
    bbox: tuple

    @property
    def text(self):
        return words_text(self.words)


@dataclass
class Grid:
    n_rows: int
    n_cols: int
    cells: list
    bbox: tuple
    columns_from: str           # lines / white space / lines + white space
    rows_from: str              # lines / text lines
    joined_lines: int = 0       # wrapped lines joined to the row above
    open_lines: int = 0         # lines that may be wrapped but were kept as rows

    def covering(self):
        """{(row, col): the cell covering that position}."""
        out = {}
        for c in self.cells:
            for r in range(c.row, c.row + c.rowspan):
                for k in range(c.col, c.col + c.colspan):
                    out[(r, k)] = c
        return out


def whitespace_gaps(lines, x_left, x_right):
    """Column boundaries where (almost) no text line has text: [(x, width)].
    A line holding one wide phrase (a title, a spanning header) is left out."""
    width = max(x_right - x_left, 1)
    counted = []
    for ln in lines:
        ps = phrases(ln)
        if len(ps) == 1 and ps[0][1] - ps[0][0] > 0.45 * width:
            continue
        counted.append([(a, b) for a, b, _ in ps])
    if not counted:
        return []
    # lines of group labels above the column names ("Three Months Ended" over six columns) cross
    # the columns on purpose: they do not count against a gap, however many there are
    most = max(len(ps) for ps in counted)
    names = next(k for k, ps in enumerate(counted) if len(ps) >= 0.6 * most)
    if most >= 4 and len(counted) - names >= 3:
        counted = [ps for k, ps in enumerate(counted) if k >= names or len(ps) > 0.5 * most]
    step = 0.5
    bins = [0] * (int(width / step) + 2)
    for ps in counted:
        hit = set()
        for a, b in ps:
            for k in range(int((a - x_left) / step), int((b - x_left) / step) + 1):
                if 0 <= k < len(bins):
                    hit.add(k)
        for k in hit:
            bins[k] += 1
    # lines allowed to cross a gap (spanning text); one even in a small table
    limit = max(1 if len(counted) >= 4 else 0, int(TABLE_GAP_NOISE * len(counted)))
    used = [k for k, n in enumerate(bins) if n > limit]
    if not used:
        return []
    # A gap may be crossed by a few lines: text spanning two columns ("Sales"
    # over 2024 | 2025) leaves it one boundary. Text lying wholly inside the
    # gap (a column name over a column that is empty in every data row, like
    # "Reference") is a column of its own: the gap is split around it.
    # (only text from lines naming several columns; a label alone on its line
    # sitting over a gap is a spanning group label, like "Sales")
    # (a line with a phrase for only a few of the columns - "2025 ... 2026" over
    # groups of columns - holds spanning labels, not column names)
    most = max(len(ps) for ps in counted)
    phrases_at = [(a, b, li) for li, ps in enumerate(counted) for a, b in ps]

    def free(li, lo, hi):           # line li has no text between lo and hi
        return not any(b > lo and a < hi for a, b in counted[li])

    def own_column(a, b, li, g0, g1):
        """Text wholly inside a gap: 'own' (a column of its own - its line names
        the columns on both sides too), 'right' / 'left' (the name of the column
        next to it, set off from its values: "Rate" over right-aligned amounts),
        or 'span' (a label centred over both)."""
        if not free(li, g1, g1 + 15) and not free(li, g0 - 15, g0):
            return "own" if len(counted[li]) >= max(2, 0.6 * most) else "span"
        # text of 3+ lines stacked in the gap: a column with few values ("Totals")
        if sum(1 for a2, b2, l2 in phrases_at if l2 != li and g0 < a2 and b2 < g1 and b2 > a and a2 < b) >= 2:
            return "own"
        left, right = a - g0, g1 - b
        return "right" if right < 0.5 * left else "left" if left < 0.5 * right else "span"
    gaps, run = [], None
    # (the white space at the table's sides counts too: a column with few
    # values at the edge, like "Totals", is there only as stacked text)
    for k in range(0, len(bins) + 1):
        if k < len(bins) and bins[k] <= limit:
            run = k if run is None else run
        elif run is not None:
            g0, g1 = x_left + run * step, x_left + k * step
            inside = sorted((a, b) for a, b, li in phrases_at if a >= g0 + 1 and b <= g1 - 1
                            and own_column(a, b, li, g0, g1) == "own")
            edges, cur = [], g0
            for a, b in inside:
                if a > cur:
                    edges.append((cur, a))
                cur = max(cur, b)
            edges.append((cur, g1))
            if run < used[0]:                # the table's left side: no boundary before the first text
                edges = edges[1:]
            if k > used[-1]:
                edges = edges[:-1]
            for e0, e1 in edges:
                if e1 - e0 >= TABLE_COL_GAP:
                    lo, hi = int((e0 - x_left) / step), int((e1 - x_left) / step)
                    # text reaching into the gap from one side ("Equipment &" over its
                    # column, "Change" over right-aligned values) pushes the boundary
                    # past it; text centred in the gap ("Sales" over 2024 | 2025)
                    # spans it and leaves it in the middle
                    b0, b1 = e0, e1
                    for a, b, li in phrases_at:
                        if b > e0 and a < e1:
                            mid = (a + b) / 2
                            side = "left" if mid < e0 else "right" if mid > e1 else \
                                "right" if b > e1 else "left" if a < e0 else own_column(a, b, li, e0, e1)
                            if side == "left":
                                b0 = max(b0, b)
                            elif side == "right":
                                b1 = min(b1, a)
                    x = (b0 + b1) / 2 if b1 - b0 >= 1 else (e0 + e1) / 2
                    gaps.append((x, e1 - e0, max(bins[lo:hi] or [0])))
            run = None
    return gaps


NUMBER_RE = re.compile(r"[-−–+±(]?[$€£]?\d[\d.,]*[%KMBk×x)*†‡]*(?:\[\d+\])?|[-−–—]")
CURRENCY_RE = re.compile(r"[$€£¥₹]|US\$|CHF|EUR|USD|GBP|INR|Rs\.?")
NUMBER_GAP = 0.45               # x font size: numbers closer than this are one value ("1 234 567")


def number_columns(lines, x0, x1):
    """Boundaries inside one column (x0 to x1) that holds several columns of numbers set too
    close for whitespace_gaps, or beside a drawn line that made white space not count: most of
    its lines are numbers only, and the numbers stand at the same places in every line. [x]"""
    rows = [ws for ln in lines for ws in [[w for w in ln if x0 <= (w.rect.x0 + w.rect.x1) / 2 < x1]] if ws]
    numeric = [ws for ws in rows if all(NUMBER_RE.fullmatch(w.text) for w in ws)]
    several = [ws for ws in numeric if len(ws) >= 2]
    if len(several) < 3 or len(numeric) < 0.6 * len(rows) or \
            any(b.rect.x0 - a.rect.x1 < NUMBER_GAP * a.size for ws in several for a, b in zip(ws, ws[1:])):
        return []
    stacks = []                 # [left, right] of the numbers standing above each other
    for a, b in sorted((w.rect.x0, w.rect.x1) for ws in numeric for w in ws):
        if stacks and a <= stacks[-1][1]:
            stacks[-1][1] = max(stacks[-1][1], b)
        else:
            stacks.append([a, b])
    if any(sum(1 for w in ws if a <= w.rect.x0 <= b) > 1 for ws in several for a, b in stacks):
        return []               # two numbers of a line in one stack: not columns
    out = []
    for (_, a), (b, _) in zip(stacks, stacks[1:]):
        # in the gap, where the fewest words of the header run across
        xs = [a + (b - a) * k / 10 for k in range(1, 10)]
        out.append(min(xs, key=lambda x: (sum(1 for ws in rows for w in ws if w.rect.x0 < x < w.rect.x1),
                                          abs(x - (a + b) / 2))))
    return out


def before_currency(lines, col_x, x):
    """Where the boundary x belongs when it cuts a currency sign from its number ("$ | 69,958",
    the sign set at the left of the column): left of the sign. None if there is a boundary
    there already; x itself when it cuts nothing."""
    signs = []
    for ln in lines:
        for a, b in zip(ln, ln[1:]):
            if a.rect.x1 <= x + 1 and b.rect.x0 >= x - 1 and CURRENCY_RE.fullmatch(a.text) and NUMBER_RE.fullmatch(b.text):
                signs.append(a.rect.x0)
    if not signs:
        return x
    left = max(c for c in col_x if c < x)
    end = max([w.rect.x1 for ln in lines for w in ln if left < (w.rect.x0 + w.rect.x1) / 2 and w.rect.x1 <= min(signs)
               and NUMBER_RE.fullmatch(w.text)] + [left])
    return None if end == left else (end + min(signs)) / 2


def _wrap_threshold(gaps):
    """The largest vertical gap that is still a wrapped line, when the gaps
    between text lines fall into two groups (tight wraps, wider rows); None
    when they are all alike."""
    g = sorted(gaps)             # overlapping lines (a tight wrap) give a negative gap
    best, cut = 1.0, None
    for a, b in zip(g, g[1:]):
        ratio = (b + 1) / (max(a, 0) + 1)
        if ratio > best:
            best, cut = ratio, (a + b) / 2
    return cut if best >= 1.4 else None


def build_grid(box, words, segs, cols=None):
    """Rows, columns and merged cells of the table in box. cols: the left edge of
    each column, from the same table's part on the page before; then the columns
    are taken from there, not found again."""
    if len(words) < 2:
        return None
    lines = text_lines(words)
    tx0, tx1 = min(w.rect.x0 for w in words), max(w.rect.x1 for w in words)
    ty0, ty1 = min(w.rect.y0 for w in words), max(w.rect.y1 for w in words)

    def cuts_text_h(y, a, b):           # only text in the line's own x-range counts
        # the box of a word read by OCR is taller than its letters: a line along the table may touch
        # its margin (a short one there is an underline)
        margin = 0.2 if b - a > 0.6 * box.width else 0
        return any(w.rect.y0 + max(1.5, margin * w.rect.height) < y < w.rect.y1 - max(1.5, margin * w.rect.height)
                   and w.rect.x1 > a and w.rect.x0 < b for w in words)

    def cuts_text_v(x, a, b):           # clearly through a word, not just touching it
        return any(crosses(w.rect.x0, w.rect.x1, x) and w.rect.y1 > a and w.rect.y0 < b for w in words)

    hs = [(y, a, b) for y, a, b in segs["h"]
          if box.y0 - 3 <= y <= box.y1 + 3 and min(b, box.x1) - max(a, box.x0) >= min(0.15 * box.width, 40)
          and not cuts_text_h(y, a, b)]
    def joins_rules(x, a, b):           # a short border from one rule to the next (one row's cell edge)
        return all(any(abs(y - e) <= 2 and h0 - 2 <= x <= h1 + 2 for y, h0, h1 in segs["h"]) for e in (a, b))

    vs = [(x, a, b) for x, a, b in segs["v"]
          if box.x0 - 3 <= x <= box.x1 + 3
          and (min(b, box.y1) - max(a, box.y0) >= min(0.25 * (ty1 - ty0 + 1), 20) or joins_rules(x, a, b))
          and not cuts_text_v(x, a, b)]
    # the table's edges: the nearest border around the text, else the text itself
    lefts = [x for x, *_ in vs if x <= tx0 + 1]
    rights = [x for x, *_ in vs if x >= tx1 - 1]
    tops = [y for y, *_ in hs if y <= ty0 + 1]
    bottoms = [y for y, *_ in hs if y >= ty1 - 1]
    x_left = max(lefts) if lefts else tx0 - 1
    x_right = min(rights) if rights else tx1 + 1
    y_top = max(tops) if tops else ty0 - 1
    y_bottom = min(bottoms) if bottoms else ty1 + 1
    inner_v = sorted({round(x, 1) for x, a, b in vs if x_left + 2 < x < x_right - 2
                      and min(b, y_bottom) - max(a, y_top) >= min(0.25 * (y_bottom - y_top), 20)})
    inner_h = sorted({round(y, 1) for y, a, b in hs if y_top + 2 < y < y_bottom - 2})

    # ---- columns: drawn lines; white space where there are none (or as well,
    # where a gap is clear in every line)
    col_x = [x_left] + inner_v + [x_right]
    kinds = {x: "line" for x in inner_v}
    added = 0
    if cols:            # a column can be empty on this page: its edges still count
        col_x = [min(x_left, cols[0])] + list(cols[1:]) + [max(x_right, cols[-1] + 1)]
        kinds = {x: "page before" for x in cols[1:]}
    for x, width, crossing in ([] if cols else whitespace_gaps(lines, x_left, x_right)):
        # a gap with a drawn line in it is that line's boundary, not a second one
        if any(x - width / 2 - 2 <= c <= x + width / 2 + 2 for c in inner_v):
            continue
        # "☑ Yes  ☐ No" in one drawn cell: every text after the gap is one more box to tick
        end = min((c for c in [*inner_v, x_right] if c > x), default=x_right)
        after = [min(ws, key=lambda w: w.rect.x0) for ln in lines
                 for ws in [[w for w in ln if x <= (w.rect.x0 + w.rect.x1) / 2 < end]] if ws]
        if inner_v and after and all(w.text[0] in "☐☑☒" for w in after):
            continue
        if not inner_v or (crossing == 0 and width >= 2 * TABLE_COL_GAP):
            col_x.append(x)
            kinds[x] = "space"
            added += 1
    col_x.sort()
    for x0, x1 in [] if cols else list(zip(col_x, col_x[1:])):
        for x in number_columns(lines, x0, x1):
            col_x.append(x)
            kinds[x] = "numbers"
            added += 1
    col_x.sort()
    for x in [] if cols else [x for x in col_x if kinds.get(x) in ("space", "numbers")]:
        new = before_currency(lines, col_x, x)
        if new != x:
            col_x.remove(x)
            if new is not None:
                col_x.append(new)
                kinds[new] = kinds[x]
            col_x.sort()
    columns_from = "the table's part on the page before" if cols else \
        "lines" if inner_v and not added else "white space" if not inner_v else "lines + white space"

    def col_of(x):
        return max(0, min(len(col_x) - 2, sum(1 for c in col_x[1:-1] if x >= c)))

    def filled(line):
        return {col_of((a + b) / 2) for a, b, _ in phrases(line)}

    def col_texts(lns):
        out = [""] * (len(col_x) - 1)
        for ln in lns:
            for a, b, ws in phrases(ln):
                j = col_of((a + b) / 2)
                out[j] = f"{out[j]} {' '.join(w.text for w in ws)}".strip()
        return out

    # ---- a label centred beside the rows it is for ("(A)" next to four rows between two rules), on a
    # line of its own between them: taken out here, put on all of these rows below
    side_labels = []            # (words, top, bottom of its band)
    edges = [y_top] + inner_h + [y_bottom]
    for y0, y1 in zip(edges, edges[1:]) if inner_h else []:
        band = [ln for ln in lines if y0 <= sum(_line_box(ln)) / 2 < y1]
        alone = [ln for ln in band if filled(ln) == {0}]
        rest = [ln for ln in band if ln not in alone]
        if len(alone) == 1 and len(rest) >= 2 and not any(0 in filled(ln) for ln in rest):
            top, low = _line_box(alone[0])
            if _line_box(rest[0])[0] < top and low < _line_box(rest[-1])[1] and \
                    any(min(low, b) - max(top, a) > 0.2 * (low - top) for a, b in map(_line_box, rest)):
                side_labels.append((alone[0], y0, y1))
    if side_labels:
        gone = {id(w) for ln, _, _ in side_labels for w in ln}
        lines = [ln for ln in lines if id(ln[0]) not in gone]
        words = [w for w in words if id(w) not in gone]

    # ---- the header between the first two rules, names of one, two or three lines centred beside
    # each other ("train / steps" beside "N"): its lines overlap in height, so they are one row
    header_lines = 0
    if inner_h:
        head = [ln for ln in lines if _line_box(ln)[1] <= inner_h[0] + 1]
        boxes = [_line_box(ln) for ln in head]
        if 2 <= len(head) <= 5 and len(lines) - len(head) >= 3 and len(set().union(*map(filled, head))) >= 3 \
                and any(b0 < a1 - 0.2 * (a1 - a0) for (a0, a1), (b0, _) in zip(boxes, boxes[1:])) \
                and not any(NUMBER_RE.fullmatch(w.text) for ln in head for w in ln) \
                and not any(crosses(a, b, c) for ln in head for a, b, _ in phrases(ln) for c in col_x[1:-1]):
            header_lines = len(head)

    # ---- rows: drawn lines when (almost) every band between them holds one
    # text line; otherwise text lines, wrapped lines joined to their row
    bands = [y_top] + inner_h + [y_bottom]
    per_band = Counter(sum(1 for y in inner_h if y < (a + b) / 2) for a, b in map(_line_box, lines))
    ruled = bool(inner_h) and sum(1 for n in per_band.values() if n <= 1) >= 0.6 * len(per_band)
    # ...but never when a band holds two lines that each fill most columns: those
    # are rows of their own between sparse rules (a header rule, a total rule)
    full = Counter(sum(1 for y in inner_h if y < (a + b) / 2) for ln in lines for a, b in [_line_box(ln)]
                   if len(filled(ln)) >= max(2, 0.6 * (len(col_x) - 1)))
    ruled = ruled and all(n <= 1 for n in full.values())
    joined = open_lines = 0
    if ruled:
        row_y, row_kind = bands, {y: "line" for y in inner_h}
        rows_from = "lines"
    else:
        boxes = [_line_box(ln) for ln in lines]
        def looks(ln):                  # style per column: {column: (bold, underlined)}
            by_col = {}
            for w in ln:
                by_col.setdefault(col_of((w.rect.x0 + w.rect.x1) / 2), []).append(w)
            return {c: line_style(ws, segs["h"]) for c, ws in by_col.items()}
        styles_by_line = [looks(ln) for ln in lines]

        def same_look(a, b):            # compared where both lines have text
            shared = set(a) & set(b)
            if shared:
                return all(a[c] == b[c] for c in shared)
            return set(a.values()) == set(b.values())
        gaps = [b[0] - a[1] for a, b in zip(boxes, boxes[1:])]
        wrap_max = _wrap_threshold(gaps)
        n_cols = len(col_x) - 1
        groups = [[0]]
        for k in range(1, len(lines)):
            prev, cur = boxes[k - 1], boxes[k]
            ruled_between = any(prev[1] - 1 <= y <= cur[0] + 1 for y in inner_h)
            group_cols = set().union(*(filled(lines[i]) for i in groups[-1]))
            mine = filled(lines[k])
            join = False
            # a wrapped line keeps the style of the line above it: a bold heading
            # over regular data, or an underlined header, is never one row with it
            spans_above = any(crosses(a, b, c) for a, b, _ in phrases(lines[k - 1]) for c in col_x[1:-1])
            continues_cells = mine < group_cols          # fewer cells, all under cells above
            # a wrapped line never starts left of the text it continues
            # ("For Service at:" outdented under a description is a heading)
            group_left = {}
            for i in groups[-1]:
                for a, _, ws in phrases(lines[i]):
                    c = col_of((a + ws[-1].rect.x1) / 2)
                    group_left[c] = min(group_left.get(c, a), a)
            aligned = all(a >= group_left.get(col_of((a + b) / 2), a) - 2 for a, b, _ in phrases(lines[k]))
            line_h = boxes[k][1] - boxes[k][0]
            above_sizes = [w.size for w in lines[k - 1] if col_of((w.rect.x0 + w.rect.x1) / 2) in mine]
            if not ruled_between and not spans_above and continues_cells and aligned and \
                    same_look(styles_by_line[k], styles_by_line[k - 1]) and \
                    not stacks_values(col_texts(lines[i] for i in groups[-1]), col_texts([lines[k]])):
                if wrap_max is not None and gaps[k - 1] <= wrap_max and gaps[k - 1] <= 0.1 * line_h:
                    join = True
                elif 0 not in mine and 0 in group_cols:
                    join = True              # first column empty, the rest continues cells above
                elif above_sizes and gaps[k - 1] <= 0.5 * (prev[1] - prev[0]) \
                        and max(w.size for w in lines[k]) <= 0.75 * min(above_sizes):
                    join = True              # small print right under its cell ("Email ID: ...")
                elif len(mine) <= max(1, n_cols // 2):
                    open_lines += 1          # mostly empty: might be a wrapped line, left for the meaning step
            if k < header_lines:
                join = True
            if join:
                groups[-1].append(k)
                joined += 1
            else:
                groups.append([k])
        row_y = [y_top]
        row_kind = {}
        for g0, g1 in zip(groups, groups[1:]):
            a = max(boxes[i][1] for i in g0)
            b = min(boxes[i][0] for i in g1)
            y = (a + max(a, b)) / 2
            row_y.append(y)
            row_kind[y] = "line" if any(a - 1 <= h <= b + 1 for h in inner_h) else "space"
        row_y.append(y_bottom)
        rows_from = "text lines"

    n_rows, n_cols = len(row_y) - 1, len(col_x) - 1
    if n_rows < 1 or n_cols < 1:
        return None

    def row_of(y):
        return max(0, min(n_rows - 1, sum(1 for r in row_y[1:-1] if y >= r)))

    base = {}
    for w in words:
        cx, cy = (w.rect.x0 + w.rect.x1) / 2, (w.rect.y0 + w.rect.y1) / 2
        base.setdefault((row_of(cy), col_of(cx)), []).append(w)
    row_phrases = {}
    for ln in lines:
        a, b = _line_box(ln)
        for p in phrases(ln):
            row_phrases.setdefault(row_of((a + b) / 2), []).append(p)

    def apart(ws, x):
        """Numbers side by side, set just too close to be phrases of their own; or a row of
        amounts OCR read as one line."""
        if all(NUMBER_RE.fullmatch(w.text.rstrip("$€£")) or CURRENCY_RE.fullmatch(w.text) for w in ws) and \
                sum(1 for w in ws if NUMBER_RE.fullmatch(w.text.rstrip("$€£"))) >= 2 and \
                not any(crosses(w.rect.x0, w.rect.x1, x) for w in ws):
            return True
        return kinds.get(x) == "numbers" and any(a.rect.x1 <= x <= b.rect.x0 and b.rect.x0 - a.rect.x1 >= NUMBER_GAP * a.size
                   for a, b in zip(ws, ws[1:]))

    # ---- merged cells: neighbours with nothing between them
    parent = {(i, j): (i, j) for i in range(n_rows) for j in range(n_cols)}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    # Merged cells. A boundary drawn as a line along most of the table is a
    # rule: where it stops, the cells are merged on purpose (a title bar, "Q1"
    # over Units | Revenue, a note spanning two rows). A boundary that is white
    # space - or a line along only a few cells, like the edge of a shaded
    # header - merges cells only where text runs across it.
    text_rows = [i for i in range(n_rows) if any(k[0] == i for k in base)]
    text_cols = [j for j in range(n_cols) if any(k[1] == j for k in base)]
    for j in range(n_cols - 1):
        x = col_x[j + 1]
        cover = [_coverage(vs, x, row_y[i], row_y[i + 1]) >= VECTOR_COVER for i in range(n_rows)]
        rule = kinds.get(x) == "line" and sum(cover[i] for i in text_rows) >= 0.5 * max(1, len(text_rows))
        for i in range(n_rows):
            if rule:
                merge = not cover[i]
            else:
                merge = any(crosses(a, b, x) and not apart(ws, x)
                            for a, b, ws in row_phrases.get(i, []))
                # a label with a short rule under it ("2025" over Landfill | Recycled
                # | Diversion) spans the columns the rule spans
                ws = base.get((i, j), []) + base.get((i, j + 1), [])
                if not merge and ws and not (base.get((i, j)) and base.get((i, j + 1))):
                    bottom = max(w.rect.y1 for w in ws)
                    merge = any(bottom - 1 <= y <= max(row_y[i + 1], bottom) + 6 and a <= x - 5 and b >= x + 5
                                and b - a < 0.9 * (x_right - x_left) for y, a, b in hs)
            if merge:
                parent[find((i, j))] = find((i, j + 1))
    if ruled:                               # only ruled rows can span rows
        for i in range(n_rows - 1):
            y = row_y[i + 1]
            cover = [_coverage(hs, y, col_x[j], col_x[j + 1]) >= VECTOR_COVER for j in range(n_cols)]
            rule = sum(cover[j] for j in text_cols) >= 0.5 * max(1, len(text_cols))
            for j in range(n_cols):
                if rule:
                    merge = not cover[j]
                else:
                    merge = any(w.rect.y0 < y - 1 and w.rect.y1 > y + 1
                                and col_x[j] <= (w.rect.x0 + w.rect.x1) / 2 <= col_x[j + 1] for w in words)
                if merge:
                    parent[find((i, j))] = find((i + 1, j))
    groups = {}
    for key in parent:
        groups.setdefault(find(key), []).append(key)
    cells = []
    for members in groups.values():
        r0, r1 = min(m[0] for m in members), max(m[0] for m in members)
        c0, c1 = min(m[1] for m in members), max(m[1] for m in members)
        blocks = [(r0, r1, c0, c1)] if len(members) == (r1 - r0 + 1) * (c1 - c0 + 1) \
            else [(i, i, j, j) for i, j in members]          # not a rectangle: keep apart
        for a, b, p, q in blocks:
            ws = [w for i in range(a, b + 1) for j in range(p, q + 1) for w in base.get((i, j), [])]
            cells.append(GCell(a, p, b - a + 1, q - p + 1, ws, (col_x[p], row_y[a], col_x[q + 1], row_y[b + 1])))

    for ws, y0, y1 in side_labels:
        rows = [i for i in range(n_rows) if y0 <= (row_y[i] + row_y[i + 1]) / 2 < y1]
        if rows:
            cells = [c for c in cells if not (c.col == 0 and c.colspan == 1 and c.row in rows and not c.words)]
            cells.append(GCell(rows[0], 0, len(rows), 1, ws,
                               (col_x[0], row_y[rows[0]], col_x[1], row_y[rows[-1] + 1])))

    # ---- rows and columns without any text go (a double border, padding); columns taken from
    # the page before stay, empty or not
    keep_r = [i for i in range(n_rows) if any(c.words and c.row <= i < c.row + c.rowspan for c in cells)]
    keep_c = list(range(n_cols)) if cols else \
        [j for j in range(n_cols) if any(c.words and c.col <= j < c.col + c.colspan for c in cells)]
    rmap, cmap = {k: i for i, k in enumerate(keep_r)}, {k: i for i, k in enumerate(keep_c)}
    final = []
    for c in cells:
        rr = [rmap[k] for k in range(c.row, c.row + c.rowspan) if k in rmap]
        cc = [cmap[k] for k in range(c.col, c.col + c.colspan) if k in cmap]
        if rr and cc:
            final.append(GCell(rr[0], cc[0], len(rr), len(cc), c.words, c.bbox))
    final.sort(key=lambda c: (c.row, c.col))
    return Grid(len(keep_r), len(keep_c), final, (x_left, y_top, x_right, y_bottom),
                columns_from, rows_from, joined, open_lines)
