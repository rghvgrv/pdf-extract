"""Docling vs MinerU table comparison (8.6): detection, continuation hints, pair and group scores,
greedy assignment, column and row alignment, cell results, structure and four separate measures.

Standard library only (difflib, unicodedata), plus PyMuPDF to read the PDF's own words for the
text-layer check. Works on copies of the tables and never changes a value; needs no Ollama.
Every threshold is in ui/config.py.
"""
import copy
import difflib
import json
import math
import re
import unicodedata
from collections import Counter
from pathlib import Path

from ui import config

CURRENCY = "$€£¥₹"
POINT_SURE = re.compile(r"\d{1,3}(,\d{3})+\.\d+|\d+\.(\d{1,2}|\d{4,})")
COMMA_SURE = re.compile(r"\d{1,3}(\.\d{3})+,\d+|\d+,(\d{1,2}|\d{4,})")
GENERIC = re.compile(r"((column|col)[ _]?\d*|\d+|)")
OK_KINDS = ("equal", "whitespace", "number_format")


# ================================================================ values

def norm(value):
    """NFKC, hyphenated line breaks joined, whitespace collapsed and trimmed."""
    s = unicodedata.normalize("NFKC", str(value if value is not None else ""))
    s = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", s)
    return re.sub(r"\s+", " ", s).strip()


def number(value, comma_decimal=False):
    """(value, has_percent) or None. Thousands separators, currency symbols and a leading + are
    ignored; (12) is -12; the Unicode minus is -. comma_decimal reads 1.234,5 as 1234.5."""
    s = norm(value).replace("−", "-")
    pct = s.endswith("%")
    s = s.rstrip("%").strip(CURRENCY + " ")
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip(CURRENCY + " ")
    if s[:1] in "+-" and s:
        neg, s = neg != (s[0] == "-"), s[1:].strip(CURRENCY + " ")
    thousands, decimal = (".", ",") if comma_decimal else (",", ".")
    if not re.fullmatch(rf"\d{{1,3}}(\{thousands}\d{{3}})*(\{decimal}\d+)?|\d+(\{decimal}\d+)?|\{decimal}\d+", s):
        return None
    v = float(s.replace(thousands, "").replace(decimal, "."))
    return (-v if neg else v, pct)


def comma_style(rows):
    """True when the table's unambiguous numbers mostly use a decimal comma."""
    votes = Counter()
    for row in rows:
        for v in row:
            s = norm(v).strip(CURRENCY + "()%+- ")
            if POINT_SURE.fullmatch(s):
                votes["point"] += 1
            elif COMMA_SURE.fullmatch(s):
                votes["comma"] += 1
    return votes["comma"] > votes["point"]


def key(value, comma=False):
    """What two cells must share to count as the same value; None for an empty cell."""
    s = norm(value)
    if not s:
        return None
    n = number(s, comma)
    return ("n", round(n[0], 9), n[1]) if n else ("t", s.casefold())


def cell_kind(d, m, d_comma=False, m_comma=False):
    if str(d) == str(m):
        return "equal"
    if norm(d) == norm(m):
        return "whitespace"
    nd, nm = number(d, d_comma), number(m, m_comma)
    if nd and nm and nd[1] == nm[1] and math.isclose(nd[0], nm[0], rel_tol=1e-9, abs_tol=1e-12):
        return "number_format"
    return "different"


def tokens(text):
    return re.findall(r"[^\W_]+", norm(text).casefold())


def jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else 1.0


def multiset(a, b):
    a, b = Counter(x for x in a if x is not None), Counter(x for x in b if x is not None)
    total = sum((a | b).values())
    return sum((a & b).values()) / total if total else 1.0


def generic(name):
    return GENERIC.fullmatch(norm(name).casefold()) is not None


def col_type(values, comma):
    vals = [v for v in values if norm(v)]
    if not vals:
        return None
    nums = sum(1 for v in vals if number(v, comma))
    return "number" if nums * 2 > len(vals) else "text"


# ================================================================ units

