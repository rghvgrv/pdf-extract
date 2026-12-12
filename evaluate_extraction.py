"""Compare an extraction output folder against its PDF: text and table retention.
usage: python evaluate.py <pdf> <output folder>"""
import json, re, sys
from collections import Counter
from pathlib import Path
import pymupdf

sys.stdout.reconfigure(encoding="utf-8")
pdf_path, out = sys.argv[1], Path(sys.argv[2])
pdf = pymupdf.open(pdf_path)
HEAD_RE = re.compile(r"^((?:S|R|C)\d+)\s+\[(SIMPLE|COMPLEX)\]")
NOTE_RE = re.compile(r"^(Edge cases|\* |Each 'Qtr'|Total due|Variance =|Legend|The December|Diversion =|Ruling:)")


def toks(text):
    return re.findall(r"\w+", (text or "").lower())


WATERMARK_COLOR = 0xBBBBBB      # the test PDF's tiled "Do Not Pay - Sample"


def page_lines(page):
    """Visible text lines, watermark letters left out: [(y0, y1, x0, x1, text, words)],
    a word = (x0, y0, x1, y1, text). Rotated text is read too."""
    out = []
    for b in page.get_text("rawdict")["blocks"]:
        for l in b.get("lines", []):
            words, cur = [], []
            for s in l["spans"]:
                if s["color"] == WATERMARK_COLOR:
                    continue
                for ch in s["chars"] + [None]:
                    if ch is None or ch["c"].isspace():
                        if cur:
                            r = pymupdf.Rect(cur[0]["bbox"])
                            for c in cur[1:]:
                                r |= pymupdf.Rect(c["bbox"])
                            words.append((r.x0, r.y0, r.x1, r.y1, "".join(c["c"] for c in cur)))
                        cur = []
                    else:
                        cur.append(ch)
            if words:
                out.append((min(w[1] for w in words), max(w[3] for w in words), min(w[0] for w in words),
                            max(w[2] for w in words), " ".join(w[4] for w in words), words))
    return sorted(out)


# ---- expected tables: region under each heading, notes/ruling lines left out
regions = []           # (name, page, Rect)
for page in pdf:
    lines = page_lines(page)
    heads = [(l[0], l[1], HEAD_RE.match(l[4]).group(1)) for l in lines if HEAD_RE.match(l[4])]
    footer_y = page.rect.height - 40
    if not heads and regions:            # a table running on from the page before
        regions.append((regions[-1][0], page.number + 1, pymupdf.Rect(0, 0, page.rect.width, footer_y)))
    for k, (y0, y1, name) in enumerate(heads):
        bottom = heads[k + 1][0] if k + 1 < len(heads) else footer_y
        notes = [l[0] for l in lines if y1 < l[0] < bottom and NOTE_RE.match(l[4]) and not l[4].startswith("Ruling")]
        if notes:
            bottom = min(notes)
        top = max([l[1] for l in lines if y1 < l[0] < bottom and l[4].startswith("Ruling")] + [y1])
        r = pymupdf.Rect(0, top, page.rect.width, bottom)
        if name == "C9":                  # two tables side by side
            regions += [("C9a", page.number + 1, r & pymupdf.Rect(0, 0, 250, 9999)),
                        ("C9b", page.number + 1, r & pymupdf.Rect(250, 0, 9999, 9999))]
        else:
            regions.append((name, page.number + 1, r))

expected = {}
for name, pno, r in regions:
    words = [w for l in page_lines(pdf[pno - 1]) for w in l[5] if pymupdf.Rect(w[:4]).intersects(r)
             and r.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))]
    e = expected.setdefault(name, {"tokens": Counter(), "parts": []})
    e["tokens"] += Counter(t for w in words for t in toks(w[4]))
    e["parts"].append((pno, r))

