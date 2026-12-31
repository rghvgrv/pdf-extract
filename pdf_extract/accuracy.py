"""Accuracy check: text kept per page, table confidence, key facts in the text."""
import json
import re
from collections import Counter

from pdf_extract.config import PAGE_CHECK_RETENTION, SCAN_LOW_CONFIDENCE
from pdf_extract.text import fix_spacing, normalize_text, page_range, strip_markdown, tokenize
from pdf_extract.watermarks import region_text


# ======================================================================
# ACCURACY CHECK
# ======================================================================

# "a credit of $15.00" is right for ($15.00) in the PDF: the word says it, not the sign
SIGN_IN_WORDS = re.compile(r"\b(?:credit|refund|loss|lost|discount|deduct|decreas|declin|reduc|drop|fell|fall|down|"
                           r"negative|minus|below|under|less|sav)", re.I)


def in_text(value, text, sign=True):
    """Is the value in the text (both normalized)? See find_text."""
    return next(find_text(value, text, sign), None) is not None


def number_sign(text, start, end):
    """-1, 1, or 0 (cannot tell) for the number at text[start:end]. Negative: -12, −$12, $-12, 12.00-
    and an amount in brackets, (12.00), in a cell, after a colon or a number: in a sentence, "the net pay
    ($12.00)", it can be an aside. A hyphen in 5-10, INV-001 or "- 12" is no minus."""
    before, after = text[max(0, start - 12):start], text[end:end + 3]
    if re.search(r"(?:^|[\s|(:;,$€£₹])[-−][$€£₹]?$", before) or re.match(r"[-−](?![\w$€£₹])", after):
        return -1
    if re.search(r"\(\s*[$€£₹]?$", before) and re.match(r"\s*%?\s*\)", after):
        amount = re.search(r"[$€£₹]$", before) or re.search(r"[.,]\d\d?\d?$", text[start:end])
        return -1 if amount and re.search(r"(?:^|[|:\d%])\s*\(\s*[$€£₹]?$", before) else 0
    return 1


def find_text(value, text, sign=True):
    """The places of the value in the text (see places). sign: a number must have the same sign there,
    when both can be told: $12.00 is not -$12.00."""
    number = re.fullmatch(r"[^\w]*(\d(?:[\d.,' ]*\d)?)\W*", value) if sign else None
    own = number_sign(value, *number.span(1)) if number else 0
    return (m for m in places(value, text) if not own or number_sign(text, m.start(), m.end()) in (0, own))


def places(value, text):
    """Every place of the value in the text (both normalized), as matches. Spacing, punctuation, currency and thousands
    separators and zeros at the end may differ (1,250.00, 1.250,00 or 1250), but it must not be a
    part of a longer number or word ("123" is not in "2026-01-23" or "$5,123"), and a percentage
    must be one in the text too."""
    # thousands separators go, a decimal comma becomes a point: "1.250,00" -> "1250.00"
    value = re.sub(r"(?<![\d.,])\d{1,3}(?:\.\d{3})+(?=,\d{1,2}(?!\d))|(?<![\d.,])\d{1,3}(?:\.\d{3}){2,}(?![\d.,])",
                   lambda m: m[0].replace(".", ""), value)
    value = re.sub(r"(?<![\d,])(\d+),(\d{1,2}|\d{4,})(?![\d,])", r"\1.\2", value)
    # 12.50 = 12.5, 100.00 = 100; 1.000 stays, it can be a thousand
    value = re.sub(r"(?<![\d.,])((?:\d+,)*\d+)\.(\d+)(?!\.?\d)", lambda m: m[0] if len(m[2]) == 3 and len(m[1]) <= 3
                   else f"{m[1]}.{m[2]}".rstrip("0").rstrip("."), value)
    points = {m.start(1) for m in re.finditer(r"(?<![\d.])\d+(\.)\d+(?!\.?\d)", value)}      # not in 31.12.2026
    chars = [(m[1], m[2], m.start(1)) for m in re.finditer(r"([\W_]*)([^\W_])", value)]
    if not chars:
        return re.finditer(re.escape(value), text) if value else iter(())
    pattern = last = ""
    for sep, c, at in chars:
        if last.isdigit() and c.isdigit() and not sep:      # 1234567 = 1,234,567 = 12,34,567
            pattern += r"(?:[\W_](?=\d{3}|\d\d,\d))?"
        elif last.isdigit() and c.isdigit() and sep == ".":  # 12.5 is not 125
            pattern += r"[.,]" if at in points else r"[^\w\s]"
        elif last:
            pattern += r"[\W_]*"
        pattern += re.escape(c)
        last = c
    first = chars[0][1]
    before = r"(?<!\d)(?<!\d[.,])" if first.isdigit() else r"(?<![a-z])" if first.isascii() else ""
    after = r"(?![a-z])" if last.isascii() else ""          # other scripts may write without spaces
    if last.isdigit():                                      # 35 = 35.00, 12.5 = 12.50
        after = (r"0*" if re.search(r"\d\.\d+[\W_]*$", value) else "") + r"(?:[.,]00?)?(?!\d|[.,]\d)"
        if re.search(r"%\s*$", value):
            after += r"\s*(?:%|per ?cent\b|pct\b|prozent\b)"
    return re.finditer(before + pattern + after, text)