def make_unit(engine, uid, parts, header, rows, header_rows=1, spans=None):
    """One table as compared. parts: [{page, bbox, rowStart, rowCount}]; spans: [[row, col, rowspan,
    colspan]] in grid rows (header rows first), or None when the engine did not report them."""
    rows = [list(r) for r in rows]
    width = max([len(header)] + [len(r) for r in rows])
    header = list(header) + [""] * (width - len(header))
    rows = [r + [""] * (width - len(r)) for r in rows]
    row_page = [parts[0]["page"]] * len(rows) if parts else [None] * len(rows)
    for p in parts:
        for r in range(p.get("rowStart", 0), min(len(rows), p.get("rowStart", 0) + p.get("rowCount", len(rows)))):
            row_page[r] = p["page"]
    body_spans = header_spans = None
    fill = set()
    if spans is not None:
        body_spans, header_spans = [], []
        for r, c, rs, cs in spans:
            (header_spans if r < header_rows else body_spans).append(
                (r if r < header_rows else r - header_rows, c, rs, cs))
            for dr in range(rs):
                for dc in range(cs):
                    if (dr or dc) and r + dr >= header_rows:
                        fill.add((r + dr - header_rows, c + dc))
    return {"engine": engine, "id": uid, "ids": [uid], "parts": copy.deepcopy(parts), "header": header,
            "headerRows": header_rows, "rows": rows, "row_page": row_page, "spans": body_spans,
            "header_spans": header_spans, "fill": fill, "pages": sorted({p["page"] for p in parts}),
            "comma": comma_style(rows), "repeated": [], "boundaries": boundaries(row_page)}


def boundaries(row_page):
    return [i for i in range(1, len(row_page)) if row_page[i] != row_page[i - 1]]


def page_box(unit, page):
    boxes = [p["bbox"] for p in unit["parts"] if p["page"] == page and p.get("bbox")]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def iou(a, b):
    if not a or not b:
        return 0.0
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def reading_order(units):
    """{(unit id, page): index}: top to bottom, then left to right, per page."""
    out = {}
    for page in sorted({p for u in units for p in u["pages"]}):
        on = sorted((u for u in units if page in u["pages"]), key=lambda u: (page_box(u, page) or [0, 0])[1::-1])
        for i, u in enumerate(on):
            out[(u["id"], page)] = i
    return out


def is_repeat(row, header):
    return [norm(x).casefold() for x in row] == [norm(x).casefold() for x in header] and any(norm(x) for x in header)


# ================================================================ step 2: continuation hints

def continuation(a, b, page_info):
    """Signals that table b (starting on page p+1) continues table a (ending on page p)."""
    pa = [p for p in a["parts"] if p["page"] == a["pages"][-1]][-1]
    pb = [p for p in b["parts"] if p["page"] == b["pages"][0]][0]
    ia, ib = page_info.get(pa["page"], {}), page_info.get(pb["page"], {})

    def frac(y, info):
        top, bottom = info.get("top", 0.0), info.get("bottom", info.get("height", 792.0))
        return (y - top) / (bottom - top) if bottom > top else 0.5

    edge = ((frac(pa["bbox"][3], ia) >= 1 - config.CONTINUATION_EDGE) +
            (frac(pb["bbox"][1], ib) <= config.CONTINUATION_EDGE)) / 2 if pa.get("bbox") and pb.get("bbox") else 0.5
    na, nb = len(a["header"]), len(b["header"])
    head_sim = jaccard(tokens(" ".join(a["header"])), tokens(" ".join(b["header"])))
    cols = 1.0 if na == nb else 0.5 if abs(na - nb) == 1 and head_sim >= 0.5 else 0.0
    xs = 0.0
    if pa.get("bbox") and pb.get("bbox"):
        wa, wb = ia.get("width", 612.0), ib.get("width", 612.0)
        a0, a1, b0, b1 = pa["bbox"][0] / wa, pa["bbox"][2] / wa, pb["bbox"][0] / wb, pb["bbox"][2] / wb
        inter, union = max(0.0, min(a1, b1) - max(a0, b0)), max(a1, b1) - min(a0, b0)
        xs = inter / union if union > 0 else 0.0
        xs = 1.0 if xs >= config.COLUMN_X_OVERLAP_MIN else xs
    kind, head = None, 0.0
    if is_repeat(b["header"], a["header"]):
        kind, head = "repeat", 1.0
    elif na == nb:
        body = [col_type([r[c] for r in a["rows"]], a["comma"]) for c in range(na)]
        first = [col_type([v], a["comma"]) for v in b["header"]]
        pairs = [(x, y) for x, y in zip(body, first) if x and y]
        if pairs and all(x == y for x, y in pairs):
            kind, head = "no_header", 1.0
    signals = {"edge": round(edge, 3), "columns": cols, "x_overlap": round(xs, 3), "header": head}
    score = 0.25 * edge + 0.25 * cols + 0.2 * xs + 0.3 * head
    return {"from": a["id"], "to": b["id"], "score": round(score, 3), "signals": signals, "kind": kind}


