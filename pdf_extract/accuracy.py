"""Accuracy check: text kept per page, table confidence, key facts in the text."""
import re

from pdf_extract.config import PAGE_CHECK_RETENTION, SCAN_LOW_CONFIDENCE
from pdf_extract.text import fix_spacing, normalize_text, page_range, recall_counts, strip_markdown
from pdf_extract.watermarks import region_text


# ======================================================================
# ACCURACY CHECK
# ======================================================================

def alnum(text):
    return re.sub(r"[\W_]+", "", (text or "").lower())


def accuracy_report(pdf, pages_md, furniture_rects, wm, scan_report, tables, charts,
                    analysis, markdown, scanned, settings):
    """Per page: share of the PDF's own words (watermarks, headers and footers
    left out) found in document.md; for scanned pages only the OCR confidence
    (their words come from our own OCR, so there is nothing to compare with). Per
    table: match with the PDF. Per key fact: is the value in the text?"""
    scans = {s["page"]: s for s in scan_report}
    pages, kept_all, total_all, to_check = [], 0, 0, []
    for page in pdf:
        n = page.number + 1
        truth = region_text(page, None, wm, furniture_rects.get(n, []))
        # same clean-up as the output
        truth = "\n".join(fix_spacing(ln) for ln in truth.splitlines())
        # a paragraph joined across a page break now sits on the page before
        target = strip_markdown(pages_md.get(
            n - 1, "") + "\n" + pages_md.get(n, ""))
        kept, total = recall_counts(truth, target)
        scan = scans.get(n)
        source = "text layer" if n not in scanned else \
            ("PaddleOCR (cleaned scan)" if scan and scan.get(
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
            to_check.append({"what": f"page {n}", "why": "; ".join(reasons)})
        pages.append(entry)

    for i, t in enumerate(tables, 1):
        if t["confidence"] == "low":
            to_check.append({"what": f"table {i} (page {page_range([t['page'], t['pageEnd']])})",
                             "why": "; ".join(t["flags"]) or "low confidence"})
    for i, (e, c) in enumerate(charts, 1):
        if c["estimated"]:
            to_check.append({"what": f"chart {i} (page {e['page']})",
                             "why": "values estimated from the axis (no data labels)"})

    facts_found = None
    if analysis.get("keyFacts"):
        plain = normalize_text(strip_markdown(markdown))
        plain_alnum = alnum(plain)
        def has(v):   # "-$3,226.40" matches "(3,226.40)": sign and currency are the model's formatting
            return any(re.search(rf"(?<![\w.]){re.escape(x)}(?![\w.])", plain)
                       for x in {v, v.lstrip("-−+$€£¥ ")} if x)
        for f in analysis["keyFacts"]:
            value = normalize_text(f["value"])
            parts = [p.strip() for p in re.split(r"[,;]\s+", value) if p.strip()]   # "4,812.07" stays whole
            f["foundInText"] = value in plain or \
                (len(alnum(f["value"])) >= 3 and alnum(
                    f["value"]) in plain_alnum) or \
                (len(parts) > 1 and all(has(p) for p in parts))  # a list of a table column's values
        missing = [f for f in analysis["keyFacts"] if not f["foundInText"]]
        facts_found = round(
            (1 - len(missing) / len(analysis["keyFacts"])) * 100, 2)
        for f in missing[:20]:
            to_check.append({"what": f"key fact '{f['field']}: {f['value']}'",
                             "why": "not found in the text (reworded by the model, or made up)"})

    return {"textRetention": round(kept_all / total_all * 100, 2) if total_all else None,
            "pages": pages, "keyFactsFoundInText": facts_found, "toCheck": to_check}