# ---- extracted tables -> expected table with the biggest overlap
tables = sorted(out.glob("tables/table_*.json"), key=lambda p: int(p.stem.split("_")[1]))
got = {}
for tp in tables:
    t = json.load(open(tp, encoding="utf-8"))
    bbox = pymupdf.Rect(t["grid"]["bbox"]) if t["grid"].get("bbox") else None
    best, score = None, 0
    for name, e in expected.items():
        for pno, r in e["parts"]:
            if pno == t["page"] and bbox is not None:
                s = (bbox & r).get_area() / max(bbox.get_area(), 1)
                if s > score:
                    best, score = name, s
    synth = {"Group"} | {c for c in t["columns"] if re.fullmatch(r"Column \d+(_\d+)?", c)}
    cols = [re.sub(r"_\d+$", "", c) for c in t["columns"] if c not in synth]
    group_cells = [row.get("Group", "") for row in t["data"]]
    # a group heading is repeated on every row it covers: count it once per run
    groups = [g for i, g in enumerate(group_cells) if g and (i == 0 or group_cells[i - 1] != g)]
    data = [v for row in t["data"] for k, v in row.items() if k != "Group"]
    # a column name made of two header rows ("Q1 2026 / Jan") repeats the upper one
    col_tokens = Counter()
    seen_upper = Counter()
    for c in cols:
        parts = c.split(" / ")
        for p in parts[:-1]:
            if seen_upper[p] == 0:
                col_tokens += Counter(toks(p))
            seen_upper[p] += 1
        col_tokens += Counter(toks(parts[-1]))
    tok = col_tokens + Counter(t2 for v in data + groups for t2 in toks(v))
    got.setdefault(best, []).append({"file": tp.name, "tokens": tok, "rows": t["rowCount"], "json": t,
                                     "cols": len(t["columns"]), "page": t["page"], "pageEnd": t["pageEnd"],
                                     "caption": t.get("caption", ""), "confidence": t.get("confidence")})