def hints(units, page_info):
    """Best next table for each table, when it reaches CONTINUATION_MIN; {from id: hint}."""
    out = {}
    for a in units:
        best = None
        for b in units:
            if b is a or b["pages"][0] != a["pages"][-1] + 1:
                continue
            h = continuation(a, b, page_info)
            # position and column count alone never make a continuation: the header or types must agree
            if h["score"] >= config.CONTINUATION_MIN and h["signals"]["header"] > 0 and \
                    (best is None or h["score"] > best["score"]):
                best = h
        if best:
            out[a["id"]] = best
    taken, final = set(), {}                       # one predecessor per table
    for h in sorted(out.values(), key=lambda h: -h["score"]):
        if h["to"] not in taken:
            taken.add(h["to"])
            final[h["from"]] = h
    return final


def join(units):
    """Several tables as one, in page order. A later table's header row equal to the first one's is
    a repeated header: left out and counted. Any other header row is data (a continuation without
    a repeated header) and is kept as a row."""
    first = units[0]
    j = copy.deepcopy(first)
    j["ids"], j["id"] = [u["id"] for u in units], "+".join(u["id"] for u in units)
    for u in units[1:]:
        offset = len(j["rows"])
        lead = []
        if is_repeat(u["header"], first["header"]):
            j["repeated"].append({"at": offset, "values": list(u["header"]), "page": u["pages"][0]})
        else:
            lead = [list(u["header"])]
        shift = len(lead)
        width = len(j["header"])
        rows = [(r + [""] * width)[:width] for r in lead + u["rows"]]
        j["rows"] += rows
        j["row_page"] += [u["pages"][0]] * shift + u["row_page"]
        j["parts"] += copy.deepcopy(u["parts"])
        if j["spans"] is not None and u["spans"] is not None:
            j["spans"] += [(r + offset + shift, c, rs, cs) for r, c, rs, cs in u["spans"]]
        else:
            j["spans"] = None
        j["fill"] |= {(r + offset + shift, c) for r, c in u["fill"]}
    j["pages"] = sorted({p["page"] for p in j["parts"]})
    j["boundaries"] = boundaries(j["row_page"])
    j["comma"] = comma_style(j["rows"])
    return j


def drop_repeats(t):
    """Rows equal to the header in any part after the first: marked and left out (step 6)."""
    t = copy.deepcopy(t)
    first_page = t["row_page"][0] if t["row_page"] else None
    keep = [i for i, r in enumerate(t["rows"]) if not (t["row_page"][i] != first_page and is_repeat(r, t["header"]))]
    if len(keep) == len(t["rows"]):
        return t
    new_index = {old: new for new, old in enumerate(keep)}
    for i, r in enumerate(t["rows"]):
        if i not in new_index:
            t["repeated"].append({"at": sum(1 for k in keep if k < i), "values": r, "page": t["row_page"][i]})
    t["rows"] = [t["rows"][i] for i in keep]
    t["row_page"] = [t["row_page"][i] for i in keep]
    t["fill"] = {(new_index[r], c) for r, c in t["fill"] if r in new_index}
    if t["spans"] is not None:
        t["spans"] = [(new_index[r], c, rs, cs) for r, c, rs, cs in t["spans"] if r in new_index]
    t["boundaries"] = boundaries(t["row_page"])
    return t


# ================================================================ step 3: pair score

def values(t):
    return [key(v, t["comma"]) for r in t["rows"] for v in r]


