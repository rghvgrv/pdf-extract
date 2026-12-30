"""Layer 5: meaning - title rows, header rows, field list, wrapped lines (rules, then the vision model for doubts)."""
import hashlib
import json
import re
from collections import Counter

import pymupdf

from pdf_extract.config import (LLM_CONTEXT_TOKENS, TABLE_LLM_CACHE, TABLE_LLM_IMAGE_MAX_SIDE, TABLE_LLM_MAX_ROWS,
    TABLE_LLM_PROMPT_VERSION, VISION_MODEL)
from pdf_extract.prompts import TABLE_MEANING_PROMPT
from pdf_extract.runlog import plural
from pdf_extract.text import normalize_text
from pdf_extract.facts import EMAIL_RE, URL_RE
from pdf_extract.tables.words import _lum, text_lines, underlined
from pdf_extract.llm import count_usage, parse_json_reply


# ----------------------------------------------------------------------
# Layer 5: meaning - title, header rows, field list, wrapped lines
# ----------------------------------------------------------------------

TABLE_NULLS = {"", "-", "–", "—", "--", "n/a", "na", "n.a.", "none", "nil", "null", "/", "x", "."}
_NUM = r"\d{1,3}(?:([.,'   ])\d{3}(?:\1\d{3})*)?(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
TABLE_NUMBER_RE = re.compile(
    r"^[(\-−+]?\s*(?:[$€£¥₹]|[A-Z]{3}\s)?\s*(?:" + _NUM +
    r")(?:\s*(?:%|[A-Z]{3}|[$€£¥₹]|k|m|bn|mn|mio|tsd|x))?\s*\)?-?$", re.I)
_MONTH = (r"(?:jan|feb|m[aä]r|apr|ma[yi]|jun|jul|aug|sep|o[ck]t|nov|de[cz]|ene|abr|ago|dic|gen|mag|giu|lug|set|ott"
          r"|janv|f[ée]v|avr|juil|ao[uû]t|d[ée]c|mrt|mei)[^\W\d_]{0,7}")
TABLE_DATE_RE = re.compile(
    r"^(?:\d{1,4}[./-]\d{1,2}[./-]\d{1,4}|\d{1,2}\.?\s+" + _MONTH + r"\.?\s+\d{2,4}|" + _MONTH +
    r"\.?\s+\d{1,2},?\s+\d{4}|(?:q[1-4]|h[12]|fy)\s*[-/]?\s*\d{2,4}|\d{4}-\d{2}|" + _MONTH + r"\.?\s+\d{4})$", re.I)
LABEL_VALUE_RE = re.compile(r"^[^\W\d_][^:]{0,40}?\s*:\s*\S")
KV_LABEL_HEADERS = {"field", "fields", "item", "key", "name", "attribute", "parameter", "property", "label",
                    "term", "terms", "particulars", "feld", "merkmal", "champ", "campo", "kenmerk"}
KV_VALUE_HEADERS = {"value", "values", "details", "detail", "description", "information", "info", "data",
                    "answer", "entry", "content", "wert", "angabe", "angaben", "valeur", "valor", "valore", "waarde"}


def cell_type(value):
    v = (value or "").strip()
    if v.lower() in TABLE_NULLS:
        return "empty"
    if TABLE_DATE_RE.match(v):
        return "date"
    if TABLE_NUMBER_RE.match(v):
        return "number"
    return "text"


def stacks_values(above, below):
    """Does below put a number or date under a number or date of above, in the
    same column? Then it is a row of its own (a second transaction on the same
    date, a total without a label), never text wrapped from the row above."""
    return any(cell_type(a) in ("number", "date") and cell_type(b) in ("number", "date")
               for a, b in zip(above, below) if a and b)


