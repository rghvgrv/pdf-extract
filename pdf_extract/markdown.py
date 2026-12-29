"""document.md: page markdown, pictures and charts in place; RAG chunks of the text."""
import re
import textwrap

from pdf_extract.config import IMAGE_PLACEHOLDER
from pdf_extract.tables.output import table_to_markdown
from pdf_extract.signatures import is_signature, signature_markdown
from pdf_extract.text import page_range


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
    if e.get("labels"):             # the PDF's own words in the picture, not repeated as OCR
        parts.append("Text in the image: " + " / ".join(e["labels"]))
    text = "" if e.get("labels") or e.get("ocrInPdfText") else (e["ocrText"] or e["visibleText"])   # PDF text: in document.md already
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


TEXT_CHUNK_CHARS = 2000          # one RAG chunk of text; a longer section is split at paragraphs


def text_chunks(pages_md, source):
    """RAG chunks of the text, without tables and chart data (table_chunks.jsonl
    has those): a new chunk at each heading, or when it would pass
    TEXT_CHUNK_CHARS; each starts with its section heading and its pages, so it
    reads on its own. A heading with no text under it joins the next one."""
    out, section, blocks, pages, fresh = [], "", [], [], False

    def close():
        if blocks:
            where = page_range(pages)
            head = (f"{section}\n" if section else "") + f"(text from {source}, page {where})"
            out.append({"id": f"{source}#text-{len(out) + 1}", "text": head + "\n\n" + "\n\n".join(blocks),
                        "metadata": {"source": source, "type": "text", "chunkNumber": len(out) + 1,
                                     "section": section, "pages": where}})
        blocks.clear()
        pages.clear()

    for n, md in sorted(pages_md.items()):
        for block in re.split(r"\n\s*\n", re.sub(r"<!--.*?-->", "", md, flags=re.S)):
            block = "\n".join(ln for ln in block.splitlines() if not ln.lstrip().startswith("|")).strip()
            heading = re.fullmatch(r"#{1,6}\s+(.+)", block)
            if heading:
                close()
                section = f"{section} / {heading[1]}" if fresh else heading[1]
                fresh = True
                continue
            budget = TEXT_CHUNK_CHARS - len(section) - len(source) - 40     # room for the heading lines
            pieces = [block] if len(block) <= budget else \
                [p for ln in block.splitlines() for p in textwrap.wrap(ln, budget)]
            for piece in filter(None, pieces):
                if blocks and sum(len(b) + 2 for b in blocks) + len(piece) > budget:
                    close()
                blocks.append(piece)
                pages.append(n)
                fresh = False
    close()
    return out