def pair_score(d, m, order):
    shared = sorted(set(d["pages"]) & set(m["pages"]))
    s = {"page": len(shared) / len(set(d["pages"]) | set(m["pages"])),
         "box": sum(iou(page_box(d, p), page_box(m, p)) for p in shared) / len(shared) if shared else 0.0,
         "header": jaccard(tokens(" ".join(d["header"])), tokens(" ".join(m["header"]))),
         "content": multiset(values(d), values(m))}
    rd, rm, cd, cm = len(d["rows"]), len(m["rows"]), len(d["header"]), len(m["header"])
    s["structure"] = (min(rd, rm) / max(rd, rm) if max(rd, rm) else 1.0) * (min(cd, cm) / max(cd, cm) if max(cd, cm) else 1.0)
    s["order"] = 0.0
    if shared:
        p = shared[0]
        od = min((order.get((i, p)) for i in d["ids"] if (i, p) in order), default=None)
        om = min((order.get((i, p)) for i in m["ids"] if (i, p) in order), default=None)
        if od is not None and om is not None:
            s["order"] = {0: 1.0, 1: 0.5}.get(abs(od - om), 0.0)
    score = sum(config.MATCH_WEIGHTS[k] * v for k, v in s.items())
    return round(score, 4), {k: round(v, 3) for k, v in s.items()}


# ================================================================ steps 4-5: groups and assignment

def chains(units, links, pages):
    """Maximal runs of linked tables lying inside pages."""
    inside = {u["id"]: u for u in units if set(u["pages"]) <= set(pages)}
    has_prev = {h["to"] for f, h in links.items() if f in inside and h["to"] in inside}
    out = []
    for uid in inside:
        if uid in has_prev:
            continue
        run = [inside[uid]]
        while run[-1]["id"] in links and links[run[-1]["id"]]["to"] in inside:
            run.append(inside[links[run[-1]["id"]]["to"]])
        if len(run) > 1:
            out.append(run)
    return out


def candidates(dl, ml, d_links, m_links, order):
    chained = {u for links in (d_links, m_links) for h in links.values() for u in (h["from"], h["to"])}
    out, best_single = [], {}
    for d in dl:
        for m in ml:
            near = set(d["pages"]) & set(m["pages"]) or (
                (d["id"] in chained or m["id"] in chained) and
                any(abs(a - b) == 1 for a in d["pages"] for b in m["pages"]))
            if not near:
                continue
            score, signals = pair_score(d, m, order)
            for side in (("d", d["id"]), ("m", m["id"])):
                best_single[side] = max(best_single.get(side, 0.0), score)
            if score >= config.MATCH_MIN:
                out.append({"score": score, "signals": signals, "docling": [d], "mineru": [m]})
    for one, many, links, side in ((dl, ml, m_links, "d"), (ml, dl, d_links, "m")):
        for u in one:
            if len(u["pages"]) < 2:
                continue
            best = None
            for run in chains(many, links, u["pages"]):
                for i in range(len(run)):
                    for k in range(i + 2, len(run) + 1):
                        g = join(run[i:k])
                        d, m = (u, g) if side == "d" else (g, u)
                        score, signals = pair_score(d, m, order)
                        if best is None or score > best["score"]:
                            best = {"score": score, "signals": signals, "docling": [u] if side == "d" else run[i:k],
                                    "mineru": run[i:k] if side == "d" else [u], "group": g}
            if best and best["score"] >= config.MATCH_MIN and \
                    best["score"] >= best_single.get((side, u["id"]), 0.0) + config.GROUP_MIN_GAIN:
                out.append(best)
    return out


def assign(cands):
    taken, accepted = set(), []
    for c in sorted(cands, key=lambda c: (-c["score"], -len(c["docling"]) - len(c["mineru"]))):
        ids = {("d", u["id"]) for u in c["docling"]} | {("m", u["id"]) for u in c["mineru"]}
        if ids & taken:
            continue
        taken |= ids
        accepted.append(c)
    return accepted


# ================================================================ steps 6-9: one match in detail

