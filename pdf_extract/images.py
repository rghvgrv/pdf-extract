"""Pictures: classify, skip, OCR, codes, vision model, vector charts."""
import re
from collections import Counter

import pymupdf
from docling_core.types.doc import DocItemLabel, TableItem, TextItem

from pdf_extract.config import (BACKGROUND_MIN_CHILD_CHARS, BACKGROUND_PAGE_COVERAGE, CHART_KINDS, CLASSIFICATION_MIN_CONFIDENCE,
    DUPLICATE_IMAGE_MAX_DIFF, MIN_IMAGE_SIDE_PX, SIGNATURE_RENDER_MIN_PX, SPECIAL_KINDS)
from pdf_extract.text import fix_chars
from pdf_extract.figures import is_figure, picture_class
from pdf_extract.geometry import item_rect, page_of
from pdf_extract.scans import mean_confidence, ocr_lines
from pdf_extract.tables.lines import collect_segments
from pdf_extract.llm import ask_vision
from pdf_extract.charts import _chart_number, chart_table, vector_charts
from pdf_extract.signatures import render_clip, signature_context, visual_lines


# ======================================================================
# IMAGES + CHARTS
# ======================================================================

def image_fingerprint(image):
    pixels = list(image.convert("L").resize((16, 16)).getdata())
    average = sum(pixels) / len(pixels)
    return [p > average for p in pixels]


def find_duplicate(fingerprint, seen):
    for name, other in seen:
        if sum(a != b for a, b in zip(fingerprint, other)) <= DUPLICATE_IMAGE_MAX_DIFF:
            return name
    return None


def background_reason(item, doc, page_has_text):
    page_no, rect = item_rect(item, doc)
    if rect is None or page_no not in doc.pages:
        return None
    size = doc.pages[page_no].size
    page_rect = pymupdf.Rect(0, 0, size.width, size.height)
    inter = rect & page_rect
    coverage = inter.get_area() / page_rect.get_area() if not inter.is_empty else 0
    if coverage >= BACKGROUND_PAGE_COVERAGE and page_has_text:
        return f"covers {coverage:.0%} of a page that has its own text"
    captions = {r.cref for r in item.captions}
    stack, chars = [r for r in item.children if r.cref not in captions], 0
    while stack:
        child = stack.pop().resolve(doc)
        stack.extend(getattr(child, "children", []))
        if isinstance(child, TableItem):
            return "a table is drawn on it"
        if isinstance(child, TextItem) and child.label != DocItemLabel.CAPTION:
            chars += len(child.text or "")
    if chars >= BACKGROUND_MIN_CHILD_CHARS:
        return f"{chars} characters of text are drawn on it"
    return None


def decode_codes(path):
    try:
        import cv2
    except ImportError:
        return []
    image = cv2.imread(str(path))
    if image is None:
        return []
    values = []
    try:
        ok, decoded, _, _ = cv2.QRCodeDetector().detectAndDecodeMulti(image)
        if ok:
            values += [{"type": "qr_code", "value": v} for v in decoded if v]
    except Exception:
        pass
    try:
        result = cv2.barcode.BarcodeDetector().detectAndDecode(image)
        texts = result[0] if isinstance(
            result[0], (list, tuple)) else result[1]
        texts = [texts] if isinstance(texts, str) else list(texts or [])
        values += [{"type": "bar_code", "value": v} for v in texts if v]
    except Exception:
        pass
    return values


def vision_not_needed(e):
    """Why the vision model need not see this picture (~3,800 tokens saved): what it would
    add is already read without a model. None when it should be asked."""
    if e["chart"]:                  # before the vision call only a vector chart is set
        return "chart read from the vector drawing"
    if e["kind"] in ("qr_code", "bar_code") and e["codes"]:
        return "code decoded"
    if e["kind"] == "logo" and e["ocrText"].strip():
        return "logo text read by OCR"
    return None


