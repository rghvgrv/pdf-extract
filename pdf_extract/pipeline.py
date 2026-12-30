"""The seven steps for one PDF."""
import json
import re
import time
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import pandas as pd
import pymupdf
from docling_core.types.doc import PictureItem, TableItem, TextItem

from pdf_extract.config import CHART_KINDS, NOT_CONTENT_LABELS, RECOVER_BELOW_RECALL, TEXT_LAYER_MIN_CHARS
from pdf_extract.runlog import Run, SEP, log, plural
from pdf_extract.text import make_unique, page_range, save_json, strip_markdown, word_recall
from pdf_extract.facts import contact_sources, find_contacts, form_fields_markdown, pdf_facts
from pdf_extract.figures import is_table_picture
from pdf_extract.geometry import item_rect, overlap_share, walk
from pdf_extract.scans import has_gaps, prepare_scans
from pdf_extract.checkboxes import place_fields, scan_marks
from pdf_extract.watermarks import detect_watermarks, remove_watermarks
from pdf_extract.cleanup import (clean_docling_text, column_order, fill_empty_pages, fix_table_captions, formulas_as_text,
                                headers_and_footers, hyphen_facts, join_split_paragraphs, split_over_columns)
from pdf_extract.tables.lines import collect_segments
from pdf_extract.tables.output import table_chunks, table_to_markdown
from pdf_extract.tables.extract import extract_tables
from pdf_extract.images import process_images
from pdf_extract.llm import LLM_USAGE
from pdf_extract.signatures import (drawn_signatures, is_signature, render_clip, signature_markdown, visual_lines)
from pdf_extract.markdown import image_markdown, join_pages, page_markdowns, text_chunks
from pdf_extract.analysis import analyse
from pdf_extract.accuracy import accuracy_report, mark_chunks
from pdf_extract.ai_score import ai_score
from pdf_extract.rebuild import rebuild_and_compare, text_items


# ======================================================================
# PIPELINE - one PDF
# ======================================================================

def make_paths(run_dir, pdf_path):
    base = re.sub(
        r"[^\w.-]+", "_", f"{pdf_path.resolve().parent.name}_{pdf_path.stem}").strip("_")
    out, n = run_dir / base, 2
    while out.exists():
        out, n = run_dir / f"{base}_{n}", n + 1
    paths = {"out": out, "tables": out / "tables", "charts": out / "charts",
             "images": out / "images", "attachments": out / "attachments"}
    for key in ("tables", "charts", "images"):
        paths[key].mkdir(parents=True, exist_ok=True)
    return paths


def save_table(folder, prefix, number, columns, rows, extra):
    columns = make_unique(columns)
    rows = [list(r) + [""] * (len(columns) - len(r)) for r in rows]
    pd.DataFrame(rows, columns=columns).to_csv(folder / f"{prefix}_{number}.csv",
                                               index=False, encoding="utf-8-sig")
    save_json(folder / f"{prefix}_{number}.json",
              {f"{prefix}Number": number, **extra, "columns": columns,
               "rowCount": len(rows), "data": [dict(zip(columns, r)) for r in rows]})


def sideways(page):
    """The clockwise turn (0, 90, 180, 270) that sets the page's text upright: 0 unless nearly all
    of it runs one other way."""
    chars = Counter()
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", []):
            chars[tuple(round(v) for v in line["dir"])] += sum(len(s["text"].strip()) for s in line["spans"])
    (way, n), = chars.most_common(1) or [((1, 0), 0)]
    if n < TEXT_LAYER_MIN_CHARS or n < 0.9 * sum(chars.values()):
        return 0
    return {(0, -1): 90, (-1, 0): 180, (0, 1): 270}.get(way, 0)


def repaired_copy(pdf_path, out_path):
    """A damaged PDF drawn anew: every page with what can still be read of it."""
    with pymupdf.open(pdf_path) as pdf:
        Path(out_path).write_bytes(pdf.convert_to_pdf())
    return out_path