def map_columns(d, m):
    sims = []
    for i, hd in enumerate(d["header"]):
        cd = [key(r[i], d["comma"]) for r in d["rows"]]
        for j, hm in enumerate(m["header"]):
            cm = [key(r[j], m["comma"]) for r in m["rows"]]
            content = multiset(cd, cm)
            if generic(hd) or generic(hm):
                sim = content
            else:
                head = 1.0 if norm(hd).casefold() == norm(hm).casefold() else jaccard(tokens(hd), tokens(hm))
                sim = 0.6 * head + 0.4 * content
            sims.append((sim, i, j))
    used_d, used_m, mapping = set(), set(), []
    for sim, i, j in sorted(sims, key=lambda x: (-x[0], abs(x[1] - x[2]))):
        if sim >= 0.3 and i not in used_d and j not in used_m:
            used_d.add(i)
            used_m.add(j)
            mapping.append((i, j))
    mapping.sort()
    js = [j for _, j in mapping]
    return {"mapping": [list(p) for p in mapping],
            "missing": [i for i in range(len(d["header"])) if i not in used_d],
            "extra": [j for j in range(len(m["header"])) if j not in used_m],
            "shifted": any(i != j for i, j in mapping),
            "order_changed": js != sorted(js)}


def align_rows(d, m, mapping):
    sig_d = [tuple(key(r[i], d["comma"]) for i, _ in mapping) for r in d["rows"]]
    sig_m = [tuple(key(r[j], m["comma"]) for _, j in mapping) for r in m["rows"]]

    def sim(a, b):
        if not mapping:
            return 0.0
        return sum(1 for (i, j) in mapping if cell_kind(d["rows"][a][i], m["rows"][b][j], d["comma"], m["comma"])
                   in OK_KINDS) / len(mapping)

    pairs = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, sig_d, sig_m, autojunk=False).get_opcodes():
        if tag == "equal":
            pairs += [(i1 + k, j1 + k) for k in range(i2 - i1)]
        elif tag == "delete":
            pairs += [(i, None) for i in range(i1, i2)]
        elif tag == "insert":
            pairs += [(None, j) for j in range(j1, j2)]
        else:
            j = j1
            for i in range(i1, i2):
                hit = next((jj for jj in range(j, j2) if sim(i, jj) >= config.ROW_PAIR_MIN), None)
                if hit is None:
                    pairs.append((i, None))
                    continue
                pairs += [(None, jj) for jj in range(j, hit)] + [(i, hit)]
                j = hit + 1
            pairs += [(None, jj) for jj in range(j, j2)]
    return pairs


def gaps(pairs, d, m):
    """Unpaired rows at a page boundary of either side: "rows missing between pages p and p+1"."""
    out = []
    for n, (i, j) in enumerate(pairs):
        if (i is None) == (j is None):
            continue
        side, idx, t, o = ("docling", i, d, m) if j is None else ("mineru", j, m, d)
        rp = t["row_page"]
        found = None
        if idx > 0 and rp[idx - 1] != rp[idx]:
            found = (rp[idx - 1], rp[idx])
        elif idx + 1 < len(rp) and rp[idx + 1] != rp[idx]:
            found = (rp[idx], rp[idx + 1])
        else:
            other = 1 if side == "docling" else 0
            prev = next((p[other] for p in reversed(pairs[:n]) if p[0] is not None and p[1] is not None), None)
            nxt = next((p[other] for p in pairs[n + 1:] if p[0] is not None and p[1] is not None), None)
            if prev is not None and nxt is not None and o["row_page"][prev] != o["row_page"][nxt]:
                found = (o["row_page"][prev], o["row_page"][nxt])
        if found:
            out.append({"missing_in": "mineru" if side == "docling" else "docling", "row": idx,
                        "pages": list(found), "text": f"rows missing between pages {found[0]} and {found[1]}"})
    return out


def compare_spans(d, m, pairs, mapping):
    if d["spans"] is None or m["spans"] is None:
        return {"only_docling": [], "only_mineru": [],
                "unknown": [e for e, t in (("docling", d), ("mineru", m)) if t["spans"] is None]}
    row_of = {j: i for i, j in pairs if i is not None and j is not None}
    col_of = {j: i for i, j in mapping}
    ds = {tuple(s) for s in d["spans"]}
    ms, only_m = set(), []
    for r, c, rs, cs in m["spans"]:
        if r in row_of and c in col_of:
            ms.add((row_of[r], col_of[c], rs, cs))
        else:
            only_m.append([r, c, rs, cs])
    hd = {tuple(s) for s in d["header_spans"] or []}
    hm = {(r, col_of[c], rs, cs) for r, c, rs, cs in m["header_spans"] or [] if c in col_of}
    return {"only_docling": sorted([list(s) for s in ds - ms] + [["header", *s] for s in hd - hm], key=str),
            "only_mineru": sorted([list(s) for s in ms - ds] + only_m + [["header", *s] for s in hm - hd], key=str),
            "unknown": []}