def process_images(pictures, doc, pdf, scanned, do_ocr, paths, models, settings, run):
    """One entry per Docling picture, in document order (skipped ones too, so
    they line up with the markdown's image placeholders)."""
    entries, seen, by_file, counts = [], [], {}, Counter()
    scanned = set(scanned)
    layout = {}

    def page_layout(n):         # text lines + horizontal lines of a page, read once
        if n not in layout:
            p = pdf[n - 1]
            layout[n] = (visual_lines(p), collect_segments(p)
                         ["h"], p.rect.height)
        return layout[n]

    for i, item in run.each(pictures, "pictures"):
        page = page_of(item)
        where = f"image {i}/{len(pictures)} (page {page})"
        kind, confidence = picture_class(item)
        if confidence is not None and confidence < CLASSIFICATION_MIN_CONFIDENCE:
            kind = None
        e = {"file": "", "page": page, "status": "ok", "reason": "", "kind": kind,
             "kindSource": "docling" if kind else None, "kindConfidence": confidence if kind else None,
             "title": "", "description": "", "visibleText": "", "ocrText": "", "ocrConfidence": None,
             "keyFacts": [], "codes": [], "chart": None, "alsoOnPages": []}
        entries.append(e)

        image = item.get_image(doc)
        if image is None:
            e.update(status="error", reason="Docling could not render it")
            run.warn(f"{where}: Docling could not render it")
            continue
        if image.mode not in ("RGB", "RGBA", "L"):
            image = image.convert("RGB")
        rect_page, rect = item_rect(item, doc)

        # a signature is recognised by where it is (label, signature line),
        # before the size check: signatures are often small pictures
        if rect is not None and rect_page and 1 <= rect_page <= len(pdf) and \
                kind not in (SPECIAL_KINDS - {"signature"}) and kind not in CHART_KINDS:
            try:
                evidence, signer = signature_context(
                    rect, *page_layout(rect_page))
            except Exception as ex:
                evidence, signer = [], {}
                run.warn(f"{where}: signature check failed: {ex}")
            if evidence:
                if kind != "signature":
                    kind = "signature"
                    e.update(kind=kind, kindSource="layout",
                             kindConfidence=None)
                e.update(signatureEvidence=evidence, signer=signer)

        tiny = min(image.size) < MIN_IMAGE_SIDE_PX
        if tiny and kind not in SPECIAL_KINDS:
            e.update(status="tiny",
                     reason=f"{image.size[0]}x{image.size[1]} px")
            counts["tiny"] += 1
            continue
        if kind in SPECIAL_KINDS and min(image.size) < SIGNATURE_RENDER_MIN_PX and \
                rect is not None and rect_page and 1 <= rect_page <= len(pdf):
            try:                # Docling's crop is too small to read: render it sharp from the PDF
                image = render_clip(pdf[rect_page - 1], rect)
                e["renderedFromPdf"] = f"{image.size[0]}x{image.size[1]} px"
                tiny = False
            except Exception as ex:
                run.warn(f"{where}: could not re-render it sharper: {ex}")
        is_scan = page in scanned and rect is not None and rect_page in doc.pages and \
            rect.get_area() >= BACKGROUND_PAGE_COVERAGE * \
            doc.pages[rect_page].size.width * doc.pages[rect_page].size.height
        reason = None
        if is_scan:
            reason = "the scanned page itself (its text is read by the page OCR)"
        elif kind not in SPECIAL_KINDS and kind not in CHART_KINDS and not is_figure(item, doc):
            reason = background_reason(item, doc, page not in scanned)
        fingerprint = image_fingerprint(image)
        duplicate_of = None if reason else find_duplicate(fingerprint, seen)

        if reason or duplicate_of:
            status = "skipped" if reason else "duplicate"
            counts[status] += 1
            skipped_dir = paths["images"] / "skipped"
            skipped_dir.mkdir(exist_ok=True)
            name = f"{status}_{counts[status]}.png"
            image.save(skipped_dir / name)
            e.update(file=f"images/skipped/{name}", status=status,
                     reason=reason or f"same image as {duplicate_of}")
            if duplicate_of:
                original = by_file[duplicate_of]
                if page not in original["alsoOnPages"] + [original["page"]]:
                    original["alsoOnPages"].append(page)
                if e["kind"] != "signature":
                    e["kind"] = original["kind"]
                if e["kind"] == "signature":
                    e["sameImageAs"] = duplicate_of
            run.info(f"{where} skipped - {e['reason']}")
            continue

        counts["ok"] += 1
        # a decorative picture leaves "ok" again but keeps its number: its file is saved already
        name = f"image_{counts['ok'] + counts['decorative']}.png"
        image.save(paths["images"] / name)
        e["file"] = f"images/{name}"
        seen.append((e["file"], fingerprint))
        by_file[e["file"]] = e
        run.info(f"{where}{' - ' + kind if kind else ''} ..."
                 + (f" ({'; '.join(e['signatureEvidence'])})" if e.get("signatureEvidence") else ""))

        # a chart drawn as vectors: its data read exactly from the drawing
        if rect is not None and rect_page and 1 <= rect_page <= len(pdf) and page not in scanned \
                and kind not in SPECIAL_KINDS:
            try:
                found = vector_charts(pdf[rect_page - 1], rect)
            except Exception as ex:
                found = []
                run.warn(f"{where}: vector chart could not be read: {ex}")
            if found:
                e["chart"], e["moreCharts"] = found[0], found[1:]     # Docling's box can hold two charts
                if e["kind"] not in CHART_KINDS:
                    e.update(kind=f"{found[0]['chartType']}_chart", kindSource="vector drawing")
                try:
                    caption = item.caption_text(doc) or ""
                except Exception:
                    caption = ""
                e["title"] = found[0]["title"] or caption
                for c in found:
                    run.info(f"   -> {c['chartType'].replace('_', ' ')} chart from the vector drawing"
                             f"{' (' + c['title'] + ')' if c['title'] else ''}: {len(c['rows'])} rows x "
                             f"{len(c['columns'])} columns")
                # the chart's labels Docling read as loose text under the picture are in its table now
                in_table = {x.lower() for c in found for x in [*c["columns"], c["xAxis"], c["yAxis"]]
                            + [v for r in c["rows"] for v in r]}
                words_in = {w.lower() for x in in_table for w in x.split()}
                loose = [ch.resolve(doc) for ch in item.children]
                loose = [t for t in loose if isinstance(t, TextItem) and t.text.strip()
                         and all(w.lower() in words_in or _chart_number(w) is not None for w in t.text.split())]
                if loose:
                    doc.delete_items(node_items=loose)

        # the words drawn in a chart or diagram are its labels, not lines of the page's text
        if is_figure(item, doc):
            captions = {r.cref for r in item.captions}
            labels = [t for ch in item.children if ch.cref not in captions for t in [ch.resolve(doc)]
                      if isinstance(t, TextItem) and t.label != DocItemLabel.CAPTION and t.text.strip()]
            if labels:
                e["labels"] = [t.text.strip() for t in labels]
                doc.delete_items(node_items=labels)

        # OCR on handwriting only gives noise ("J5R"); the signer comes from the printed lines
        if kind != "signature" and settings.ocr and (ocr := models.ocr(run)) is not None:
            try:
                lines = ocr_lines(ocr, str(paths["images"] / name))
                e["ocrText"] = "\n".join(t for t, _, _ in lines)
                e["ocrConfidence"] = mean_confidence(lines)
                # a table or chart Docling took for a picture: its words are PDF text, already in
                # document.md, so the OCR stays in document.json only
                if rect is not None and rect_page and 1 <= rect_page <= len(pdf) and page not in scanned:
                    pdf_words = {w.lower() for x in pdf[rect_page - 1].get_text("words", clip=rect)
                                 for w in re.findall(r"\w+", x[4])}
                    ocr_words = re.findall(r"\w+", e["ocrText"].lower())
                    e["ocrInPdfText"] = bool(ocr_words) and \
                        sum(w in pdf_words for w in ocr_words) >= 0.8 * len(ocr_words)
            except Exception as ex:
                run.error(f"OCR failed on {name}: {ex}")
        e["codes"] = decode_codes(paths["images"] / name)

        if settings.vision and not tiny and (skip := vision_not_needed(e)):
            e["visionSkipped"] = skip
            run.info(f"   -> vision model not asked: {skip}")
        elif settings.vision and not tiny:
            hint = f"An image classifier says it is a {kind.replace('_', ' ')}." if kind else ""
            if e.get("signatureEvidence"):
                hint = ("It is probably a handwritten signature (" + "; ".join(e["signatureEvidence"])
                        + "). Do not try to read a name out of the handwriting.")
            try:
                v = ask_vision(image, hint, settings.vision_model)
            except Exception as ex:
                v = {"error": str(ex)}
                run.error(f"vision model failed on {name}: {ex} - is Ollama running and "
                          f"'{settings.vision_model}' pulled?")
            if "raw" in v:
                run.warn(f"{name}: the vision model did not return valid JSON")
            v_type = re.sub(
                r"[\s-]+", "_", str(v.get("imageType") or "").strip().lower()) or None
            v_type = {"qr": "qr_code", "qrcode": "qr_code",
                      "barcode": "bar_code"}.get(v_type, v_type)
            e.update(title=e["title"] or fix_chars(str(v.get("title") or "").strip()),
                     description=fix_chars(
                         str(v.get("description") or "").strip()),
                     visibleText=fix_chars(
                         str(v.get("visibleText") or "").strip()),
                     keyFacts=[str(x) for x in v.get("keyFacts") or []])
            if not e["kind"] and v_type:
                e["kind"], e["kindSource"] = v_type, "vision"
            if v_type == "decorative" and e["kind"] not in SPECIAL_KINDS and kind not in CHART_KINDS:
                e.update(status="decorative", kind="decorative",
                         reason="vision model: no content (background, pattern, ornament...)")
                counts["ok"] -= 1
                counts["decorative"] += 1
                run.info("   -> decorative, left out of the text")
                continue
            if (kind in CHART_KINDS or v_type == "chart" or v.get("chart")) and not e["chart"]:
                table = chart_table(v.get("chart"))
                chart = v.get("chart") if isinstance(
                    v.get("chart"), dict) else {}
                if table:
                    e["chart"] = {"chartType": chart.get("chartType") or (kind or "").replace("_chart", ""),
                                  "xAxis": chart.get("xAxis") or "", "yAxis": chart.get("yAxis") or "",
                                  "unit": chart.get("unit") or "", "estimated": bool(chart.get("estimated")),
                                  "source": "vision", "columns": table[0], "rows": table[1]}
                    run.info(
                        f"   -> chart data: {len(table[1])} rows x {len(table[0])} columns")
                else:
                    run.warn(
                        f"{name}: looks like a chart, but no data could be read from it")
        if e["codes"]:
            if e["kind"] not in ("qr_code", "bar_code"):
                e["kind"] = e["codes"][0]["type"]
            run.info("   -> decoded: " +
                     ", ".join(c["value"][:60] for c in e["codes"]))
    return entries, counts