def stacked_number_cells(rows):
    """How many cells hold several numbers and nothing else ("4.50 12.00") in a
    column where most cells hold one number: rows merged by mistake, whatever
    merged them. A column of "1,234 (5%)" cells is not such a column."""
    def numbers(ws):
        return all(cell_type(w) == "number" for w in ws)
    count = 0
    for j in range(max((len(r) for r in rows), default=0)):
        cells = [r[j].split() for r in rows if j < len(r) and r[j].strip()]
        single = sum(1 for ws in cells if len(ws) == 1 and numbers(ws))
        if single >= 2 and single >= 0.5 * len(cells):
            count += sum(1 for ws in cells if len(ws) >= 2 and numbers(ws))
    return count


def _label_like(text):
    t = (text or "").strip()
    return bool(t) and len(t) <= 60 and len(t.split()) <= 7 and cell_type(t) == "text" \
        and bool(re.search(r"[^\W\d_]{2,}", t)) and not re.search(r"\d{3,}", t)


def _value_like(text):
    t = (text or "").strip()
    return bool(t) and (cell_type(t) in ("number", "date") or bool(re.search(r"\d", t))
                        or len(t.split()) > 7 or bool(EMAIL_RE.search(t) or URL_RE.search(t)))


def cell_style(cell, fills, hsegs=()):
    """(bold, fill colour, underlined) of a cell - most of its letters decide."""
    n = sum(len(w.text) for w in cell.words)
    bold = n > 0 and sum(len(w.text) for w in cell.words if w.bold) / n >= 0.5
    # the cell's own bottom border is a rule, not an underline (text sits on it or not, by padding)
    hsegs = [s for s in hsegs if abs(s[0] - cell.bbox[3]) > 2]
    under = n > 0 and sum(len(w.text) for w in cell.words if underlined(w, hsegs)) / n >= 0.5
    cx, cy = (cell.bbox[0] + cell.bbox[2]) / 2, (cell.bbox[1] + cell.bbox[3]) / 2
    shade = [(r.get_area(), c) for r, c in fills if r.x0 <= cx <= r.x1 and r.y0 <= cy <= r.y1]
    lum = _lum(min(shade)[1]) if shade else 1.0
    return bold, ("none" if lum >= 0.97 else "tint" if lum >= 0.6 else "dark"), under


def _majority(items):
    items = [i for i in items if i is not None]
    return Counter(items).most_common(1)[0][0] if items else None


def field_pairs(grid, start, styles=None):
    """The grid read as label | value pairs from row `start` on (columns 0|1,
    and 2|3 in a 4-column form): (labels, values, label styles, value styles)."""
    styles = styles or {}
    pairs = [(0, 1)] if grid.n_cols == 2 else [(0, 1), (2, 3)]
    cover = grid.covering()
    lab, val, lst, vst = [], [], [], []
    for r in range(start, grid.n_rows):
        for l, v in pairs:
            lc, vc = cover.get((r, l)), cover.get((r, v))
            lt = lc.text if lc and lc.col == l and lc.row == r else ""
            vt = vc.text if vc and vc.col == v and vc.row == r else ""
            if lt or vt:
                lab.append(lt)
                val.append(vt)
                lst.append(styles.get((r, l)))
                vst.append(styles.get((r, v)))
    return lab, val, lst, vst


def labels_fit(labels):
    """Every label cell holds a label (words, not a number, a price or an
    empty cell beside a value), and the labels hardly repeat: a list of
    records (invoice lines) repeats its descriptions and has amounts on the left
    of the second pair, a field list does not."""
    return bool(labels) and all(_label_like(x) for x in labels) and \
        len({normalize_text(x) for x in labels}) >= 0.9 * len(labels)


def field_list_problem(grid, start):
    """Why the rows from `start` can't be a field list, or None if they can."""
    if grid.n_cols not in (2, 4):
        return f"field list with {grid.n_cols} columns"
    lab = field_pairs(grid, start)[0]
    if not lab:
        return "no rows to read as label | value"
    bad = [x for x in lab if not _label_like(x)]
    if bad:
        return (f"{len(bad)} of {len(lab)} cells on the label side are not labels "
                f"(e.g. '{bad[0][:40] or '(empty, beside a value)'}')")
    if not labels_fit(lab):
        return "the labels repeat: rows of records, not a list of fields"
    return None