def text_layer(t, words):
    """Share of non-empty cells whose tokens all appear in the PDF's words inside the table's box."""
    if words is None:
        return None, False
    found = total = 0
    verifiable = False
    for page in t["pages"]:
        page_words = words.get(page)
        box = page_box(t, page)
        if not page_words or not box:
            continue
        verifiable = True
        x0, y0, x1, y1 = box[0] - 3, box[1] - 3, box[2] + 3, box[3] + 3
        inside = Counter(tok for (a, b, c, e, w) in page_words
                         if a >= x0 - 2 and c <= x1 + 2 and b >= y0 - 2 and e <= y1 + 2 for tok in tokens(w))
        for r, row in enumerate(t["rows"]):
            if t["row_page"][r] != page:
                continue
            for v in row:
                toks = tokens(v)
                if toks:
                    total += 1
                    found += all(inside[x] for x in toks)
    if not verifiable or not total:
        return None, verifiable
    return round(found / total, 4), True


def detail(match, words):
    d = drop_repeats(join(match["docling"]) if len(match["docling"]) > 1 else match["docling"][0])
    m = drop_repeats(join(match["mineru"]) if len(match["mineru"]) > 1 else match["mineru"][0])
    cols = map_columns(d, m)
    mapping = [tuple(p) for p in cols["mapping"]]
    pairs = align_rows(d, m, mapping)
    counts = Counter({k: 0 for k in ("equal", "whitespace", "number_format", "different", "missing", "extra")})
    diffs, view = [], []
    paired = [(i, j) for i, j in pairs if i is not None and j is not None]
    rep_d, rep_m = list(d["repeated"]), list(m["repeated"])
    for i, j in pairs:
        while rep_d and i is not None and rep_d[0]["at"] <= i:
            view.append({"d": None, "m": None, "dv": rep_d.pop(0)["values"], "mv": None, "repeated": "docling"})
        while rep_m and j is not None and rep_m[0]["at"] <= j:
            view.append({"d": None, "m": None, "dv": None, "mv": rep_m.pop(0)["values"], "repeated": "mineru"})
        dk, mk = ["missing"] * len(d["header"]), ["extra"] * len(m["header"])
        if i is not None and j is not None:
            for ci, cj in mapping:
                kind = cell_kind(d["rows"][i][ci], m["rows"][j][cj], d["comma"], m["comma"])
                dk[ci] = mk[cj] = kind
                if (i, ci) in d["fill"] or (j, cj) in m["fill"]:
                    continue                      # a span's copies are compared once, as its anchor
                counts[kind] += 1
                if kind != "equal":
                    diffs.append({"docling": [i, ci], "mineru": [j, cj], "kind": kind,
                                  "docling_value": d["rows"][i][ci], "mineru_value": m["rows"][j][cj]})
            counts["missing"] += len(cols["missing"])
            counts["extra"] += len(cols["extra"])
        elif j is None:
            counts["missing"] += len(mapping) + len(cols["missing"])
        else:
            counts["extra"] += len(mapping) + len(cols["extra"])
        view.append({"d": i, "m": j, "dv": d["rows"][i] if i is not None else None,
                     "mv": m["rows"][j] if j is not None else None, "dk": dk, "mk": mk})
    view += [{"d": None, "m": None, "dv": r["values"], "mv": None, "repeated": "docling"} for r in rep_d]
    view += [{"d": None, "m": None, "dv": None, "mv": r["values"], "repeated": "mineru"} for r in rep_m]

    spans = compare_spans(d, m, pairs, mapping)
    empty = [sum(1 for r in t["rows"] for v in r if not norm(v)) for t in (d, m)]
    col_head_diffs = [{"docling": i, "mineru": j, "docling_header": d["header"][i], "mineru_header": m["header"][j]}
                      for i, j in mapping if norm(d["header"][i]).casefold() != norm(m["header"][j]).casefold()]
    first = mapping[0] if mapping and mapping[0][0] == 0 else None
    row_head = sum(1 for i, j in paired if first and cell_kind(d["rows"][i][0], m["rows"][j][first[1]],
                                                                 d["comma"], m["comma"]) not in OK_KINDS)
    problems = []
    if cols["shifted"]:
        problems.append("column shift")
    if cols["order_changed"]:
        problems.append("columns in another order")
    missing_rows = [i for i, j in pairs if j is None]
    extra_rows = [j for i, j in pairs if i is None]
    if len(missing_rows) == 1 and len(extra_rows) == 1:
        problems.append("rows off by one")
    structure = {
        "rows": [len(d["rows"]), len(m["rows"])], "columns": [len(d["header"]), len(m["header"])],
        "header_rows": [d["headerRows"], m["headerRows"]], "column_header_diffs": col_head_diffs,
        "row_header_diffs": row_head,
        "merged_cells": [len(d["spans"]) if d["spans"] is not None else "unknown",
                         len(m["spans"]) if m["spans"] is not None else "unknown"],
        "empty_cells": empty, "repeated_headers_removed": [len(d["repeated"]), len(m["repeated"])],
        "orientation": "unknown", "alignment": problems}
    compared = sum(counts.values())
    agreement = round(sum(counts[k] for k in OK_KINDS) / compared, 4) if compared else None
    parts = [min(len(d["rows"]), len(m["rows"])) / max(len(d["rows"]), len(m["rows"]), 1),
             min(len(d["header"]), len(m["header"])) / max(len(d["header"]), len(m["header"]), 1),
             1.0 if d["headerRows"] == m["headerRows"] else 0.0]
    if not spans["unknown"]:
        ds, ms = len(d["spans"]), len(m["spans"])
        parts.append(1.0 if ds + ms == 0 else 1 - (len(spans["only_docling"]) + len(spans["only_mineru"])) / (ds + ms))
    tl_d, ver_d = text_layer(d, words)
    tl_m, ver_m = text_layer(m, words)
    return {
        "docling_table": d, "mineru_table": m,
        "structure": structure, "columns": cols,
        "rows": {"missing_in_mineru": missing_rows, "missing_in_docling": extra_rows,
                 "repeated_headers": {"docling": len(d["repeated"]), "mineru": len(m["repeated"])},
                 "page_boundary_gaps": gaps(pairs, d, m), "pairs": [list(p) for p in pairs]},
        "cells": {**counts, "diffs": diffs},
        "spans": spans,
        "measures": {"agreement": agreement, "structure": round(sum(parts) / len(parts), 4),
                     "content": round(multiset(values(d), values(m)), 4),
                     "text_layer": {"docling": tl_d, "mineru": tl_m, "verifiable": ver_d or ver_m}},
        "view": {"docling_header": d["header"], "mineru_header": m["header"], "rows": view},
    }