# ---- structure: header names, row count and probe cells, read off the page images
# probe: ({key column: value, ...}, column, expected value)  or  ("pair", label, value) for forms
TRUTH = {
    "S1": (["Container", "Size", "Pickups per week", "Monthly rate"], 6, [({"Container": "Roll-off"}, "Monthly rate", "$455.00")]),
    "S2": (["Name", "Role", "Phone", "Email"], 5, [({"Name": "Grace Obi"}, "Email", "billing@example.com")]),
    "S3": (["Month", "Invoices", "Amount billed", "Paid on time"], 5, [({"Month": "October"}, "Paid on time", "No")]),
    "S4": (["Code", "Meaning"], 6, [({"Code": "CT"}, "Meaning", "Contamination fee")]),
    "R1": (["Driver", "Route", "Start", "Stops", "Truck"], 5, [({"Driver": "D. Patel"}, "Truck", "T-109")]),
    "R2": (["Material", "Price per ton", "Change", "Buyer"], 6,
           [({"Material": "Glass (mixed)"}, "Price per ton", "-$12.00"), ({"Material": "Glass (mixed)"}, "Change", "0.0%")]),
    "R3": (["Asset ID", "Type", "Site", "In service", "Condition"], 5, [({"Asset ID": "EQ-0433"}, "Condition", "Poor")]),
    "R4": (["Fee", "Unit", "Rate", "Effective"], 6,
           [({"Fee": "Lock service"}, "Rate", "$8.00"), ({"Fee": "Lock service"}, "Effective", "03/01/2027")]),
    "R5": (["Day", "Route A", "Route B", "Route C", "Route D"], 6, [({"Day": "Thursday"}, "Route D", "Lindqvist")]),
    "R6": (["Facility", "County", "Gate fee", "Hours"], 5, [({"Facility": "Quarry MRF"}, "Hours", "05:00-19:00")]),
    "R7": (["Request", "Property", "From", "To", "Date"], 5, [({"Request": "SW-304"}, "To", "30 yd")]),
    "C1": (["Date", "Material", "Description", "Size", "Equipment & Loc. Pos.", "PO/Freq.", "Schedule", "Sub-Total",
            "Tax", "Total"], 19,
           [({"Date": "12/21/2026"}, "Total", "($15.00)"), ({"Date": "12/21/2026"}, "Equipment & Loc. Pos.", "FEL Bin Pos. 2/3"),
            ({"Date": "12/1/2026"}, "PO/Freq.", "P5117742-58241947"), ({"Date": "12/1/2026"}, "Description", "Casters SCode: Franchise")]),
    "C2": (["COVERAGE", "MINIMAL RISK", "LOW RISK", "MODERATE RISK", "HIGH RISK", "OFF-SITE PROFESSIONAL", "EXEMPT",
            "NO INSURANCE REQUIRED"], 14,
           [({"COVERAGE": "Cyber Liability **"}, "HIGH RISK", "$5,000,000"), ({"COVERAGE": "Statutory Limits"}, "Group", "WORKERS' COMPENSATION")]),
    "C3": (["Region", "District", "Stream", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Dec", "FY Total"], 18,
           [({"District": "Elk Bend", "Stream": "Organics"}, "FY Total", "2,877.1"),
            ({"Region": "GRAND TOTAL"}, "FY Total", "38,428.5"), ({"District": "Dunmore", "Stream": "MSW"}, "Q3 2026 / Qtr", "687.4")]),
    "C4": (["Date", "Quantity", "Description", "Charges", "Credits", "Totals"], 13,
           [({"Description": "3 cy Trash Bin 2x wk - removed"}, "Credits", "1,164.16"),
            ({"Description": "Returned payment fee Ref# RTN-88213 (NSF)"}, "Charges", "35.00"),
            ({"Description": "TOTAL AMOUNT DUE BY 12/28/26"}, "Totals", "5,429.13"),
            ({"Description": "Bulk pickup - mattress (2)"}, "Quantity", "1")]),
    "C5": (["ACCT", "DESCRIPTION", "BUDGET", "ACTUAL", "VARIANCE", "VAR %"], 10,
           [({"ACCT": "5130"}, "VARIANCE", "1,417.55"), ({"DESCRIPTION": "Fuel surcharge"}, "BUDGET", "-"),
            ({"DESCRIPTION": "TOTAL WASTE SERVICES"}, "VAR %", "(2.5%)")]),
    "C6": (["#", "Ticket", "Date / Time", "Site", "Container", "Weight (lbs)", "Driver", "Status", "Notes"], 85,
           [({"#": "57"}, "Status", "Missed"), ({"#": "85"}, "Notes", "Overfilled; lid open"),
            ({"#": "3"}, "Notes", "Contaminated - see photo set A")]),
    "C7": (["Site", "Inspector", "Enclosure gate", "Signage posted", "Recycling labels", "Spill kit", "Lid closes",
            "Wash-down log", "Grease bin sealed", "E-waste stored", "Fire lane clear", "Pest bait stations", "Score"], 7,
           [({"Site": "Elk Bend Storage"}, "Score", "5/6"), ({"Site": "Harbor Point"}, "Pest bait stations", "✗")]),
    "C8": ([], None, [("pair", "Account No.", "NWS-0044-18832"), ("pair", "Due Date", "12/28/2026"),
                      ("pair", "Auto-pay", "Enrolled - ACH ****4471"), ("pair", "Customer", "Harbor Point Residences LLC c/o Fictional Property Mgmt"),
                      ("pair", "25 tons", "$38.50")]),
    "C9a": (["Container", "Qty", "Freq"], 4, [({"Container": "30 yd RO"}, "Freq", "On call")]),
    "C9b": (["Month", "Invoiced", "Paid", "Open"], 5, [({"Month": "Oct"}, "Open", "233.10"), ({"Month": "Total"}, "Paid", "14,914.51")]),
    "C10": (["Property", "Landfill (t)", "Recycled (t)", "Diversion"], 10,
            [({"Property": "Elk Bend Storage"}, "2026 / Recycled (t)", "165"), ({"Property": "Elk Bend Storage"}, "Group",
                                                                               "Portfolio B - Retail and storage"),
             ({"Property": "All properties"}, "2025 / Diversion", "28.4%")]),
    "C11": (["Req #", "Requested", "Property", "Change requested", "Status", "Owner"], 6,
            [({"Req #": "CR-1105"}, "Requested", ""), ({"Req #": "CR-1102"}, "Requested", "11/05/2026 (re-filed 11/19)"),
             ({"Req #": "CR-1104"}, "Owner", "P. Raman")]),
}


def norm(s):
    return re.sub(r"[^\w%#*&/✓✗-]+", "", (s or "").lower())


def col_of(cols, name):
    """The column named name; a two-level name matches on its lower part ("Q1 2026 / Jan" ~ Jan)."""
    n = norm(name)
    exact = [c for c in cols if norm(re.sub(r"_\d+$", "", c)) == n]
    return exact[0] if exact else next((c for c in cols if norm(re.sub(r"_\d+$", "", c)).endswith(n)), None)


def check(name, parts):
    if name not in TRUTH:
        return None
    heads, n_rows, probes = TRUTH[name]
    if not parts:
        return {"ok": False, "why": "not found", "score": 0.0}
    t = parts[0]["json"]
    cols, rows = t["columns"], t["data"]
    why, total, good = [], 0, 0
    for h in heads:
        total += 1
        if col_of(cols, h):
            good += 1
        else:
            why.append(f"no column '{h}'")
    if n_rows is not None:
        total += 1
        if len(rows) == n_rows:
            good += 1
        else:
            why.append(f"{len(rows)} rows, not {n_rows}")
    for pr in probes:
        total += 1
        if pr[0] == "pair":
            _, label, value = pr
            hit = any(norm(a) == norm(label) and norm(b) == norm(value)
                      for r in rows for vals in [[v for v in r.values() if v]] for a, b in zip(vals, vals[1:]))
            hit = hit or any(norm(k) == norm(label) and norm(v) == norm(value) for r in rows for k, v in r.items())
            hit = hit or any(norm(r.get("Field", "")) == norm(label) and norm(r.get("Value", "")) == norm(value) for r in rows)
        else:
            keys, col, value = pr
            kc = {col_of(cols, k): v for k, v in keys.items()}
            c = col_of(cols, col)
            hit = None not in kc and c is not None and any(
                all(norm(r.get(k)) == norm(v) for k, v in kc.items()) and norm(r.get(c)) == norm(value) for r in rows)
        if hit:
            good += 1
        else:
            why.append(f"cell {pr[1]}->{pr[2]!r} wrong")
    return {"ok": good == total, "why": "; ".join(why), "score": good / total}

print(f"{'table':6} {'found as':22} {'rows x cols':12} {'content kept':>12} {'extra':>6}  structure")
structure = []
tot_exp = tot_kept = tot_extra = tot_got = 0
for name, e in expected.items():
    exp = e["tokens"]
    parts = got.get(name, [])
    g = sum((p["tokens"] for p in parts), Counter())
    kept = sum((exp & g).values())
    extra = sum((g - exp).values())
    tot_exp += sum(exp.values()); tot_kept += kept; tot_extra += extra; tot_got += sum(g.values())
    shape = ", ".join(f"{p['rows']}x{p['cols']}" for p in parts) or "-"
    files = ", ".join(p["file"].replace("table_", "t").replace(".json", "") for p in parts) or "NOT FOUND"
    st = check(name, parts)
    structure.append(st)
    print(f"{name:6} {files:22} {shape:12} {100 * kept / max(1, sum(exp.values())):11.1f}% {extra:6}  "
          + ("-" if st is None else ("OK" if st["ok"] else f"{100 * st['score']:.0f}%: {st['why']}")))
    missing = exp - g
    if missing and kept / max(1, sum(exp.values())) < 0.999:
        print("        missing:", " ".join(f"{k}" + (f"x{v}" if v > 1 else "") for k, v in list(missing.items())[:25]))
unmatched = got.get(None, [])
done = [x for x in structure if x is not None]
print(f"\nTABLE STRUCTURE: {sum(x['ok'] for x in done)}/{len(done)} tables fully correct; "
      f"{100 * sum(x['score'] for x in done) / len(done):.1f}% of header, row-count and cell checks pass")
print(f"\nTABLE CONTENT RETENTION: {100 * tot_kept / tot_exp:.2f}%  ({tot_kept}/{tot_exp} PDF words of the tables "
      f"found in the extracted tables)")
print(f"TABLE PRECISION: {100 * (tot_got - tot_extra) / max(1, tot_got):.2f}%  ({tot_extra} extracted words not in the PDF table)")
print(f"tables found: {sum(1 for n in expected if got.get(n))}/{len(expected)}; extracted tables not matching any: {len(unmatched)}")

# ---- text retention: every visible PDF word vs document.md
md = (out / "document.md").read_text(encoding="utf-8")
mdt = Counter(toks(md))
allw = Counter(); body = Counter()
for page in pdf:
    for l in page_lines(page):
        c = Counter(toks(l[4]))
        allw += c
        if l[0] < page.rect.height - 40:
            body += c
for label, c in (("all visible words", allw), ("without page footer", body)):
    kept = sum((c & mdt).values())
    print(f"TEXT RETENTION ({label}): {100 * kept / sum(c.values()):.2f}%  ({kept}/{sum(c.values())})")
miss = body - mdt
print("text missing from document.md:", " ".join(f"{k}x{v}" if v > 1 else k for k, v in miss.most_common(40)))