def process_pdf(pdf_path, run_dir, settings, models, label="", on_event=None, should_stop=None):
    """One PDF. on_event / should_stop: see Run; a cancel raises runlog.Cancelled to the caller."""
    run = Run(f"{label}{pdf_path.name}", on_event, should_stop)
    paths = make_paths(run_dir, pdf_path)
    started = time.time()
    LLM_USAGE.clear()

    # ---------------- 1. PARSE ----------------
    with run.step("1/7 PARSE (scans cleaned + Docling)") as notes:
        with pymupdf.open(pdf_path) as original:
            if original.needs_pass:
                raise RuntimeError(
                    "the PDF is password protected - remove the password and run again")
            # a /Rotate page keeps its words sideways in page space: turn it
            # upright first, or every table comes out transposed
            turned = [page for page in original if page.rotation]
            for page in turned:
                page.remove_rotation()
            # a page set sideways without /Rotate (a wide table on an upright sheet)
            for page in original:
                turn = sideways(page)
                if turn:
                    page.set_rotation(turn)
                    page.remove_rotation()
                    turned += [page] if page not in turned else []
            src = pdf_path
            if turned:
                src = paths["out"] / "upright.pdf"
                original.save(src)
                run.info(f"{plural(len(turned), 'rotated page')} turned upright")
            damaged = original.is_repaired       # cut off, or its index is broken
            empty = [p.number + 1 for p in original if damaged and not p.get_text().strip() and not p.get_images()]
            facts = pdf_facts(original, pdf_path, paths["attachments"], run)
        scanned = facts["scannedPages"]
        work_path, scan_report = prepare_scans(src, scanned, paths["out"] / "scans_cleaned.pdf",
                                               models, settings, run)
        marks = {n: scan_marks({}) for n in scanned} | {e["page"]: scan_marks(e) for e in scan_report}
        # Docling's own OCR replaces what our text layer says, with more mistakes: only for the gaps in it
        do_ocr = settings.docling_ocr == "on" or settings.docling_ocr == "auto" and bool(scanned) and (
            settings.scan_ocr != "paddle" or not scan_report or has_gaps(scan_report))
        run.info(f"Docling OCR {'on' if do_ocr else 'off'}"
                 + (f" ({plural(len(scanned), 'scanned page')})" if scanned else " (every page has text)"))
        try:
            conversion = models.convert(work_path, do_ocr, run)
        except Exception as ex:
            if not damaged or work_path != pdf_path:
                raise
            run.warn(f"Docling cannot read the damaged file ({ex}) - the pages that could be saved are used")
            src = work_path = repaired_copy(pdf_path, paths["out"] / "repaired.pdf")
            conversion = models.convert(work_path, do_ocr, run)
        status = getattr(conversion.status, "name", str(conversion.status))
        if status != "SUCCESS":
            run.warn(f"Docling status is {status} - some pages may be missing")
        doc = conversion.document
        notes.append(f"{plural(len(doc.pages), 'page')}"
                     + (f", {sum('failed' not in s for s in scan_report)} scanned pages cleaned" if scan_report else ""))

    with pymupdf.open(work_path) as pdf:
        # ---------------- 2. CLEAN TEXT ----------------
        with run.step("2/7 CLEAN TEXT (watermarks, headers/footers, split paragraphs, spacing)") as notes:
            wm = detect_watermarks(pdf)
            wm_removed = remove_watermarks(doc, wm)
            filled = fill_empty_pages(doc, pdf, wm, scanned, run)
            place_fields(doc, pdf, wm, marks, run)
            split_over_columns(doc, pdf, scanned)
            reordered = column_order(doc)
            # one log line per watermark: lines of one tiled phrase cut at
            # different places ("o Not Pay - Sample  Do Not ...") are the same
            seen = {}
            for w in wm.found:
                key = frozenset(x for x, n in Counter(w["text"].lower().split()).items() if n >= 2) or w["text"]
                g = seen.setdefault(key, {"text": w["text"], "lines": 0, "pages": set(), "signals": []})
                g["lines"] += 1
                g["pages"] |= set(w["pages"])
                g["signals"] += [x for x in w["signals"] if x not in g["signals"]]
            for g in seen.values():
                text = g["text"] if len(g["text"]) <= 60 else g["text"][:60] + "..."
                run.info(f"watermark '{text}'" + (f" ({g['lines']} lines)" if g["lines"] > 1 else "")
                         + f" on {plural(len(g['pages']), 'page')} ({', '.join(g['signals'])})")
            formulas = formulas_as_text(doc)
            compounds, restore = hyphen_facts(pdf)
            changed = clean_docling_text(doc, restore)
            furniture, furniture_rects, moved = headers_and_footers(
                doc, len(doc.pages))
            joins = join_split_paragraphs(doc, compounds)
            fix_table_captions(doc, [i for i, _ in walk(doc) if isinstance(i, TableItem)])
            notes.append(f"{plural(len(wm.found), 'watermark')} ({wm_removed} removals), "
                         f"{moved} header/footer items moved out of the body, "
                         f"{plural(len(joins), 'split paragraph')} joined, {changed} items cleaned"
                         + (f", {plural(len(filled), 'page')} Docling left empty filled from the text layer"
                            if filled else "")
                         + (f", two-column reading order fixed on page {', '.join(map(str, reordered))}"
                            if reordered else ""))

            pictures, table_items, follows, last_table = [], [], {}, None
            for item, _ in walk(doc):
                if isinstance(item, PictureItem):
                    pictures.append(item)
                    last_table = None
                elif isinstance(item, TableItem):
                    follows[id(item)] = last_table
                    table_items.append(item)
                    last_table = item
                elif isinstance(item, TextItem) and item.label not in NOT_CONTENT_LABELS:
                    last_table = None

        # ---------------- 3. TABLES ----------------
        with run.step("3/7 TABLES") as notes:
            tables, replacements = extract_tables(
                pdf, doc, table_items, follows, wm, run, settings, scanned, marks)
            for number, t in enumerate(tables, 1):
                pages = page_range([t["page"], t["pageEnd"]])
                run.info(f"table {number} (page {pages}): {len(t['rows'])} rows x {len(t['columns'])} columns, "
                         f"{t['layout']['layout']}, {t['method']}, confidence {t['confidence']}"
                         + (f", LLM {t['llm']['status']}" if t["llm"]["status"] != "not needed" else "")
                         + (f" - {t['note']}" if t["note"] else "")
                         + (f", merged from {t['mergedParts']} pages" if t["mergedParts"] > 1 else ""))
                save_table(paths["tables"], "table", number, t["columns"], t["rows"],
                           {"page": t["page"], "pageEnd": t["pageEnd"], "caption": t["caption"],
                            "source": t["source"], "note": t["note"], "method": t["method"],
                            "layout": t["layout"]["layout"], "titleRows": t["layout"]["titleRows"],
                            "headerRows": t["layout"]["headerRows"], "evidence": t["layout"]["evidence"],
                            **({"fields": t["layout"]["fields"]} if t["layout"].get("fields") else {}),
                            "confidence": t["confidence"], "flags": t["flags"], "llm": t["llm"],
                            "grid": t["grid"], "mergedParts": t["mergedParts"],
                            "alsoOnPages": t.get("alsoOnPages", []), "footnotes": t.get("footnotes", []),
                            "spans": t["spans"], "gridHeaderRows": t["gridHeaderRows"]})
            chunks = table_chunks(tables, pdf_path.name)
            with open(paths["out"] / "table_chunks.jsonl", "w", encoding="utf-8") as f:
                f.writelines(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks)
            notes.append(f"{len(tables)} saved; from: {dict(Counter(t['source'] for t in tables))}; "
                         f"confidence: {dict(Counter(t['confidence'] for t in tables))}; "
                         f"LLM: {dict(Counter(t['llm']['status'] for t in tables))}; "
                         f"{sum(t['mergedParts'] - 1 for t in tables)} page continuations merged")

        # ---------------- 4. IMAGES + CHARTS ----------------
        with run.step("4/7 IMAGES + CHARTS (OCR, vision)") as notes:
            entries, counts = process_images(
                pictures, doc, pdf, scanned, do_ocr, paths, models, settings, run)
            # signatures that are not pictures: freehand vector strokes, ink annotations
            drawn = []
            picture_rects = {}
            for item in pictures:
                p, r = item_rect(item, doc)
                if r is not None:
                    picture_rects.setdefault(p, []).append(r)
            for page in pdf:
                n = page.number + 1
                try:
                    found = drawn_signatures(page, picture_rects.get(n, []),
                                             visual_lines(page), collect_segments(page)["h"])
                except Exception as ex:
                    run.warn(f"page {n}: drawn-signature check failed: {ex}")
                    continue
                for rect, source, evidence, signer in found:
                    name = f"signature_drawn_{len(drawn) + 1}.png"
                    render_clip(page, rect + (-3, -3, 3, 3)
                                ).save(paths["images"] / name)
                    drawn.append({"file": f"images/{name}", "page": n, "status": "ok", "kind": "signature",
                                  "kindSource": source, "signatureEvidence": evidence, "signer": signer,
                                  "bbox": [round(v, 1) for v in rect]})
                    run.info(
                        f"page {n}: signature ({source}; {'; '.join(evidence)})")
            signatures = [e for e in entries if is_signature(e)] + drawn
            charts = [(e, c) for e in entries if e["status"] == "ok" and e.get("chart")
                      for c in [e["chart"]] + e.get("moreCharts", [])]
            for number, (e, c) in enumerate(charts, 1):
                save_table(paths["charts"], "chart", number, c["columns"], c["rows"],
                           {"page": e["page"], "image": e["file"], "title": c.get("title") or e["title"],
                            "chartType": c["chartType"], "xAxis": c["xAxis"], "yAxis": c["yAxis"],
                            "unit": c["unit"], "estimated": c["estimated"], "description": e["description"],
                            "dataFrom": c.get("source", "vision"), **({"axes": c["axes"]} if c.get("axes") else {})})
            # chart data is RAG content too: one chunk per chart, after the tables' chunks
            with open(paths["out"] / "table_chunks.jsonl", "a", encoding="utf-8") as f:
                for number, (e, c) in enumerate(charts, 1):
                    title = c.get("title") or e["title"]
                    head = f"{title or f'Chart {number}'}\n(chart from {pdf_path.name}, page {e['page']})"
                    f.write(json.dumps({
                        "id": f"{pdf_path.name}#chart-{number}",
                        "text": f"{head}\n\n{table_to_markdown(c['columns'], c['rows'])}"
                                + (f"\n\n{e['description']}" if e["description"] else ""),
                        "metadata": {"source": pdf_path.name, "type": "chart", "chartNumber": number,
                                     "caption": title, "pages": str(e["page"]), "chartType": c["chartType"],
                                     "columns": c["columns"], "rows": len(c["rows"]),
                                     "dataFrom": c.get("source", "vision")}}, ensure_ascii=False) + "\n")
            kinds = Counter(e["kind"]
                            for e in entries if e["status"] == "ok" and e["kind"])
            notes.append(f"{counts['ok']} described, {len(charts)} charts with data, {counts['tiny']} tiny, "
                         f"{counts['skipped']} background/scan, {counts['duplicate']} repeated, "
                         f"{counts['decorative']} decorative" +
                         (f"; kinds: {dict(kinds)}" if kinds else "")
                         + f"; {plural(len(signatures), 'signature')}")

        # ---------------- 5. MARKDOWN ----------------
        with run.step("5/7 MARKDOWN + CONTACTS") as notes:
            pages_md = page_markdowns(doc, entries)
            for s in drawn:
                if s["page"] in pages_md:
                    pages_md[s["page"]] += f"\n\n**[Signature - drawn in the PDF]** ({s['file']})\n\n" + \
                        signature_markdown(s)
            for old, new, which in replacements:
                for n, md in pages_md.items():
                    if old and md.count(old) == 1:
                        # a table left out takes its blank line with it
                        gap = "\n\n" if not new and old + "\n\n" in md else ""
                        pages_md[n] = md.replace(old + gap, new)
                        break
                else:
                    run.warn(f"{which}: our reading could not be put into document.md (Docling's text "
                             "for it was not found once on one page) - document.md keeps Docling's version, "
                             "the tables/ files have ours")
            plain = strip_markdown(join_pages(pages_md))
            for t in tables:
                if t["source"].endswith("-recovered") and t["page"] in pages_md:
                    text = " ".join(
                        t["columns"] + [c for r in t["rows"] for c in r])
                    if (word_recall(text, plain) or 100) < RECOVER_BELOW_RECALL:
                        pages_md[t["page"]] += "\n\n<!-- recovered from the PDF -->\n\n" + \
                            table_to_markdown(t["columns"], t["rows"])
            for n in sorted({f["page"] for f in facts["formFields"]}):
                lines = form_fields_markdown(
                    [f for f in facts["formFields"] if f["page"] == n])
                if lines and n in pages_md:
                    pages_md[n] += f"\n\n<!-- form fields -->\n\n{lines}"
            markdown = join_pages(pages_md)
            (paths["out"] / "document.md").write_text(markdown, encoding="utf-8")
            with open(paths["out"] / "text_chunks.jsonl", "w", encoding="utf-8") as f:
                f.writelines(json.dumps(c, ensure_ascii=False) + "\n" for c in text_chunks(pages_md, pdf_path.name))
            contacts = find_contacts(
                contact_sources(facts, pdf, pages_md, entries))
            notes.append(f"{len(markdown):,} characters; {plural(len(contacts['emails']), 'e-mail address')}, "
                         f"{plural(len(contacts['urls']), 'URL')}")

        # ---------------- 6. ANALYSIS ----------------
        tokens_in = tokens_out = 0
        with run.step("6/7 ANALYSIS + KEY FACTS (LLM)") as notes:
            if settings.llm:
                analysis, tokens_in, tokens_out = analyse(
                    pages_md, entries, facts, settings, run)
                notes.append(f"type: {analysis.get('documentType') or 'unknown'}, "
                             f"{plural(len(analysis['keyFacts']), 'key fact')}")
            else:
                analysis = {}
                notes.append("skipped (--no-llm)")

        # ---------------- 7. ACCURACY ----------------
        with run.step("7/7 ACCURACY CHECK") as notes:
            picture_md = {n: "\n\n".join(image_markdown(e) for e in entries if e["page"] == n) for n in pages_md}
            # the text model was given these too (analysis.py)
            properties = "\n".join([f"{k}: {v}" for k, v in facts["properties"].items() if v]
                                   + [f"bookmark: {o['title']}" for o in facts["outline"]])
            quality = accuracy_report(pdf, pages_md, furniture_rects, wm, scan_report, tables, charts,
                                      analysis, f"{markdown}\n\n{properties}", set(scanned), settings, picture_md)
            quality["aiScore"], doubts = ai_score(analysis, pages_md, entries, properties)
            quality["toCheck"] += doubts
            quality["toCheck"] += [{"what": f"page {s['page']}", "why": why, "pages": [s["page"]]}
                                   for s in scan_report for why in s.get("toCheck", [])]
            quality["toCheck"] += [{"what": f"{e['file']} (page {e['page']})", "why": "a chart, but no data could be read from it",
                                    "pages": [e["page"]]}
                                   for e in entries if e["status"] == "ok" and not e["chart"]
                                   and e["kind"] in CHART_KINDS | {"chart"}]
            for e, item in zip(entries, pictures):
                n, r = item_rect(item, doc)
                if e["status"] == "ok" and is_table_picture(item) and not any(
                        p["page"] == n and p["bbox"] and overlap_share(p["bbox"], r) >= 0.3 for t in tables for p in t["parts"]):
                    quality["toCheck"].append({"what": f"{e['file']} (page {n})",
                                               "why": "a table kept as a picture: its rows and columns were not read", "pages": [n]})
            if damaged:
                quality["toCheck"].append({"what": "damaged file", "why": "it had to be repaired to be read" + (
                    f"; nothing readable on {'page' if len(empty) == 1 else 'pages'} {', '.join(map(str, empty))}" if empty else ""), "pages": sorted(pages_md)})
            if scanned:
                quality["toCheck"].append({"what": f"scanned {'page' if len(scanned) == 1 else 'pages'} {page_range(scanned)}",
                                           "why": "text and tables read by OCR: raised digits lose their place "
                                                  "(10² is read as 102), check the numbers that matter", "pages": sorted(scanned)})
            quality["toCheck"] += [{"what": f"page {n}", "why": f"faint text that could be a watermark, kept: '{text}'", "pages": [n]}
                                   for n, text in wm.doubtful]
            quality["toCheck"] += [{"what": f"chart {i} (page {e['page']})", "why": f"{plural(c['pointsNotRead'], 'point')} "
                                    "past the end of the numbered axis not in the data", "chart": i}
                                   for i, (e, c) in enumerate(charts, 1) if c.get("pointsNotRead")]
            quality["toCheck"] += [{"what": f"page {n}", "why": f"{plural(k, 'formula')} kept as plain text: "
                                    "fractions, powers and indices are not marked", "pages": [n]} for n, k in sorted(formulas.items())]
            save_json(paths["out"] / "analysis.json", analysis)
            mark_chunks(paths["out"], quality["toCheck"])
            notes.append(f"text retention {quality['textRetention']}%"
                         + (f", key facts found in text {quality['keyFactsFoundInText']}%"
                            if quality["keyFactsFoundInText"] is not None else "")
                         + (f", AI score {quality['aiScore']['score']}%" if (quality["aiScore"] or {}).get("checked") else "")
                         + f", {plural(len(quality['toCheck']), 'item')} to check")
            for c in quality["toCheck"]:
                run.warn(f"check {c['what']}: {c['why']}")
            texts = text_items(doc, pdf)            # every text item's box and font size (rebuild)

    def box(rect):
        return [round(v, 1) for v in rect] if rect is not None else None

    # entries line up with pictures, one per Docling picture
    picture_boxes = {id(e): box(item_rect(item, doc)[1]) for e, item in zip(entries, pictures)}
    result = {
        "documentId": facts["sha256"],
        "file": {k: facts[k] for k in ("fileName", "filePath", "fileSizeBytes", "sha256",
                                       "pageCount", "pageSizes", "scannedPages")},
        "pdfProperties": facts["properties"],
        "analysis": {k: v for k, v in analysis.items() if k not in ("keyFacts", "raw")},
        "keyFacts": analysis.get("keyFacts", []),
        "quality": quality,
        "texts": texts,
        # the left edge of each table's grid columns, by table (rebuild); [] when Docling's reading was kept
        "tableColumnX": [[round(x, 1) for x in t.get("colX") or []] for t in tables],
        "tables": [{"tableNumber": i, "pages": page_range([t["page"], t["pageEnd"]]),
                    "caption": t["caption"], "columns": t["columns"], "rows": len(t["rows"]),
                    "source": t["source"], "method": t["method"], "layout": t["layout"]["layout"],
                    "headerRows": t["layout"]["headerRows"],
                    **({"fields": t["layout"]["fields"]} if t["layout"].get("fields") else {}),
                    "confidence": t["confidence"], "flags": t["flags"],
                    "llm": {k: v for k, v in t["llm"].items() if k in ("status", "askedBecause", "reasons", "changed")},
                    "alsoOnPages": t.get("alsoOnPages", []),
                    "csv": f"tables/table_{i}.csv", "json": f"tables/table_{i}.json",
                    "bbox": t["grid"].get("bbox"), "parts": t["parts"]}
                   for i, t in enumerate(tables, 1)],
        "charts": [{"chartNumber": i, "page": e["page"], "title": e["title"], "chartType": c["chartType"],
                    "image": e["file"], "estimated": c["estimated"],
                    "csv": f"charts/chart_{i}.csv", "json": f"charts/chart_{i}.json",
                    "bbox": picture_boxes.get(id(e))}
                   for i, (e, c) in enumerate(charts, 1)],
        "images": [{**{k: v for k, v in e.items() if k != "chart"}, "bbox": picture_boxes.get(id(e))}
                   for e in entries],
        "logos": [e for e in entries if e["status"] == "ok" and e["kind"] == "logo"],
        "signatures": [{"file": s.get("sameImageAs") or s["file"], "page": s["page"], "source": s.get("kindSource"),
                        "evidence": s.get("signatureEvidence", []), "signer": s.get("signer", {}),
                        "alsoOnPages": s.get("alsoOnPages", [])} for s in signatures]
        + [{"file": "", "page": f["page"], "source": "digital signature field", "field": f["name"],
            "signed": bool(f["value"])} for f in facts["formFields"]
           if str(f.get("type", "")).lower() == "signature"],
        "stamps": [e["file"] for e in entries if e["status"] == "ok" and e["kind"] == "stamp"],
        "codes": [{"file": e["file"], "page": e["page"], "values": e["codes"]} for e in entries if e["codes"]],
        "watermarks": wm.found + [{"text": a["text"], "pages": [a["page"]], "signals": ["watermark annotation"]}
                                  for a in facts["watermarkAnnotations"]],
        "pageHeaders": furniture["pageHeaders"],
        "pageFooters": furniture["pageFooters"],
        "textFixes": {"itemsCleaned": changed, "watermarkRemovals": wm_removed,
                      "headerFooterItemsMoved": moved, "paragraphsJoined": joins,
                      "compoundsRestored": [h for _, h in restore]},
        "scans": scan_report,
        "outline": facts["outline"], "links": facts["links"],
        "contacts": contacts,
        "formFields": facts["formFields"], "comments": facts["comments"],
        "attachments": facts["attachments"],
        "issues": run.issues,
        "processing": {
            "processedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "timeSeconds": round(time.time() - started, 2), "steps": run.steps,
            "tokens": {"input": sum(u["input"] for u in LLM_USAGE.values()),
                       "output": sum(u["output"] for u in LLM_USAGE.values()),
                       "byUse": dict(LLM_USAGE)},
            "settings": {**asdict(settings), "doclingOcrUsed": do_ocr},
            "models": {"text": settings.text_model if settings.llm else None,
                       "vision": settings.vision_model if settings.vision else None,
                       "pictureClassifier": models.classifier_ok,
                       "tableStructure": settings.vision_model if settings.table_llm != "off" else None,
                       "ocr": None if models.ocr_unavailable else "RapidOCR"},
        },
    }
    save_json(paths["out"] / "document.json", result)
    try:                                            # rebuilt.pdf and rebuild.json: the PDF made again from the data
        # cleaned scans are other pages than src's (straightened, OCR text): src is searched on its own then
        rebuilt = rebuild_and_compare(src, paths["out"], wm if work_path == src else None)
        log(f"   rebuilt       {rebuilt['score']}% of the words in place (rebuild.json)")
    except Exception as ex:
        log(f"   rebuilt       failed: {type(ex).__name__}: {ex}")

    log(f"{SEP}\n RESULT: {pdf_path.name}")
    log(f"   type          {analysis.get('documentType') or '-'}")
    log(
        f"   found         {len(tables)} tables, {len(charts)} charts, {counts['ok']} images, "
        f"{plural(len(signatures), 'signature')}")
    log(f"   text kept     {quality['textRetention'] if quality['textRetention'] is not None else '-'}%")
    if (quality["aiScore"] or {}).get("checked"):
        ai = quality["aiScore"]
        log(f"   AI score      {ai['score']}% ({ai['confirmed']} of {ai['checked']} numbers, names and key facts confirmed in the PDF)")
    if scan_report:
        confs = [s["ocrConfidence"]
                 for s in scan_report if s.get("ocrConfidence") is not None]
        log(f"   scan OCR      {len(scan_report)} pages, mean confidence "
            f"{round(sum(confs) / len(confs), 3) if confs else '-'}")
    log(f"   contacts      {plural(len(contacts['emails']), 'e-mail address')}, "
        f"{plural(len(contacts['urls']), 'URL')}")
    log(f"   to check      {len(quality['toCheck'])}")
    for c in quality["toCheck"][:15]:
        log(f"     - {c['what']}: {c['why']}")
    log(f"   time          {result['processing']['timeSeconds']:.1f}s")
    log(f"   output        {paths['out']}")
    return {"file": pdf_path.name, "documentType": analysis.get("documentType"),
            "textRetention": quality["textRetention"], "toCheck": len(quality["toCheck"]),
            "tables": len(tables), "charts": len(charts), "images": counts["ok"],
            "issues": len(run.issues), "timeSeconds": result["processing"]["timeSeconds"],
            "output": str(paths["out"])}
