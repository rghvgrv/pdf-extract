"""document.md: page markdown, pictures and charts in place."""
import re

from pdf_extract.config import IMAGE_PLACEHOLDER
from pdf_extract.tables.output import table_to_markdown
from pdf_extract.signatures import is_signature, signature_markdown


def image_markdown(e):
    if is_signature(e):
        return f"**[Signature]** ({e.get('sameImageAs') or e['file']})\n\n{signature_markdown(e)}"
    if e["status"] != "ok":
        return ""
    if e.get("chart"):
        what = f"Chart: {(e['chart']['chartType'] or 'chart').replace('_', ' ')}"
        what += "" if "chart" in what[7:] or "plot" in what else " chart"
    else:
        what = f"Image: {(e['kind'] or 'image').replace('_', ' ')}"
    parts = [
        f"**[{what}{' - ' + e['title'] if e['title'] else ''}]** ({e['file']})"]
    if e["description"]:
        parts.append(e["description"])
    text = "" if e.get("ocrInPdfText") else (e["ocrText"] or e["visibleText"])   # PDF text: in document.md already
    if text:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        parts.append("Text in the image: " + " / ".join(lines)[:1500])
    if e["codes"]:
        parts.append("Code value: " +
                     "; ".join(c["value"] for c in e["codes"]))
    for k, c in enumerate([e["chart"]] + e.get("moreCharts", []) if e.get("chart") else []):
        if k:
            parts.append(f"**[Chart: {c['chartType'].replace('_', ' ')} chart"
                         f"{' - ' + c['title'] if c.get('title') else ''}]**")
        parts.append(table_to_markdown(c["columns"], c["rows"]))
        if c.get("ticks"):
            parts.append("Axis ticks: " + "; ".join(f"{k}: {', '.join(v)}" for k, v in c["ticks"].items()))
        parts.append(("(Chart data read from the chart's drawing in the PDF" if c.get("source") == "vector"
                      else "(Chart data read by the vision model")
                     + f"{', values estimated from the axis' if c['estimated'] else ''}"
                     f"{', unit: ' + c['unit'] if c['unit'] else ''}.)")
    return "\n\n".join(parts)


# ======================================================================
# MARKDOWN
# ======================================================================

def page_markdowns(doc, entries):
    by_page = {}
    for e in entries:
        by_page.setdefault(e["page"], []).append(e)
    pages = {}
    for n in sorted(doc.pages):
        try:
            # (no "Bar chart" line from Docling's classifier: the image block names the kind)
            md = doc.export_to_markdown(page_no=n, traverse_pictures=True,
                                        image_placeholder=IMAGE_PLACEHOLDER, include_picture_classification=False)
        except TypeError:
            md = doc.export_to_markdown(
                page_no=n, image_placeholder=IMAGE_PLACEHOLDER)
        blocks = [image_markdown(e) for e in by_page.get(n, [])]
        if md.count(IMAGE_PLACEHOLDER) == len(blocks):
            for block in blocks:
                md = md.replace(IMAGE_PLACEHOLDER, block, 1)
        else:
            md = md.replace(IMAGE_PLACEHOLDER, "")
            md += "\n\n" + "\n\n".join(b for b in blocks if b)
        pages[n] = re.sub(r"\n{3,}", "\n\n", md).strip()
    return pages


def join_pages(pages):
    return "\n\n".join(f"<!-- page {n} -->\n\n{md}" for n, md in sorted(pages.items()))


def llm_text(md):
    md = re.sub(r"<!-- page (\d+) -->", r"[Page \1]", md)
    md = re.sub(r"[ \t]{2,}", " ", md)     # padded table cells cost tokens, carry nothing
    return re.sub(r"<!--.*?-->", "", md, flags=re.S)