# ================================================================ whole comparison

def compare_units(docling, mineru, page_info=None, words=None, pages=None):
    """compare.json from two lists of units (make_unit). Inputs are deep-copied, never changed."""
    dl, ml = copy.deepcopy(docling), copy.deepcopy(mineru)
    page_info = page_info or {}
    d_links, m_links = hints(dl, page_info), hints(ml, page_info)
    order = {**reading_order(dl), **reading_order(ml)}
    accepted = assign(candidates(dl, ml, d_links, m_links, order))
    matches = []
    lo, hi = config.MATCH_REVIEW_BAND
    for n, c in enumerate(sorted(accepted, key=lambda c: (min(p for u in c["docling"] for p in u["pages"]),
                                                          c["docling"][0]["id"])), 1):
        nd, nm = len(c["docling"]), len(c["mineru"])
        kind = "one_to_one" if nd == nm == 1 else "one_to_many" if nd == 1 else "many_to_one"
        info = detail(c, words)
        d_pages = sorted({p for u in c["docling"] for p in u["pages"]})
        m_pages = sorted({p for u in c["mineru"] for p in u["pages"]})
        links = [h for links in (d_links, m_links) for h in links.values()
                 if {h["from"], h["to"]} <= {u["id"] for u in c["docling"] + c["mineru"]}]
        info.pop("docling_table")
        info.pop("mineru_table")
        matches.append({"id": f"m{n}", "type": kind, "docling": [u["id"] for u in c["docling"]],
                        "mineru": [u["id"] for u in c["mineru"]], "score": c["score"],
                        "uncertain": lo <= c["score"] < hi, "signals": c["signals"],
                        "pages": {"docling": prange(d_pages), "mineru": prange(m_pages)},
                        "continuations": links, **info})
    used_d = {i for x in matches for i in x["docling"]}
    used_m = {i for x in matches for i in x["mineru"]}
    unmatched = {"docling": [{"id": u["id"], "pages": prange(u["pages"])} for u in dl if u["id"] not in used_d],
                 "mineru": [{"id": u["id"], "pages": prange(u["pages"])} for u in ml if u["id"] not in used_m]}
    all_pages = sorted({p for u in dl + ml for p in u["pages"]} | set((pages or {}).keys()))
    page_rows = [{"page": p, "docling_tables": sum(1 for u in dl if p in u["pages"]),
                  "mineru_tables": sum(1 for u in ml if p in u["pages"]),
                  "docling_text_kept": (pages or {}).get(p, {}).get("docling"),
                  "mineru_text_kept": (pages or {}).get(p, {}).get("mineru")} for p in all_pages]
    return {"summary": {"docling_tables": len(dl), "mineru_tables": len(ml), "matched": len(matches),
                        "split": sum(1 for x in matches if x["type"] == "one_to_many"),
                        "merged": sum(1 for x in matches if x["type"] == "many_to_one"),
                        "uncertain": sum(1 for x in matches if x["uncertain"]),
                        "only_docling": len(unmatched["docling"]), "only_mineru": len(unmatched["mineru"])},
            "pages": page_rows,
            "continuations": {"docling": list(d_links.values()), "mineru": list(m_links.values())},
            "matches": matches, "unmatched": unmatched}