def named_field_header(grid, row):
    """The row names a field list ("Field | Value", "Item | Details")."""
    cover = grid.covering()
    pairs = [(0, 1)] if grid.n_cols == 2 else [(0, 1), (2, 3)]

    def text(j):
        c = cover.get((row, j))
        return normalize_text(c.text).rstrip(":") if c and c.words and c.col == j else ""
    return all(text(l) in KV_LABEL_HEADERS and text(v) in KV_VALUE_HEADERS for l, v in pairs)


def decide_meaning(grid, fills, hsegs=()):
    """Title rows, header rows and layout of a grid, by rules. Returns a dict
    with the decision, the evidence for it, and what remains uncertain."""
    nr, nc = grid.n_rows, grid.n_cols
    rows = [[c for c in grid.cells if c.row == r and c.words] for r in range(nr)]
    styles = {(c.row, c.col): cell_style(c, fills, hsegs) for c in grid.cells if c.words}
    width = grid.bbox[2] - grid.bbox[0]
    evidence, uncertain = [], []

    # title rows: one cell across the whole table at the top
    title = 0
    while title < 2 and nr - title >= 3 and len(rows[title]) == 1:
        c = rows[title][0]
        x0, x1 = min(w.rect.x0 for w in c.words), max(w.rect.x1 for w in c.words)
        centred = abs((x0 + x1) / 2 - (grid.bbox[0] + grid.bbox[2]) / 2) <= 0.08 * width
        # across every column; in a table without drawn columns, a centred line
        # or a line alone above the column names ("Ruling: NO LINES" over
        # ACCT | DESCRIPTION | ...): a group heading is followed by data, not names
        nxt = rows[title + 1]
        names_below = c.rowspan == 1 and len(nxt) >= max(2, 0.6 * nc) and all(
            _label_like(o.text) for o in nxt)
        if c.colspan == nc or names_below or (grid.columns_from == "white space" and centred and c.rowspan == 1
                                              and x1 - x0 >= 0.15 * width):
            title += 1
        else:
            break
    if title:
        evidence.append(f"{plural(title, 'title row')} (one cell across the table)")

    # a column name: words, or a period ("2011", "2009/10", "Q1", "2010 restated"),
    # maybe with a footnote reference ("2010/11 [1]")
    period = r"(?:19|20)\d\d(?:\s*[/-]\s*(?:19|20)?\d\d)?|(?:q[1-4]|h[12]|fy)\s*\d{0,4}"

    def headerish(r):
        return all(re.fullmatch(rf"(?:{period})(?:\s*\[\d{{1,2}}\])?|[#№%]|no\.", c.text.strip(), re.I)
                   or _label_like(re.sub(rf"\b(?:{period})\b", "", c.text, flags=re.I))
                   for c in rows[r])

    def mostly_names(r):            # one name can hold a number ("params ×10[6]"); none is one
        return headerish(r) or (len(rows[r]) >= 5 and not any(cell_type(c.text) in ("number", "date") for c in rows[r])
                                and sum(_label_like(c.text) for c in rows[r]) >= 0.8 * len(rows[r]))

    # header rows: spans, then styling, then the cells themselves
    header, how = 0, None
    if title < nr:
        top = rows[title]
        span = max([c.rowspan for c in top] + [0]) if len(top) >= 2 else 0
        # a cell over several columns ("2008" over Yes | No) makes a second
        # header row only if the row under it holds column names, not data
        # ("Expenditure" over the two label columns of the data rows)
        if len(top) >= 2 and any(1 < c.colspan < nc for c in top) and title + 1 < nr \
                and rows[title + 1] and headerish(title + 1):
            span = max(span, 2)
        if span > 1:
            header, how = min(span, 3), "spans"

    def body_style(col, start):
        return _majority(styles.get((r, col)) for r in range(start, nr))

    def styled_apart(r):
        cs = rows[r]
        diff = sum(1 for c in cs if body_style(c.col, r + 1) is not None
                   and styles[(c.row, c.col)] != body_style(c.col, r + 1))
        return bool(cs) and diff >= max(1, len(cs) / 2)

    style_rows = 0
    for k in range(3):
        r = title + k
        # short codes ("C1", "P2") are names too, over columns of numbers
        codes = r < nr - 1 and len(rows[r]) >= 2 and all(cell_type(c.text) == "text" for c in rows[r]) and all(
            cell_type(c.text) in ("number", "date", "empty") for q in range(r + 1, nr) for c in rows[q])
        if r >= nr - 1 or not styled_apart(r) or not (headerish(r) or codes):
            break
        cs = rows[r]
        # header rows have cells in several columns; one cell is a group label
        # of a multi-level header only if it sits over data columns (not in the
        # first column, where a group heading is) and header rows follow it
        if len(cs) >= 2 or (cs[0].col > 0 and r + 1 < nr - 1 and len(rows[r + 1]) >= 2 and styled_apart(r + 1)):
            style_rows = k + 1
        else:
            break
    if style_rows > header:
        header, how = style_rows, "style"
    first = rows[title] if title < nr else []
    if how is None and first:
        label_row = all(_label_like(c.text) for c in first) and len(first) >= max(2, nc / 2)
        contrast = any(_label_like(c.text) and sum(cell_type(o.text) in ("number", "date")
                                                   for o in grid.cells if o.col == c.col and o.row > title and o.words)
                       >= 0.6 * max(1, sum(1 for o in grid.cells if o.col == c.col and o.row > title and o.words))
                       for c in first)
        if label_row and contrast:
            header, how = 1, "content"
        elif label_row:
            header, how = 1, "content (guess)"
    # a rule across the whole table under the first rows (top / header / bottom
    # rules): the rows above it are the header, also when they are not styled
    x0, y0, x1, y1 = grid.bbox
    rules = sorted(y for y, a, b in hsegs if y0 + 2 < y < y1 - 2 and min(b, x1) - max(a, x0) >= 0.9 * (x1 - x0))
    if rules and how in (None, "content (guess)", "content", "spans") and title < nr:
        bottoms = {}
        for c in grid.cells:
            r = c.row + c.rowspan - 1
            bottoms[r] = max(bottoms.get(r, 0), c.bbox[3])
        k = sum(1 for r in range(title, nr) if bottoms.get(r, y1) <= rules[0] + 2)
        if header < k <= 3 and title + k < nr and all(mostly_names(r) for r in range(title, title + k)) \
                and any(cell_type(c.text) in ("number", "date") for r in range(title + k, nr) for c in rows[r]):
            header, how = k, "the rule under it"
    if how:
        evidence.append(f"{plural(header, 'header row')} by {how}")

    # field list: labels down the left (and in column 3 of a 4-column form)
    layout, kv_how = "grid", None
    if nc in (2, 4):
        lab, val, lst, vst = field_pairs(grid, title, styles)
        labels_ok = labels_fit(lab)
        named = bool(lab) and normalize_text(lab[0]).rstrip(":") in KV_LABEL_HEADERS and \
            normalize_text(val[0]).rstrip(":") in KV_VALUE_HEADERS
        ls, vs_ = _majority(lst), _majority(vst)
        styled = ls is not None and ls != vs_ and sum(s == ls for s in lst) >= 0.8 * len(lst)
        colons = sum(1 for x in lab if x.rstrip().endswith(":"))
        if labels_ok and named:
            layout, kv_how, header, how = "key-value", "its header names a field list", 1, "named header"
        elif labels_ok and styled and how != "style":
            layout, kv_how = "key-value", "labels styled alike in every row, first row like the rest"
        elif labels_ok and colons >= max(2, 0.8 * len(lab)):
            layout, kv_how = "key-value", "labels end with ':'"
        elif labels_ok and how in (None, "content (guess)") and _value_like(val[0]):
            layout, kv_how = "key-value", "first row holds a value where a column name would be"
            uncertain.append("field list recognised from the words alone")
        if layout == "key-value":
            if kv_how != "its header names a field list":
                header = 0
            evidence.append(f"field list: {kv_how}")
    # group headings inside the body: one cell in the first column, bold or
    # running across columns, with data rows after it ("The Asher <msw> ...",
    # "Region: North") - they go into a Group column, not into the header
    # A heading can sit in any column ("For Service at: ..." in Description);
    # it is set apart by spanning columns, by its style, or by starting left of
    # the data under it (outdented). Headings in different styles nest: the
    # first style seen is the outer level ("Current Charges" > "For Service at").
    groups = {}
    if layout == "grid":
        start = title + header
        multi = [r for r in range(start, nr) if len(rows[r]) >= 2]

        def data_style(col):
            return _majority(styles.get((r, col)) for r in multi)

        def data_left(col):
            xs = sorted(min(w.rect.x0 for w in c.words) for r in multi for c in rows[r] if c.col == col)
            return xs[len(xs) // 2] if xs else None

        levels = []
        for r in range(start, nr):
            cs = rows[r]
            # a heading is words or a period ("2010" over the rows of that year)
            if len(cs) != 1 or not any(k in multi for k in range(r + 1, nr)) or \
                    (cell_type(cs[0].text) != "text" and not re.fullmatch(period, cs[0].text.strip(), re.I)):
                continue
            c = cs[0]
            left, ds = data_left(c.col), data_style(c.col)
            outdented = left is not None and min(w.rect.x0 for w in c.words) < left - 5
            styled = ds is not None and styles[(r, c.col)] != ds
            if c.colspan > 1 or styled or outdented:
                look = styles[(r, c.col)]
                if look not in levels:
                    levels.append(look)
                groups[r] = levels.index(look)
        # "label : value" lines one right after another are fields (a form's header block read
        # with its table), not headings: a heading has data rows under it
        kv = {r for r in groups if LABEL_VALUE_RE.match(rows[r][0].text)}
        for r in [r for r in kv if r - 1 in kv or r + 1 in kv]:
            del groups[r]
        if groups:
            evidence.append(f"{plural(len(groups), 'group heading row')} (one cell set apart by spanning, style "
                            f"or indent{', ' + str(len(levels)) + ' levels' if len(levels) > 1 else ''}) "
                            "- put in a Group column")
    if layout == "grid" and how == "content (guess)":
        uncertain.append("header row guessed from the words alone (no styling, no typed values)")
    # rows that may be a wrapped line of the row above: few cells, all under
    # cells of the row above, not a heading, not starting with a date or number
    open_rows = []
    if grid.rows_from == "text lines":
        for r in range(title + header + 1, nr):
            cs, above = rows[r], rows[r - 1]
            if cs and r not in groups and r - 1 not in groups and len(cs) <= max(1, nc // 2) \
                    and {c.col for c in cs} <= {c.col for c in above} and cell_type(cs[0].text) == "text":
                open_rows.append(r)
    if open_rows:
        uncertain.append(f"{plural(len(open_rows), 'row')} that may be wrapped text of the row above")
    if grid.rows_from == "text lines" and grid.joined_lines:
        evidence.append(f"{plural(grid.joined_lines, 'wrapped line')} joined to their row")
    return {"titleRows": title, "headerRows": header, "layout": layout, "continuations": [],
            "groups": groups, "evidence": evidence, "uncertain": uncertain,
            "headerDrawn": how in ("spans", "the rule under it")}  # groups: {row: level}


def grid_rows_text(grid, limit):
    cover = grid.covering()
    out = []
    for r in range(min(grid.n_rows, limit)):
        cells = []
        for j in range(grid.n_cols):
            c = cover.get((r, j))
            if c is None or not c.words:
                cells.append("-")
            elif c.col == j and c.row == r:
                t = c.text
                cells.append((t[:60] + "…" if len(t) > 60 else t) +
                             (f" [across {c.colspan} columns]" if c.colspan > 1 else ""))
            elif c.col != j:
                continue                     # shown once, in its first column
            else:
                cells.append("-")            # a cell from the row above reaching down
        out.append(f"R{r + 1}: " + " | ".join(cells))
    return "\n".join(out)


def ask_table_meaning(page, grid, run, model=VISION_MODEL):
    """The vision model's answers about one grid, checked; (answer, error)."""
    box = pymupdf.Rect(grid.bbox) + (-4, -4, 4, 4)
    longest = max(box.width, box.height, 1)
    zoom = max(1.0, min(4.0, TABLE_LLM_IMAGE_MAX_SIDE / longest))
    png = page.get_pixmap(clip=box, matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")
    prompt = TABLE_MEANING_PROMPT.replace("<<ROWS>>", grid_rows_text(grid, TABLE_LLM_MAX_ROWS))
    key = hashlib.sha256((model + TABLE_LLM_PROMPT_VERSION + prompt).encode() + png).hexdigest()
    path = TABLE_LLM_CACHE / f"{key}.json"
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8")), None
        except Exception:
            pass
    try:
        from ollama import chat
        response = chat(model=model, format="json",
                        messages=[{"role": "user", "content": prompt, "images": [png]}],
                        options={"temperature": 0, "num_ctx": LLM_CONTEXT_TOKENS, "num_predict": 300})
    except Exception as ex:
        return None, f"no answer from {model}: {type(ex).__name__}: {ex}"
    count_usage("tables", response)
    reply = parse_json_reply(response.message.content)
    if not isinstance(reply, dict) or "error" in reply:
        return None, "the model did not return valid JSON"
    TABLE_LLM_CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reply), encoding="utf-8")
    return reply, None


def check_meaning(reply, grid, rules):
    """The model's answer as a decision, or (None, why) if it doesn't fit the grid."""
    def num(key, lo, hi):
        try:
            n = int(reply.get(key, 0) or 0)
        except (TypeError, ValueError):
            raise ValueError(f"{key} is not a number")
        if not lo <= n <= hi:
            raise ValueError(f"{key} = {n} is out of range")
        return n
    try:
        title = num("titleRows", 0, 2)
        header = num("headerRows", 0, 4)
        if title + header >= grid.n_rows:
            raise ValueError("title and header rows leave no data")
        # a title is one cell across the table (as the rules see it): a row of column names is not
        for r in range(title):
            if sum(1 for c in grid.cells if c.row == r and c.words) > 1:
                raise ValueError(f"R{r + 1} is a title row but holds several cells")
        layout = "key-value" if str(reply.get("layout", "")).lower().startswith("key") else "grid"
        corrected = None
        if layout == "key-value":
            # The model only confirms a field list the cells allow: a table of
            # records (invoice lines: description | qty | price | amount) with
            # 4 columns is not two label | value pairs, whatever the model says.
            # Its other answers (header, wrapped rows) are still used.
            problem = field_list_problem(grid, title + header)
            if not problem and header and not named_field_header(grid, title):
                problem = "the header row holds column names, so the rows are records"
            if problem:
                layout, corrected = "grid", f"layout 'key-value' overruled: {problem}"
                if not header:      # its 0 meant "a field list has no header": the rules' header stands
                    title, header = rules["titleRows"], rules["headerRows"]
        if rules.get("headerDrawn") and title + header < rules["titleRows"] + rules["headerRows"]:
            title, header = rules["titleRows"], rules["headerRows"]
            corrected = corrected or "fewer header rows overruled: the PDF draws the header's end"
        cont = []
        for v in reply.get("continuationRows") or []:
            m = re.search(r"\d+", str(v))
            if not m:
                raise ValueError("continuationRows holds something other than row numbers")
            r = int(m.group(0)) - 1
            if not title + header + 1 <= r < min(grid.n_rows, TABLE_LLM_MAX_ROWS):
                raise ValueError(f"R{r + 1} can't continue a row above it")
            if grid.rows_from == "lines":
                raise ValueError(f"R{r + 1}: the PDF draws a line between these rows")
            texts = [[""] * grid.n_cols for _ in range(2)]
            for c in grid.cells:
                if c.words and c.row in (r - 1, r):
                    texts[c.row - r + 1][c.col] = c.text
            if stacks_values(*texts):
                raise ValueError(f"R{r + 1} has a number or date under one of R{r}: a row of its own")
            cont.append(r)
        groups = []
        for v in reply.get("groupRows") or []:     # (not answered: the rules' headings stand)
            m = re.search(r"\d+", str(v))
            if not m:
                raise ValueError("groupRows holds something other than row numbers")
            r = int(m.group(0)) - 1
            if not title + header <= r < min(grid.n_rows, TABLE_LLM_MAX_ROWS):
                raise ValueError(f"R{r + 1} is not below the header")
            groups.append(r)
        if layout == "key-value":
            groups = []
    except ValueError as ex:
        return None, str(ex)
    if "groupRows" not in reply or corrected:     # (a field-list answer has no group rows)
        groups = list(rules["groups"])
    return {"titleRows": title, "headerRows": header, "layout": layout,
            "continuations": sorted(set(cont)),
            "groups": {r: rules["groups"].get(r, 0) for r in sorted(set(groups) - set(cont))},
            "corrected": corrected}, None


def assemble(grid, title_rows, header_rows, layout, continuations, groups=(), keep_empty=False):
    """(columns, rows, title, fields) from the grid and the decisions. Group
    heading rows become a Group column on the rows under them. keep_empty: keep
    columns with no text (columns taken from the table's part on the page before)."""
    nr, nc = grid.n_rows, grid.n_cols
    cover = grid.covering()
    title = " ".join(c.text for c in grid.cells if c.row < title_rows and c.words)
    h0, h1 = title_rows, title_rows + header_rows
    columns = []
    for j in range(nc):
        name, last = "", None
        for r in range(h0, h1):
            c = cover.get((r, j))
            if c is None or not c.words or c.row < h0 or c is last:
                continue
            # a name over several columns is a group ("Q1 / Units"); over its own
            # column only, it is the same name wrapped ("Equipment & Loc. Pos.")
            sep = " / " if last is not None and last.colspan > 1 else " "
            name = f"{name}{sep}{c.text}" if name else c.text
            last = c
        columns.append(name)
    body, labels, group, last_group, path, last_level = [], [], "", False, [], 0
    for r in range(h1, nr):
        row = []
        for j in range(nc):
            c = cover.get((r, j))
            # a cell spanning columns: its value in the first; spanning rows: repeated
            row.append(c.text if c is not None and c.words and c.col == j and c.row >= h1 else "")
        if r in groups:
            text = " ".join(" / ".join(" ".join(w.text for w in ln) for ln in text_lines(c.words))
                            for c in grid.cells if c.row == r and c.words)
            level = groups[r] if isinstance(groups, dict) else 0
            if last_group and level >= last_level:
                path.append(text)            # heading lines one after another build up
            else:
                path = path[:level] + [text]
            last_level = level
            group = " / ".join(path)
            last_group = True
            continue
        last_group = False
        if (r in continuations) and body:
            body[-1] = [f"{a} {b}".strip() for a, b in zip(body[-1], row)]
        else:
            body.append(row)
            labels.append(group)
    keep = [j for j in range(nc) if keep_empty or columns[j] or any(row[j] for row in body)]
    columns = [columns[j] or f"Column {k + 1}" for k, j in enumerate(keep)]
    body = [[row[j] for j in keep] for row in body]
    pairs_kept = [(g, row) for g, row in zip(labels, body) if any(row)]
    body = [row for _, row in pairs_kept]
    if groups and any(g for g, _ in pairs_kept):
        columns = ["Group"] + columns
        body = [[g] + row for g, row in pairs_kept]
    fields = None
    if layout == "key-value" and len(columns) in (2, 4):
        pairs = [(0, 1)] if len(columns) == 2 else [(0, 1), (2, 3)]
        kv = [[r[l].strip().rstrip(":").strip(), r[v]] for r in body for l, v in pairs if r[l] or r[v]]
        fields = as_fields(kv)
        columns, body = ["Field", "Value"], kv
    return columns, body, title, fields


def as_fields(kv):
    """{label: value} of [label, value] pairs; a label seen again gets " (2)"."""
    fields = {}
    for label, value in kv:
        k, i = label or "(no label)", 2
        while k in fields:
            k, i = f"{label or '(no label)'} ({i})", i + 1
        fields[k] = value
    return fields
