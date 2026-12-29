"""Tables continuing on the next page."""
import re

from pdf_extract.config import SPLIT_ROW_FIRST_COL_FILL
from pdf_extract.text import normalize_text
from pdf_extract.tables.output import CONFIDENCE_ORDER
from pdf_extract.tables.meaning import stacks_values
from pdf_extract.tables.lines import CONTINUATION_RE


def _data_columns(t):
    return t["columns"][1:] if t["columns"][:1] == ["Group"] else t["columns"]


def continues_on(prev, nxt):
    """Is nxt (first table on its page) the rest of prev (last table on the page
    before)? Docling linking them is enough; otherwise they must have the same
    columns and either the same header, no header of their own, a "Continued"
    marker, or columns at the same positions. A table with a caption of its
    own ("Table 9: ..." after "Table 8: ...") is a new table."""
    cap = nxt.get("caption") or ""
    if cap and not (re.search(r"\bcont(?:inued|'d|d|\.)", cap, re.I) or CONTINUATION_RE.search(cap)) \
            and normalize_text(cap) != normalize_text(prev.get("caption") or ""):
        return False
    if nxt["followsId"] is not None and nxt["followsId"] == prev["itemId"]:
        return True
    a, b = _data_columns(prev), _data_columns(nxt)
    if len(a) != len(b) or prev["layout"]["layout"] != nxt["layout"]["layout"]:
        return False
    if prev.get("continues"):
        return True
    if nxt["layout"]["layout"] == "key-value":
        return False                 # two field lists only join when marked "Continued"
    same_header = nxt["layout"]["headerRows"] >= 1 and _same_header(a, b)
    no_header = nxt["layout"]["headerRows"] == 0 or all(re.fullmatch(r"Column \d+", x) for x in b)
    xa, xb = prev.get("colX") or [], nxt.get("colX") or []
    aligned = bool(xa) and len(xa) == len(xb) and all(abs(p - q) <= 15 for p, q in zip(xa, xb))
    return same_header or (no_header and aligned)


def may_continue(prev, nxt):
    """Could nxt still be the rest of prev when continues_on says no: same
    layout, no caption of its own, prev's column edges known, but another
    number of columns (an empty column on the next page is not found from the
    white space, a header cell read as two). Then nxt is read again with
    prev's columns (extract.py) and merged if continues_on agrees."""
    cap = nxt.get("caption") or ""
    if cap and not (re.search(r"\bcont(?:inued|'d|d|\.)", cap, re.I) or CONTINUATION_RE.search(cap)) \
            and normalize_text(cap) != normalize_text(prev.get("caption") or ""):
        return False
    return bool(prev.get("colX")) and prev["layout"]["layout"] == nxt["layout"]["layout"] != "key-value" \
        and {prev["source"], nxt["source"]} <= {"pdf", "pdf-text"}


def _same_header(a, b):
    """Two header rows alike, also when one wraps its words over another line."""
    def key(cells): return [re.sub(r"[\s\-]+", "", normalize_text(c)) for c in cells]   # noqa: E731
    return key(a) == key(b)


def page_part(t):
    """A table's one page part: {page, bbox, rowStart, rowCount} in rows of the final table."""
    return {"page": t["page"], "bbox": t["grid"].get("bbox"), "rowStart": 0, "rowCount": len(t["rows"])}


def merge_tables(prev, nxt):
    """Append the next page's part of a table to prev; False if the column
    counts differ. Rows on the next page before its first group heading
    belong to the last group of the page before. prev is only changed when
    the parts are joined."""
    p_cols, p_rows = prev["columns"], prev["rows"]
    p_group, n_group = p_cols[:1] == ["Group"], nxt["columns"][:1] == ["Group"]
    if p_group and not n_group:
        nxt = dict(nxt, columns=["Group"] + nxt["columns"], rows=[[""] + list(r) for r in nxt["rows"]])
    elif n_group and not p_group:
        p_cols, p_rows = ["Group"] + p_cols, [[""] + list(r) for r in p_rows]
    if p_cols[:1] == ["Group"] and p_rows:
        carry = p_rows[-1][0]
        rows = [list(r) for r in nxt["rows"]]
        for r in rows:
            if r[0]:
                break
            r[0] = carry
        nxt = dict(nxt, rows=rows)
    if len(p_cols) != len(nxt["columns"]):
        return False
    prev["columns"], prev["rows"] = p_cols, p_rows
    prev.setdefault("parts", [page_part(prev)])
    same_header = _same_header(prev["columns"], nxt["columns"])
    generic = all(re.fullmatch(r"Column \d+", c) for c in nxt["columns"])
    rows = [] if same_header or generic else \
        [["" if re.fullmatch(r"Column \d+", c) else c for c in nxt["columns"]]]
    rows += [list(r) for r in nxt["rows"]]
    rows = [r for r in rows if not _same_header(r, prev["columns"])]
    if rows and prev["rows"]:
        first = rows[0]
        key_fill = sum(1 for r in prev["rows"] if r and r[0]) / len(prev["rows"])
        if not first[0] and any(first[1:]) and key_fill >= SPLIT_ROW_FIRST_COL_FILL \
                and not stacks_values(prev["rows"][-1], first):
            prev["rows"][-1] = [f"{a} {b}".strip() for a, b in zip(prev["rows"][-1], first)]
            rows = rows[1:]      # a split row joined: it counts for the part above
    start = len(prev["rows"])
    prev["parts"].append({**page_part(nxt), "rowStart": start, "rowCount": len(rows)})
    # nxt's spans in prev's grid rows: its data row k becomes row rowStart + k, its own header
    # rows are not in the merged table. Rows joined, dropped or added: unknown (None)
    if prev.get("spans") is not None and nxt.get("spans") is not None and len(rows) == len(nxt["rows"]):
        head, offset = nxt["gridHeaderRows"], prev["gridHeaderRows"] + start - nxt["gridHeaderRows"]
        prev["spans"] = prev["spans"] + [[r + offset, c, rs, cs] for r, c, rs, cs in nxt["spans"] if r >= head]
    else:
        prev["spans"] = None
    prev["rows"] += rows
    if prev["layout"].get("fields") is not None and nxt["layout"].get("fields"):
        for k, v in nxt["layout"]["fields"].items():     # a field list going on over the page
            key, i = k, 2
            while key in prev["layout"]["fields"]:
                key, i = f"{k} ({i})", i + 1
            prev["layout"]["fields"][key] = v
    prev["pageEnd"] = nxt["pageEnd"]
    prev["mergedParts"] += nxt["mergedParts"]
    prev["itemId"] = nxt["itemId"]
    prev["confidence"] = min(prev["confidence"], nxt["confidence"], key=CONFIDENCE_ORDER.get)
    prev["flags"] = prev["flags"] + [f"(page {nxt['page']}) {f}" for f in nxt["flags"]]
    prev["continues"] = nxt.get("continues", False)
    prev["colX"] = nxt.get("colX") or prev.get("colX")
    prev["footnotes"] = prev.get("footnotes", []) + nxt.get("footnotes", [])
    return True


FOOTNOTE_RE = re.compile(r"^(?:\(\d{1,2}\)|\[\d{1,2}\]|\d{1,2}[.)]?\s|[*†‡§]|(?:notes?|source|sources)\b)", re.I)
