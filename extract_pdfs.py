"""
extract_pdfs.py - accurate PDF extraction: text, OCR, tables, images, charts
==========================================================================
The command line. The work is done by the pdf_extract package (see Code layout).

For each PDF:
  1. Parse     Scanned pages are cleaned first (300 dpi, straightened, uneven
               lighting and noise removed, turned upright) and read with
               OCR into an invisible text layer. Docling then reads the
               layout, reading order (multi-column pages too), text, tables
               and pictures; its own OCR only fills gaps.
  2. Clean     Fixes the usual extraction errors in Docling's text:
               - text watermarks (CONFIDENTIAL, DRAFT...) removed
               - page headers / footers / page numbers taken out of the body,
                 also the ones Docling missed (repeated in the same place)
               - paragraphs split across columns or pages joined again
               - odd characters (ligatures, soft hyphens, no-break and
                 zero-width spaces), letter-spaced words ("R E P O R T"),
                 double spaces, and compounds Docling joined at a line break
                 ("wellknown" -> "well-known")
  3. Tables    One pipeline for every kind of table. Docling locates each
               table (ruled tables it missed are found from their lines);
               the grid is built from the PDF's own words and lines - drawn
               lines where there are any, white space and text lines where
               there are none, merged cells from where lines stop; the
               meaning (title rows, header rows, field list, wrapped lines)
               comes from bold / shading and the cells, and where that leaves
               doubt the vision model answers just those questions. Every
               value is PDF text. Doubtful tables are flagged. Tables
               continuing on the next page are merged. CSV + JSON each.
  4. Images    Every picture saved and classified (chart, logo, photo...).
               OCR reads its text, the vision model (Qwen2.5-VL)
               describes it, charts come back as data, QR / barcodes decoded.
  5. Markdown  document.md, page by page, image descriptions and chart data
               where the image is.
  6. Analysis  Qwen2.5: title, type, issuer, date, summary, key facts.
  7. Accuracy  Per page: share of the PDF's words found in document.md, OCR
               confidence of scanned pages; per table: how well it matches the
               PDF; per key fact: whether it is really in the text. Anything
               doubtful is listed under quality.toCheck in document.json.

Output per PDF, in output/<date-time>/<name>/:
    document.md         the whole document as markdown
    document.json       file facts, analysis, key facts, tables, images,
                        charts, watermarks, headers/footers, scan report,
                        quality report, links, form fields, comments...
    analysis.json       the LLM analysis on its own
    table_chunks.jsonl  one RAG chunk per table (long tables split by rows,
                        header repeated): caption, page, markdown, notes
    text_chunks.jsonl   RAG chunks of the text without tables and chart data,
                        one per section (split past 2000 characters)
    tables/             table_N.csv + table_N.json
    charts/             chart_N.csv + chart_N.json
    images/             image_N.png (images/skipped/ for skipped ones)
    attachments/        files embedded in the PDF
    scans_cleaned.pdf   only for PDFs with scanned pages: the cleaned pages
                        with the OCR text layer (searchable, selectable)

Usage:
    python extract_pdfs.py                       # INPUT_PDF in pdf_extract/config.py (None: every PDF in ./Doc)
    python extract_pdfs.py report.pdf             # one file
    python extract_pdfs.py D:\\docs -r             # a folder and its sub-folders
    python extract_pdfs.py scan.pdf --lang de     # German (OCR language)
    python extract_pdfs.py a.pdf --no-vision      # no image descriptions / chart data
    python extract_pdfs.py a.pdf --no-llm         # no summary / key facts
    python extract_pdfs.py scan.pdf --scan-ocr docling   # Docling's OCR for scans
    python extract_pdfs.py a.pdf --table-llm always      # ask the LLM about every table
    python extract_pdfs.py a.pdf --table-llm off         # tables by rules only

Code layout:
    extract_pdfs.py           command line: find the PDFs, run each one, batch summary
    pdf_extract/config.py     every tunable value, and the per-run Settings
    pdf_extract/prompts.py    the prompts sent to the local models
    pdf_extract/pipeline.py   the seven steps for one PDF
    pdf_extract/models.py     Docling and the OCR engine, loaded once
    pdf_extract/llm.py        Ollama calls and their token usage
    pdf_extract/scans.py      scanned pages: clean-up and OCR text layer
    pdf_extract/paddle_ocr.py PaddleOCR in a process of its own
    pdf_extract/figures.py    which pictures are figures: their words are labels, not tables
    pdf_extract/watermarks.py text watermarks
    pdf_extract/cleanup.py    headers / footers, split paragraphs, hyphens, captions
    pdf_extract/tables/       lines -> words -> grid -> meaning -> read -> output / merge / recover -> extract
    pdf_extract/images.py     pictures: classify, skip, OCR, codes, vision
    pdf_extract/charts.py     charts read from vector drawings, vision chart JSON as a table
    pdf_extract/signatures.py signatures found by their surroundings
    pdf_extract/markdown.py   document.md
    pdf_extract/analysis.py   summary and key facts with the text model
    pdf_extract/accuracy.py   self-check: text kept, table confidence, key facts
    pdf_extract/facts.py, text.py, geometry.py, runlog.py
                              PDF metadata and contacts, text helpers, boxes, console output

Install:
    pip install docling pymupdf ollama pandas rapidocr paddleocr paddlepaddle opencv-python-headless
    ollama pull qwen2.5:7b
    ollama pull qwen2.5vl:7b
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

from pdf_extract.config import (DEFAULT_LANGUAGE, DOCLING_OCR, INPUT_FOLDER, INPUT_PDF, OUTPUT_ROOT, Settings,
    TABLE_LLM)
from pdf_extract.runlog import BANNER, log, plural
from pdf_extract.models import Models
from pdf_extract.text import file_sha256, save_json
from pdf_extract.pipeline import process_pdf


# ======================================================================
# ENTRY POINT
# ======================================================================

def find_pdfs(inputs, recursive):
    pdfs = []
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            found = p.rglob("*") if recursive else p.iterdir()
            pdfs += sorted(x for x in found if x.is_file()
                           and x.suffix.lower() == ".pdf")
        elif p.is_file() and p.suffix.lower() == ".pdf":
            pdfs.append(p)
        else:
            log(f"skipping {p} - not a PDF or a folder")
    return pdfs


def main(argv=None):
    # a Windows console (cp1252) can't print "Ω" or "²": show "?" there rather than fail the PDF
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Accurate extraction of text, OCR, tables, images "
                                             "and charts from PDFs.")
    ap.add_argument("inputs", nargs="*",
                    help=f"PDF files and/or folders (default: {INPUT_PDF or INPUT_FOLDER})")
    ap.add_argument("-r", "--recursive", action="store_true",
                    help="also search sub-folders")
    ap.add_argument("--lang", default=DEFAULT_LANGUAGE,
                    help="OCR language code, e.g. en, de, fr")
    ap.add_argument("--docling-ocr", choices=["auto", "on", "off"], default=DOCLING_OCR,
                    help="Docling page OCR: auto = only for PDFs with scanned pages")
    ap.add_argument("--scan-ocr", choices=["paddle", "docling"], default="paddle",
                    help="scanned pages: paddle = cleaned + our OCR text layer (default), "
                         "docling = cleaned, then Docling's OCR")
    ap.add_argument("--no-scan-cleanup", action="store_true",
                    help="give scans to Docling as they are")
    ap.add_argument("--no-ocr", action="store_true",
                    help="no OCR on pictures")
    ap.add_argument("--no-vision", action="store_true",
                    help="no vision model (no descriptions, no chart data)")
    ap.add_argument("--table-llm", choices=["auto", "always", "off"], default=None,
                    help="vision model for a table's title / header / field list / wrapped lines: "
                         "auto = only when the rules are unsure (default; off with --no-vision), always, off")
    ap.add_argument("--no-llm", action="store_true",
                    help="no text model (no summary, no key facts)")
    ap.add_argument("--fast", action="store_true",
                    help="analyse the first part of long documents only")
    args = ap.parse_args(argv)

    settings = Settings(language=args.lang.lower(), docling_ocr=args.docling_ocr,
                        scan_ocr=args.scan_ocr, clean_scans=not args.no_scan_cleanup,
                        ocr=not args.no_ocr, vision=not args.no_vision,
                        llm=not args.no_llm, full_analysis=not args.fast,
                        table_llm=args.table_llm or ("off" if args.no_vision else TABLE_LLM))
    default = Path(INPUT_PDF or INPUT_FOLDER)      # no path given: the PDF set in config.py, else Doc/
    if not args.inputs and not default.exists():
        sys.exit(f"No input given and '{default}' does not exist. Pass PDF files or folders, "
                 "or set INPUT_PDF in pdf_extract/config.py.")
    pdfs = find_pdfs(args.inputs or [default], args.recursive)
    if not pdfs:
        sys.exit("No PDF files found.")

    run_dir = OUTPUT_ROOT / datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    models = Models(settings)
    log(f"Found {plural(len(pdfs), 'PDF')}. Output: {run_dir}")

    results, seen = [], {}
    for i, pdf_path in enumerate(pdfs, 1):
        label = f"PDF {i}/{len(pdfs)}: " if len(pdfs) > 1 else ""
        sha = file_sha256(pdf_path)
        if sha in seen:
            log(
                f"\n{label}{pdf_path.name}: skipped - identical to {seen[sha]}")
            results.append({"file": pdf_path.name, "duplicateOf": seen[sha]})
            continue
        seen[sha] = pdf_path.name
        try:
            results.append(process_pdf(
                pdf_path, run_dir, settings, models, label))
        except Exception as ex:
            log(f"   FAILED: {ex}")
            results.append({"file": pdf_path.name, "error": str(ex)})

    save_json(run_dir / "batch_summary.json", results)
    failed = sum(1 for r in results if "error" in r)
    if len(pdfs) > 1:
        log(f"\n{BANNER}\n ALL FILES\n{BANNER}")
        for r in results:
            state = ("FAILED: " + r["error"][:50]) if "error" in r else \
                (f"duplicate of {r['duplicateOf']}" if "duplicateOf" in r else
                 f"text kept {r['textRetention']}%, {r['toCheck']} to check, {r['tables']} tables, "
                 f"{r['charts']} charts, {r['timeSeconds']:.0f}s")
            log(f" {r['file'][:40]:<42}{state}")
    log(f"\nDONE{f' - {failed} failed' if failed else ''}. Summary: {run_dir / 'batch_summary.json'}")


if __name__ == "__main__":
    main()