def accuracy_report(pdf, pages_md, furniture_rects, wm, scan_report, tables, charts,
                    analysis, markdown, scanned, settings, picture_md=None):
    """Per page: share of the PDF's own words (watermarks, headers and footers
    left out) found in document.md; for scanned pages only the OCR confidence
    (their words come from our own OCR, so there is nothing to compare with). Per
    table: match with the PDF. Per key fact: is the value in the text?
    picture_md: {page: the picture blocks in pages_md}, text that is not the PDF's own."""
    scans = {s["page"]: s for s in scan_report}
    pages, kept_all, total_all, to_check = [], 0, 0, []
    spare = Counter()       # words of the page before in document.md that are not its own
    for page in pdf:
        n = page.number + 1
        truth = region_text(page, None, wm, furniture_rects.get(n, []))
        # same clean-up as the output
        truth = "\n".join(fix_spacing(ln) for ln in truth.splitlines())
        # a paragraph joined across a page break now sits on the page before: words left over
        # there count here, words that page needed itself do not
        words, own = Counter(tokenize(truth)), Counter(tokenize(strip_markdown(pages_md.get(n, ""))))
        found = own + spare
        kept, total = sum((words & found).values()), sum(words.values())
        spare = (found - words) & (own - Counter(tokenize(strip_markdown((picture_md or {}).get(n, "")))))
        scan = scans.get(n)
        source = "text layer" if n not in scanned else \
            ("RapidOCR (cleaned scan)" if scan and scan.get(
                "ocrLines") else "Docling OCR")
        if n in scanned:      # compared with our own OCR text: that would only measure OCR against OCR
            source += " - not measurable: text comes from OCR"
        entry = {"page": n, "source": source, "words": total,
                 "retention": round(kept / total * 100, 2) if total and n not in scanned else None}
        if scan:
            entry["ocrConfidence"] = scan.get("ocrConfidence")
        if total and n not in scanned:
            kept_all, total_all = kept_all + kept, total_all + total
        reasons = []
        if entry["retention"] is not None and entry["retention"] < PAGE_CHECK_RETENTION:
            reasons.append(
                f"only {entry['retention']}% of its words are in document.md")
        if scan and scan.get("ocrConfidence") is not None and scan["ocrConfidence"] < SCAN_LOW_CONFIDENCE:
            reasons.append(f"OCR confidence {scan['ocrConfidence']}")
        if n in scanned and not (scan and scan.get("ocrLines")) and not entry["words"]:
            reasons.append("scanned page with no measurable OCR text")
        if reasons:
            to_check.append({"what": f"page {n}", "why": "; ".join(reasons), "pages": [n]})
        pages.append(entry)

    for i, t in enumerate(tables, 1):
        if t["confidence"] == "low":
            to_check.append({"what": f"table {i} (page {page_range([t['page'], t['pageEnd']])})",
                             "why": "; ".join(t["flags"]) or "low confidence", "table": i})
    for i, (e, c) in enumerate(charts, 1):
        if c["estimated"] or c.get("source") == "vision":
            to_check.append({"what": f"chart {i} (page {e['page']})",
                             "why": "values estimated from the axis (no data labels)" if c["estimated"]
                             else "values read from the picture by the vision model", "chart": i})

    facts_found = None
    if analysis.get("keyFacts"):
        plain = normalize_text(strip_markdown(markdown))
        for f in analysis["keyFacts"]:
            value = normalize_text(f["value"])
            parts = [p.strip() for p in re.split(r"[,;]\s+", value) if p.strip()]   # "4,812.07" stays whole
            sign = not SIGN_IN_WORDS.search(f["field"])
            f["foundInText"] = in_text(value, plain, sign) or \
                (len(parts) > 1 and all(in_text(p, plain, sign) for p in parts))  # a list of a table column's values
        missing = [f for f in analysis["keyFacts"] if not f["foundInText"]]
        facts_found = round(
            (1 - len(missing) / len(analysis["keyFacts"])) * 100, 2)
        for f in missing[:20]:
            to_check.append({"what": f"key fact '{f['field']}: {f['value']}'",
                             "why": "not found in the text (reworded by the model, or made up)"})

    return {"textRetention": round(kept_all / total_all * 100, 2) if total_all else None,
            "pageCheckRetention": PAGE_CHECK_RETENTION,
            "pages": pages, "keyFactsFoundInText": facts_found, "toCheck": to_check}


def mark_chunks(out, to_check):
    """The doubts about a chunk's page, table or chart go into its metadata (toCheck), for rag/ask.py
    to show beside an answer. The chunk files are written before the doubts are known."""
    for path in (out / "text_chunks.jsonl", out / "table_chunks.jsonl"):
        chunks = [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]
        for c in chunks:
            m = c["metadata"]
            first, _, last = m["pages"].partition("-")
            pages = set(range(int(first or 0), int(last or first or 0) + 1))
            why = [d["why"] for d in to_check if pages & set(d.get("pages", ()))
                   or any(k in d and d[k] == m.get(k + "Number") for k in ("table", "chart"))]
            if why:
                m["toCheck"] = why
        if any("toCheck" in c["metadata"] for c in chunks):
            path.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks), encoding="utf-8")