def prange(pages):
    pages = sorted(pages)
    return "" if not pages else str(pages[0]) if pages[0] == pages[-1] else f"{pages[0]}-{pages[-1]}"


# ================================================================ output folders

def load_units(folder, engine):
    """Units from an output folder (document.json tables[] + tables/table_N.json), read only."""
    folder = Path(folder)
    doc = json.loads((folder / "document.json").read_text(encoding="utf-8"))
    units = []
    for t in doc.get("tables", []):
        tj = json.loads((folder / t["json"]).read_text(encoding="utf-8"))
        keys = tj.get("columns") or []
        rows = [[str(r.get(k, "") if r.get(k) is not None else "") for k in keys] for r in tj.get("data", [])]
        parts = t.get("parts") or [{"page": tj.get("page") or int(str(t["pages"]).split("-")[0]),
                                    "bbox": t.get("bbox"), "rowStart": 0, "rowCount": len(rows)}]
        header_rows = tj.get("gridHeaderRows") or tj.get("headerRows") or 1
        units.append(make_unit(engine, f"t{t['tableNumber']}", parts, t.get("columns") or keys, rows,
                               header_rows, tj.get("spans")))
    kept = {p["page"]: p.get("retention") for p in (doc.get("quality") or {}).get("pages", [])}
    return units, kept


def pdf_pages(pdf_path):
    """page_info (size and text area per page) and words per page, from the PDF itself."""
    import pymupdf
    info, words = {}, {}
    with pymupdf.open(pdf_path) as pdf:
        for i, page in enumerate(pdf, 1):
            ws = page.get_text("words")
            words[i] = [(w[0], w[1], w[2], w[3], w[4]) for w in ws]
            top = min((w[1] for w in ws), default=0.0)
            bottom = max((w[3] for w in ws), default=page.rect.height)
            info[i] = {"width": page.rect.width, "height": page.rect.height, "top": top, "bottom": bottom}
    return info, words


def compare_folders(docling_dir, mineru_dir, pdf_path):
    dl, d_kept = load_units(docling_dir, "docling")
    ml, m_kept = load_units(mineru_dir, "mineru")
    info, words = pdf_pages(pdf_path)
    pages = {p: {"docling": d_kept.get(p), "mineru": m_kept.get(p)} for p in info}
    return compare_units(dl, ml, info, words, pages)


def save(result, path):
    Path(path).write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
