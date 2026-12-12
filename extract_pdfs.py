"""
extract_pdfs.py - accurate PDF extraction: text, OCR, tables, images, charts
==========================================================================

For each PDF:
  1. Parse     Scanned pages are cleaned first (300 dpi, straightened, uneven
               lighting and noise removed, turned upright) and read with
               PaddleOCR into an invisible text layer. Docling then reads the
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
               PaddleOCR reads its text, the vision model (Qwen2.5-VL)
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
    tables/             table_N.csv + table_N.json
    charts/             chart_N.csv + chart_N.json
    images/             image_N.png (images/skipped/ for skipped ones)
    attachments/        files embedded in the PDF
    scans_cleaned.pdf   only for PDFs with scanned pages: the cleaned pages
                        with the OCR text layer (searchable, selectable)

Usage:
    python extract_pdfs.py                       # every PDF in ./Doc (next to this script)
    python extract_pdfs.py report.pdf             # one file
    python extract_pdfs.py D:\\docs -r             # a folder and its sub-folders
    python extract_pdfs.py scan.pdf --lang de     # German (OCR language)
    python extract_pdfs.py a.pdf --no-vision      # no image descriptions / chart data
    python extract_pdfs.py a.pdf --no-llm         # no summary / key facts
    python extract_pdfs.py scan.pdf --scan-ocr docling   # Docling's OCR for scans
    python extract_pdfs.py a.pdf --table-llm always      # ask the LLM about every table
    python extract_pdfs.py a.pdf --table-llm off         # tables by rules only

Install:
    pip install docling pymupdf ollama pandas paddleocr paddlepaddle opencv-python-headless
    ollama pull qwen2.5:7b
    ollama pull qwen2.5vl:7b
"""

import argparse
import hashlib
import html
import io
import json
import math
import re
import sys
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd
import pymupdf
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc import (ContentLayer, DocItemLabel, PictureItem, TableItem,
                                    TextItem)


# ======================================================================
# CONFIG - every tunable value in one place
# ======================================================================

# default input / output: next to this script, so the project runs from any folder or machine
HERE = Path(__file__).resolve().parent
INPUT_FOLDER = HERE / "Doc"
OUTPUT_ROOT = HERE / "output"
# PaddleOCR language code: en, de, fr, es, it...
DEFAULT_LANGUAGE = "en"
# oneDNN (MKL-DNN) CPU acceleration in PaddleOCR. Off: PaddlePaddle 3.x with the new
# PIR executor fails on it ("ConvertPirAttribute2RuntimeAttribute not support").
# Slower on CPU but correct; turn on only with a Paddle build where it works.
PADDLE_ONEDNN = False

# ---- Ollama models ----
TEXT_MODEL = "qwen2.5:7b"
VISION_MODEL = "qwen2.5vl:7b"
# Ollama's default (2-4k) silently cuts prompts
LLM_CONTEXT_TOKENS = 8192
LLM_ANSWER_TOKENS = 1500
VISION_ANSWER_TOKENS = 2000       # chart data can be long
LLM_TEMPERATURE = 0               # same input -> same output
# Token estimate for qwen2.5 (see token_estimate): every digit and non-ASCII character
# is one token, other text CHARS_PER_TOKEN characters per token. Measured within 1% on
# table-heavy documents; a plain character count was off by 2.5x and Ollama silently
# cuts a prompt that overflows the context.
CHARS_PER_TOKEN = 3.0
PROMPT_TEMPLATE_TOKENS = 600      # instructions + JSON schema around the text
# document text per text-model call: 6,092 tokens
MAX_PROMPT_TOKENS = LLM_CONTEXT_TOKENS - LLM_ANSWER_TOKENS - PROMPT_TEMPLATE_TOKENS

# ---- Docling ----
IMAGE_SCALE = 2.0                 # 144 dpi picture crops
DOCLING_OCR = "auto"              # auto = only for PDFs with scanned pages
TEXT_LAYER_MIN_CHARS = 50         # fewer characters on a page = scanned page
PICTURE_CLASSIFICATION = True
CLASSIFICATION_MIN_CONFIDENCE = 0.5
IMAGE_PLACEHOLDER = "<!-- image -->"

# ---- Scanned pages ----
SCAN_DPI = 300                    # OCR accuracy drops below ~200 dpi
SCAN_MAX_SKEW = 10                # degrees searched when straightening
SCAN_SKEW_WORK_WIDTH = 1000       # px, the skew search runs on a small copy
SCAN_UNEVEN_BACKGROUND = 12       # grey-level spread of the paper above which
# shadows / yellowing are flattened out
SCAN_DENOISE = True               # strength is set per page from its measured noise
SCAN_JPEG_QUALITY = 90            # cleaned page images in scans_cleaned.pdf
SCAN_MIN_LINE_CONFIDENCE = 0.5    # OCR lines below this are left out (noise)
SCAN_LOW_CONFIDENCE = 0.85        # page average below this -> "check this page"
SCAN_ROTATION_RETRY = 0.75        # below this, also try the page turned 90/180/270

# ---- Watermarks ----
# A text span is a watermark when it is rotated and (a known word, faint, or
# repeated in the same place on many pages), or very large and (faint or
# repeated). A large heading "DRAFT AGREEMENT" alone is NOT removed.
WATERMARK_MIN_ANGLE = 15          # degrees from horizontal
WATERMARK_SIZE_RATIO = 2.0        # x body text size
# grey, but not white (white = text on dark cells)
WATERMARK_LIGHT_LUMINANCE = 0.6
WATERMARK_MAX_OPACITY = 0.8
WATERMARK_MAX_CHARS = 60
WATERMARK_REPEAT_SHARE = 0.5      # same text + place on this share of pages
WATERMARK_WORDS_RE = re.compile(
    r"\b(?:draft|confidential|strictly confidential|copy|sample|specimen|void|duplicate|"
    r"original|paid|unpaid|do not pay|not paid|not valid|cancel+ed|internal|preliminary|proof|not for (?:distribution|sale|resale)|"
    r"do not copy|entwurf|vertraulich|kopie|muster|bezahlt|storniert|brouillon|confidentiel|"
    r"copie|payé|annulé|borrador|confidencial|copia|pagado|bozza|riservato|pagato|betaald)\b", re.I)

# ---- Headers / footers ----
PAGE_BAND_SHARE = 0.10            # top / bottom 10% of a page = header / footer zone
# same text (numbers ignored) on this share of pages
HEADER_REPEAT_SHARE = 0.5
PAGE_NUMBER_RE = re.compile(
    r"^\s*[-–(]?\s*(?:page|seite|página|pagina|pag\.|p\.|s\.)?\s*\d{1,4}\s*"
    r"(?:(?:of|/|von|de|di|sur)\s*\d{1,4})?\s*[-–)]?\s*$", re.I)

# ---- Split paragraphs ----
JOIN_MIN_CHARS = 30               # the first half must be at least this long

# ---- Images ----
MIN_IMAGE_SIDE_PX = 64
VISION_MAX_SIDE_PX = 1024
DUPLICATE_IMAGE_MAX_DIFF = 12
BACKGROUND_PAGE_COVERAGE = 0.6
BACKGROUND_MIN_CHILD_CHARS = 300
CHART_KINDS = {"bar_chart", "stacked_bar_chart", "line_chart", "pie_chart",
               "scatter_plot", "scatter_chart", "box_plot", "heatmap", "other_chart"}
SPECIAL_KINDS = {"logo", "signature", "stamp", "qr_code", "bar_code"}

# ---- Signatures ----
# A picture (or freehand drawing / ink annotation) is a signature when a
# signature label sits beside or under it ("By:", "Signature", "Sign here"...),
# or a signature line runs under it. Such pictures are kept however small,
# re-rendered sharp from the PDF, and the printed Name / Title / Date below
# them is read as the signer.
SIGNATURE_LABEL_RE = re.compile(
    r"^\s*(?:by|signed(?:\s+by)?|signature|sign\s+here|signatory|authori[sz]ed\s+(?:signatory|signature)|"
    r"unterschrift|unterzeichnet|sign[ée]|firma|firmado|firmato|handtekening|x)(?=$|[\s_:.])", re.I)
SIGNER_FIELD_RE = re.compile(
    r"^\s*(name|printed\s+name|print\s+name|title|position|capacity|its|date|dated|place|"
    r"datum|ort|nom|titre|nombre|cargo|fecha|nome|titolo)\s*[:.]\s*(.*\S)", re.I)
SIGNER_KEYS = {"name": "name", "printed name": "name", "print name": "name", "nom": "name", "nombre": "name",
               "nome": "name", "title": "title", "position": "title", "capacity": "title", "its": "title",
               "titre": "title", "cargo": "title", "titolo": "title", "date": "date", "dated": "date",
               "datum": "date", "fecha": "date", "place": "place", "ort": "place"}
# pt: a label left of the picture, at most this far away
SIGNATURE_LABEL_DISTANCE = 150
SIGNATURE_MAX_HEIGHT = 120        # pt: taller pictures are not taken for signatures
# pt below the signature searched for Name: / Title: / Date:
SIGNER_SEARCH_BELOW = 80
# small signatures are re-rendered to at least this (short side)
SIGNATURE_RENDER_MIN_PX = 300
SIGNATURE_RENDER_MAX_DPI = 600

# ---- Tables ----
# Every table: Docling locates it, the grid comes from the PDF's own words and
# lines, the meaning (title, header, field list, wrapped lines) from styling and
# cells - and from the vision model only where that leaves doubt.
TABLE_MIN_COLS = 2
TABLE_MIN_ROWS = 2
TABLE_REGION_MARGIN = 3           # pt added around Docling's table box
TABLE_COL_GAP = 7                 # pt of clear white space down the table = a column boundary
TABLE_GAP_NOISE = 0.15            # share of text lines allowed to cross such a gap (spanning text)
TABLE_PHRASE_GAP = 0.6            # x font size: a wider gap between two words ends a phrase
TABLE_FAINT_CONTRAST = 0.2        # text closer than this in brightness to what is under it is decoration
MERGE_MULTIPAGE_TABLES = True
SPLIT_ROW_FIRST_COL_FILL = 0.8    # page-break merge: a row cut in two is joined back
RECOVER_BELOW_RECALL = 70         # a table Docling missed is added to the markdown below this
# The vision model answers only: how many title rows, how many header rows,
# field list or not, which rows are wrapped lines. Asked when the rules are
# unsure (auto), for every table (always), or never (off).
TABLE_LLM = "auto"
TABLE_LLM_MODEL = VISION_MODEL
TABLE_LLM_MAX_ROWS = 40           # rows shown to the model
TABLE_LLM_IMAGE_MAX_SIDE = 1280   # px
TABLE_LLM_CACHE = OUTPUT_ROOT / ".table_llm_cache"
TABLE_LLM_PROMPT_VERSION = "3"
# Drawn lines (borders, rules, edges of shaded areas)
VECTOR_SNAP = 2.0                 # pt: lines closer than this are the same line
VECTOR_JOIN = 3.0                 # pt: gaps up to this inside one line are closed
VECTOR_MIN_LEN = 4.0              # pt: shorter strokes are ignored (ticks, bullets)
VECTOR_MAX_THICK = 3.0            # pt: a filled rectangle thinner than this is a line
VECTOR_COVER = 0.6                # a line covering this share of a cell edge separates two cells

# ---- Accuracy check ----
# page with fewer of its words in the output -> check
PAGE_CHECK_RETENTION = 90

NOT_CONTENT_LABELS = {DocItemLabel.CAPTION, DocItemLabel.FOOTNOTE,
                      DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER}
PUNCT = ".,;:!?()[]{}\"'«»„“”‘’"


@dataclass
class Settings:
    language: str = DEFAULT_LANGUAGE
    docling_ocr: str = DOCLING_OCR    # auto / on / off
    # paddle = clean + PaddleOCR layer; docling = Docling OCR
    scan_ocr: str = "paddle"
    clean_scans: bool = True
    ocr: bool = True                  # PaddleOCR on pictures
    vision: bool = True
    llm: bool = True
    full_analysis: bool = True
    table_llm: str = TABLE_LLM        # auto / always / off


# ======================================================================
# PROMPTS  (<<TEXT>> / <<HINT>> are replaced, so JSON braces need no escaping)
# ======================================================================

VISION_PROMPT = """You are looking at one image cut out of a PDF page. <<HINT>>
Describe only what is really visible. Never guess.

Return ONLY JSON with exactly these keys:
{
  "imageType": "chart, diagram, table, photo, logo, signature, stamp, qr_code, bar_code, screenshot, map, scan, decorative or other",
  "title": "",
  "description": "",
  "visibleText": "",
  "keyFacts": [],
  "chart": null
}

- description: 2-5 sentences on what the image shows and what it means.
- visibleText: all readable text in the image, one line per line.
- keyFacts: numbers, dates, names and findings a reader would look up.
- If the image is a chart or graph, "chart" is:
  {"chartType": "bar, line, pie, scatter, area or other", "xAxis": "", "yAxis": "",
   "unit": "", "categories": [], "series": [{"name": "", "values": []}],
   "estimated": false}
  categories = the x-axis labels (or pie slices), in order. Each series has one
  value per category, in the same order, as a number, or null when it can't be
  read. Use the printed data labels when there are any; otherwise read the
  values off the axis and set "estimated": true.
- If the image carries no information (page background, texture, gradient,
  border, ornament, hologram, security pattern), set imageType to "decorative"
  and leave everything else empty.
"""

SECTION_PROMPT = """Below is one part of a longer document. Return ONLY JSON:
{"summary": "", "keyFacts": [{"field": "", "value": "", "page": 0}]}

summary: 2-4 sentences on what this part says (facts, results, amounts,
obligations, decisions), in the document's language.
keyFacts: names of people and organisations, IDs and reference numbers, dates,
amounts and prices, addresses, contact details, terms - each value copied
exactly as written. "page" is the number of the nearest [Page N] line above it.
Use only what is in the text.

Document part:

<<TEXT>>
"""

ANALYSIS_PROMPT = """Analyze this document. It can be any kind of document
(contract, report, invoice, manual, form, letter, policy, statement,
certificate, presentation...).

Return ONLY JSON with exactly these keys:
{
  "documentTitle": "", "documentType": "", "language": "", "confidence": 0,
  "issuer": "", "recipients": [], "documentDate": "", "referenceNumber": "",
  "shortSummary": "", "summary": "", "keyPoints": [], "topics": [],
  "keyFacts": [{"field": "", "value": "", "page": 0}]
}

- confidence: 0-100, how sure you are about documentType.
- issuer: who issued or wrote it (letterhead, logo, sender, signatory).
- documentDate / referenceNumber: copied exactly as written.
- shortSummary: one sentence. summary: one paragraph covering the WHOLE
  document - use the PART SUMMARIES when they are given.
- keyPoints: 3-8 short points a reader must know (amounts, dates, results).
- keyFacts: names, IDs, dates, amounts, addresses, contacts, copied exactly,
  with the page from the nearest [Page N] line.
- Use only information in the document. Leave a field empty rather than guess.

Document:

<<TEXT>>
"""


# ======================================================================
# CONSOLE + PER-PDF RUN STATE (no globals: each PDF has its own Run)
# ======================================================================

BANNER, SEP = "=" * 64, "-" * 64


def log(message=""):
    print(message, flush=True)


def plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}es" if word.endswith(("s", "x", "ch", "sh")) else f"{n} {word}s"


class Run:
    """Timings and warnings of one PDF."""

    def __init__(self, title):
        self.steps, self.issues, self.current = {}, [], None
        log(f"\n{BANNER}\n {title}\n{BANNER}")

    @contextmanager
    def step(self, title):
        """with run.step("Tables") as notes: ... notes.append("3 tables")"""
        self.current, start, notes = title, time.time(), []
        log(f"{SEP}\n[{title}]")
        yield notes
        seconds = round(time.time() - start, 2)
        self.steps[title] = {"seconds": seconds, "result": "; ".join(notes)}
        log(f"   done in {seconds:.1f}s" +
            (f" - {'; '.join(notes)}" if notes else ""))

    def info(self, message):
        log(f"   {message}")

    def warn(self, message):
        self.issues.append(
            {"level": "WARNING", "step": self.current, "message": str(message)})
        log(f"   WARNING: {message}")

    def error(self, message):
        self.issues.append(
            {"level": "ERROR", "step": self.current, "message": str(message)})
        log(f"   ERROR: {message}")


# ======================================================================
# MODELS - loaded once, on first use, shared by every PDF of a run
# ======================================================================

class Models:
    def __init__(self, settings):
        self.settings = settings
        self._converters = {}
        self._ocr = None
        self.ocr_unavailable = None
        self.classifier_ok = PICTURE_CLASSIFICATION

    def _converter(self, do_ocr, classify):
        key = (do_ocr, classify)
        if key not in self._converters:
            log(f"   loading Docling models (OCR {'on' if do_ocr else 'off'}"
                f"{', picture classifier' if classify else ''}) ...")
            o = PdfPipelineOptions()
            o.do_ocr = do_ocr
            o.do_table_structure = True
            o.generate_picture_images = True
            o.images_scale = IMAGE_SCALE
            if classify and hasattr(o, "do_picture_classification"):
                o.do_picture_classification = True
            t = o.table_structure_options
            if hasattr(t, "mode"):
                t.mode = TableFormerMode.ACCURATE
            if hasattr(t, "do_cell_matching"):
                t.do_cell_matching = True
            self._converters[key] = DocumentConverter(
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=o)})
        return self._converters[key]

    def convert(self, pdf_path, do_ocr, run):
        """Docling conversion; without the picture classifier if (only) that fails."""
        if not self.classifier_ok:
            return self._converter(do_ocr, False).convert(str(pdf_path))
        try:
            return self._converter(do_ocr, True).convert(str(pdf_path))
        except Exception as ex:
            first_error = ex
        result = self._converter(do_ocr, False).convert(
            str(pdf_path))   # raises if not
        self.classifier_ok = False
        run.warn(f"Docling picture classifier unavailable ({first_error}) - image kinds "
                 "come from the vision model only")
        return result

    def ocr(self, run):
        """PaddleOCR (3.x, or 2.x as a fallback), or None if not installed."""
        if self._ocr is None and self.ocr_unavailable is None:
            try:
                from paddleocr import PaddleOCR
            except ImportError as ex:
                self.ocr_unavailable = str(ex)
            else:
                lang = self.settings.language
                try:   # 3.x; our own clean-up straightens pages, so no unwarping
                    self._ocr = PaddleOCR(lang=lang, use_doc_orientation_classify=False,
                                          use_doc_unwarping=False, use_textline_orientation=True,
                                          enable_mkldnn=PADDLE_ONEDNN)
                except Exception:
                    try:
                        self._ocr = PaddleOCR(
                            lang=lang, use_angle_cls=True)   # 2.x
                    except Exception as ex:
                        self.ocr_unavailable = str(ex)
            if self.ocr_unavailable:
                run.warn(f"PaddleOCR not available ({self.ocr_unavailable}) - "
                         "pip install paddleocr paddlepaddle")
        return self._ocr


# ======================================================================
# TEXT HELPERS
# ======================================================================

# Characters that break search and comparison: ligatures, invisible
# characters, odd spaces, Word's private-use bullets.
CHAR_FIXES = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
              "\ufb05": "st", "\ufb06": "st", "\u00ad": "", "\u200b": "", "\u200c": "",
              "\u200d": "", "\u2060": "", "\ufeff": "", "\u00a0": " ", "\u2007": " ",
              "\u2009": " ", "\u202f": " ", "\u3000": " ", "\uf0b7": "•", "\uf0a7": "▪",
              "\uf0d8": "➢", "\uf076": "❖", "\uf0fc": "✓",
              "\uf0fb": "✗", "\uf0fd": "☒", "\uf0fe": "☑"}  # Wingdings ballot marks
MATH_FONT_RE = re.compile(r"Ma?thSy|MathSymbol|CMSY", re.I)
UNIT_END_RE = re.compile(r"(?:^|[/(·\s])(?:[kcmdnµμ]?m|ft|in|s|sec)$")
CHAR_FIX_RE = re.compile("|".join(map(re.escape, CHAR_FIXES)))
# 4+ single letters separated by single spaces: "R E P O R T"
LETTER_SPACED_RE = re.compile(r"(?<!\S)(?:[^\W\d_] ){3,}[^\W\d_](?!\S)")


def fix_chars(text):
    return CHAR_FIX_RE.sub(lambda m: CHAR_FIXES[m.group(0)], text) if text else text


def fix_spacing(text, letter_spacing=True):
    """Letter-spaced words joined, runs of spaces collapsed, no space before
    , . ) ] or after ( [ (French : ; ! ? spacing is left alone)."""
    if not text:
        return text
    if letter_spacing:
        text = LETTER_SPACED_RE.sub(
            lambda m: m.group(0).replace(" ", ""), text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"(?<=\w) +(?=[,.)\]](?:\s|$))", "", text)
    text = re.sub(r"(?<=[(\[]) +(?=\w)", "", text)
    return text.strip()


def normalize_text(text):
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def tokenize(text):
    return re.findall(r"[^\W_]+", (text or "").lower())


def recall_counts(source, target):
    """(kept, total): source words (with repeats) also found in target."""
    s, t = Counter(tokenize(source)), Counter(tokenize(target))
    return sum(min(n, t[w]) for w, n in s.items()), sum(s.values())


def word_recall(source, target):
    kept, total = recall_counts(source, target)
    return round(kept / total * 100, 2) if total else None


def strip_markdown(md):
    text = html.unescape(md)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", " ", text, flags=re.M)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)
    text = text.replace("|", " ")
    text = re.sub(r"[*_`]{1,3}", "", text)
    return re.sub(r"\\([\\`*_{}\[\]()#+\-.!|])", r"\1", text)


def token_estimate(text):
    """Tokens of text for qwen2.5: its tokenizer splits every digit, and most
    non-ASCII characters, into a token of their own."""
    heavy = len(re.findall(r"\d|[^\x00-\x7f]", text))
    return heavy + (len(text) - heavy) / CHARS_PER_TOKEN


def fit_tokens(text, budget):
    """The longest start of text whose token estimate fits the budget."""
    while text and token_estimate(text) > budget:
        text = text[: int(len(text) * budget / token_estimate(text) * 0.98)]
    return text


def split_text(text, max_chars):
    parts, current = [], ""
    for para in text.split("\n\n"):
        while len(para) > max_chars:
            if current.strip():
                parts.append(current)
                current = ""
            parts.append(para[:max_chars])
            para = para[max_chars:]
        if current and len(current) + len(para) + 2 > max_chars:
            parts.append(current)
            current = ""
        current += para + "\n\n"
    if current.strip():
        parts.append(current)
    return parts


def page_range(pages):
    pages = sorted(p for p in pages if p)
    if not pages:
        return ""
    return str(pages[0]) if pages[0] == pages[-1] else f"{pages[0]}-{pages[-1]}"


def make_unique(names):
    used, out = set(), []
    for name in names:
        base = str(name).strip() or "column"
        candidate, n = base, 2
        while candidate in used:
            candidate, n = f"{base}_{n}", n + 1
        used.add(candidate)
        out.append(candidate)
    return out


def save_json(path, data):
    path.write_text(json.dumps(
        data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_name(name, fallback="file"):
    return re.sub(r"[^\w.-]+", "_", Path(str(name)).name).strip("._") or fallback


# ======================================================================
# PDF FACTS (PyMuPDF, on the original file)
# ======================================================================

def pdf_date(value):
    m = re.match(r"D?:?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?([Zz]|[+-]\d{2}'?\d{2}'?)?",
                 value or "")
    if not m:
        return value or None
    y, mo, d, h, mi, s, tz = m.groups()
    text = f"{y}-{mo or '01'}-{d or '01'}"
    if h:
        text += f"T{h}:{mi or '00'}:{s or '00'}"
        if tz:
            text += "Z" if tz.upper(
            ) == "Z" else f"{tz[:3]}:{tz.replace(chr(39), '')[3:5]}"
    return text


def pdf_facts(pdf, pdf_path, attachments_dir, run):
    """File, properties, bookmarks, links, form fields, comments, embedded
    files, watermark annotations, and which pages are scans."""
    meta = {k: v for k, v in (pdf.metadata or {}).items() if v}
    for key in ("creationDate", "modDate"):
        if key in meta:
            meta[key] = pdf_date(meta[key])
    sizes = Counter((round(p.rect.width), round(p.rect.height)) for p in pdf)
    facts = {
        "fileName": pdf_path.name, "filePath": str(pdf_path.resolve()),
        "fileSizeBytes": pdf_path.stat().st_size, "sha256": file_sha256(pdf_path),
        "pageCount": len(pdf),
        "pageSizes": [{"widthPt": w, "heightPt": h, "pages": n,
                       "orientation": "landscape" if w > h else "portrait"}
                      for (w, h), n in sizes.most_common()],
        "properties": meta,
        "outline": [{"level": lvl, "title": title, "page": page}
                    for lvl, title, page, *_ in pdf.get_toc()],
        "scannedPages": [], "links": [], "pageTexts": {},
        "formFields": [], "comments": [], "attachments": [], "watermarkAnnotations": [],
    }
    links = {}
    for page in pdf:
        n = page.number + 1
        text = page.get_text()
        facts["pageTexts"][n] = text
        if len(text.strip()) < TEXT_LAYER_MIN_CHARS:
            facts["scannedPages"].append(n)
        for link in page.get_links():
            if link.get("uri"):
                links.setdefault(link["uri"], set()).add(n)
        for w in page.widgets() or []:
            value = w.field_value
            if w.field_type in (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON):
                value = value not in (None, "", "Off", False)
            facts["formFields"].append({"page": n, "name": w.field_name, "label": w.field_label or "",
                                        "type": w.field_type_string, "value": value})
        for annot in page.annots() or []:
            content = (annot.info or {}).get("content", "").strip()
            if annot.type[0] == pymupdf.PDF_ANNOT_WATERMARK:
                facts["watermarkAnnotations"].append(
                    {"page": n, "text": content})
                continue
            if annot.type[1] in ("Link", "Widget", "Popup") or not content:
                continue
            facts["comments"].append({"page": n, "type": annot.type[1],
                                      "author": annot.info.get("title", ""), "content": content})
    facts["links"] = [{"uri": u, "pages": sorted(p)} for u, p in links.items()]
    for name in pdf.embfile_names():
        try:
            info = pdf.embfile_info(name)
            attachments_dir.mkdir(parents=True, exist_ok=True)
            target = attachments_dir / safe_name(info.get("filename") or name)
            target.write_bytes(pdf.embfile_get(name))
            facts["attachments"].append({"name": name, "file": f"attachments/{target.name}",
                                         "sizeBytes": info.get("size"),
                                         "description": info.get("description", "")})
        except Exception as ex:
            run.warn(f"embedded file '{name}' could not be saved: {ex}")
    return facts


# ======================================================================
# CONTACTS - e-mail addresses and URLs from every source
# ======================================================================

# Common top-level domains, for web addresses written without www / https
# ("acme.com"). A fixed list, so "report.pdf" or "e.g." are not taken for one.
BARE_TLDS = ("com|org|net|edu|gov|mil|int|info|biz|io|co|ai|app|dev|eu|de|at|ch|li|uk|fr|es|it|"
             "nl|be|lu|se|no|dk|fi|is|ie|pt|pl|cz|sk|hu|ro|bg|gr|hr|si|rs|lt|lv|ee|us|ca|mx|br|ar|"
             "cl|au|nz|in|jp|cn|kr|sg|hk|tw|ae|sa|qa|tr|il|za|ru|ua|tv|online|shop|store|site|"
             "tech|cloud|global|group|company|xyz|email|digital|solutions|services")
EMAIL_RE = re.compile(
    r"(?<![\w.+%-])[A-Za-z0-9][\w.+%-]*@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}(?![\w-])")
URL_RE = re.compile(r"(?:\b(?:https?|ftp)://|\bwww\.)[^\s<>\"'{}|\\^`]+", re.I)
BARE_URL_RE = re.compile(r"(?<![\w@./:-])(?:[a-z0-9][a-z0-9-]*[a-z0-9]\.)+(?:" + BARE_TLDS +
                         r")(?:/[^\s<>\"']*)?(?![\w@-])", re.I)
# "name [at] firm [dot] com", "name(at)firm.de", "name {at} firm (punkt) de"
OBFUSCATED_AT_RE = re.compile(r"\s*[\[({<]\s*(?:at|@|ät)\s*[\])}>]\s*", re.I)
OBFUSCATED_DOT_RE = re.compile(
    r"\s*[\[({<]\s*(?:dot|punkt|point|punto)\s*[\])}>]\s*", re.I)
SPACED_AT_RE = re.compile(r"(?<=[\w.+-])[ \t]*@[ \t]*(?=[A-Za-z0-9-]+\.)")
WRAP_CHARS = "./-_@=&?#%~+"


def unwrap_contacts(text):
    """Re-join an e-mail address or URL that a line break cut in two:
    the line's last word is a started address (has ://, www. or @) and the
    break falls on a character such as / . - @ = &, or the address has no
    domain ending yet ("name@" / "subsidiary-example.co.uk")."""
    lines = text.split("\n")
    out = lines[0] if lines else ""
    for nxt in lines[1:]:
        last = out.rsplit(None, 1)[-1] if out.strip() else ""
        first = nxt.lstrip()
        started = bool(re.search(r"://|www\.|@", last)
                       ) and not out[-1:].isspace()
        # "...api)." or "...com." ending a sentence is not a cut: a full stop only
        # continues an address when the next line goes on in lower case
        sentence_end = bool(re.search(r"[)\]}>\"'»”’][.,;:!?]$", last)) or \
            (last.endswith(".") and not first[:1].islower())
        if started and first and not sentence_end and (
                last[-1] in WRAP_CHARS or first[0] in WRAP_CHARS
                or ("@" in last and not re.search(r"@.+\.[A-Za-z]{2,}$", last))):
            out += first
        else:
            out += "\n" + nxt
    return out


def clean_url(url):
    """Strip sentence punctuation and unbalanced brackets from the end."""
    url = url.rstrip(".,;:!?'\"»”’")
    while url and url[-1] in ")]}" and url.count({")": "(", "]": "[", "}": "{"}[url[-1]]) < url.count(url[-1]):
        url = url[:-1].rstrip(".,;:!?'\"")
    return url


def find_contacts(sources):
    """sources: [(text, page, source name)]. Returns {"emails": [...], "urls": [...]},
    each {"value", "pages", "sources"}; "obfuscated" marks a written-out
    address ("name [at] firm [dot] com")."""
    found = {"emails": {}, "urls": {}}

    def add(kind, value, page, source):
        if kind == "emails":
            value = value.strip(".-").lower()
            key = value
        else:
            value = clean_url(value)
            key = re.sub(r"^(?:https?|ftp)://", "", value.lower()).rstrip("/")
            if len(key) < 4 or "." not in key:
                return
        e = found[kind].setdefault(
            key, {"value": value, "pages": set(), "sources": set()})
        if kind == "urls" and "://" in value and "://" not in e["value"]:
            # prefer the written-out https:// form
            e["value"] = value
        if page:
            e["pages"].add(page)
        e["sources"].add(source)

    for text, page, source in sources:
        if not text:
            continue
        text = unwrap_contacts(fix_chars(text))
        for m in EMAIL_RE.finditer(text):
            add("emails", m.group(0), page, source)
        joined = SPACED_AT_RE.sub("@", text)
        if joined != text:
            for m in EMAIL_RE.finditer(joined):
                add("emails", m.group(0), page, source)
        plain = OBFUSCATED_DOT_RE.sub(".", OBFUSCATED_AT_RE.sub("@", text))
        if plain != text:
            for m in EMAIL_RE.finditer(plain):
                if m.group(0).lower() not in found["emails"]:
                    add("emails", m.group(0), page, f"{source} (obfuscated)")
        for m in URL_RE.finditer(text):
            if "@" not in m.group(0).split("/")[0] or "://" in m.group(0):
                add("urls", m.group(0), page, source)
        # web addresses without www / https, once every kind of e-mail address
        # is taken out (so "kontakt(at)firma.de" doesn't also give "firma.de")
        no_emails = EMAIL_RE.sub(" ", SPACED_AT_RE.sub("@", plain))
        for m in BARE_URL_RE.finditer(URL_RE.sub(" ", no_emails)):
            add("urls", m.group(0), page, source)

    return {kind: [{"value": e["value"], "pages": sorted(e["pages"]), "sources": sorted(e["sources"])}
                   for e in sorted(entries.values(), key=lambda e: (min(e["pages"] or {0}), e["value"]))]
            for kind, entries in found.items()}


def contact_sources(facts, work_pdf, pages_md, entries):
    """Every place an address can hide: the PDF's text (headers and footers
    included), the OCR text of scanned pages, link targets, text read from
    images, form fields and comments."""
    sources = [(t, n, "text") for n, t in facts["pageTexts"].items()
               if n not in facts["scannedPages"]]
    for n in facts["scannedPages"]:
        if n <= len(work_pdf):
            sources.append((work_pdf[n - 1].get_text(), n, "scan OCR"))
        sources.append((pages_md.get(n, ""), n, "scan OCR"))
    for link in facts["links"]:
        uri = link["uri"]
        if uri.lower().startswith("mailto:"):
            for address in uri[7:].split("?")[0].split(","):
                sources += [(address.strip(), p, "link")
                            for p in link["pages"]]
        else:
            sources += [(uri if "://" in uri or uri.lower().startswith("www.") else "https://" + uri, p, "link")
                        for p in link["pages"]]
    for e in entries:
        if e["status"] == "ok":
            sources.append((e["ocrText"], e["page"], "image OCR"))
            if not e["ocrText"]:
                sources.append((e["visibleText"], e["page"],
                               "image (vision model, unverified)"))
            sources += [(c["value"], e["page"], "QR / barcode")
                        for c in e["codes"]]
    sources += [(str(f["value"]), f["page"], "form field") for f in facts["formFields"]
                if isinstance(f["value"], str)]
    sources += [(c["content"], c["page"], "comment")
                for c in facts["comments"]]
    return sources


def form_fields_markdown(fields):
    lines = []
    for f in fields:
        if f["value"] in (None, "", False):
            continue
        lines.append(
            f"- {f['label'] or f['name']}: {'yes' if f['value'] is True else f['value']}")
    return "\n".join(lines)


# ======================================================================
# GEOMETRY - Docling boxes as pymupdf.Rect (top-left origin, PDF points)
# ======================================================================

def page_of(item):
    return item.prov[0].page_no if item.prov else None


def item_rect(item, doc, k=0):
    if not item.prov:
        return None, None
    prov = item.prov[k]
    page = doc.pages.get(prov.page_no)
    if page is None:
        return prov.page_no, None
    box = prov.bbox.to_top_left_origin(page.size.height)
    return prov.page_no, pymupdf.Rect(box.l, box.t, box.r, box.b)


def overlap_share(a, b):
    """Share of the smaller rect's area that overlaps the other (0-1)."""
    a, b = pymupdf.Rect(a), pymupdf.Rect(b)
    inter = a & b
    smaller = min(a.get_area(), b.get_area())
    return inter.get_area() / smaller if smaller > 0 and not inter.is_empty else 0.0


def walk(doc, traverse_pictures=True, layers=None):
    """All items in reading order; also inside pictures (text drawn on a
    background image). layers: content layers to include (default: body)."""
    kwargs = {"included_content_layers": layers} if layers else {}
    try:
        return list(doc.iterate_items(traverse_pictures=traverse_pictures, **kwargs))
    except TypeError:
        return list(doc.iterate_items(**kwargs))


# ======================================================================
# SCANNED PAGES - clean the image, OCR it into an invisible text layer
# ======================================================================

def estimate_skew(gray):
    """Angle (degrees) that makes the text lines horizontal: the rotation
    whose row-ink profile has the sharpest peaks."""
    import cv2
    import numpy as np
    scale = min(1.0, SCAN_SKEW_WORK_WIDTH / gray.shape[1])
    small = cv2.resize(gray, None, fx=scale, fy=scale,
                       interpolation=cv2.INTER_AREA)
    _, ink = cv2.threshold(
        small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if ink.mean() < 0.5:                         # (almost) blank page
        return 0.0
    h, w = ink.shape

    def sharpness(angle):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
        rows = cv2.warpAffine(ink, m, (w, h), flags=cv2.INTER_NEAREST).sum(
            axis=1, dtype=np.float64)
        return float(np.sum(np.diff(rows) ** 2))

    best = max(np.arange(-SCAN_MAX_SKEW,
               SCAN_MAX_SKEW + 0.01, 0.5), key=sharpness)
    best = max(np.arange(best - 0.5, best + 0.51, 0.1), key=sharpness)
    return round(float(best), 2)


def rotate_image(gray, angle):
    import cv2
    h, w = gray.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)


def noise_sigma(gray):
    """Pixel noise level (Immerkaer's fast estimate)."""
    import cv2
    import numpy as np
    kernel = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float32)
    conv = cv2.filter2D(gray.astype(np.float32), -1, kernel)[1:-1, 1:-1]
    return float(np.sqrt(np.pi / 2) * np.abs(conv).sum() / (6 * conv.shape[0] * conv.shape[1]))


def scan_image(page):
    """(greyscale image, its dpi) of a scanned page. A page that is one
    upright full-page image is taken from the image itself, at its own
    resolution (noise is measured and removed best there); any other page
    is rendered at SCAN_DPI."""
    import numpy as np
    try:
        infos = [i for i in page.get_image_info(xrefs=True) if i.get("xref")]
        area = page.rect.get_area()
        if page.rotation == 0 and len(infos) == 1 and area:
            info = infos[0]
            a, b, c, d = info["transform"][:4]
            covers = (pymupdf.Rect(info["bbox"]) & page.rect).get_area() / area
            if covers >= 0.95 and abs(b) < 1e-3 and abs(c) < 1e-3 and a > 0 and d > 0:
                pix = pymupdf.Pixmap(page.parent, info["xref"])
                if pix.alpha or pix.n != 1:
                    pix = pymupdf.Pixmap(
                        pymupdf.csGRAY, pix if not pix.alpha else pymupdf.Pixmap(pix, 0))
                dpi = pix.width / (page.rect.width / 72)
                gray = np.frombuffer(pix.samples, np.uint8).reshape(
                    pix.height, pix.stride)[:, :pix.width]
                return np.ascontiguousarray(gray), dpi
    except Exception:
        pass
    pix = page.get_pixmap(dpi=SCAN_DPI, colorspace=pymupdf.csGRAY, alpha=False)
    gray = np.frombuffer(pix.samples, np.uint8).reshape(
        pix.height, pix.stride)[:, :pix.width]
    return np.ascontiguousarray(gray), SCAN_DPI


def clean_scan(gray):
    """Straighten, flatten uneven lighting, stretch contrast, remove speckle.
    Returns (image, {what was done}). Kept greyscale: OCR reads grey better
    than hard black/white."""
    import cv2
    import numpy as np
    done = {}
    angle = estimate_skew(gray)
    if abs(angle) >= 0.1:
        gray = rotate_image(gray, angle)
    done["skewCorrectedDegrees"] = angle

    # paper colour estimated by removing the text (dilate) and smoothing
    small = cv2.resize(gray, None, fx=0.25, fy=0.25,
                       interpolation=cv2.INTER_AREA)
    paper = cv2.medianBlur(cv2.dilate(small, np.ones((7, 7), np.uint8)), 21)
    spread = float(np.percentile(paper, 95) - np.percentile(paper, 5))
    if spread > SCAN_UNEVEN_BACKGROUND:          # shadows, yellowing, phone photo
        paper = cv2.resize(
            paper, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_LINEAR)
        gray = cv2.normalize(255 - cv2.absdiff(gray, paper),
                             None, 0, 255, cv2.NORM_MINMAX)
        done["backgroundFlattened"] = True
    if SCAN_DENOISE:
        strength = int(min(20, round(noise_sigma(gray))))
        if strength >= 3:
            gray = cv2.fastNlMeansDenoising(
                gray, None, h=strength, templateWindowSize=7, searchWindowSize=21)
            done["denoiseStrength"] = strength
    # after denoising, so speckle isn't amplified
    lo, hi = np.percentile(gray, (1, 99))
    if hi - lo > 10 and (lo > 5 or hi < 250):    # faded / grey scan
        gray = np.clip((gray.astype(np.float32) - lo) *
                       255.0 / (hi - lo), 0, 255).astype(np.uint8)
        done["contrastStretched"] = True
    return gray, done


def ocr_lines(ocr, image):
    """[(text, confidence, (x0, y0, x1, y1))] from PaddleOCR (3.x or 2.x).
    image: a file path or a numpy array (greyscale or BGR)."""
    import numpy as np
    if not isinstance(image, str):
        import cv2
        if image.ndim == 2:
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    lines = []

    def box(poly):
        pts = np.array(poly, dtype=float).reshape(-1, 2)
        return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())

    if hasattr(ocr, "predict"):                                          # 3.x
        for res in ocr.predict(image):
            data = res if isinstance(res, dict) else getattr(res, "json", None)
            if not isinstance(data, dict):
                continue
            data = data.get("res", data)
            polys = data.get("rec_polys")
            if polys is None or len(polys) == 0:
                polys = data.get("rec_boxes") if data.get(
                    "rec_boxes") is not None else []
            for text, score, poly in zip(data.get("rec_texts") or [], data.get("rec_scores") or [], polys):
                if str(text).strip():
                    lines.append(
                        (fix_chars(str(text)), float(score), box(poly)))
    else:                                                                # 2.x
        for page in ocr.ocr(image, cls=True) or []:
            for poly, (text, score) in page or []:
                if str(text).strip():
                    lines.append(
                        (fix_chars(str(text)), float(score), box(poly)))
    return lines


def mean_confidence(lines):
    """Character-weighted mean OCR confidence, or None."""
    chars = sum(len(t) for t, _, _ in lines)
    return round(sum(s * len(t) for t, s, _ in lines) / chars, 3) if chars else None


def best_rotation(ocr, gray):
    """Quarter turns (0-3, counter-clockwise) that make the page upright,
    judged by how much confident text OCR finds on a small copy."""
    import cv2
    import numpy as np
    scale = min(1.0, 1400 / max(gray.shape))
    small = cv2.resize(gray, None, fx=scale, fy=scale,
                       interpolation=cv2.INTER_AREA)
    scores = {}
    for k in range(4):
        lines = ocr_lines(ocr, np.ascontiguousarray(np.rot90(small, k)))
        scores[k] = sum(s * len(t) for t, s, _ in lines)
    best = max(scores, key=scores.get)
    return best if best and scores[best] > 1.2 * scores[0] else 0


def prepare_scans(pdf_path, scanned, out_path, models, settings, run):
    """A copy of the PDF in which every scanned page is cleaned and carries an
    invisible PaddleOCR text layer (like OCRmyPDF). Docling reads that layer
    as text; its own OCR only fills gaps. Returns (path, report per page)."""
    if not scanned or not settings.clean_scans:
        return pdf_path, []
    try:
        import cv2
        import numpy as np
    except ImportError:
        run.warn("OpenCV not installed - scanned pages are not cleaned "
                 "(pip install opencv-python-headless)")
        return pdf_path, []
    ocr = models.ocr(run) if settings.scan_ocr == "paddle" else None
    font = pymupdf.Font("cjk")          # covers Latin, Cyrillic, Greek, CJK...
    report = []
    with pymupdf.open(pdf_path) as src, pymupdf.open() as out:
        for page in src:
            n = page.number + 1
            if n not in scanned:
                out.insert_pdf(src, from_page=page.number, to_page=page.number)
                continue
            run.info(
                f"page {n}: cleaning the scan{' + OCR' if ocr else ''} ...")
            gray, dpi = scan_image(page)
            # very high-res scan: shrink first (speed)
            if dpi > SCAN_DPI * 1.5:
                gray = cv2.resize(gray, None, fx=SCAN_DPI / dpi,
                                  fy=SCAN_DPI / dpi, interpolation=cv2.INTER_AREA)
            image, done = clean_scan(gray)
            if dpi < SCAN_DPI * 0.9:                 # low-res scan: enlarge after cleaning
                image = cv2.resize(image, None, fx=SCAN_DPI / dpi,
                                   fy=SCAN_DPI / dpi, interpolation=cv2.INTER_CUBIC)
            entry = {"page": n, "scanDpi": round(dpi), "ocrDpi": max(SCAN_DPI, round(min(dpi, SCAN_DPI * 1.5))),
                     **done, "rotatedQuarterTurns": 0}
            lines = []
            if ocr is not None:
                try:
                    lines = ocr_lines(ocr, image)
                    conf = mean_confidence(lines)
                    if conf is None or conf < SCAN_ROTATION_RETRY or len(lines) < 3:
                        turns = best_rotation(ocr, image)
                        if turns:                        # sideways / upside-down scan
                            image, done2 = clean_scan(
                                np.ascontiguousarray(np.rot90(image, turns)))
                            entry.update(rotatedQuarterTurns=turns,
                                         skewCorrectedDegrees=done2["skewCorrectedDegrees"])
                            lines = ocr_lines(ocr, image)
                except Exception as ex:
                    run.error(f"page {n}: OCR failed: {ex}")
                    lines = []
            sideways = entry["rotatedQuarterTurns"] % 2 == 1
            w, h = (page.rect.height, page.rect.width) if sideways else (
                page.rect.width, page.rect.height)
            new = out.new_page(width=w, height=h)
            new.insert_image(new.rect, stream=cv2.imencode(
                ".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, SCAN_JPEG_QUALITY])[1].tobytes())
            if lines:
                new.insert_font(fontname="F0", fontbuffer=font.buffer)
                sx, sy = w / image.shape[1], h / image.shape[0]
                kept = 0
                for text, score, (x0, y0, x1, y1) in lines:
                    if score < SCAN_MIN_LINE_CONFIDENCE:
                        continue
                    r = pymupdf.Rect(x0 * sx, y0 * sy, x1 * sx, y1 * sy)
                    if r.height > 1.5 * r.width and len(text) > 2:
                        continue        # vertical text: left to Docling's OCR
                    size = max(1.0, r.height * 0.8)
                    width = font.text_length(text, fontsize=size)
                    if width <= 0:
                        continue
                    origin = pymupdf.Point(r.x0, r.y1 - r.height * 0.2)
                    new.insert_text(origin, text, fontsize=size, fontname="F0", render_mode=3,
                                    morph=(origin, pymupdf.Matrix(r.width / width, 1)))
                    kept += 1
                low = sum(1 for _, s, _ in lines if s < SCAN_LOW_CONFIDENCE)
                entry.update(ocrLines=len(lines), ocrLinesKept=kept, lowConfidenceLines=low,
                             ocrConfidence=mean_confidence(lines))
            else:
                entry.update(ocrLines=0, ocrConfidence=None)
            report.append(entry)
        out.subset_fonts()
        out.save(out_path, garbage=3, deflate=True)
    return out_path, report


# ======================================================================
# WATERMARKS
# ======================================================================

class Watermarks:
    """Text watermarks of one PDF: the exact box of each watermark word."""

    def __init__(self):
        self.words = {}      # page -> [(Rect, word)]
        self.chars = {}      # page -> [(Rect, character)]
        self.found = []      # [{text, pages, signals}]

    def is_word(self, page_no, rect, word):
        w = word.strip(PUNCT)
        return any(w == mw and overlap_share(mr, rect) >= 0.5
                   for mr, mw in self.words.get(page_no, []))


def _luminance(color):
    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255


def _span_words(chars):
    words, current, rect = [], "", None
    for c in chars:
        if c["c"].isspace():
            if current:
                words.append((rect, current))
            current, rect = "", None
            continue
        current += c["c"]
        r = pymupdf.Rect(c["bbox"])
        rect = r if rect is None else rect | r
    if current:
        words.append((rect, current))
    # only words with letters: a "-" between tiles must not cost a real dash
    return [(r, w.strip(PUNCT)) for r, w in words if re.search(r"[^\W\d_]", w.strip(PUNCT))]


def detect_watermarks(pdf):
    wm = Watermarks()
    spans, sizes = [], Counter()
    for page in pdf:
        height = page.rect.height
        for block in rawdict(page)["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    chars = span.get("chars", [])
                    text = "".join(c["c"] for c in chars).strip()
                    sizes[round(span["size"], 1)] += len(text)
                    if text:
                        spans.append(
                            (page.number + 1, height, line.get("dir", (1, 0)), span, text, chars))
    body = sizes.most_common(1)[0][0] if sizes else 0
    n_pages = len(pdf)
    need = max(2, math.ceil(n_pages * WATERMARK_REPEAT_SHARE))

    # flat, normal-size watermarks ("Do Not Pay" tiled behind the text): the same
    # words many times on one page, or lying on top of other text
    tiles, by_page = Counter(), {}
    for page_no, height, d, span, text, chars in spans:
        tiles[(page_no, frozenset(tokenize(text)))] += 1
        by_page.setdefault(page_no, []).append(
            (pymupdf.Rect(span["bbox"]), normalize_text(text)))

    def overlaps_text(page_no, rect, text):
        others = by_page.get(page_no, [])
        if len(others) > 3000:
            return False
        t = normalize_text(text)
        return any(o != t and overlap_share(rect, r) >= 0.3 for r, o in others)

    candidates, places = [], {}
    for page_no, height, d, span, text, chars in spans:
        if not re.search(r"[^\W\d_]", text):
            continue
        words = tokenize(text)
        # a long line is a watermark only as a phrase tiled over and over
        # ("Do Not Pay - Sample Do Not Pay - Sample ...")
        if len(text) > WATERMARK_MAX_CHARS and not (len(words) >= 6 and len(set(words)) <= 0.4 * len(words)):
            continue
        rect = pymupdf.Rect(span["bbox"])
        angle = abs(math.degrees(math.atan2(d[1], d[0]))) % 180
        alpha = span.get("alpha")
        lum = _luminance(span.get("color", 0) or 0)
        s = {"rotated": WATERMARK_MIN_ANGLE <= angle <= 180 - WATERMARK_MIN_ANGLE,
             "large": bool(body) and span["size"] >= body * WATERMARK_SIZE_RATIO,
             "faint": WATERMARK_LIGHT_LUMINANCE <= lum < 0.97
             or (alpha is not None and alpha / 255 <= WATERMARK_MAX_OPACITY),
             "known word": bool(WATERMARK_WORDS_RE.search(text)),
             "in margin band": rect.y1 <= height * PAGE_BAND_SHARE or rect.y0 >= height * (1 - PAGE_BAND_SHARE),
             "tiled": tiles[(page_no, frozenset(tokenize(text)))] >= 3}
        s["on other text"] = s["faint"] and overlaps_text(page_no, rect, text)
        place = (normalize_text(text), round(
            rect.x0 / 20), round(rect.y0 / 20))
        places.setdefault(place, set()).add(page_no)
        candidates.append((page_no, text, rect, s, chars, place))

    confirmed = set()
    marked = []
    for page_no, text, rect, s, chars, place in candidates:
        s["repeated"] = n_pages >= 2 and len(places[place]) >= need
        is_wm = (s["rotated"] and (s["known word"] or s["faint"] or s["repeated"])) or \
            (s["large"] and not s["in margin band"]
             and (s["faint"] or s["repeated"])) or \
            (s["faint"] and (s["known word"] or s["tiled"] or s["on other text"]))
        if is_wm:
            confirmed.add(normalize_text(text))
        marked.append((is_wm, page_no, text, rect, s, chars))
    found = {}
    for is_wm, page_no, text, rect, s, chars in marked:
        # the same phrase, styled like a watermark, on another page is one too
        if is_wm or (normalize_text(text) in confirmed and (s["rotated"] or s["faint"] or s["large"])):
            wm.words.setdefault(page_no, []).extend(_span_words(chars))
            wm.chars.setdefault(page_no, []).extend(
                (pymupdf.Rect(c["bbox"]), c["c"]) for c in chars if not c["c"].isspace())
            entry = found.setdefault(normalize_text(
                text), {"text": text, "pages": set(), "signals": set()})
            entry["pages"].add(page_no)
            entry["signals"] |= {
                k for k, v in s.items() if v and k != "in margin band"}
    wm.found = [{"text": e["text"], "pages": sorted(e["pages"]), "signals": sorted(e["signals"])}
                for e in found.values()]
    return wm


def strip_words(text, budget, eligible):
    """Remove watermark words from text, each at most as often as it lies on
    this item (eligible) and is still unaccounted for on the page (budget).
    Exact case, whole words: a normal "Confidential" stays."""
    removed = 0
    if not text:
        return text, 0
    for word, n in eligible.items():
        n = min(n, budget[word])
        if n <= 0:
            continue
        text, k = re.subn(r"(?<!\w)" + re.escape(word) +
                          r"(?!\w)", " ", text, count=n)
        budget[word] -= k
        removed += k
    if removed:
        text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return text, removed


def remove_watermarks(doc, wm):
    """Watermark words out of Docling's text items and table cells. Items
    that held nothing else are hidden. Per page, items lying most on the
    watermark go first, so a real word elsewhere is not taken for it."""
    if not wm.words:
        return 0
    by_page = {}
    for item, _ in walk(doc):
        if not isinstance(item, (TextItem, TableItem)):
            continue
        page_no, rect = item_rect(item, doc)
        if rect is None:
            continue
        near = [(r, w) for r, w in wm.words.get(
            page_no, []) if r.intersects(rect)]
        if near:
            share = max(overlap_share(r, rect) for r, _ in near)
            by_page.setdefault(page_no, []).append(
                (share, id(item), item, near))
    removed = 0
    for page_no, items in by_page.items():
        budget = Counter(w for _, w in wm.words[page_no])
        height = doc.pages[page_no].size.height
        for _, _, item, near in sorted(items, key=lambda x: -x[0]):
            if isinstance(item, TableItem):
                for cell in item.data.table_cells:
                    if not cell.text:
                        continue
                    eligible = Counter(w for _, w in near)
                    if getattr(cell, "bbox", None) is not None:
                        b = cell.bbox.to_top_left_origin(height)
                        cr = pymupdf.Rect(b.l, b.t, b.r, b.b)
                        eligible = Counter(
                            w for r, w in near if r.intersects(cr))
                    cell.text, k = strip_words(cell.text, budget, eligible)
                    removed += k
                continue
            new, k = strip_words(
                item.text, budget, Counter(w for _, w in near))
            letters = re.sub(r"[\W\d_]", "", item.text or "")
            # rotated text sometimes comes out letter by letter ("C", "ON")
            fragment = 0 < len(letters) <= 3 and letters.upper(
            ) in "".join(w for _, w in near).upper()
            if not new.strip() or fragment:
                item.content_layer = ContentLayer.BACKGROUND
                removed += max(k, 1)
            elif k:
                item.text = new
                removed += k
    return removed


def _char_key(c, bbox):
    return (c, round(bbox[0], 1), round(bbox[1], 1))


def region_text(page, rect=None, wm=None, exclude=()):
    """PDF words (in rect, if given) in reading order, one line per line,
    without watermark characters and words inside the `exclude` rects.
    Filtered letter by letter: a watermark tiled through real text breaks
    into odd pieces ("P", "ot Pay") that a word filter misses."""
    page_no = page.number + 1
    marks = {_char_key(c, r)
             for r, c in wm.chars.get(page_no, [])} if wm else set()
    kwargs = {"clip": rect} if rect is not None else {}
    lines = []
    for block in rawdict(page, sort=True, **kwargs)["blocks"]:
        for line in block.get("lines", []):
            words, current, box = [], "", None

            def flush():
                nonlocal current, box
                if current and not (box is not None and any(e.contains(pymupdf.Point(
                        (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)) for e in exclude)):
                    words.append(fix_chars(current))
                current, box = "", None

            for span in line["spans"]:
                for ch in span["chars"]:
                    c, b = ch["c"], ch["bbox"]
                    if c.isspace() or _char_key(c, b) in marks:
                        flush()
                        continue
                    r = pymupdf.Rect(b)
                    if rect is not None and not rect.contains(pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)):
                        flush()
                        continue
                    current += c
                    box = r if box is None else box | r
            flush()
            if words:
                lines.append(" ".join(words))
    return "\n".join(lines)


# ======================================================================
# TEXT CLEAN-UP ON DOCLING'S DOCUMENT
# ======================================================================

def hyphen_facts(pdf):
    """compounds: hyphenated words written on one line ("well-known");
    breaks: (left, right) pairs hyphenated at a line end."""
    compounds, breaks = set(), set()
    for page in pdf:
        lines = [ln.strip() for ln in fix_chars(page.get_text()).splitlines()]
        for i, ln in enumerate(lines):
            for m in re.finditer(r"([^\W\d_]+)-([^\W\d_]+)", ln):
                compounds.add(f"{m.group(1)}-{m.group(2)}".lower())
            m = re.search(r"([^\W\d_]+)-$", ln)
            if m and i + 1 < len(lines):
                n = re.match(r"([^\W\d_]+)", lines[i + 1])
                if n:
                    breaks.add((m.group(1), n.group(1)))
    restore = [(re.compile(r"(?<!\w)" + re.escape(a + b) + r"(?!\w)"), f"{a}-{b}")
               for a, b in breaks if f"{a}-{b}".lower() in compounds]
    return compounds, restore


def restore_hyphens(text, restore):
    """Docling drops the hyphen at a line break: right for "algo-/rithm",
    wrong for "well-/known". Put it back where the PDF uses the compound."""
    for pattern, hyphenated in restore:
        text = pattern.sub(hyphenated, text)
    return text


def clean_docling_text(doc, restore):
    """Odd characters, spacing and broken compounds fixed in every text item
    and table cell. Returns how many items changed."""
    changed = 0
    for item, _ in walk(doc):
        if isinstance(item, TableItem):
            for cell in item.data.table_cells:
                if cell.text:
                    new = restore_hyphens(fix_spacing(
                        fix_chars(cell.text), letter_spacing=False), restore)
                    if new != cell.text:
                        cell.text, changed = new, changed + 1
        elif isinstance(item, TextItem) and item.text:
            new = fix_chars(item.text)
            if item.label not in (DocItemLabel.CODE, DocItemLabel.FORMULA):
                new = restore_hyphens(fix_spacing(new), restore)
            if new != item.text:
                item.text, changed = new, changed + 1
    return changed


def headers_and_footers(doc, n_pages):
    """Running headers, footers and page numbers out of the body: the ones
    Docling labelled, plus text it left in the body that repeats in the top
    or bottom band of many pages (numbers ignored, so "Page 3" = "Page 4").
    Returns ({pageHeaders, pageFooters}, {page: [Rect]})."""
    found = {"pageHeaders": {}, "pageFooters": {}}
    rects = {}

    def record(kind, item, source):
        page_no, rect = item_rect(item, doc)
        if rect is not None:
            rects.setdefault(page_no, []).append(rect)
        key = re.sub(r"\d+", "#", normalize_text(item.text))
        e = found[kind].setdefault(
            key, {"text": item.text.strip(), "pages": set(), "source": source})
        e["pages"].add(page_no)

    for item, _ in walk(doc, layers={ContentLayer.FURNITURE}):
        if isinstance(item, TextItem) and (item.text or "").strip():
            page_no, rect = item_rect(item, doc)
            top = rect is not None and rect.y1 <= doc.pages[page_no].size.height / 2
            kind = "pageHeaders" if item.label == DocItemLabel.PAGE_HEADER or \
                (item.label != DocItemLabel.PAGE_FOOTER and top) else "pageFooters"
            record(kind, item, "docling")

    band_items, pages_of = [], {}
    for item, _ in walk(doc, traverse_pictures=False):
        if not isinstance(item, TextItem) or not (item.text or "").strip() or len(item.text) > 200:
            continue
        page_no, rect = item_rect(item, doc)
        if rect is None:
            continue
        height = doc.pages[page_no].size.height
        zone = "pageHeaders" if rect.y1 <= height * PAGE_BAND_SHARE else \
            "pageFooters" if rect.y0 >= height * \
            (1 - PAGE_BAND_SHARE) else None
        if zone:
            # "Page 3" = "Page 4" for running text, but headings must match exactly:
            # "Section 1" and "Section 2" at the top of their pages are real headings
            heading = item.label in (
                DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE)
            text = normalize_text(item.text)
            key = (zone, text if heading else re.sub(r"\d+", "#", text))
            band_items.append((key, item))
            pages_of.setdefault(key, set()).add(page_no)
    need = max(2, math.ceil(n_pages * HEADER_REPEAT_SHARE))
    moved = 0
    for key, item in band_items:
        if (n_pages >= 2 and len(pages_of[key]) >= need) or PAGE_NUMBER_RE.match(item.text):
            item.content_layer = ContentLayer.FURNITURE
            record(key[0], item, "repeated in the page margin")
            moved += 1
    result = {k: [{"text": e["text"], "pages": sorted(p for p in e["pages"] if p), "source": e["source"]}
                  for e in v.values()] for k, v in found.items()}
    return result, rects, moved


def join_split_paragraphs(doc, compounds):
    """A paragraph cut by a column or page break comes out as two items: the
    first ends without . ! ? : ; and the next starts in lower case. They are
    joined (captions, footnotes, pictures and tables may lie between)."""
    joins, prev = [], None
    for item, _ in walk(doc, traverse_pictures=False):
        if isinstance(item, (PictureItem, TableItem)) or \
                (isinstance(item, TextItem) and item.label in (DocItemLabel.CAPTION, DocItemLabel.FOOTNOTE)):
            continue
        if not (isinstance(item, TextItem) and item.label in (DocItemLabel.TEXT, DocItemLabel.PARAGRAPH)):
            prev = None
            continue
        a, b = (prev.text or "").rstrip(
        ) if prev else "", (item.text or "").lstrip()
        if prev is not None and len(a) >= JOIN_MIN_CHARS and b and b[0].islower() \
                and not re.search(r"[.!?:;…]['\")\]”’»]*$", a) and re.search(r"[\w,\-–(]$", a):
            m = re.search(r"([^\W\d_]+)-$", a)
            if m and a[-2:-1].isalpha():
                right = re.match(r"[^\W\d_]+", b)
                hyphen = right and f"{m.group(1)}-{right.group(0)}".lower() in compounds
                prev.text = (a + b) if hyphen else (a[:-1] + b)
            else:
                prev.text = a + " " + b
            item.content_layer = ContentLayer.BACKGROUND
            joins.append({"from": page_of(prev), "to": page_of(item)})
            continue                    # a paragraph may run over 3 pieces
        prev = item
    return joins


CAPTION_START_RE = re.compile(r"(?:table|tab\.|figure|fig\.|chart|exhibit)\s*\d+", re.I)


def fix_table_captions(doc, tables):
    """Docling joins text across a page break even when the part on the next
    page is a caption of its own ("Table 6: ... Table 7: ..."): such a part is
    split off again, as an item on its own page. And a caption Docling gave a
    table on another page goes to the first table without a caption below it
    on the caption's page. Returns how many were fixed."""
    moved = 0
    for item in list(doc.texts):
        text = item.text or ""
        for k in range(len(item.prov) - 1, 0, -1):          # from the end: pieces keep their order
            if item.prov[k].page_no == item.prov[k - 1].page_no:
                continue
            start = item.prov[k].charspan[0]
            m = CAPTION_START_RE.search(text, max(0, start - 10))
            if not m or m.start() > start + 10 or not text[:m.start()].strip():
                continue
            cut = m.start()
            prov = [p.model_copy(update={"charspan": (max(0, p.charspan[0] - cut), max(0, p.charspan[1] - cut))})
                    for p in item.prov[k:]]
            # a caption hangs under its table: the new piece goes after that table
            parent = item.parent.resolve(doc) if item.parent else None
            sibling = parent if isinstance(parent, (TableItem, PictureItem)) else item
            label = DocItemLabel.TEXT if sibling is not item else item.label
            new = doc.insert_text(sibling=sibling, label=label, text=text[cut:].strip(), prov=prov[0])
            new.prov = prov
            text, item.prov = text[:cut].rstrip(), item.prov[:k]
            item.text = item.orig = text
            moved += 1
    for t in tables:
        keep = []
        for ref in t.captions:
            cap = ref.resolve(doc)
            if page_of(cap) in (None, page_of(t)):
                keep.append(ref)
                continue
            cp, cr = item_rect(cap, doc)
            below = [(r.y0, o) for o in tables if o is not t and not o.captions
                     for p, r in [item_rect(o, doc)] if p == cp and r is not None and cr is not None
                     and r.y0 >= cr.y1 - 2]
            if below:
                min(below, key=lambda x: x[0])[1].captions.append(ref)
                moved += 1
            else:
                keep.append(ref)
        t.captions = keep
    return moved


# ======================================================================
# TABLES - one layered pipeline for every kind of table
# ======================================================================
# A table can have full borders, rules only, shading only or nothing; a
# watermark or not; a normal header, a title bar, multi-level headers, a field
# list, wrapped or merged cells; text or a scan. These vary independently, so
# instead of a rule per kind of table, every table goes through the same
# layers, each handling one of them:
#
#   1. clean    watermark letters never reach a table (left out of the words)
#   2. locate   Docling says where each table is; ruled tables it missed are
#               found from their lines
#   3. words    every word in the box with its exact position and style
#               (PDF text, or the OCR layer on scanned pages)
#   4. grid     rows and columns - from drawn lines (borders, rules, shading
#               edges) where there are any, from white space and text lines
#               where there are none; merged cells from where lines stop or
#               text runs across a column gap
#   5. meaning  title rows, header rows, field list, wrapped lines - from the
#               styling (bold, shading) and the cells; where that leaves doubt,
#               the vision model answers these few questions about the grid
#   6. verify   every value is PDF text; doubtful tables are flagged
#
# Docling's own reading of a table is only used when no grid can be built.

BOLD_FONT_RE = re.compile(r"bold|black|heavy|semibold|demi", re.I)
CONTINUED_RE = re.compile(r"^\(?\s*(?:continued|cont(?:inued|\.|')?(?:\s+(?:on|to)\s+(?:next|the next|following)?\s*"
                          r"page(?:\s*\d+)?)?|continued from (?:previous|the previous|prior) page|suite|fortsetzung|"
                          r"continua|continuación|vervolg)\s*\)?[.:]*\s*$", re.I)


# ----------------------------------------------------------------------
# Drawn lines: borders, rules and the edges of shaded areas
# ----------------------------------------------------------------------

def _is_white(color):
    return color is not None and all(v >= 0.95 for v in color)


def _stripes(rects):
    """Indexes of tall thin areas that share their top and bottom with many
    others: a striped page background, not cells or rules."""
    rows = {}
    for k, r in enumerate(rects):
        if r.height >= 3 * r.width and r.height >= 100 and r.width < 60:
            rows.setdefault((round(r.y0), round(r.y1)), []).append(k)
    return {k for ks in rows.values() if len(ks) >= 6 for k in ks}


def collect_segments(page, clip=None):
    """{'h': [(y, x0, x1)], 'v': [(x, y0, y1)]} of every visible line: stroked
    lines, thin filled rectangles (a common way to draw borders) and the four
    edges of boxes and shaded areas."""
    h, v = [], []

    def add_line(p, q):
        if abs(p.y - q.y) <= 1.0 and abs(p.x - q.x) >= VECTOR_MIN_LEN:
            h.append(((p.y + q.y) / 2, min(p.x, q.x), max(p.x, q.x)))
        elif abs(p.x - q.x) <= 1.0 and abs(p.y - q.y) >= VECTOR_MIN_LEN:
            v.append(((p.x + q.x) / 2, min(p.y, q.y), max(p.y, q.y)))

    def add_rect(r):
        r = pymupdf.Rect(r).normalize()
        if r.height <= VECTOR_MAX_THICK and r.width >= VECTOR_MIN_LEN:
            h.append(((r.y0 + r.y1) / 2, r.x0, r.x1))
        elif r.width <= VECTOR_MAX_THICK and r.height >= VECTOR_MIN_LEN:
            v.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
        else:                                   # a box or a shaded area: its 4 edges
            h.extend([(r.y0, r.x0, r.x1), (r.y1, r.x0, r.x1)])
            v.extend([(r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)])

    shaded = []                                 # (Rect, colour) of plain filled areas
    paths = page.get_drawings()
    plain = [pymupdf.Rect(it[1]).normalize() for path in paths
             if "f" in (path.get("type") or "") and "s" not in (path.get("type") or "")
             for it in path["items"] if it[0] == "re"]
    bg = {(round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)) for k, r in enumerate(plain)
          if k in _stripes(plain)}
    for path in paths:
        kind = path.get("type") or ""
        stroked = "s" in kind and path.get("color") is not None and not _is_white(path.get("color"))
        filled = "f" in kind and path.get("fill") is not None and not _is_white(path.get("fill"))
        if not (stroked or filled):
            continue                            # invisible: white, or not painted
        for item in path["items"]:
            op = item[0]
            if op == "l":
                add_line(item[1], item[2])
            elif op in ("re", "qu"):
                r = pymupdf.Rect(item[1] if op == "re" else item[1].rect).normalize()
                if (round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)) in bg:
                    continue                    # a stripe of a striped background
                if filled and not stroked and r.width > VECTOR_MAX_THICK and r.height > VECTOR_MAX_THICK:
                    shaded.append((r, path["fill"]))
                else:
                    add_rect(r)
    # A shaded area: its edges are lines - except where it touches another
    # area of nearly the same colour (a gradient drawn as many slices)
    def similar(a, b):
        return all(abs(x - y) <= 0.12 for x, y in zip(a, b))

    by_x0, by_x1, by_y0, by_y1 = {}, {}, {}, {}
    for k, (r, c) in enumerate(shaded):
        by_x0.setdefault(round(r.x0), []).append(k)
        by_x1.setdefault(round(r.x1), []).append(k)
        by_y0.setdefault(round(r.y0), []).append(k)
        by_y1.setdefault(round(r.y1), []).append(k)

    def touching(index, pos, me, lo, hi, axis):
        for key in (round(pos) - 1, round(pos), round(pos) + 1):
            for k in index.get(key, []):
                if k == me:
                    continue
                q, qc = shaded[k]
                a, b = (q.y0, q.y1) if axis == "v" else (q.x0, q.x1)
                if similar(qc, shaded[me][1]) and min(b, hi) - max(a, lo) >= 0.9 * (hi - lo):
                    return True
        return False

    for k, (r, _) in enumerate(shaded):
        if not touching(by_x1, r.x0, k, r.y0, r.y1, "v"):
            v.append((r.x0, r.y0, r.y1))
        if not touching(by_x0, r.x1, k, r.y0, r.y1, "v"):
            v.append((r.x1, r.y0, r.y1))
        if not touching(by_y1, r.y0, k, r.x0, r.x1, "h"):
            h.append((r.y0, r.x0, r.x1))
        if not touching(by_y0, r.y1, k, r.x0, r.x1, "h"):
            h.append((r.y1, r.x0, r.x1))

    if clip is not None:
        c = pymupdf.Rect(clip) + (-VECTOR_SNAP, -VECTOR_SNAP, VECTOR_SNAP, VECTOR_SNAP)
        h = [(y, max(a, c.x0), min(b, c.x1)) for y, a, b in h
             if c.y0 <= y <= c.y1 and min(b, c.x1) - max(a, c.x0) >= VECTOR_MIN_LEN]
        v = [(x, max(a, c.y0), min(b, c.y1)) for x, a, b in v
             if c.x0 <= x <= c.x1 and min(b, c.y1) - max(a, c.y0) >= VECTOR_MIN_LEN]
    return {"h": merge_segments(h), "v": merge_segments(v)}


def merge_segments(segs):
    """Snap positions within VECTOR_SNAP to one, join pieces with gaps up to VECTOR_JOIN."""
    out, cluster = [], []

    def flush():
        if not cluster:
            return
        pos = sum(s[0] for s in cluster) / len(cluster)
        spans = sorted((a, b) for _, a, b in cluster)
        a0, b0 = spans[0]
        for a, b in spans[1:]:
            if a <= b0 + VECTOR_JOIN:
                b0 = max(b0, b)
            else:
                out.append((pos, a0, b0))
                a0, b0 = a, b
        out.append((pos, a0, b0))

    for s in sorted(segs):
        if cluster and s[0] - cluster[-1][0] > VECTOR_SNAP:
            flush()
            cluster = []
        cluster.append(s)
    flush()
    return [s for s in out if s[2] - s[1] >= VECTOR_MIN_LEN]


def _components(h, v):
    """Groups of horizontal and vertical lines that touch: one ruled table each."""
    parent = list(range(len(h) + len(v)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (y, x0, x1) in enumerate(h):
        for j, (x, y0, y1) in enumerate(v):
            if x0 - VECTOR_SNAP <= x <= x1 + VECTOR_SNAP and y0 - VECTOR_SNAP <= y <= y1 + VECTOR_SNAP:
                parent[find(i)] = find(len(h) + j)
    groups = {}
    for i in range(len(h)):
        groups.setdefault(find(i), ([], []))[0].append(h[i])
    for j in range(len(v)):
        groups.setdefault(find(len(h) + j), ([], []))[1].append(v[j])
    return list(groups.values())


def _coverage(segs, pos, lo, hi):
    """Share of [lo, hi] covered by the segments lying at pos."""
    if hi <= lo:
        return 1.0
    spans = sorted((max(a, lo), min(b, hi)) for p, a, b in segs
                   if abs(p - pos) <= VECTOR_SNAP and b > lo and a < hi)
    total, end = 0.0, lo
    for a, b in spans:
        if b > end:
            total += b - max(a, end)
            end = b
    return total / (hi - lo)


def _centre_in(r, box):
    cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
    return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]


def page_fills(page):
    """[(Rect, colour)] of every filled, non-white area (cell shading, title
    bars) - each rectangle of a drawing on its own; line-thin ones (borders)
    are not areas."""
    out = []
    for path in page.get_drawings():
        fill = path.get("fill")
        if "f" not in (path.get("type") or "") or fill is None or all(v >= 0.98 for v in fill):
            continue
        colour = tuple(round(v, 2) for v in fill)
        rects = [pymupdf.Rect(it[1] if it[0] == "re" else it[1].rect) for it in path["items"] if it[0] in ("re", "qu")]
        if len(rects) != len(path["items"]):
            rects = [pymupdf.Rect(path["rect"])]          # a curved or free shape: its outline
        out += [(r, colour) for r in rects if r.width > VECTOR_MAX_THICK and r.height > VECTOR_MAX_THICK]
    bg = _stripes([r for r, _ in out])
    return [x for k, x in enumerate(out) if k not in bg]


# ----------------------------------------------------------------------
# Layer 3: words with position and style
# ----------------------------------------------------------------------

@dataclass
class TWord:
    text: str
    rect: object            # pymupdf.Rect
    size: float
    bold: bool


def _lum(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def rawdict(page, **kw):
    """page.get_text("rawdict"). Some PDFs (Word, tagged) attach ActualText that
    lands on the wrong glyphs: letters of no width, "Total income" read as
    "TotalotalTotalincome". Then the glyphs themselves are read instead."""
    raw = page.get_text("rawdict", **kw)
    if any(ch["bbox"][2] - ch["bbox"][0] <= 0.01 and not ch["c"].isspace()
           for b in raw["blocks"] for ln in b.get("lines", []) for s in ln["spans"] for ch in s["chars"]):
        raw = page.get_text("rawdict", flags=kw.pop("flags", pymupdf.TEXTFLAGS_RAWDICT)
                            | pymupdf.TEXT_IGNORE_ACTUALTEXT, **kw)
    return raw


def table_words(page, box, wm=None, fills=None):
    """Every word whose centre lies in box: text, position, font size, bold.
    Left out: watermark letters, rotated text, and faint text - text barely
    darker or lighter than what is under it (a slogan or logo text behind the
    table); white text on a dark header stays."""
    page_no = page.number + 1
    fills = fills or []

    def faint(rect, color):
        rgb = ((color >> 16) & 255) / 255, ((color >> 8) & 255) / 255, (color & 255) / 255
        cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
        under = [(r.get_area(), c) for r, c in fills if r.x0 <= cx <= r.x1 and r.y0 <= cy <= r.y1]
        background = _lum(min(under)[1]) if under else 1.0
        return abs(_lum(rgb) - background) < TABLE_FAINT_CONTRAST
    marks = {_char_key(c, r) for r, c in wm.chars.get(page_no, [])} if wm else set()
    words = []
    for block in rawdict(page, clip=box)["blocks"]:
        for line in block.get("lines", []):
            dx, dy = line.get("dir", (1, 0))
            if abs(dx) <= 0.05 and abs(dy) >= 0.95:
                # text turned 90° (a narrow column's header): the whole line is one
                # word, so it lands in its cell as one name
                chars = [(ch, s) for s in line["spans"] for ch in s["chars"]
                         if _char_key(ch["c"], ch["bbox"]) not in marks]
                text = re.sub(r"\s+", " ", "".join(ch["c"] for ch, _ in chars)).strip()
                if text:
                    rect = pymupdf.Rect(chars[0][0]["bbox"])
                    for ch, _ in chars[1:]:
                        rect |= pymupdf.Rect(ch["bbox"])
                    s0 = chars[0][1]
                    if _centre_in(rect, box) and not faint(rect, s0.get("color", 0) or 0):
                        words.append(TWord(fix_chars(text), rect, s0["size"],
                                           bool(s0["flags"] & 16) or bool(BOLD_FONT_RE.search(s0.get("font", "")))))
                continue
            if abs(dy) > 0.05 or dx <= 0:
                continue
            for span in line["spans"]:
                bold = bool(span["flags"] & 16) or bool(BOLD_FONT_RE.search(span.get("font", "")))
                current, rect = "", None
                for ch in span["chars"] + [None]:
                    if ch is None or ch["c"].isspace() or _char_key(ch["c"], ch["bbox"]) in marks:
                        if current and rect is not None and _centre_in(rect, box) \
                                and not faint(rect, span.get("color", 0) or 0):
                            words.append(TWord(fix_chars(current), rect, span["size"], bold))
                        current, rect = "", None
                        continue
                    r = pymupdf.Rect(ch["bbox"])
                    # a math font's minus with no Unicode of its own (Elsevier: "\x03")
                    current += "−" if ch["c"] == "\x03" and MATH_FONT_RE.search(span.get("font", "")) else ch["c"]
                    rect = r if rect is None else rect | r
    # footnote references ("2010/11 ¹", "Information ²"): smaller and raised
    # next to a word of normal size - kept as [1] so they never read as values
    # a raised 2 or 3 right after a unit ("A/cm²", "m³") is its power, not a note
    for w in list(words):
        if not re.fullmatch(r"\d{1,2}|[*†‡§]", w.text):
            continue
        base = [o for o in words if o.size >= 1.2 * w.size and o.rect.y0 - 2 <= w.rect.y0 and w.rect.y1 < o.rect.y1 - 1
                and -1 <= w.rect.x0 - o.rect.x1 <= 2 * o.size]
        if base and w.text in ("2", "3") and w.rect.x0 - base[0].rect.x1 <= 1 and UNIT_END_RE.search(base[0].text):
            base[0].text += "²" if w.text == "2" else "³"
            base[0].rect = pymupdf.Rect(base[0].rect.x0, base[0].rect.y0, w.rect.x1, base[0].rect.y1)
            words.remove(w)
        elif base:
            w.text = f"[{w.text}]"
    return words


def text_lines(words):
    """Words grouped into visual lines (top to bottom, each left to right);
    a word cut in two by a font change is joined again."""
    lines = []
    for w in sorted(words, key=lambda w: ((w.rect.y0 + w.rect.y1) / 2, w.rect.x0)):
        cy = (w.rect.y0 + w.rect.y1) / 2
        if lines and abs(cy - lines[-1][0]) <= 0.4 * min(w.rect.height, lines[-1][1]):
            lines[-1][2].append(w)
        else:
            lines.append([cy, w.rect.height, [w]])
    out = []
    for _, _, ws in lines:
        ws = sorted(ws, key=lambda w: w.rect.x0)
        merged = [ws[0]]
        for w in ws[1:]:
            p = merged[-1]
            gap = w.rect.x0 - p.rect.x1
            # (a sign set in another font: "−" + "0.9393")
            if gap < 0.08 * max(p.size, 1) or (p.text in ("−", "-", "+", "±") and w.text[:1].isdigit()
                                                and gap < 0.25 * max(p.size, 1)):
                merged[-1] = TWord(p.text + w.text, p.rect | w.rect, p.size, p.bold and w.bold)
            else:
                merged.append(w)
        out.append(merged)
    return out


def phrases(line):
    """A line cut where the gap between words is wider than a space:
    [(x0, x1, words)] - usually one phrase per cell."""
    out = [[line[0]]]
    for a, b in zip(line, line[1:]):
        if b.rect.x0 - a.rect.x1 > TABLE_PHRASE_GAP * max(a.size, b.size, 1):
            out.append([])
        out[-1].append(b)
    return [(min(w.rect.x0 for w in p), max(w.rect.x1 for w in p), p) for p in out]


def crosses(a, b, x):
    """Text from a to b runs across x - clearly, on both sides."""
    m = min(6.0, 0.15 * (b - a))
    return a < x - m and b > x + m


def _line_box(line):
    return min(w.rect.y0 for w in line), max(w.rect.y1 for w in line)


def underlined(w, hsegs):
    """A line drawn right under the word (an underline, or a rule just below it)."""
    x0, x1 = w.rect.x0, w.rect.x1
    # (a rule across the table under a line of words is a row border, not an underline)
    return any(w.rect.y1 - 0.45 * w.rect.height <= y <= w.rect.y1 + 3
               and min(b, x1) - max(a, x0) >= 0.7 * (x1 - x0)
               and not (b - a > 150 and b - a > 8 * (x1 - x0)) for y, a, b in hsegs)


def line_style(line, hsegs):
    """(bold, underlined) of a text line - most of its letters decide."""
    n = sum(len(w.text) for w in line) or 1
    return (sum(len(w.text) for w in line if w.bold) / n >= 0.5,
            sum(len(w.text) for w in line if underlined(w, hsegs)) / n >= 0.5)


def words_text(words):
    out = ""
    for ln in text_lines(words) if words else []:
        text = " ".join(w.text for w in ln)
        out = out + text if out.endswith("-") and text[:1].isalnum() else (f"{out} {text}" if out else text)
    return out


# ----------------------------------------------------------------------
# Layer 4: the grid
# ----------------------------------------------------------------------

@dataclass
class GCell:
    row: int
    col: int
    rowspan: int
    colspan: int
    words: list
    bbox: tuple

    @property
    def text(self):
        return words_text(self.words)


@dataclass
class Grid:
    n_rows: int
    n_cols: int
    cells: list
    bbox: tuple
    columns_from: str           # lines / white space / lines + white space
    rows_from: str              # lines / text lines
    joined_lines: int = 0       # wrapped lines joined to the row above
    open_lines: int = 0         # lines that may be wrapped but were kept as rows

    def covering(self):
        """{(row, col): the cell covering that position}."""
        out = {}
        for c in self.cells:
            for r in range(c.row, c.row + c.rowspan):
                for k in range(c.col, c.col + c.colspan):
                    out[(r, k)] = c
        return out


def whitespace_gaps(lines, x_left, x_right):
    """Column boundaries where (almost) no text line has text: [(x, width)].
    A line holding one wide phrase (a title, a spanning header) is left out."""
    width = max(x_right - x_left, 1)
    counted = []
    for ln in lines:
        ps = phrases(ln)
        if len(ps) == 1 and ps[0][1] - ps[0][0] > 0.45 * width:
            continue
        counted.append([(a, b) for a, b, _ in ps])
    if not counted:
        return []
    step = 0.5
    bins = [0] * (int(width / step) + 2)
    for ps in counted:
        hit = set()
        for a, b in ps:
            for k in range(int((a - x_left) / step), int((b - x_left) / step) + 1):
                if 0 <= k < len(bins):
                    hit.add(k)
        for k in hit:
            bins[k] += 1
    # lines allowed to cross a gap (spanning text); one even in a small table
    limit = max(1 if len(counted) >= 4 else 0, int(TABLE_GAP_NOISE * len(counted)))
    used = [k for k, n in enumerate(bins) if n > limit]
    if not used:
        return []
    # A gap may be crossed by a few lines: text spanning two columns ("Sales"
    # over 2024 | 2025) leaves it one boundary. Text lying wholly inside the
    # gap (a column name over a column that is empty in every data row, like
    # "Reference") is a column of its own: the gap is split around it.
    # (only text from lines naming several columns; a label alone on its line
    # sitting over a gap is a spanning group label, like "Sales")
    # (a line with a phrase for only a few of the columns - "2025 ... 2026" over
    # groups of columns - holds spanning labels, not column names)
    most = max(len(ps) for ps in counted)
    phrases_at = [(a, b, li) for li, ps in enumerate(counted) for a, b in ps]

    def free(li, lo, hi):           # line li has no text between lo and hi
        return not any(b > lo and a < hi for a, b in counted[li])

    def own_column(a, b, li, g0, g1):
        """Text wholly inside a gap: 'own' (a column of its own - its line names
        the columns on both sides too), 'right' / 'left' (the name of the column
        next to it, set off from its values: "Rate" over right-aligned amounts),
        or 'span' (a label centred over both)."""
        if not free(li, g1, g1 + 15) and not free(li, g0 - 15, g0):
            return "own" if len(counted[li]) >= max(2, 0.6 * most) else "span"
        # text of 3+ lines stacked in the gap: a column with few values ("Totals")
        if sum(1 for a2, b2, l2 in phrases_at if l2 != li and g0 < a2 and b2 < g1 and b2 > a and a2 < b) >= 2:
            return "own"
        left, right = a - g0, g1 - b
        return "right" if right < 0.5 * left else "left" if left < 0.5 * right else "span"
    gaps, run = [], None
    # (the white space at the table's sides counts too: a column with few
    # values at the edge, like "Totals", is there only as stacked text)
    for k in range(0, len(bins) + 1):
        if k < len(bins) and bins[k] <= limit:
            run = k if run is None else run
        elif run is not None:
            g0, g1 = x_left + run * step, x_left + k * step
            inside = sorted((a, b) for a, b, li in phrases_at if a >= g0 + 1 and b <= g1 - 1
                            and own_column(a, b, li, g0, g1) == "own")
            edges, cur = [], g0
            for a, b in inside:
                if a > cur:
                    edges.append((cur, a))
                cur = max(cur, b)
            edges.append((cur, g1))
            if run < used[0]:                # the table's left side: no boundary before the first text
                edges = edges[1:]
            if k > used[-1]:
                edges = edges[:-1]
            for e0, e1 in edges:
                if e1 - e0 >= TABLE_COL_GAP:
                    lo, hi = int((e0 - x_left) / step), int((e1 - x_left) / step)
                    # text reaching into the gap from one side ("Equipment &" over its
                    # column, "Change" over right-aligned values) pushes the boundary
                    # past it; text centred in the gap ("Sales" over 2024 | 2025)
                    # spans it and leaves it in the middle
                    b0, b1 = e0, e1
                    for a, b, li in phrases_at:
                        if b > e0 and a < e1:
                            mid = (a + b) / 2
                            side = "left" if mid < e0 else "right" if mid > e1 else \
                                "right" if b > e1 else "left" if a < e0 else own_column(a, b, li, e0, e1)
                            if side == "left":
                                b0 = max(b0, b)
                            elif side == "right":
                                b1 = min(b1, a)
                    x = (b0 + b1) / 2 if b1 - b0 >= 1 else (e0 + e1) / 2
                    gaps.append((x, e1 - e0, max(bins[lo:hi] or [0])))
            run = None
    return gaps


def _wrap_threshold(gaps):
    """The largest vertical gap that is still a wrapped line, when the gaps
    between text lines fall into two groups (tight wraps, wider rows); None
    when they are all alike."""
    g = sorted(gaps)             # overlapping lines (a tight wrap) give a negative gap
    best, cut = 1.0, None
    for a, b in zip(g, g[1:]):
        ratio = (b + 1) / (max(a, 0) + 1)
        if ratio > best:
            best, cut = ratio, (a + b) / 2
    return cut if best >= 1.4 else None


def build_grid(box, words, segs):
    """Rows, columns and merged cells of the table in box."""
    if len(words) < 2:
        return None
    lines = text_lines(words)
    tx0, tx1 = min(w.rect.x0 for w in words), max(w.rect.x1 for w in words)
    ty0, ty1 = min(w.rect.y0 for w in words), max(w.rect.y1 for w in words)

    def cuts_text_h(y, a, b):           # only text in the line's own x-range counts
        return any(w.rect.y0 + 1.5 < y < w.rect.y1 - 1.5 and w.rect.x1 > a and w.rect.x0 < b for w in words)

    def cuts_text_v(x, a, b):           # clearly through a word, not just touching it
        return any(crosses(w.rect.x0, w.rect.x1, x) and w.rect.y1 > a and w.rect.y0 < b for w in words)

    hs = [(y, a, b) for y, a, b in segs["h"]
          if box.y0 - 3 <= y <= box.y1 + 3 and min(b, box.x1) - max(a, box.x0) >= min(0.15 * box.width, 40)
          and not cuts_text_h(y, a, b)]
    def joins_rules(x, a, b):           # a short border from one rule to the next (one row's cell edge)
        return all(any(abs(y - e) <= 2 and h0 - 2 <= x <= h1 + 2 for y, h0, h1 in segs["h"]) for e in (a, b))

    vs = [(x, a, b) for x, a, b in segs["v"]
          if box.x0 - 3 <= x <= box.x1 + 3
          and (min(b, box.y1) - max(a, box.y0) >= min(0.25 * (ty1 - ty0 + 1), 20) or joins_rules(x, a, b))
          and not cuts_text_v(x, a, b)]
    # the table's edges: the nearest border around the text, else the text itself
    lefts = [x for x, *_ in vs if x <= tx0 + 1]
    rights = [x for x, *_ in vs if x >= tx1 - 1]
    tops = [y for y, *_ in hs if y <= ty0 + 1]
    bottoms = [y for y, *_ in hs if y >= ty1 - 1]
    x_left = max(lefts) if lefts else tx0 - 1
    x_right = min(rights) if rights else tx1 + 1
    y_top = max(tops) if tops else ty0 - 1
    y_bottom = min(bottoms) if bottoms else ty1 + 1
    inner_v = sorted({round(x, 1) for x, a, b in vs if x_left + 2 < x < x_right - 2
                      and min(b, y_bottom) - max(a, y_top) >= min(0.25 * (y_bottom - y_top), 20)})
    inner_h = sorted({round(y, 1) for y, a, b in hs if y_top + 2 < y < y_bottom - 2})

    # ---- columns: drawn lines; white space where there are none (or as well,
    # where a gap is clear in every line)
    col_x = [x_left] + inner_v + [x_right]
    kinds = {x: "line" for x in inner_v}
    added = 0
    for x, width, crossing in whitespace_gaps(lines, x_left, x_right):
        # a gap with a drawn line in it is that line's boundary, not a second one
        if any(x - width / 2 - 2 <= c <= x + width / 2 + 2 for c in col_x):
            continue
        if not inner_v or (crossing == 0 and width >= 2 * TABLE_COL_GAP):
            col_x.append(x)
            kinds[x] = "space"
            added += 1
    col_x.sort()
    columns_from = "lines" if inner_v and not added else "white space" if not inner_v else "lines + white space"

    def col_of(x):
        return max(0, min(len(col_x) - 2, sum(1 for c in col_x[1:-1] if x >= c)))

    def filled(line):
        return {col_of((a + b) / 2) for a, b, _ in phrases(line)}

    # ---- rows: drawn lines when (almost) every band between them holds one
    # text line; otherwise text lines, wrapped lines joined to their row
    bands = [y_top] + inner_h + [y_bottom]
    per_band = Counter(sum(1 for y in inner_h if y < (a + b) / 2) for a, b in map(_line_box, lines))
    ruled = bool(inner_h) and sum(1 for n in per_band.values() if n <= 1) >= 0.6 * len(per_band)
    # ...but never when a band holds two lines that each fill most columns: those
    # are rows of their own between sparse rules (a header rule, a total rule)
    full = Counter(sum(1 for y in inner_h if y < (a + b) / 2) for ln in lines for a, b in [_line_box(ln)]
                   if len(filled(ln)) >= max(2, 0.6 * (len(col_x) - 1)))
    ruled = ruled and all(n <= 1 for n in full.values())
    joined = open_lines = 0
    if ruled:
        row_y, row_kind = bands, {y: "line" for y in inner_h}
        rows_from = "lines"
    else:
        boxes = [_line_box(ln) for ln in lines]
        def looks(ln):                  # style per column: {column: (bold, underlined)}
            by_col = {}
            for w in ln:
                by_col.setdefault(col_of((w.rect.x0 + w.rect.x1) / 2), []).append(w)
            return {c: line_style(ws, segs["h"]) for c, ws in by_col.items()}
        styles_by_line = [looks(ln) for ln in lines]

        def same_look(a, b):            # compared where both lines have text
            shared = set(a) & set(b)
            if shared:
                return all(a[c] == b[c] for c in shared)
            return set(a.values()) == set(b.values())
        gaps = [b[0] - a[1] for a, b in zip(boxes, boxes[1:])]
        wrap_max = _wrap_threshold(gaps)
        n_cols = len(col_x) - 1
        groups = [[0]]
        for k in range(1, len(lines)):
            prev, cur = boxes[k - 1], boxes[k]
            ruled_between = any(prev[1] - 1 <= y <= cur[0] + 1 for y in inner_h)
            group_cols = set().union(*(filled(lines[i]) for i in groups[-1]))
            mine = filled(lines[k])
            join = False
            # a wrapped line keeps the style of the line above it: a bold heading
            # over regular data, or an underlined header, is never one row with it
            spans_above = any(crosses(a, b, c) for a, b, _ in phrases(lines[k - 1]) for c in col_x[1:-1])
            continues_cells = mine < group_cols          # fewer cells, all under cells above
            # a wrapped line never starts left of the text it continues
            # ("For Service at:" outdented under a description is a heading)
            group_left = {}
            for i in groups[-1]:
                for a, _, ws in phrases(lines[i]):
                    c = col_of((a + ws[-1].rect.x1) / 2)
                    group_left[c] = min(group_left.get(c, a), a)
            aligned = all(a >= group_left.get(col_of((a + b) / 2), a) - 2 for a, b, _ in phrases(lines[k]))
            line_h = boxes[k][1] - boxes[k][0]
            if not ruled_between and not spans_above and continues_cells and aligned and \
                    same_look(styles_by_line[k], styles_by_line[k - 1]):
                if wrap_max is not None and gaps[k - 1] <= wrap_max and gaps[k - 1] <= 0.1 * line_h:
                    join = True
                elif 0 not in mine and 0 in group_cols:
                    join = True              # first column empty, the rest continues cells above
                elif len(mine) <= max(1, n_cols // 2):
                    open_lines += 1          # mostly empty: might be a wrapped line, left for the meaning step
            if join:
                groups[-1].append(k)
                joined += 1
            else:
                groups.append([k])
        row_y = [y_top]
        row_kind = {}
        for g0, g1 in zip(groups, groups[1:]):
            a = max(boxes[i][1] for i in g0)
            b = min(boxes[i][0] for i in g1)
            y = (a + max(a, b)) / 2
            row_y.append(y)
            row_kind[y] = "line" if any(a - 1 <= h <= b + 1 for h in inner_h) else "space"
        row_y.append(y_bottom)
        rows_from = "text lines"

    n_rows, n_cols = len(row_y) - 1, len(col_x) - 1
    if n_rows < 1 or n_cols < 1:
        return None

    def row_of(y):
        return max(0, min(n_rows - 1, sum(1 for r in row_y[1:-1] if y >= r)))

    base = {}
    for w in words:
        cx, cy = (w.rect.x0 + w.rect.x1) / 2, (w.rect.y0 + w.rect.y1) / 2
        base.setdefault((row_of(cy), col_of(cx)), []).append(w)
    row_phrases = {}
    for ln in lines:
        a, b = _line_box(ln)
        for p in phrases(ln):
            row_phrases.setdefault(row_of((a + b) / 2), []).append(p)

    # ---- merged cells: neighbours with nothing between them
    parent = {(i, j): (i, j) for i in range(n_rows) for j in range(n_cols)}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    # Merged cells. A boundary drawn as a line along most of the table is a
    # rule: where it stops, the cells are merged on purpose (a title bar, "Q1"
    # over Units | Revenue, a note spanning two rows). A boundary that is white
    # space - or a line along only a few cells, like the edge of a shaded
    # header - merges cells only where text runs across it.
    text_rows = [i for i in range(n_rows) if any(k[0] == i for k in base)]
    text_cols = [j for j in range(n_cols) if any(k[1] == j for k in base)]
    for j in range(n_cols - 1):
        x = col_x[j + 1]
        cover = [_coverage(vs, x, row_y[i], row_y[i + 1]) >= VECTOR_COVER for i in range(n_rows)]
        rule = kinds.get(x) == "line" and sum(cover[i] for i in text_rows) >= 0.5 * max(1, len(text_rows))
        for i in range(n_rows):
            if rule:
                merge = not cover[i]
            else:
                merge = any(crosses(a, b, x) for a, b, _ in row_phrases.get(i, []))
                # a label with a short rule under it ("2025" over Landfill | Recycled
                # | Diversion) spans the columns the rule spans
                ws = base.get((i, j), []) + base.get((i, j + 1), [])
                if not merge and ws and not (base.get((i, j)) and base.get((i, j + 1))):
                    bottom = max(w.rect.y1 for w in ws)
                    merge = any(bottom - 1 <= y <= max(row_y[i + 1], bottom) + 6 and a <= x - 5 and b >= x + 5
                                and b - a < 0.9 * (x_right - x_left) for y, a, b in hs)
            if merge:
                parent[find((i, j))] = find((i, j + 1))
    if ruled:                               # only ruled rows can span rows
        for i in range(n_rows - 1):
            y = row_y[i + 1]
            cover = [_coverage(hs, y, col_x[j], col_x[j + 1]) >= VECTOR_COVER for j in range(n_cols)]
            rule = sum(cover[j] for j in text_cols) >= 0.5 * max(1, len(text_cols))
            for j in range(n_cols):
                if rule:
                    merge = not cover[j]
                else:
                    merge = any(w.rect.y0 < y - 1 and w.rect.y1 > y + 1
                                and col_x[j] <= (w.rect.x0 + w.rect.x1) / 2 <= col_x[j + 1] for w in words)
                if merge:
                    parent[find((i, j))] = find((i + 1, j))
    groups = {}
    for key in parent:
        groups.setdefault(find(key), []).append(key)
    cells = []
    for members in groups.values():
        r0, r1 = min(m[0] for m in members), max(m[0] for m in members)
        c0, c1 = min(m[1] for m in members), max(m[1] for m in members)
        blocks = [(r0, r1, c0, c1)] if len(members) == (r1 - r0 + 1) * (c1 - c0 + 1) \
            else [(i, i, j, j) for i, j in members]          # not a rectangle: keep apart
        for a, b, p, q in blocks:
            ws = [w for i in range(a, b + 1) for j in range(p, q + 1) for w in base.get((i, j), [])]
            cells.append(GCell(a, p, b - a + 1, q - p + 1, ws, (col_x[p], row_y[a], col_x[q + 1], row_y[b + 1])))

    # ---- rows and columns without any text go (a double border, padding)
    keep_r = [i for i in range(n_rows) if any(c.words and c.row <= i < c.row + c.rowspan for c in cells)]
    keep_c = [j for j in range(n_cols) if any(c.words and c.col <= j < c.col + c.colspan for c in cells)]
    rmap, cmap = {k: i for i, k in enumerate(keep_r)}, {k: i for i, k in enumerate(keep_c)}
    final = []
    for c in cells:
        rr = [rmap[k] for k in range(c.row, c.row + c.rowspan) if k in rmap]
        cc = [cmap[k] for k in range(c.col, c.col + c.colspan) if k in cmap]
        if rr and cc:
            final.append(GCell(rr[0], cc[0], len(rr), len(cc), c.words, c.bbox))
    final.sort(key=lambda c: (c.row, c.col))
    return Grid(len(keep_r), len(keep_c), final, (x_left, y_top, x_right, y_bottom),
                columns_from, rows_from, joined, open_lines)


# ----------------------------------------------------------------------
# Layer 5: meaning - title, header rows, field list, wrapped lines
# ----------------------------------------------------------------------

TABLE_NULLS = {"", "-", "–", "—", "--", "n/a", "na", "n.a.", "none", "nil", "null", "/", "x", "."}
_NUM = r"\d{1,3}(?:([.,'   ])\d{3}(?:\1\d{3})*)?(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
TABLE_NUMBER_RE = re.compile(
    r"^[(\-−+]?\s*(?:[$€£¥₹]|[A-Z]{3}\s)?\s*(?:" + _NUM +
    r")(?:\s*(?:%|[A-Z]{3}|[$€£¥₹]|k|m|bn|mn|mio|tsd|x))?\s*\)?-?$", re.I)
_MONTH = (r"(?:jan|feb|m[aä]r|apr|ma[yi]|jun|jul|aug|sep|o[ck]t|nov|de[cz]|ene|abr|ago|dic|gen|mag|giu|lug|set|ott"
          r"|janv|f[ée]v|avr|juil|ao[uû]t|d[ée]c|mrt|mei)[^\W\d_]{0,7}")
TABLE_DATE_RE = re.compile(
    r"^(?:\d{1,4}[./-]\d{1,2}[./-]\d{1,4}|\d{1,2}\.?\s+" + _MONTH + r"\.?\s+\d{2,4}|" + _MONTH +
    r"\.?\s+\d{1,2},?\s+\d{4}|(?:q[1-4]|h[12]|fy)\s*[-/]?\s*\d{2,4}|\d{4}-\d{2}|" + _MONTH + r"\.?\s+\d{4})$", re.I)
KV_LABEL_HEADERS = {"field", "fields", "item", "key", "name", "attribute", "parameter", "property", "label",
                    "term", "terms", "particulars", "feld", "merkmal", "champ", "campo", "kenmerk"}
KV_VALUE_HEADERS = {"value", "values", "details", "detail", "description", "information", "info", "data",
                    "answer", "entry", "content", "wert", "angabe", "angaben", "valeur", "valor", "valore", "waarde"}


def cell_type(value):
    v = (value or "").strip()
    if v.lower() in TABLE_NULLS:
        return "empty"
    if TABLE_DATE_RE.match(v):
        return "date"
    if TABLE_NUMBER_RE.match(v):
        return "number"
    return "text"


def _label_like(text):
    t = (text or "").strip()
    return bool(t) and len(t) <= 60 and len(t.split()) <= 7 and cell_type(t) == "text" \
        and bool(re.search(r"[^\W\d_]{2,}", t)) and not re.search(r"\d{3,}", t)


def _value_like(text):
    t = (text or "").strip()
    return bool(t) and (cell_type(t) in ("number", "date") or bool(re.search(r"\d", t))
                        or len(t.split()) > 7 or bool(EMAIL_RE.search(t) or URL_RE.search(t)))


def cell_style(cell, fills, hsegs=()):
    """(bold, fill colour, underlined) of a cell - most of its letters decide."""
    n = sum(len(w.text) for w in cell.words)
    bold = n > 0 and sum(len(w.text) for w in cell.words if w.bold) / n >= 0.5
    # the cell's own bottom border is a rule, not an underline (text sits on it or not, by padding)
    hsegs = [s for s in hsegs if abs(s[0] - cell.bbox[3]) > 2]
    under = n > 0 and sum(len(w.text) for w in cell.words if underlined(w, hsegs)) / n >= 0.5
    cx, cy = (cell.bbox[0] + cell.bbox[2]) / 2, (cell.bbox[1] + cell.bbox[3]) / 2
    shade = [(r.get_area(), c) for r, c in fills if r.x0 <= cx <= r.x1 and r.y0 <= cy <= r.y1]
    lum = _lum(min(shade)[1]) if shade else 1.0
    return bold, ("none" if lum >= 0.97 else "tint" if lum >= 0.6 else "dark"), under


def _majority(items):
    items = [i for i in items if i is not None]
    return Counter(items).most_common(1)[0][0] if items else None


def decide_meaning(grid, fills, hsegs=()):
    """Title rows, header rows and layout of a grid, by rules. Returns a dict
    with the decision, the evidence for it, and what remains uncertain."""
    nr, nc = grid.n_rows, grid.n_cols
    rows = [[c for c in grid.cells if c.row == r and c.words] for r in range(nr)]
    styles = {(c.row, c.col): cell_style(c, fills, hsegs) for c in grid.cells if c.words}
    width = grid.bbox[2] - grid.bbox[0]
    evidence, uncertain = [], []

    # title rows: one cell across the whole table at the top
    title = 0
    while title < 2 and nr - title >= 3 and len(rows[title]) == 1:
        c = rows[title][0]
        x0, x1 = min(w.rect.x0 for w in c.words), max(w.rect.x1 for w in c.words)
        centred = abs((x0 + x1) / 2 - (grid.bbox[0] + grid.bbox[2]) / 2) <= 0.08 * width
        # across every column; in a table without drawn columns, a centred line
        # or a line alone above the column names ("Ruling: NO LINES" over
        # ACCT | DESCRIPTION | ...): a group heading is followed by data, not names
        nxt = rows[title + 1]
        names_below = c.rowspan == 1 and len(nxt) >= max(2, 0.6 * nc) and all(
            _label_like(o.text) for o in nxt)
        if c.colspan == nc or names_below or (grid.columns_from == "white space" and centred and c.rowspan == 1
                                              and x1 - x0 >= 0.15 * width):
            title += 1
        else:
            break
    if title:
        evidence.append(f"{plural(title, 'title row')} (one cell across the table)")

    # a column name: words, or a period ("2011", "2009/10", "Q1", "2010 restated"),
    # maybe with a footnote reference ("2010/11 [1]")
    period = r"(?:19|20)\d\d(?:\s*[/-]\s*(?:19|20)?\d\d)?|(?:q[1-4]|h[12]|fy)\s*\d{0,4}"

    def headerish(r):
        return all(re.fullmatch(rf"(?:{period})(?:\s*\[\d{{1,2}}\])?|[#№%]|no\.", c.text.strip(), re.I)
                   or _label_like(re.sub(rf"\b(?:{period})\b", "", c.text, flags=re.I))
                   for c in rows[r])

    # header rows: spans, then styling, then the cells themselves
    header, how = 0, None
    if title < nr:
        top = rows[title]
        span = max([c.rowspan for c in top] + [0]) if len(top) >= 2 else 0
        # a cell over several columns ("2008" over Yes | No) makes a second
        # header row only if the row under it holds column names, not data
        # ("Expenditure" over the two label columns of the data rows)
        if len(top) >= 2 and any(1 < c.colspan < nc for c in top) and title + 1 < nr \
                and rows[title + 1] and headerish(title + 1):
            span = max(span, 2)
        if span > 1:
            header, how = min(span, 3), "spans"

    def body_style(col, start):
        return _majority(styles.get((r, col)) for r in range(start, nr))

    def styled_apart(r):
        cs = rows[r]
        diff = sum(1 for c in cs if body_style(c.col, r + 1) is not None
                   and styles[(c.row, c.col)] != body_style(c.col, r + 1))
        return bool(cs) and diff >= max(1, len(cs) / 2)

    style_rows = 0
    for k in range(3):
        r = title + k
        if r >= nr - 1 or not styled_apart(r) or not headerish(r):
            break
        cs = rows[r]
        # header rows have cells in several columns; one cell is a group label
        # of a multi-level header only if it sits over data columns (not in the
        # first column, where a group heading is) and header rows follow it
        if len(cs) >= 2 or (cs[0].col > 0 and r + 1 < nr - 1 and len(rows[r + 1]) >= 2 and styled_apart(r + 1)):
            style_rows = k + 1
        else:
            break
    if style_rows > header:
        header, how = style_rows, "style"
    first = rows[title] if title < nr else []
    if how is None and first:
        label_row = all(_label_like(c.text) for c in first) and len(first) >= max(2, nc / 2)
        contrast = any(_label_like(c.text) and sum(cell_type(o.text) in ("number", "date")
                                                   for o in grid.cells if o.col == c.col and o.row > title and o.words)
                       >= 0.6 * max(1, sum(1 for o in grid.cells if o.col == c.col and o.row > title and o.words))
                       for c in first)
        if label_row and contrast:
            header, how = 1, "content"
        elif label_row:
            header, how = 1, "content (guess)"
    # a rule across the whole table under the first rows (top / header / bottom
    # rules): the rows above it are the header, also when they are not styled
    x0, y0, x1, y1 = grid.bbox
    rules = sorted(y for y, a, b in hsegs if y0 + 2 < y < y1 - 2 and min(b, x1) - max(a, x0) >= 0.9 * (x1 - x0))
    if rules and how in (None, "content (guess)", "content", "spans") and title < nr:
        bottoms = {}
        for c in grid.cells:
            r = c.row + c.rowspan - 1
            bottoms[r] = max(bottoms.get(r, 0), c.bbox[3])
        k = sum(1 for r in range(title, nr) if bottoms.get(r, y1) <= rules[0] + 2)
        if header < k <= 3 and title + k < nr and all(headerish(r) for r in range(title, title + k)) \
                and any(cell_type(c.text) in ("number", "date") for r in range(title + k, nr) for c in rows[r]):
            header, how = k, "the rule under it"
    if how:
        evidence.append(f"{plural(header, 'header row')} by {how}")

    # field list: labels down the left (and in column 3 of a 4-column form)
    layout, kv_how = "grid", None
    if nc in (2, 4):
        pairs = [(0, 1)] if nc == 2 else [(0, 1), (2, 3)]
        cover = grid.covering()
        lab, val, lst, vst = [], [], [], []
        for r in range(title, nr):
            for l, v in pairs:
                lc, vc = cover.get((r, l)), cover.get((r, v))
                lt = lc.text if lc and lc.col == l and lc.row == r else ""
                vt = vc.text if vc and vc.col == v and vc.row == r else ""
                if lt or vt:
                    lab.append(lt)
                    val.append(vt)
                    lst.append(styles.get((r, l)))
                    vst.append(styles.get((r, v)))
        labels_ok = lab and all(_label_like(x) for x in lab) and \
            len({normalize_text(x) for x in lab}) >= 0.9 * len(lab)
        named = bool(lab) and normalize_text(lab[0]).rstrip(":") in KV_LABEL_HEADERS and \
            normalize_text(val[0]).rstrip(":") in KV_VALUE_HEADERS
        ls, vs_ = _majority(lst), _majority(vst)
        styled = ls is not None and ls != vs_ and sum(s == ls for s in lst) >= 0.8 * len(lst)
        colons = sum(1 for x in lab if x.rstrip().endswith(":"))
        if labels_ok and named:
            layout, kv_how, header, how = "key-value", "its header names a field list", 1, "named header"
        elif labels_ok and styled and how != "style":
            layout, kv_how = "key-value", "labels styled alike in every row, first row like the rest"
        elif labels_ok and colons >= max(2, 0.8 * len(lab)):
            layout, kv_how = "key-value", "labels end with ':'"
        elif labels_ok and how in (None, "content (guess)") and _value_like(val[0]):
            layout, kv_how = "key-value", "first row holds a value where a column name would be"
            uncertain.append("field list recognised from the words alone")
        if layout == "key-value":
            if kv_how != "its header names a field list":
                header = 0
            evidence.append(f"field list: {kv_how}")
    # group headings inside the body: one cell in the first column, bold or
    # running across columns, with data rows after it ("The Asher <msw> ...",
    # "Region: North") - they go into a Group column, not into the header
    # A heading can sit in any column ("For Service at: ..." in Description);
    # it is set apart by spanning columns, by its style, or by starting left of
    # the data under it (outdented). Headings in different styles nest: the
    # first style seen is the outer level ("Current Charges" > "For Service at").
    groups = {}
    if layout == "grid":
        start = title + header
        multi = [r for r in range(start, nr) if len(rows[r]) >= 2]

        def data_style(col):
            return _majority(styles.get((r, col)) for r in multi)

        def data_left(col):
            xs = sorted(min(w.rect.x0 for w in c.words) for r in multi for c in rows[r] if c.col == col)
            return xs[len(xs) // 2] if xs else None

        levels = []
        for r in range(start, nr):
            cs = rows[r]
            # a heading is words or a period ("2010" over the rows of that year)
            if len(cs) != 1 or not any(k in multi for k in range(r + 1, nr)) or \
                    (cell_type(cs[0].text) != "text" and not re.fullmatch(period, cs[0].text.strip(), re.I)):
                continue
            c = cs[0]
            left, ds = data_left(c.col), data_style(c.col)
            outdented = left is not None and min(w.rect.x0 for w in c.words) < left - 5
            styled = ds is not None and styles[(r, c.col)] != ds
            if c.colspan > 1 or styled or outdented:
                look = styles[(r, c.col)]
                if look not in levels:
                    levels.append(look)
                groups[r] = levels.index(look)
        if groups:
            evidence.append(f"{plural(len(groups), 'group heading row')} (one cell set apart by spanning, style "
                            f"or indent{', ' + str(len(levels)) + ' levels' if len(levels) > 1 else ''}) "
                            "- put in a Group column")
    if layout == "grid" and how == "content (guess)":
        uncertain.append("header row guessed from the words alone (no styling, no typed values)")
    # rows that may be a wrapped line of the row above: few cells, all under
    # cells of the row above, not a heading, not starting with a date or number
    open_rows = []
    if grid.rows_from == "text lines":
        for r in range(title + header + 1, nr):
            cs, above = rows[r], rows[r - 1]
            if cs and r not in groups and r - 1 not in groups and len(cs) <= max(1, nc // 2) \
                    and {c.col for c in cs} <= {c.col for c in above} and cell_type(cs[0].text) == "text":
                open_rows.append(r)
    if open_rows:
        uncertain.append(f"{plural(len(open_rows), 'row')} that may be wrapped text of the row above")
    if grid.rows_from == "text lines" and grid.joined_lines:
        evidence.append(f"{plural(grid.joined_lines, 'wrapped line')} joined to their row")
    return {"titleRows": title, "headerRows": header, "layout": layout, "continuations": [],
            "groups": groups, "evidence": evidence, "uncertain": uncertain}  # groups: {row: level}


TABLE_MEANING_PROMPT = """The image shows one table from a PDF. Below are its rows as they were read
from the PDF: cells separated by " | ", an empty cell is "-".

<<ROWS>>

Answer these questions about the table. Return ONLY JSON:
{"titleRows": 0, "headerRows": 1, "layout": "grid", "continuationRows": [], "groupRows": []}

- titleRows: how many rows at the very top are a title or caption, not column names (0, 1 or 2).
- headerRows: how many rows after the title rows are column headers. 0 if there are none,
  for example a list of fields with labels on the left and their values on the right.
- layout: "key-value" if every row is a label with its value beside it (labels down the
  left; possibly two label/value pairs per row), otherwise "grid".
- continuationRows: the numbers of rows (e.g. 7 for R7) that are not a new record but the
  wrapped next line of the row above. [] if there are none.
- groupRows: the numbers of rows below the header that are a heading for the rows under
  them (e.g. a site, account or category name), not data. [] if there are none.
"""


def grid_rows_text(grid, limit):
    cover = grid.covering()
    out = []
    for r in range(min(grid.n_rows, limit)):
        cells = []
        for j in range(grid.n_cols):
            c = cover.get((r, j))
            if c is None or not c.words:
                cells.append("-")
            elif c.col == j and c.row == r:
                t = c.text
                cells.append((t[:60] + "…" if len(t) > 60 else t) +
                             (f" [across {c.colspan} columns]" if c.colspan > 1 else ""))
            elif c.col != j:
                continue                     # shown once, in its first column
            else:
                cells.append("-")            # a cell from the row above reaching down
        out.append(f"R{r + 1}: " + " | ".join(cells))
    return "\n".join(out)


def ask_table_meaning(page, grid, run):
    """The vision model's answers about one grid, checked; (answer, error)."""
    box = pymupdf.Rect(grid.bbox) + (-4, -4, 4, 4)
    longest = max(box.width, box.height, 1)
    zoom = max(1.0, min(4.0, TABLE_LLM_IMAGE_MAX_SIDE / longest))
    png = page.get_pixmap(clip=box, matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")
    prompt = TABLE_MEANING_PROMPT.replace("<<ROWS>>", grid_rows_text(grid, TABLE_LLM_MAX_ROWS))
    key = hashlib.sha256((TABLE_LLM_MODEL + TABLE_LLM_PROMPT_VERSION + prompt).encode() + png).hexdigest()
    path = TABLE_LLM_CACHE / f"{key}.json"
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8")), None
        except Exception:
            pass
    try:
        from ollama import chat
        response = chat(model=TABLE_LLM_MODEL, format="json",
                        messages=[{"role": "user", "content": prompt, "images": [png]}],
                        options={"temperature": 0, "num_ctx": LLM_CONTEXT_TOKENS, "num_predict": 300})
    except Exception as ex:
        return None, f"no answer from {TABLE_LLM_MODEL}: {type(ex).__name__}: {ex}"
    count_usage("tables", response)
    reply = parse_json_reply(response.message.content)
    if not isinstance(reply, dict) or "error" in reply:
        return None, "the model did not return valid JSON"
    TABLE_LLM_CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reply), encoding="utf-8")
    return reply, None


def check_meaning(reply, grid, rules):
    """The model's answer as a decision, or (None, why) if it doesn't fit the grid."""
    def num(key, lo, hi):
        try:
            n = int(reply.get(key, 0) or 0)
        except (TypeError, ValueError):
            raise ValueError(f"{key} is not a number")
        if not lo <= n <= hi:
            raise ValueError(f"{key} = {n} is out of range")
        return n
    try:
        title = num("titleRows", 0, 2)
        header = num("headerRows", 0, 4)
        if title + header >= grid.n_rows:
            raise ValueError("title and header rows leave no data")
        layout = "key-value" if str(reply.get("layout", "")).lower().startswith("key") else "grid"
        if layout == "key-value" and grid.n_cols not in (2, 4):
            raise ValueError(f"field list with {grid.n_cols} columns")
        cont = []
        for v in reply.get("continuationRows") or []:
            m = re.search(r"\d+", str(v))
            if not m:
                raise ValueError("continuationRows holds something other than row numbers")
            r = int(m.group(0)) - 1
            if not title + header + 1 <= r < min(grid.n_rows, TABLE_LLM_MAX_ROWS):
                raise ValueError(f"R{r + 1} can't continue a row above it")
            if grid.rows_from == "lines":
                raise ValueError(f"R{r + 1}: the PDF draws a line between these rows")
            cont.append(r)
        groups = []
        for v in reply.get("groupRows") or []:     # (not answered: the rules' headings stand)
            m = re.search(r"\d+", str(v))
            if not m:
                raise ValueError("groupRows holds something other than row numbers")
            r = int(m.group(0)) - 1
            if not title + header <= r < min(grid.n_rows, TABLE_LLM_MAX_ROWS):
                raise ValueError(f"R{r + 1} is not below the header")
            groups.append(r)
        if layout == "key-value":
            groups = []
    except ValueError as ex:
        return None, str(ex)
    if "groupRows" not in reply:
        groups = list(rules["groups"])
    return {"titleRows": title, "headerRows": header, "layout": layout,
            "continuations": sorted(set(cont)),
            "groups": {r: rules["groups"].get(r, 0) for r in sorted(set(groups) - set(cont))}}, None


def assemble(grid, title_rows, header_rows, layout, continuations, groups=()):
    """(columns, rows, title, fields) from the grid and the decisions. Group
    heading rows become a Group column on the rows under them."""
    nr, nc = grid.n_rows, grid.n_cols
    cover = grid.covering()
    title = " ".join(c.text for c in grid.cells if c.row < title_rows and c.words)
    h0, h1 = title_rows, title_rows + header_rows
    columns = []
    for j in range(nc):
        name, last = "", None
        for r in range(h0, h1):
            c = cover.get((r, j))
            if c is None or not c.words or c.row < h0 or c is last:
                continue
            # a name over several columns is a group ("Q1 / Units"); over its own
            # column only, it is the same name wrapped ("Equipment & Loc. Pos.")
            sep = " / " if last is not None and last.colspan > 1 else " "
            name = f"{name}{sep}{c.text}" if name else c.text
            last = c
        columns.append(name)
    body, labels, group, last_group, path, last_level = [], [], "", False, [], 0
    for r in range(h1, nr):
        row = []
        for j in range(nc):
            c = cover.get((r, j))
            # a cell spanning columns: its value in the first; spanning rows: repeated
            row.append(c.text if c is not None and c.words and c.col == j and c.row >= h1 else "")
        if r in groups:
            text = " ".join(" / ".join(" ".join(w.text for w in ln) for ln in text_lines(c.words))
                            for c in grid.cells if c.row == r and c.words)
            level = groups[r] if isinstance(groups, dict) else 0
            if last_group and level >= last_level:
                path.append(text)            # heading lines one after another build up
            else:
                path = path[:level] + [text]
            last_level = level
            group = " / ".join(path)
            last_group = True
            continue
        last_group = False
        if (r in continuations) and body:
            body[-1] = [f"{a} {b}".strip() for a, b in zip(body[-1], row)]
        else:
            body.append(row)
            labels.append(group)
    keep = [j for j in range(nc) if columns[j] or any(row[j] for row in body)]
    columns = [columns[j] or f"Column {k + 1}" for k, j in enumerate(keep)]
    body = [[row[j] for j in keep] for row in body]
    pairs_kept = [(g, row) for g, row in zip(labels, body) if any(row)]
    body = [row for _, row in pairs_kept]
    if groups and any(g for g, _ in pairs_kept):
        columns = ["Group"] + columns
        body = [[g] + row for g, row in pairs_kept]
    fields = None
    if layout == "key-value" and len(columns) in (2, 4):
        pairs = [(0, 1)] if len(columns) == 2 else [(0, 1), (2, 3)]
        kv = [[r[l].strip().rstrip(":").strip(), r[v]] for r in body for l, v in pairs if r[l] or r[v]]
        fields = {}
        for label, value in kv:
            k, i = label or "(no label)", 2
            while k in fields:
                k, i = f"{label or '(no label)'} ({i})", i + 1
            fields[k] = value
        columns, body = ["Field", "Value"], kv
    return columns, body, title, fields


# ----------------------------------------------------------------------
# Layers 2-6 for one table
# ----------------------------------------------------------------------

def read_table(page, page_no, box, ctx):
    """One table, from words and lines to columns and rows. None if no grid
    of at least 2 x 2 can be built."""
    info = ctx["page"](page_no)
    words = table_words(page, box, ctx["wm"], info["fills"])
    # a "Continued" line is a page marker, not part of the table
    marker_lines = [ln for ln in text_lines(words) if CONTINUED_RE.match(" ".join(w.text for w in ln))]
    if marker_lines:
        drop = {id(w) for ln in marker_lines for w in ln}
        words = [w for w in words if id(w) not in drop]
    grid = build_grid(box, words, info["segs"])
    if grid is None or grid.n_cols < TABLE_MIN_COLS or grid.n_rows < TABLE_MIN_ROWS:
        return None
    rules = decide_meaning(grid, info["fills"], info["segs"]["h"])
    decision = dict(rules)
    mode = ctx["settings"].table_llm if ctx["settings"] is not None else "off"
    llm = {"status": "not needed"}
    flags = []
    ask = mode == "always" or (mode == "auto" and rules["uncertain"])
    if ask and ctx["llm_down"]:
        llm = {"status": "unavailable", "askedBecause": rules["uncertain"] or ["always on"]}
    elif ask:
        reply, error = ask_table_meaning(page, grid, ctx["run"])
        llm = {"askedBecause": rules["uncertain"] or ["always on (--table-llm always)"], "model": TABLE_LLM_MODEL}
        if error and error.startswith("no answer"):
            ctx["llm_down"] = True
            ctx["run"].warn(f"page {page_no}: {error} - tables are decided by rules only from here "
                            f"(is Ollama running, '{TABLE_LLM_MODEL}' pulled?)")
            llm.update(status="unavailable", reasons=[error])
        elif error:
            llm.update(status="rejected", reasons=[error])
        else:
            answer, why = check_meaning(reply, grid, rules)
            llm["answer"] = reply
            if answer is None:
                llm.update(status="rejected", reasons=[f"answer doesn't fit the grid: {why}"])
            else:
                changed = [k for k in ("titleRows", "headerRows", "layout", "groups") if answer[k] != rules[k]]
                if answer["continuations"]:
                    changed.append("continuationRows")
                decision.update(answer)
                llm.update(status="used", changed=changed)
    confidence = "high"
    if rules["uncertain"]:
        if llm["status"] == "used":
            confidence = "high" if not llm.get("changed") else "medium"
        else:
            confidence = "low"
            flags += rules["uncertain"]
            if llm["status"] in ("unavailable", "rejected"):
                flags.append(f"the LLM could not settle it ({'; '.join(llm.get('reasons', [llm['status']]))})")
    columns, rows, title, fields = assemble(grid, decision["titleRows"], decision["headerRows"],
                                            decision["layout"], set(decision["continuations"]),
                                            decision.get("groups", {}))
    marker = [r for r in rows if CONTINUED_RE.match(" ".join(x for x in r[1 if columns[0] == "Group" else 0:] if x))]
    rows = [r for r in rows if r not in marker]
    # a rule typed as text ("-------  ------") is not a row
    rows = [r for r in rows if not all(re.fullmatch(r"[-=_.\s]{3,}", x) for x in r if x) or not any(r)]
    marker = marker or marker_lines
    # a sentence across the columns under the last row: a note, not a row
    notes = []
    for r in range(grid.n_rows - 1, 0, -1):
        cs = [c for c in grid.cells if c.row == r and c.words]
        if not (rows and len(cs) == 1 and cs[0].colspan >= 2 and len(cs[0].words) >= 6
                and [x for x in rows[-1] if x] == [cs[0].text]):
            break
        notes.insert(0, cs[0].text)
        rows = rows[:-1]
    if len(columns) < TABLE_MIN_COLS or not rows:
        return None
    merged = [c for c in grid.cells if c.words and (c.rowspan > 1 or c.colspan > 1)]
    col_x = [min((c.bbox[0] for c in grid.cells if c.col == j), default=0) for j in range(grid.n_cols)]
    return {"columns": columns, "rows": rows, "title": title, "fields": fields,
            "layout": {"layout": decision["layout"], "titleRows": decision["titleRows"],
                       "headerRows": decision["headerRows"], "groupRows": len(decision.get("groups", [])),
                       "evidence": rules["evidence"],
                       **({"fields": fields} if fields else {})},
            "method": f"columns from {grid.columns_from}, rows from {grid.rows_from}",
            "continues": bool(marker), "colX": col_x,
            "grid": {"rows": grid.n_rows, "columns": grid.n_cols, "mergedCells": len(merged),
                     "wrappedLinesJoined": grid.joined_lines + len(decision["continuations"]),
                     "bbox": [round(v, 1) for v in grid.bbox]},
            "confidence": confidence, "flags": flags, "llm": llm, "notes": notes}


# ----------------------------------------------------------------------
# Docling's own reading - kept only when no grid can be built
# ----------------------------------------------------------------------

def cell_text(value):
    if value is None or (isinstance(value, float) and value != value):   # NaN
        return ""
    return re.sub(r"\s+", " ", fix_chars(str(value))).strip()


def is_generic_header(name, index=None):
    """Docling names header-less columns 0, 1, 2... A number is generic only
    when it is the column's own position, so real headers such as "2024" stay."""
    name = cell_text(name)
    if not name or re.fullmatch(r"col(?:umn)?\s*\d+|none|nan", name, re.I):
        return True
    return index is not None and name.isdigit() and int(name) in (index, index + 1)


def clean_table(columns, rows):
    columns = [cell_text(c) for c in columns]
    width = max([len(columns)] + [len(r) for r in rows]) if (columns or rows) else 0
    columns += [""] * (width - len(columns))
    rows = [[cell_text(c) for c in r] + [""] * (width - len(r)) for r in rows]
    rows = [r for r in rows if any(r)]
    keep = [j for j in range(width) if not is_generic_header(columns[j], j) or any(r[j] for r in rows)]
    columns, rows = [columns[j] for j in keep], [[r[j] for j in keep] for r in rows]
    columns = [c if not is_generic_header(c, j) else f"Column {j + 1}" for j, c in enumerate(columns)]
    return columns, rows


def docling_table(item, doc):
    grid = item.data.grid
    if not grid:
        return [], []

    def text_of(cell):
        try:
            return cell._get_text(doc=doc)
        except Exception:
            return cell.text or ""

    header_rows = 0
    for row in grid:
        if row and any(getattr(c, "column_header", False) for c in row) and \
                all(getattr(c, "column_header", False) or not (c.text or "").strip() for c in row):
            header_rows += 1
        else:
            break
    width = max(len(r) for r in grid)
    columns = []
    for j in range(width):
        parts = []
        for i in range(header_rows):
            if j < len(grid[i]):
                t = cell_text(text_of(grid[i][j]))
                if t and (not parts or parts[-1] != t):
                    parts.append(t)
        columns.append(" / ".join(parts))
    return columns, [[text_of(c) for c in row] for row in grid[header_rows:]]


def table_to_markdown(columns, rows):
    def esc(t):
        return str(t).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(esc(c) for c in columns) + " |",
             "|" + "|".join("---" for _ in columns) + "|"]
    return "\n".join(lines + ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows])


TABLE_CHUNK_CHARS = 2000         # one RAG chunk; a longer table is split by rows, header repeated


def table_chunks(tables, source):
    """RAG chunks, one per table (or per run of rows of a long one): caption,
    where it is from, the table as markdown with its header, and its notes -
    each chunk readable on its own."""
    out = []
    for i, t in enumerate(tables, 1):
        pages = page_range([t["page"], t["pageEnd"]])
        head = f"{t['caption'] or f'Table {i}'}\n(table from {source}, page {pages})"
        notes = "\n".join(t.get("footnotes", []))
        notes = f"\n\nNotes:\n{notes}" if notes else ""
        budget = TABLE_CHUNK_CHARS - len(head) - len(notes) - len(table_to_markdown(t["columns"], []))
        parts, size = [[]], 0
        for r in t["rows"]:
            line = len(" | ".join(map(str, r))) + 5          # this row's markdown line
            if parts[-1] and size + line > budget:
                parts.append([])
                size = 0
            parts[-1].append(r)
            size += line
        for k, rows in enumerate(parts, 1):
            more = f" - part {k} of {len(parts)}" if len(parts) > 1 else ""
            out.append({"id": f"{source}#table-{i}" + (f"-{k}" if len(parts) > 1 else ""),
                        "text": f"{head}{more}\n\n{table_to_markdown(t['columns'], rows)}{notes}",
                        "metadata": {"source": source, "type": "table", "tableNumber": i, "caption": t["caption"],
                                     "pages": pages, "part": k, "parts": len(parts), "columns": t["columns"],
                                     "rows": len(rows), "confidence": t["confidence"]}})
    return out


CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}


def _data_columns(t):
    return t["columns"][1:] if t["columns"][:1] == ["Group"] else t["columns"]


def continues_on(prev, nxt):
    """Is nxt (first table on its page) the rest of prev (last table on the page
    before)? Docling linking them is enough; otherwise they must have the same
    columns and either the same header, no header of their own, a "Continued"
    marker, or columns at the same positions. A table with a caption of its
    own ("Table 9: ..." after "Table 8: ...") is a new table."""
    cap = nxt.get("caption") or ""
    if cap and not re.search(r"\bcont(?:inued|'d|d|\.)", cap, re.I) \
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
    same_header = nxt["layout"]["headerRows"] >= 1 and \
        [normalize_text(x) for x in a] == [normalize_text(x) for x in b]
    no_header = nxt["layout"]["headerRows"] == 0 or all(re.fullmatch(r"Column \d+", x) for x in b)
    xa, xb = prev.get("colX") or [], nxt.get("colX") or []
    aligned = bool(xa) and len(xa) == len(xb) and all(abs(p - q) <= 15 for p, q in zip(xa, xb))
    return same_header or (no_header and aligned)


def merge_tables(prev, nxt):
    """Append the next page's part of a table to prev; False if the column
    counts differ. Rows on the next page before its first group heading
    belong to the last group of the page before."""
    p_group, n_group = prev["columns"][:1] == ["Group"], nxt["columns"][:1] == ["Group"]
    if p_group and not n_group:
        nxt = dict(nxt, columns=["Group"] + nxt["columns"], rows=[[""] + list(r) for r in nxt["rows"]])
    elif n_group and not p_group:
        prev["columns"] = ["Group"] + prev["columns"]
        prev["rows"] = [[""] + list(r) for r in prev["rows"]]
    if prev["columns"][:1] == ["Group"] and prev["rows"]:
        carry = prev["rows"][-1][0]
        rows = [list(r) for r in nxt["rows"]]
        for r in rows:
            if r[0]:
                break
            r[0] = carry
        nxt = dict(nxt, rows=rows)
    if len(prev["columns"]) != len(nxt["columns"]):
        return False

    def norm(cells): return [normalize_text(c) for c in cells]            # noqa: E731
    same_header = norm(prev["columns"]) == norm(nxt["columns"])
    generic = all(re.fullmatch(r"Column \d+", c) for c in nxt["columns"])
    rows = [] if same_header or generic else \
        [["" if re.fullmatch(r"Column \d+", c) else c for c in nxt["columns"]]]
    rows += [list(r) for r in nxt["rows"]]
    rows = [r for r in rows if norm(r) != norm(prev["columns"])]
    if rows and prev["rows"]:
        first = rows[0]
        key_fill = sum(1 for r in prev["rows"] if r and r[0]) / len(prev["rows"])
        if not first[0] and any(first[1:]) and key_fill >= SPLIT_ROW_FIRST_COL_FILL:
            prev["rows"][-1] = [f"{a} {b}".strip() for a, b in zip(prev["rows"][-1], first)]
            rows = rows[1:]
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


def table_footnotes(page, bbox, wm, fills):
    """The notes printed right under a table ("(1) Provisional total ...",
    "Source: ..."): a note line, or a line wrapped from one, close below the
    table and the line before; stops at anything else."""
    x0, y0, x1, y1 = bbox
    words = table_words(page, pymupdf.Rect(x0 - 10, y1, x1 + 10, min(page.rect.y1, y1 + 120)), wm, fills)
    notes, bottom, note_x = [], y1, None
    for ln in text_lines(words):
        top, low = _line_box(ln)
        text = " ".join(w.text for w in ln).strip()
        if top - bottom > max(1.5 * (low - top), 8) or CAPTION_START_RE.match(text):
            break
        if FOOTNOTE_RE.match(text):
            notes.append(text)
            note_x = ln[0].rect.x0
        elif notes and ln[0].rect.x0 > note_x + 2:      # a wrapped note line (hanging indent)
            notes[-1] += " " + text
        else:
            break
        bottom = low
    return notes


# ----------------------------------------------------------------------
# Every table of the PDF
# ----------------------------------------------------------------------

def include_header_above(page, box, wm, fills=None):
    """Docling's box often starts one line too low, leaving the header row out.
    Up to 2 lines right above it are taken in when they have text in several
    places (column names do; a heading or a paragraph line doesn't)."""
    inside = table_words(page, box, wm, fills)
    if not inside:
        return box, 0
    top = min(w.rect.y0 for w in inside)
    first = [w for w in inside if w.rect.y0 <= top + 2]
    height = max(w.rect.height for w in first)
    margin = 0.1 * box.width
    above = pymupdf.Rect(box.x0 - margin, max(0, box.y0 - 4 * height), box.x1 + margin, box.y0 + 1)
    lines = [ln for ln in text_lines(table_words(page, above, wm, fills)) if _line_box(ln)[1] <= top + 1]
    added = 0
    for ln in sorted(lines, key=lambda ln: -_line_box(ln)[1]):
        y0, y1 = _line_box(ln)
        if top - y1 > max(1.2 * (y1 - y0), 8) or len(phrases(ln)) < 2:
            break
        box = pymupdf.Rect(box.x0, min(box.y0, y0 - 1), box.x1, box.y1)
        top, added = y0, added + 1
        if added == 2:
            break
    return box, added



def text_tables(page, wm, fills, covered=()):
    """Areas of a page whose lines are laid out in aligned columns (3+ pieces
    of text a line, at the same places) - tables without a full grid that
    Docling took for text or a picture. Lines with one piece between them
    (wrapped cells, a group heading) belong to the table; a table already
    found (covered) ends one. [Rect]"""
    lines = text_lines(table_words(page, page.rect, wm, fills))
    blocks, cur, pending = [], [], []
    for ln in lines:
        y0, y1 = _line_box(ln)
        mid = pymupdf.Point((ln[0].rect.x0 + ln[-1].rect.x1) / 2, (y0 + y1) / 2)
        if any(pymupdf.Rect(c).contains(mid) for c in covered):
            if cur:
                blocks.append(cur)
            cur, pending = [], []
            continue
        tabular = len(phrases(ln)) >= 3
        last = (cur + pending)[-1] if cur else None
        if cur and y0 - _line_box(last)[1] > 1.5 * (y1 - y0):
            blocks.append(cur)
            cur, pending = [], []
        if tabular:
            cur += pending + [ln]
            pending = []
        elif cur:
            pending.append(ln)
            if len(pending) > 3:
                blocks.append(cur)
                cur, pending = [], []
    if cur:
        blocks.append(cur)
    out = []
    for b in blocks:
        rows = [ln for ln in b if len(phrases(ln)) >= 3]
        if len(rows) < 3:
            continue
        # columns: places where a piece of text starts, ends or is centred in half the rows
        edges = Counter(k for ln in rows for k in {round(x / 4) for a, z, _ in phrases(ln) for x in (a, z, (a + z) / 2)})
        if sum(1 for n in edges.values() if n >= 0.5 * len(rows)) < 3:
            continue
        r = pymupdf.Rect(min(w.rect.x0 for ln in b for w in ln), _line_box(b[0])[0],
                         max(w.rect.x1 for ln in b for w in ln), _line_box(b[-1])[1])
        out.append(r + (-2, -2, 2, 2))
    return out


def side_by_side(page, box, wm, fills, hsegs):
    """Two tables next to each other in one box ("Container | Qty | Freq" beside
    "Month | Invoiced | ..."): split where a clear gap runs down the whole box,
    no rule crosses it, and each side has rules of its own. [box] if not."""
    words = table_words(page, box, wm, fills)
    hs = [(y, max(a, box.x0), min(b, box.x1)) for y, a, b in hsegs
          if box.y0 - 2 <= y <= box.y1 + 2 and min(b, box.x1) - max(a, box.x0) >= 20]
    if len(words) < 8 or len(hs) < 2:
        return [box]
    best, run = None, None
    x = box.x0 + 0.2 * box.width
    while x <= box.x1 - 0.2 * box.width + 1:
        clear = not any(w.rect.x0 - 1 < x < w.rect.x1 + 1 for w in words) and \
            not any(a < x - 2 and b > x + 2 for _, a, b in hs)
        if clear:
            run = (run[0], x) if run else (x, x)
            if run[1] - run[0] >= 12 and (best is None or run[1] - run[0] > best[1] - best[0]):
                best = run
        else:
            run = None
        x += 1
    if best is None:
        return [box]
    cut = (best[0] + best[1]) / 2
    sides = [pymupdf.Rect(box.x0, box.y0, cut, box.y1), pymupdf.Rect(cut, box.y0, box.x1, box.y1)]
    if all(any(r.x0 - 1 <= a and b <= r.x1 + 1 for _, a, b in hs) and
           len(text_lines([w for w in words if r.contains(w.rect)])) >= 3 for r in sides):
        return sides
    return [box]


def extract_tables(pdf, doc, docling_items, follows, wm, run, settings=None, scanned=()):
    """Every table: Docling's tables read through the layers, ruled tables
    Docling missed added, tables running over a page break merged. Returns
    (tables, markdown replacements [(Docling's markdown, ours)])."""
    cache = {}

    def page_info(n):
        if n not in cache:
            p = pdf[n - 1]
            segs = collect_segments(p)
            cache[n] = {"segs": segs, "fills": page_fills(p),
                        "ruled": [c for c in _components(segs["h"], segs["v"])
                                  if len(c[0]) >= 2 and len(c[1]) >= 2]}
        return cache[n]

    ctx = {"wm": wm, "run": run, "settings": settings, "page": page_info, "llm_down": False}
    pieces, replacements, covered = [], [], {}

    def ruled_box(comp):
        h, v = comp
        return pymupdf.Rect(min(x for x, *_ in v), min(y for y, *_ in h),
                            max(x for x, *_ in v), max(y for y, *_ in h))

    for number, item in enumerate(docling_items, 1):
        page_no, rect = item_rect(item, doc)
        try:
            try:
                d_cols, d_rows = docling_table(item, doc)
            except Exception:
                d_cols, d_rows = [], []
            if not d_cols and not d_rows:           # no grid: Docling's other export
                df = item.export_to_dataframe(doc=doc)
                d_cols, d_rows = list(df.columns), df.values.tolist()
            d_cols, d_rows = clean_table(d_cols, d_rows)
        except Exception as ex:
            run.error(f"table {number} (page {page_no}): Docling export failed: {ex}")
            d_cols, d_rows = [], []
        t = None
        if rect is not None and page_no and 1 <= page_no <= len(pdf):
            page = pdf[page_no - 1]
            m = TABLE_REGION_MARGIN
            box = pymupdf.Rect(rect.x0 - m, rect.y0 - m, rect.x1 + m, rect.y1 + m)
            # Docling's box can cut a ruled table short: take the whole ruled area
            for comp in page_info(page_no)["ruled"]:
                rb = ruled_box(comp)
                if overlap_share(rb, box) >= 0.5 and rb.get_area() <= 4 * max(box.get_area(), 1.0):
                    box |= rb + (-1, -1, 1, 1)
            box, header_lines = include_header_above(page, box, wm, page_info(page_no)["fills"])
            covered.setdefault(page_no, []).append(box)
            try:
                boxes = side_by_side(page, box, wm, page_info(page_no)["fills"], page_info(page_no)["segs"]["h"])
                found = [(b, read_table(page, page_no, b, ctx)) for b in boxes]
                beside = [(b, x) for b, x in found[1:] if x is not None]   # a table next to the first
                t = found[0][1] if found[0][1] is not None else (beside.pop(0)[1] if beside else None)
                if t is not None and header_lines:
                    t["layout"]["evidence"].insert(0, f"{plural(header_lines, 'line')} right above Docling's "
                                                      "box taken in (header row)")
            except Exception as ex:
                run.error(f"table {number} (page {page_no}): could not be read from the PDF: {ex}")
                beside = []
        else:
            beside = []
        if t is not None:
            t.update(source="pdf", note="")
            if (d_cols, d_rows) != (t["columns"], t["rows"]) or beside:
                try:
                    # Docling's table markdown starts with the caption: keep it
                    cap = item.caption_text(doc) or ""
                    if t["title"] and t["title"] not in cap:     # a title row read off the table
                        cap = (cap + "\n\n" if cap else "") + t["title"]
                    replacements.append((item.export_to_markdown(doc=doc),
                                         (cap + "\n\n" if cap else "")
                                         + "\n\n".join(table_to_markdown(x["columns"], x["rows"])
                                                       + "".join("\n\n" + n for n in x["notes"])
                                                       for x in [t] + [x for _, x in beside])
                                         # Docling's table footnotes: left out of its table markdown
                                         + "".join("\n\n" + f.resolve(doc).text for f in item.footnotes)))
                except Exception:
                    pass
        elif d_cols:
            t = {"columns": d_cols, "rows": d_rows, "title": "", "fields": None,
                 "layout": {"layout": "grid", "titleRows": 0, "headerRows": 1, "evidence": []},
                 "method": "Docling's own reading", "grid": {}, "confidence": "low",
                 "flags": ["no grid could be built from the PDF's words and lines - Docling's reading kept"],
                 "llm": {"status": "not needed"}, "source": "docling", "note": "", "continues": False, "colX": []}
        if t is None:
            continue
        try:
            caption = item.caption_text(doc) or ""
        except Exception:
            caption = ""
        if not caption and rect is not None:
            # "Table 27: ..." read as a heading or text right above the table
            above = [(rect.y0 - r.y1, tx.text) for tx in doc.texts
                     if re.match(r"(?:table|tab\.)\s*\d+", tx.text or "", re.I)
                     for p, r in [item_rect(tx, doc)] if p == page_no and r is not None
                     and -2 <= rect.y0 - r.y1 <= 40]
            caption = min(above)[1] if above else ""
        if caption and rect is not None:
            # a caption's second line Docling read as a heading of its own
            # ("Table 19: Human Development Index (HDI)" / "trends, 1980 to 2010 ...")
            for tx in doc.texts:
                p, r = item_rect(tx, doc)
                text = (tx.text or "").strip()
                if p == page_no and r is not None and -2 <= rect.y0 - r.y1 <= 25 and r.x0 < rect.x1 \
                        and text and len(text) <= 200 and text not in caption and not CAPTION_START_RE.match(text):
                    caption += " " + text
        t.update(page=page_no, pageEnd=item.prov[-1].page_no if item.prov else page_no,
                 top=rect.y0 if rect is not None else 0, caption=caption or t["title"],
                 mergedParts=1, itemId=id(item),
                 followsId=id(follows[id(item)]) if follows.get(id(item)) else None)
        pieces.append(t)
        for b, x in beside:
            x.update(source="pdf", note="a separate table beside the one before, in the same Docling box",
                     page=page_no, pageEnd=page_no, top=b.y0 + 0.01, caption=t["caption"], mergedParts=1,
                     itemId=None, followsId=None)
            pieces.append(x)

    # ruled tables Docling missed (often drawn over a background image)
    for page_no in range(1, len(pdf) + 1):
        page = pdf[page_no - 1]
        page_area = page.rect.get_area()
        for comp in page_info(page_no)["ruled"]:
            rb = ruled_box(comp)
            if rb.width < 20 or rb.height < 10 or rb.get_area() > 0.7 * page_area:
                continue                       # a rule or a page frame, not a table
            if any(overlap_share(rb, c) >= 0.3 for c in covered.get(page_no, [])):
                continue
            try:
                t = read_table(page, page_no, rb + (-1, -1, 1, 1), ctx)
            except Exception as ex:
                run.warn(f"page {page_no}: ruled area could not be read: {ex}")
                continue
            if t is None:
                continue
            covered.setdefault(page_no, []).append(rb)
            t.update(source="pdf-recovered", note="missed by Docling, found from its lines", page=page_no,
                     pageEnd=page_no, top=rb.y0, caption=t["title"], mergedParts=1, itemId=None, followsId=None)
            pieces.append(t)

    # tables without a full grid Docling read as text or as a picture: the
    # table is put where its first piece of text was, the text taken out
    marker = 0
    for page_no in range(1, len(pdf) + 1):
        if page_no in scanned:
            continue
        page = pdf[page_no - 1]
        for rb in text_tables(page, wm, page_info(page_no)["fills"], covered.get(page_no, [])):
            if any(overlap_share(rb, c) >= 0.3 for c in covered.get(page_no, [])):
                continue
            try:
                t = read_table(page, page_no, rb, ctx)
            except Exception as ex:
                run.warn(f"page {page_no}: table-like text could not be read: {ex}")
                continue
            if t is None or len(t["columns"]) < 3 or len(t["rows"]) < 2:
                continue
            inside, picture = [], None
            for item, _ in walk(doc):
                p, r = item_rect(item, doc)
                if p != page_no or r is None:
                    continue
                if isinstance(item, PictureItem) and overlap_share(r, rb) >= 0.8:
                    picture = picture or item
                elif not isinstance(item, (PictureItem, TableItem)) and rb.contains(
                        pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)):
                    inside.append(item)
            sibling = inside[0] if inside else picture
            if sibling is None:
                continue
            marker += 1
            key = f"RECOVEREDTABLE{marker}X"
            doc.insert_text(sibling=sibling, label=DocItemLabel.TEXT, text=key, after=sibling is picture,
                            prov=sibling.prov[0] if sibling.prov else None)
            if inside:
                doc.delete_items(node_items=inside)
            covered.setdefault(page_no, []).append(rb)
            replacements.append((key, (t["title"] + "\n\n" if t["title"] else "")
                                 + table_to_markdown(t["columns"], t["rows"])
                                 + "".join("\n\n" + n for n in t["notes"])))
            t.update(source="pdf-text", note="laid out as a table but not read as one by Docling", page=page_no,
                     pageEnd=page_no, top=rb.y0, caption=t["title"], mergedParts=1, itemId=None, followsId=None)
            pieces.append(t)

    for t in pieces:
        bbox = t["grid"].get("bbox")
        t["footnotes"] = t.pop("notes", []) + \
            (table_footnotes(pdf[t["page"] - 1], bbox, wm, page_info(t["page"])["fills"]) if bbox else [])
    pieces.sort(key=lambda t: (t["page"] or 0, t["top"]))
    tables = []
    for piece in pieces:
        prev = tables[-1] if tables else None
        if MERGE_MULTIPAGE_TABLES and prev and prev["pageEnd"] and piece["page"] == prev["pageEnd"] + 1 \
                and continues_on(prev, piece):
            if merge_tables(prev, piece):
                continue
            run.warn(f"the table on page {piece['page']} seems to continue the one on page "
                     f"{prev['page']} but has a different number of columns - kept apart")
        tables.append(piece)

    unique, seen = [], {}
    for t in tables:
        # the same table printed again; under another caption it is a table of its own
        key = json.dumps([normalize_text(t["caption"] or ""), [normalize_text(c) for c in t["columns"]],
                          [[normalize_text(c) for c in r] for r in t["rows"]]])
        if key in seen:
            seen[key].setdefault("alsoOnPages", []).append(t["page"])
            continue
        seen[key] = t
        unique.append(t)
    return unique, replacements


# ======================================================================
# IMAGES + CHARTS
# ======================================================================

def picture_class(item):
    meta = getattr(item, "meta", None)
    preds = list(getattr(getattr(meta, "classification", None),
                 "predictions", None) or [])
    if not preds:
        for ann in getattr(item, "annotations", None) or []:
            preds += list(getattr(ann, "predicted_classes", None) or [])
    if not preds:
        return None, None
    best = max(preds, key=lambda p: getattr(p, "confidence", 0) or 0)
    return str(best.class_name), round(float(best.confidence or 0), 3)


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


LLM_USAGE = {}   # tokens per use of the models (analysis / pictures / tables), reset for every PDF


def count_usage(use, response):
    u = LLM_USAGE.setdefault(use, {"calls": 0, "input": 0, "output": 0})
    u["calls"] += 1
    u["input"] += getattr(response, "prompt_eval_count", 0) or 0
    u["output"] += getattr(response, "eval_count", 0) or 0


def parse_json_reply(content):
    content = (content or "").strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {"error": "the model did not return valid JSON", "raw": content}


def ask_vision(image, hint):
    from ollama import chat
    small = image.convert("RGB")
    small.thumbnail((VISION_MAX_SIDE_PX, VISION_MAX_SIDE_PX))
    buffer = io.BytesIO()
    small.save(buffer, format="PNG")
    response = chat(
        model=VISION_MODEL, format="json",
        messages=[{"role": "user", "content": VISION_PROMPT.replace("<<HINT>>", hint),
                   "images": [buffer.getvalue()]}],
        options={"temperature": LLM_TEMPERATURE, "num_ctx": LLM_CONTEXT_TOKENS,
                 "num_predict": VISION_ANSWER_TOKENS})
    count_usage("pictures", response)
    data = parse_json_reply(response.message.content)
    return data if isinstance(data, dict) else {"error": "unexpected reply", "raw": str(data)}


def chart_table(chart):
    if not isinstance(chart, dict):
        return None
    series = [s for s in chart.get("series") or [] if isinstance(s, dict)]
    categories = [str(c) for c in chart.get("categories") or []]
    if not series:
        return None

    def value(v):
        return v.get("y", v.get("value")) if isinstance(v, dict) else v

    if not categories and isinstance((series[0].get("values") or [None])[0], dict):
        categories = [str(p.get("x", ""))
                      for p in series[0]["values"] if isinstance(p, dict)]
    count = max([len(categories)] + [len(s.get("values") or [])
                for s in series])
    if not count:
        return None
    columns = make_unique([chart.get("xAxis") or "Category"] +
                          [s.get("name") or f"Series {i}" for i, s in enumerate(series, 1)])
    rows = []
    for i in range(count):
        row = [categories[i] if i < len(categories) else str(i + 1)]
        for s in series:
            values = s.get("values") or []
            v = value(values[i]) if i < len(values) else None
            row.append("" if v is None else str(v))
        rows.append(row)
    return columns, rows


# ----------------------------------------------------------------------
# Charts drawn as vectors: the data is in the drawing itself
# ----------------------------------------------------------------------

CHART_NUMBER_RE = re.compile(r"[−–-]?\d+(?:[.,]\d+)*(?:[eE][−+-]?\d+)?%?")


def _chart_number(text):
    t = text.replace("−", "-").replace("–", "-").replace(",", "").rstrip("%")
    try:
        return float(t)
    except ValueError:
        return None


def _axis_fit(points):
    """value = a * position + b through the tick labels [(position, value)];
    on a log axis (values x10 each step) on log10 of the value. None when the
    labels don't lie on a straight scale."""
    def fit(pv):
        n = len(pv)
        mx, my = sum(p for p, _ in pv) / n, sum(v for _, v in pv) / n
        sxx = sum((p - mx) ** 2 for p, _ in pv)
        if sxx == 0:
            return None
        a = sum((p - mx) * (v - my) for p, v in pv) / sxx
        b = my - a * mx
        spread = max(v for _, v in pv) - min(v for _, v in pv)
        if a == 0 or not spread or max(abs(a * p + b - v) for p, v in pv) > 0.02 * spread:
            return None
        return a, b
    line = fit(points)
    if line:
        return line + (False,)
    if all(v > 0 for _, v in points):
        log = fit([(p, math.log10(v)) for p, v in points])
        if log:
            return log + (True,)
    return None


def _colour(c):
    return tuple(round(v, 2) for v in c) if c else None


def _chart_phrases(words):
    """Words of a chart joined into labels: one line, gaps of a space."""
    out = []
    for r, t in sorted(words, key=lambda w: (round((w[0].y0 + w[0].y1) / 2), w[0].x0)):
        last = out[-1] if out else None
        if last and abs((r.y0 + r.y1) / 2 - (last[0].y0 + last[0].y1) / 2) <= 2 and 0 <= r.x0 - last[0].x1 <= 4:
            out[-1] = (last[0] | r, last[1] + " " + t)
        else:
            out.append((pymupdf.Rect(r), t))
    return out


def _legend_name(drawings, col, labels, inside):
    """The legend label of a series: text just right of a small sample of its
    colour that is not part of the chart itself (inside: the plot or the pie)."""
    for d in drawings:
        r = d["rect"]
        if _colour(d.get("fill") or d.get("color")) != col or r.width > 16 or r.height > 16 or inside.contains(r):
            continue
        name = [t for q, t in labels if 0 <= q.x0 - r.x1 <= 12 and abs((q.y0 + q.y1) / 2 - (r.y0 + r.y1) / 2) <= 4]
        if name:
            return name[0]
    return ""


def _pie_chart(drawings, words):
    """Shares of a pie drawn as filled slices around one centre: each slice's
    area of the whole, named from the legend or the label beside it, with the
    value printed on it if there is one."""
    def bez(p0, p1, p2, p3, t):
        u = 1 - t
        return (u ** 3 * p0.x + 3 * u * u * t * p1.x + 3 * u * t * t * p2.x + t ** 3 * p3.x,
                u ** 3 * p0.y + 3 * u * u * t * p1.y + 3 * u * t * t * p2.y + t ** 3 * p3.y)
    slices = []
    for d in drawings:
        fill = d.get("fill")
        if not fill or _is_white(fill) or not any(it[0] == "c" for it in d["items"]):
            continue
        pts = []
        for it in d["items"]:
            if it[0] == "l":
                pts += [(it[1].x, it[1].y), (it[2].x, it[2].y)]
            elif it[0] == "c":
                pts += [bez(*it[1:5], k / 32) for k in range(33)]
        slices.append((_colour(fill), pts))
    if len(slices) < 2:
        return None
    centre, n = Counter(q for _, pts in slices for q in {(round(x), round(y)) for x, y in pts}).most_common(1)[0]
    slices = [(c, pts) for c, pts in slices if centre in {(round(x), round(y)) for x, y in pts}]
    if n < 2 or len(slices) < 2:
        return None
    cx, cy = (sum(x for _, pts in slices for x, y in pts if (round(x), round(y)) == centre) /
              sum(1 for _, pts in slices for x, y in pts if (round(x), round(y)) == centre),
              sum(y for _, pts in slices for x, y in pts if (round(x), round(y)) == centre) /
              sum(1 for _, pts in slices for x, y in pts if (round(x), round(y)) == centre))
    radius = max(math.hypot(x - cx, y - cy) for _, pts in slices for x, y in pts)
    if radius < 15:
        return None                              # round markers, not a pie
    areas = [abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]))) / 2
             for _, pts in slices]
    if not 0.9 <= sum(areas) / (math.pi * radius ** 2) <= 1.1:
        return None                              # not a whole circle cut into slices
    labels = _chart_phrases([(r, t) for r, t in words])
    names_, printed = [], []
    circle = pymupdf.Rect(cx - radius, cy - radius, cx + radius, cy + radius)
    for (col, pts), share in zip(slices, areas):
        rim = [(x, y) for x, y in pts if math.hypot(x - cx, y - cy) > 0.9 * radius]
        ux, uy = sum(x - cx for x, _ in rim), sum(y - cy for _, y in rim)
        norm = math.hypot(ux, uy) or 1
        ux, uy = ux / norm, uy / norm                    # towards the middle of the slice

        def near(k, numeric):
            px, py = cx + k * radius * ux, cy + k * radius * uy
            cands = [(math.hypot((q.x0 + q.x1) / 2 - px, (q.y0 + q.y1) / 2 - py), t) for q, t in labels
                     if bool(CHART_NUMBER_RE.fullmatch(t)) == numeric]
            best = min(cands, default=None)
            return best[1] if best and best[0] <= 0.45 * radius + 10 else ""
        names_.append(_legend_name(drawings, col, labels, circle) or near(1.3, False) or near(0.6, False))
        printed.append(near(0.6, True) or near(1.3, True))
    total = sum(areas)
    columns = ["Category", "Share (%)"] + (["Printed value"] if any(printed) else [])
    rows_ = [[n or f"Slice {i}", f"{100 * a / total:.1f}"] + ([v] if any(printed) else [])
             for i, (n, a, v) in enumerate(zip(names_, areas, printed), 1)]
    return {"chartType": "pie", "xAxis": "", "yAxis": "", "unit": "%", "estimated": False,
            "source": "vector", "columns": make_unique(columns), "rows": rows_}


def _bar_chart(drawings, words, xl, yl, xs, ys):
    """Bars drawn as filled rectangles on a value axis: each bar's value from
    its ends (a stacked piece: top minus bottom), its category from the label
    under (or beside) it, its series from its colour."""
    labels = _chart_phrases(words)
    bars = []
    for d in drawings:
        fill = d.get("fill")
        if not fill or _is_white(fill):
            continue
        for it in d["items"]:
            if it[0] != "re":
                continue
            r = pymupdf.Rect(it[1]).normalize()
            if min(r.width, r.height) < 2 or max(r.width, r.height) < 4:
                continue
            if max(r.width, r.height) <= 16 and any(0 <= q.x0 - r.x1 <= 12 and abs(
                    (q.y0 + q.y1) / 2 - (r.y0 + r.y1) / 2) <= 4 for q, _ in labels):
                continue                         # a legend sample
            bars.append((_colour(fill), r))
    if len(bars) < 2:
        return None

    def value(fit, pos):
        a, b, log = fit
        return 10 ** (a * pos + b) if log else a * pos + b

    def position(fit, v):
        a, b, _ = fit
        return (v - b) / a

    def anchored(lo, hi, base, other):
        return abs(lo - base) <= 1.5 or abs(hi - base) <= 1.5 or any(
            abs(lo - o_hi) <= 1 or abs(hi - o_lo) <= 1 for o_lo, o_hi in other)
    best = None
    for vertical, fit, axis in ((True, ys, yl), (False, xs, xl)):
        if not fit or fit[2]:
            continue
        vals = [v for _, v in axis]
        base = position(fit, 0 if min(vals) <= 0 <= max(vals) else min(vals))
        spans = [(r.y0, r.y1) if vertical else (r.x0, r.x1) for _, r in bars]
        n = sum(anchored(lo, hi, base, spans[:k] + spans[k + 1:]) for k, (lo, hi) in enumerate(spans))
        if n >= 0.8 * len(bars) and (best is None or n > best[0]):
            best = (n, vertical, fit, base, axis)
    if best is None:
        return None
    _, vertical, fit, base, axis = best

    def bar_value(r):
        lo, hi = (r.y0, r.y1) if vertical else (r.x0, r.x1)
        far, near = (lo, hi) if vertical else (hi, lo)       # bars grow up, or to the right
        if abs(near - base) <= 1.5:
            return value(fit, far)
        if abs(far - base) <= 1.5:
            return value(fit, near)                          # below zero
        return abs(value(fit, far) - value(fit, near))       # a stacked piece
    stacked = any(not (abs(r.y1 - base) <= 1.5 or abs(r.y0 - base) <= 1.5) if vertical else
                  not (abs(r.x0 - base) <= 1.5 or abs(r.x1 - base) <= 1.5) for _, r in bars)
    # categories: labels on the first line under the bars (or in the column left of them)
    if vertical:
        cand = [(q, t) for q, t in labels if base - 1 <= q.y0 <= base + 20]
        first = min((q.y0 for q, _ in cand), default=0)
        cats = sorted([(q, t) for q, t in cand if q.y0 <= first + 2], key=lambda x: x[0].x0)
        centre = lambda q: (q.x0 + q.x1) / 2
        under = [(q, t) for q, t in labels if first + 8 <= q.y0 <= first + 25]
        cat_title = under[0][1] if under else ""
    else:
        cand = [(q, t) for q, t in labels if base - 60 <= q.x1 <= base + 1 and not CHART_NUMBER_RE.fullmatch(t)]
        cats = sorted(cand, key=lambda x: x[0].y0)
        centre = lambda q: (q.y0 + q.y1) / 2
        cat_title = ""
    # (a category label lies beside the bars, not past their ends: not a title)
    lo = min((r.x0 if vertical else r.y0) for _, r in bars) - 15
    hi = max((r.x1 if vertical else r.y1) for _, r in bars) + 15
    cats = [(q, t) for q, t in cats if not any(q == a for a, _ in axis) and lo <= centre(q) <= hi]
    if not cats:
        return None
    colours = list(dict.fromkeys(c for c, _ in bars))
    table = {}
    for col, r in bars:
        mid = (r.x0 + r.x1) / 2 if vertical else (r.y0 + r.y1) / 2
        k = min(range(len(cats)), key=lambda i: abs(centre(cats[i][0]) - mid))
        table.setdefault((k, col), 0.0)
        table[(k, col)] += bar_value(r)
    labels_axis = [t for q, t in words if any(q == a for a, _ in axis)]
    dec = max((len(t.split(".")[1]) if "." in t else 0) for t in labels_axis) + 1
    names = make_unique([_legend_name(drawings, c, labels, pymupdf.Rect()) or
                         ("Value" if len(colours) == 1 else f"Series {i}") for i, c in enumerate(colours, 1)])
    rows_ = [[t] + [f"{table[(k, c)]:.{dec}f}" if (k, c) in table else "" for c in colours]
             for k, (_, t) in enumerate(cats)]
    return {"chartType": ("stacked_bar" if stacked else "bar"), "xAxis": cat_title, "yAxis": "",
            "unit": "", "estimated": False, "source": "vector", "columns": [cat_title or "Category"] + names,
            "rows": rows_, "orientation": "vertical" if vertical else "horizontal"}


def vector_charts(page, rect):
    """Every chart drawn as vectors in and around rect (Docling's picture box
    can cut a chart or hold two): the drawings touching the box are followed
    out to the whole figure, split into separate charts (drawings that touch
    each other), and each one read by vector_chart. [chart] with "bbox"."""
    rect = pymupdf.Rect(rect)
    if any(overlap_share(pymupdf.Rect(i["bbox"]), rect) >= 0.5 for i in page.get_image_info()):
        return []                                # a picture of a chart: for the vision model
    limit = 0.5 * page.rect.get_area()
    every = [d for d in page.get_drawings() if d["rect"].get_area() < limit]

    def join(a, b):                              # a | b, also for a line's rect (no area)
        return pymupdf.Rect(min(a.x0, b.x0), min(a.y0, b.y0), max(a.x1, b.x1), max(a.y1, b.y1))

    def touches(r, a, gap):
        return r.x0 <= a.x1 + gap and r.x1 >= a.x0 - gap and r.y0 <= a.y1 + gap and r.y1 >= a.y0 - gap
    region = pymupdf.Rect(rect)
    for _ in range(6):                           # follow the figure's lines out of the box
        grown = pymupdf.Rect(region)
        for d in every:
            if touches(d["rect"], region, 3):
                grown = join(grown, d["rect"])
        if grown == region:
            break
        region = grown
    inside = [d for d in every if touches(d["rect"], region, 0)]
    parts = []                                   # drawings that touch each other: one chart
    for d in sorted(inside, key=lambda d: -d["rect"].get_area()):
        hit = [g for g in parts if touches(d["rect"], g[0], 6)]
        if hit:
            g = hit[0]
            g[0] = join(g[0], d["rect"])
            g[1].append(d)
            for other in hit[1:]:
                g[0] = join(g[0], other[0])
                g[1] += other[1]
                parts.remove(other)
        else:
            parts.append([pymupdf.Rect(d["rect"]), [d]])
    charts = []
    for box, _ in sorted(parts, key=lambda g: (g[0].y0, g[0].x0)):
        if box.width < 30 or box.height < 30:
            continue                             # a legend sample, a rule, a marker
        area = box + (-70, -30, 110, 40)          # room for axis labels, legend, the top tick
        # (Rect.contains is False for a line's rect, which has no area)
        chart = vector_chart(page, area, drawings=[d for d in every if touches(d["rect"], area, 0) and (
            (box.x0 <= d["rect"].x0 and d["rect"].x1 <= box.x1 and box.y0 <= d["rect"].y0 and d["rect"].y1 <= box.y1)
            or (d["rect"].width <= 16 and d["rect"].height <= 16))])
        if chart:
            # its own title: a "Figure 3. ..." line right above it
            strip = pymupdf.Rect(page.rect.x0, box.y0 - 45, page.rect.x1, box.y0 + 1)
            above = [(box.y0 - r.y1, t) for r, t in _chart_phrases(
                [(pymupdf.Rect(w[:4]), w[4]) for w in page.get_text("words", clip=strip)])
                if r.y1 <= box.y0 + 1 and r.x0 < box.x1 and r.x1 > box.x0 and CAPTION_START_RE.match(t)]
            chart.update(bbox=[round(v, 1) for v in box], title=min(above)[1] if above else "")
            charts.append(chart)
    return charts


def vector_chart(page, rect, drawings=None):
    """Data of a chart drawn as vectors in rect: a pie (shares of its slices),
    bars (on a value axis), or a line / scatter chart (both axes from their
    numeric tick labels, each series from its markers or else the corners of
    its line), series named from the legend. None if rect holds no such chart
    (a photo, a picture of a chart: those are for the vision model)."""
    rect = pymupdf.Rect(rect)
    if any(overlap_share(pymupdf.Rect(i["bbox"]), rect) >= 0.5 for i in page.get_image_info()):
        return None                              # a picture of a chart: for the vision model
    area = rect + (-15, -15, 15, 15) if drawings is None else rect
    # (whole words: a clip would cut a title running out of the area into "gu e 3")
    words = [(pymupdf.Rect(w[:4]), w[4]) for w in page.get_text("words")
             if area.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))]
    nums = [(r, _chart_number(t)) for r, t in words if CHART_NUMBER_RE.fullmatch(t)]
    nums = [(r, v) for r, v in nums if v is not None]
    # (a straight line's rect has no area: Rect.intersects would leave it out)
    if drawings is None:
        drawings = [d for d in page.get_drawings() if d["rect"].x0 <= area.x1 and d["rect"].x1 >= area.x0
                    and d["rect"].y0 <= area.y1 and d["rect"].y1 >= area.y0]
    pie = _pie_chart(drawings, words)
    if pie:
        return pie

    def groups(key, near):                      # labels in one row (x axis) or one column (y axis)
        out = []
        for r, v in sorted(nums, key=lambda x: key(x[0])):
            if out and abs(key(r) - key(out[-1][-1][0])) <= near:
                out[-1].append((r, v))
            else:
                out.append([(r, v)])
        return [g for g in out if len({v for _, v in g}) >= 3]
    rows = groups(lambda r: (r.y0 + r.y1) / 2, 2)
    cols = groups(lambda r: r.x1, 2)            # y labels are right-aligned
    xl = max(rows, key=lambda g: (g[0][0].y0, len(g))) if rows else []    # the lowest row: the x axis
    yl = min(cols, key=lambda g: (g[0][0].x1, -len(g))) if cols else []   # the leftmost column: the y axis
    # a label sits by its tick mark or grid line: the line is the exact position
    straight = [(it[1], it[2]) for d in drawings for it in d["items"] if it[0] == "l"]
    h_at = [a.y for a, b in straight if abs(a.y - b.y) < 0.3]
    v_at = [a.x for a, b in straight if abs(a.x - b.x) < 0.3]

    def snap(pos, lines):
        near = [q for q in lines if abs(q - pos) <= 3]
        return min(near, key=lambda q: abs(q - pos)) if near else pos
    xs = _axis_fit([(snap((r.x0 + r.x1) / 2, v_at), v) for r, v in xl]) if xl else None
    ys = _axis_fit([(snap((r.y0 + r.y1) / 2, h_at), v) for r, v in yl]) if yl else None
    # the axes' tick labels, kept with the data (the loose labels are taken out of the text)
    ticks = {k: [t for r, t in sorted(words, key=lambda w: w[0].x0 if k == "x" else -w[0].y0)
                 if any(r == a for a, _ in g)] for k, g in (("x", xl), ("y", yl)) if g}
    bars = _bar_chart(drawings, words, xl, yl, xs, ys)
    if bars:
        return {**bars, "ticks": ticks}
    if not xs or not ys:
        return None
    px0, px1 = min((r.x0 + r.x1) / 2 for r, _ in xl), max((r.x0 + r.x1) / 2 for r, _ in xl)
    py0, py1 = min((r.y0 + r.y1) / 2 for r, _ in yl), max((r.y0 + r.y1) / 2 for r, _ in yl)
    plot = pymupdf.Rect(px0, py0, px1, py1) + (-3, -3, 3, 3)
    texts = [(r, t) for r, t in words if not CHART_NUMBER_RE.fullmatch(t)]

    colour = _colour
    markers, segments = {}, {}
    for d in drawings:
        col = colour(d.get("fill") or d.get("color"))
        if col is None or (d.get("fill") and _is_white(d["fill"])):
            continue
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if not (plot.contains(a) and plot.contains(b)):
                    continue
                if abs(a.x - b.x) < 0.5 or abs(a.y - b.y) < 0.5:
                    # an axis, grid line or tick: straight across or a short stub
                    if abs(a.x - b.x) + abs(a.y - b.y) > 0.3 * min(plot.width, plot.height) or \
                            abs(a.x - b.x) + abs(a.y - b.y) < 4:
                        continue
                segments.setdefault(col, []).extend([(a.x, a.y), (b.x, b.y)])
            elif it[0] in ("re", "qu", "c"):
                r = pymupdf.Rect(it[1] if it[0] == "re" else it[1].rect if it[0] == "qu" else d["rect"])
                if 0.5 <= r.width <= 8 and 0.5 <= r.height <= 8 and plot.contains(r.tl + (r.br - r.tl) / 2):
                    # a marker drawn twice (fill + outline, one clipped at the axis): the whole one
                    same = [q for q in markers.get(col, []) if q.intersects(r)]
                    if not same:
                        markers.setdefault(col, []).append(r)
                    elif r.get_area() > same[0].get_area():
                        markers[col][markers[col].index(same[0])] = r

    def value(fit, pos):
        a, b, log = fit
        v = a * pos + b
        return 10 ** v if log else v

    def dedupe(points):
        out = []
        for q in sorted(points):
            if not out or abs(q[0] - out[-1][0]) > 1 or abs(q[1] - out[-1][1]) > 1:
                out.append(q)
        return out
    series = []
    for col in list(markers) + [c for c in segments if c not in markers]:
        points = dedupe([((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) for r in markers.get(col, [])]
                        or segments.get(col, []))
        if len(points) < 2:
            continue
        # the series' name: legend text just right of a sample of its colour outside
        # the points, else nothing
        name = ""
        for d in drawings:
            if colour(d.get("fill") or d.get("color")) == col and area.contains(d["rect"]) \
                    and not plot.contains(d["rect"]):
                label = [t for r, t in texts if 0 <= r.x0 - d["rect"].x1 <= 12 and abs(
                    (r.y0 + r.y1) / 2 - (d["rect"].y0 + d["rect"].y1) / 2) <= 4]
                if label:
                    name = " ".join(label)
                    break
        series.append({"name": name, "points": [(value(xs, x), value(ys, y)) for x, y in points],
                       "markers": col in markers})
    if not series:
        return None
    below = [(r, t) for r, t in texts if max(r2.y1 for r2, _ in xl) - 1 <= r.y0 <= max(r2.y1 for r2, _ in xl) + 20
             and r.x0 < plot.x1 and r.x1 > plot.x0]
    x_title = " ".join(t for r, t in below if r.y0 <= min(r2.y0 for r2, _ in below) + 2)  # the line under the labels
    y_title = " ".join(t for r, t in texts if r.x1 <= min(r2.x0 for r2, _ in yl) + 1
                       and plot.y0 - 10 <= (r.y0 + r.y1) / 2 <= plot.y1 + 10)

    def decimals(labels):
        return max((len(t.split(".")[1]) if "." in t else 0) for t in labels)
    dx = decimals([t for r, t in words if any(r == r2 for r2, _ in xl)]) + 2
    dy = decimals([t for r, t in words if any(r == r2 for r2, _ in yl)]) + 2

    def fmt(v, k, log):
        return f"{v:.3g}" if log else f"{round(v, k):.{k}f}"
    names = make_unique([s_["name"] or (y_title if len(series) == 1 else "") or f"Series {i}"
                         for i, s_ in enumerate(series, 1)])
    shared = all(len(s_["points"]) == len(series[0]["points"]) and all(
        abs(a[0] - b[0]) <= abs(xs[0]) * 1.5 for a, b in zip(s_["points"], series[0]["points"])) for s_ in series)
    if shared:                                    # one x column, a column per series
        columns = [x_title or "x"] + names
        rows_ = [[fmt(p[0], dx, xs[2])] + [fmt(s_["points"][i][1], dy, ys[2]) for s_ in series]
                 for i, p in enumerate(series[0]["points"])]
    else:
        columns = ["Series", x_title or "x", y_title or "y"]
        rows_ = [[n, fmt(x, dx, xs[2]), fmt(y, dy, ys[2])] for n, s_ in zip(names, series) for x, y in s_["points"]]
    kind = "scatter" if all(s_["markers"] for s_ in series) and not segments else "line"
    return {"chartType": kind, "xAxis": x_title, "yAxis": y_title, "unit": "", "estimated": False,
            "source": "vector", "columns": columns, "rows": rows_, "ticks": ticks,
            "axes": {"x": "log" if xs[2] else "linear", "y": "log" if ys[2] else "linear"}}


# ======================================================================
# SIGNATURES - found by where they are, not by how big the picture is
# ======================================================================

def visual_lines(page):
    """[(Rect, text)] of the page's text as it looks: words on the same height
    form one line, split where a wide gap separates two columns (two signature
    blocks side by side stay apart)."""
    words = sorted(page.get_text("words"),
                   key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows = []
    for w in words:
        r = pymupdf.Rect(w[:4])
        cy, h = (r.y0 + r.y1) / 2, max(r.height, 1)
        if rows and abs(cy - rows[-1][0]) <= 0.5 * h:
            rows[-1][1].append((r, fix_chars(w[4])))
        else:
            rows.append([cy, [(r, fix_chars(w[4]))]])
    lines = []
    for _, ws in rows:
        ws.sort(key=lambda x: x[0].x0)
        part = [ws[0]]
        for prev, cur in zip(ws, ws[1:]):
            if cur[0].x0 - prev[0].x1 > 30:
                lines.append(part)
                part = []
            part.append(cur)
        lines.append(part)
    out = []
    for part in lines:
        rect = pymupdf.Rect(part[0][0])
        for r, _ in part[1:]:
            rect |= r
        out.append((rect, " ".join(t for _, t in part)))
    return out


def signature_context(rect, lines, hsegs, page_height):
    """(evidence, signer) for something drawn at rect. evidence is empty when
    nothing marks it as a signature; signer holds name / title / date / place /
    signsFor read from the printed lines around it."""
    evidence = []
    if rect.height > SIGNATURE_MAX_HEIGHT:
        return evidence, {}
    for r, text in lines:
        if not SIGNATURE_LABEL_RE.match(text) or (len(text.split()) > 6 and ":" not in text):
            continue
        beside = r.y1 >= rect.y0 - 6 and r.y0 <= rect.y1 + 14 and r.x1 <= rect.x0 + 10 \
            and rect.x0 - r.x1 <= SIGNATURE_LABEL_DISTANCE
        under = 0 <= r.y0 - rect.y1 <= 20 and r.x0 < rect.x1 and r.x1 > rect.x0 - 20
        if beside or under:
            evidence.append(
                f"label '{text[:40]}' {'beside' if beside else 'under'} it")
            break
    for y, a, b in hsegs:
        if rect.y0 + 0.4 * rect.height <= y <= rect.y1 + 12 and \
                min(b, rect.x1) - max(a, rect.x0) >= 0.5 * rect.width:
            evidence.append("signature line under it")
            break
    else:
        for r, text in lines:
            if "_____" in text and rect.y0 + 0.4 * rect.height <= r.y1 <= rect.y1 + 14 and \
                    min(r.x1, rect.x1) - max(r.x0, rect.x0) >= 0.5 * rect.width:
                evidence.append("signature line (____) under it")
                break
    in_margin = rect.y1 <= page_height * \
        PAGE_BAND_SHARE or rect.y0 >= page_height * (1 - PAGE_BAND_SHARE)
    has_label = any(x.startswith("label") for x in evidence)
    # a line alone (no label) counts only for a small, wide mark outside the
    # page margins - a logo above a header rule is not a signature
    if not has_label and (in_margin or rect.height > 60 or rect.width < 1.3 * rect.height):
        evidence = []
    if not evidence:
        return evidence, {}
    signer = {}
    for r, text in sorted(lines, key=lambda x: x[0].y0):
        near_x = r.x0 <= rect.x1 + 40 and r.x1 >= rect.x0 - SIGNATURE_LABEL_DISTANCE
        if near_x and rect.y0 - 4 <= r.y0 <= rect.y1 + SIGNER_SEARCH_BELOW:
            m = SIGNER_FIELD_RE.match(text)
            if m:
                value = m.group(2).strip(" _.")
                key = SIGNER_KEYS.get(re.sub(r"\s+", " ", m.group(1).lower()))
                if key and value:
                    signer.setdefault(key, value)
    # "By: GS San Clemente Manager, LLC" just above: the party it is signed for
    above = [(r, t) for r, t in lines if r.y1 <= rect.y0 + 2 and rect.y0 - r.y1 <= 70
             and r.x0 <= rect.x1 and r.x1 >= rect.x0 - SIGNATURE_LABEL_DISTANCE]
    for r, text in sorted(above, key=lambda x: -x[0].y1):
        m = re.match(r"^\s*by\s*:\s*(\S.*)$", text, re.I)
        if m and "____" not in m.group(1):
            signer["signsFor"] = m.group(1).strip()
            break
    return evidence, signer


def render_clip(page, rect, min_px=SIGNATURE_RENDER_MIN_PX):
    """The page area at rect as a PIL image, sharp enough that its short side
    has at least min_px pixels (a small signature crop from Docling is ~40 px)."""
    from PIL import Image
    short = max(1.0, min(rect.width, rect.height))
    dpi = int(min(SIGNATURE_RENDER_MAX_DPI, max(144, 72 * min_px / short)))
    pix = page.get_pixmap(clip=rect, dpi=dpi, alpha=False)
    return Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")


def drawn_signatures(page, picture_rects, lines, hsegs):
    """[(Rect, source)] of signatures that are not pictures: ink annotations
    and freehand vector strokes (curves / many short slanted lines) at a
    signature label or line. Pictures (handled already) are left out."""
    candidates = []
    for annot in page.annots() or []:
        if annot.type[0] == pymupdf.PDF_ANNOT_INK:
            candidates.append((pymupdf.Rect(annot.rect), "ink annotation"))
    strokes = []
    for path in page.get_drawings():
        items = path["items"]
        curves = sum(1 for it in items if it[0] == "c")
        slanted = sum(1 for it in items if it[0] == "l"
                      and abs(it[1].x - it[2].x) > 0.5 and abs(it[1].y - it[2].y) > 0.5)
        if curves >= 3 or slanted >= 6:
            strokes.append(pymupdf.Rect(path["rect"]))
    groups = []
    # strokes close together = one signature
    for r in sorted(strokes, key=lambda r: r.x0):
        for g in groups:
            if (g + (-8, -8, 8, 8)).intersects(r):
                g |= r
                break
        else:
            groups.append(pymupdf.Rect(r))
    inks = [r for r, _ in candidates]
    candidates += [(g, "vector drawing") for g in groups if g.width >= 15 and g.height >= 4
                   # an ink's own strokes
                   and not any(overlap_share(g, r) >= 0.5 for r in inks)]
    found = []
    for rect, source in candidates:
        if any(overlap_share(rect, p) >= 0.5 for p in picture_rects):
            continue
        evidence, signer = signature_context(
            rect, lines, hsegs, page.rect.height)
        if evidence:
            found.append((rect, source, evidence, signer))
    return found


def signature_markdown(e):
    s = e.get("signer") or {}
    who = s.get("name", "") + (f" ({s['title']})" if s.get("title") else "")
    text = f"Signed by: {who.strip()}" if who.strip(
    ) else "Signed (no printed name next to it)"
    text += (f", on {s['date']}" if s.get("date") else "") + \
        (f", at {s['place']}" if s.get("place") else "")
    return text + (f" - for {s['signsFor']}" if s.get("signsFor") else "")


def is_signature(e):
    """A signature entry, also when the same signature image was already
    saved (initials on every page): each placement is a signing."""
    return e.get("kind") == "signature" and (e["status"] == "ok" or
                                             (e["status"] == "duplicate" and e.get("sameImageAs")))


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
    text = e["ocrText"] or e["visibleText"]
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

    for i, item in enumerate(pictures, 1):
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
        elif kind not in SPECIAL_KINDS and kind not in CHART_KINDS:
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
        name = f"image_{counts['ok']}.png"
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

        # OCR on handwriting only gives noise ("J5R"); the signer comes from the printed lines
        if kind != "signature" and settings.ocr and (ocr := models.ocr(run)) is not None:
            try:
                lines = ocr_lines(ocr, str(paths["images"] / name))
                e["ocrText"] = "\n".join(t for t, _, _ in lines)
                e["ocrConfidence"] = mean_confidence(lines)
            except Exception as ex:
                run.error(f"OCR failed on {name}: {ex}")
        e["codes"] = decode_codes(paths["images"] / name)

        if settings.vision and not tiny:
            hint = f"An image classifier says it is a {kind.replace('_', ' ')}." if kind else ""
            if e.get("signatureEvidence"):
                hint = ("It is probably a handwritten signature (" + "; ".join(e["signatureEvidence"])
                        + "). Do not try to read a name out of the handwriting.")
            try:
                v = ask_vision(image, hint)
            except Exception as ex:
                v = {"error": str(ex)}
                run.error(f"vision model failed on {name}: {ex} - is Ollama running and "
                          f"'{VISION_MODEL}' pulled?")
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


# ======================================================================
# ANALYSIS (text model)
# ======================================================================

def ask_llm_json(prompt, run):
    from ollama import chat
    try:
        r = chat(model=TEXT_MODEL, format="json", messages=[{"role": "user", "content": prompt}],
                 options={"temperature": LLM_TEMPERATURE, "num_ctx": LLM_CONTEXT_TOKENS,
                          "num_predict": LLM_ANSWER_TOKENS})
    except Exception as ex:
        run.error(f"LLM call failed ({TEXT_MODEL}): {ex} - is Ollama running?")
        return {"error": str(ex)}, 0, 0
    count_usage("analysis", r)
    tin, tout = getattr(r, "prompt_eval_count", 0) or 0, getattr(
        r, "eval_count", 0) or 0
    if tin + LLM_ANSWER_TOKENS > LLM_CONTEXT_TOKENS:
        run.warn(
            "prompt larger than planned, its end may be cut - lower CHARS_PER_TOKEN")   # ponytail: estimate, not the tokenizer
    data = parse_json_reply(r.message.content)
    if not isinstance(data, dict):
        data = {"error": "unexpected reply", "raw": str(data)}
    if "raw" in data:
        run.warn("the text model did not return valid JSON - reply skipped")
    return data, tin, tout


def group_pages(page_texts, max_tokens):
    parts, pages, current = [], [], ""
    for page, text in page_texts:
        tokens = token_estimate(text)
        if tokens > max_tokens:
            if current.strip():
                parts.append((pages, current))
                pages, current = [], ""
            max_chars = int(len(text) * max_tokens / tokens * 0.9)   # density varies inside a page
            parts += [([page], piece) for piece in split_text(text, max_chars)]
            continue
        if current and token_estimate(current) + tokens + 1 > max_tokens:
            parts.append((pages, current))
            pages, current = [], ""
        current += text + "\n\n"
        pages.append(page)
    if current.strip():
        parts.append((pages, current))
    return parts


def merge_facts(replies):
    merged, index = [], {}
    for data in replies:
        for item in (data.get("keyFacts") if isinstance(data, dict) else None) or []:
            if not isinstance(item, dict):
                continue
            field, value = str(item.get("field") or "").strip(), str(
                item.get("value") or "").strip()
            if not value:
                continue
            try:
                page = int(item.get("page") or 0) or None
            except (TypeError, ValueError):
                page = None
            key = (normalize_text(field), normalize_text(value))
            if key in index:
                if page and page not in index[key]["pages"]:
                    index[key]["pages"] = sorted(index[key]["pages"] + [page])
                continue
            index[key] = {"field": field, "value": value,
                          "pages": [page] if page else []}
            merged.append(index[key])
    return merged


def analyse(pages_md, entries, facts, settings, run):
    page_texts = [(n, llm_text(f"<!-- page {n} -->\n{md}"))
                  for n, md in sorted(pages_md.items())]
    full_text = "\n\n".join(t for _, t in page_texts)
    outline = "\n".join(ln for ln in full_text.splitlines()
                        if ln.startswith("#"))
    outline = fit_tokens(outline, MAX_PROMPT_TOKENS // 7)
    context = [f"{k}: {facts['properties'][k]}" for k in ("title", "author", "subject", "keywords")
               if facts["properties"].get(k)]
    context += [f"logo (page {e['page']}): {(e['ocrText'] or e['description'])[:200]}"
                for e in entries if e["status"] == "ok" and e["kind"] == "logo"
                and (e["ocrText"] or e["description"])]
    context += [
        f"bookmark: {'  ' * (o['level'] - 1)}{o['title']}" for o in facts["outline"]][:40]

    parts = group_pages(page_texts, MAX_PROMPT_TOKENS)
    replies, summaries, tin, tout = [], [], 0, 0
    if len(parts) > 1 and settings.full_analysis:
        for i, (pages, text) in enumerate(parts, 1):
            run.info(
                f"part {i}/{len(parts)} (pages {page_range(pages)}, {len(text):,} characters) ...")
            data, a, b = ask_llm_json(
                SECTION_PROMPT.replace("<<TEXT>>", text), run)
            replies.append(data)
            tin, tout = tin + a, tout + b
            summaries.append({"pages": page_range(pages), "summary": str(
                data.get("summary") or "").strip()})

    header = [f"DOCUMENT OUTLINE:\n{outline}"] if outline else []
    if context:
        header.append("PDF PROPERTIES / LOGOS / BOOKMARKS:\n" +
                      fit_tokens("\n".join(context), MAX_PROMPT_TOKENS // 10))
    if summaries:
        header.append("PART SUMMARIES (the whole document, in order):\n" + fit_tokens("\n".join(
            f"- pages {s['pages']}: {s['summary']}" for s in summaries if s["summary"]
        ), int(MAX_PROMPT_TOKENS * 0.35)))
    header = "\n\n".join(header) + "\n\nDOCUMENT TEXT (start):\n"
    sample = fit_tokens(header + full_text, MAX_PROMPT_TOKENS)
    analysis, a, b = ask_llm_json(
        ANALYSIS_PROMPT.replace("<<TEXT>>", sample), run)
    analysis["keyFacts"] = merge_facts(replies + [analysis])
    analysis["partSummaries"] = summaries
    return analysis, tin + a, tout + b


# ======================================================================
# ACCURACY CHECK
# ======================================================================

def alnum(text):
    return re.sub(r"[\W_]+", "", (text or "").lower())


def accuracy_report(pdf, pages_md, furniture_rects, wm, scan_report, tables, charts,
                    analysis, markdown, scanned, settings):
    """Per page: share of the PDF's own words (watermarks, headers and footers
    left out) found in document.md, next to the OCR confidence of scans. Per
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
        entry = {"page": n, "source": source, "words": total,
                 "retention": round(kept / total * 100, 2) if total else None}
        if scan:
            entry["ocrConfidence"] = scan.get("ocrConfidence")
        if total:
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


def process_pdf(pdf_path, run_dir, settings, models, label=""):
    run = Run(f"{label}{pdf_path.name}")
    paths = make_paths(run_dir, pdf_path)
    started = time.time()
    LLM_USAGE.clear()

    # ---------------- 1. PARSE ----------------
    with run.step("1/7 PARSE (scans cleaned + Docling)") as notes:
        with pymupdf.open(pdf_path) as original:
            if original.needs_pass:
                raise RuntimeError(
                    "the PDF is password protected - remove the password and run again")
            facts = pdf_facts(original, pdf_path, paths["attachments"], run)
        scanned = facts["scannedPages"]
        work_path, scan_report = prepare_scans(pdf_path, scanned, paths["out"] / "scans_cleaned.pdf",
                                               models, settings, run)
        do_ocr = settings.docling_ocr == "on" or (
            settings.docling_ocr == "auto" and bool(scanned))
        run.info(f"Docling OCR {'on' if do_ocr else 'off'}"
                 + (f" ({plural(len(scanned), 'scanned page')})" if scanned else " (every page has text)"))
        conversion = models.convert(work_path, do_ocr, run)
        status = getattr(conversion.status, "name", str(conversion.status))
        if status != "SUCCESS":
            run.warn(f"Docling status is {status} - some pages may be missing")
        doc = conversion.document
        notes.append(f"{plural(len(doc.pages), 'page')}"
                     + (f", {len(scan_report)} scanned pages cleaned" if scan_report else ""))

    with pymupdf.open(work_path) as pdf:
        # ---------------- 2. CLEAN TEXT ----------------
        with run.step("2/7 CLEAN TEXT (watermarks, headers/footers, split paragraphs, spacing)") as notes:
            wm = detect_watermarks(pdf)
            wm_removed = remove_watermarks(doc, wm)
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
            compounds, restore = hyphen_facts(pdf)
            changed = clean_docling_text(doc, restore)
            furniture, furniture_rects, moved = headers_and_footers(
                doc, len(doc.pages))
            joins = join_split_paragraphs(doc, compounds)
            fix_table_captions(doc, [i for i, _ in walk(doc) if isinstance(i, TableItem)])
            notes.append(f"{plural(len(wm.found), 'watermark')} ({wm_removed} removals), "
                         f"{moved} header/footer items moved out of the body, "
                         f"{plural(len(joins), 'split paragraph')} joined, {changed} items cleaned")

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
                pdf, doc, table_items, follows, wm, run, settings, scanned)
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
                            "alsoOnPages": t.get("alsoOnPages", []), "footnotes": t.get("footnotes", [])})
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
            for old, new in replacements:
                for n, md in pages_md.items():
                    if old and md.count(old) == 1:
                        pages_md[n] = md.replace(old, new)
                        break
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
            quality = accuracy_report(pdf, pages_md, furniture_rects, wm, scan_report, tables, charts,
                                      analysis, markdown, set(scanned), settings)
            save_json(paths["out"] / "analysis.json", analysis)
            notes.append(f"text retention {quality['textRetention']}%"
                         + (f", key facts found in text {quality['keyFactsFoundInText']}%"
                            if quality["keyFactsFoundInText"] is not None else "")
                         + f", {plural(len(quality['toCheck']), 'item')} to check")
            for c in quality["toCheck"]:
                run.warn(f"check {c['what']}: {c['why']}")

    result = {
        "documentId": facts["sha256"],
        "file": {k: facts[k] for k in ("fileName", "filePath", "fileSizeBytes", "sha256",
                                       "pageCount", "pageSizes", "scannedPages")},
        "pdfProperties": facts["properties"],
        "analysis": {k: v for k, v in analysis.items() if k not in ("keyFacts", "raw")},
        "keyFacts": analysis.get("keyFacts", []),
        "quality": quality,
        "tables": [{"tableNumber": i, "pages": page_range([t["page"], t["pageEnd"]]),
                    "caption": t["caption"], "columns": t["columns"], "rows": len(t["rows"]),
                    "source": t["source"], "method": t["method"], "layout": t["layout"]["layout"],
                    "headerRows": t["layout"]["headerRows"],
                    **({"fields": t["layout"]["fields"]} if t["layout"].get("fields") else {}),
                    "confidence": t["confidence"], "flags": t["flags"],
                    "llm": {k: v for k, v in t["llm"].items() if k in ("status", "askedBecause", "reasons", "changed")},
                    "alsoOnPages": t.get("alsoOnPages", []),
                    "csv": f"tables/table_{i}.csv", "json": f"tables/table_{i}.json"}
                   for i, t in enumerate(tables, 1)],
        "charts": [{"chartNumber": i, "page": e["page"], "title": e["title"], "chartType": c["chartType"],
                    "image": e["file"], "estimated": c["estimated"],
                    "csv": f"charts/chart_{i}.csv", "json": f"charts/chart_{i}.json"}
                   for i, (e, c) in enumerate(charts, 1)],
        "images": [{k: v for k, v in e.items() if k != "chart"} for e in entries],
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
            "models": {"text": TEXT_MODEL if settings.llm else None,
                       "vision": VISION_MODEL if settings.vision else None,
                       "pictureClassifier": models.classifier_ok,
                       "tableStructure": TABLE_LLM_MODEL if settings.table_llm != "off" else None,
                       "ocr": None if models.ocr_unavailable else "PaddleOCR"},
        },
    }
    save_json(paths["out"] / "document.json", result)

    log(f"{SEP}\n RESULT: {pdf_path.name}")
    log(f"   type          {analysis.get('documentType') or '-'}")
    log(
        f"   found         {len(tables)} tables, {len(charts)} charts, {counts['ok']} images, "
        f"{plural(len(signatures), 'signature')}")
    log(f"   text kept     {quality['textRetention'] if quality['textRetention'] is not None else '-'}%")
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
                    help=f"PDF files and/or folders (default: {INPUT_FOLDER})")
    ap.add_argument("-r", "--recursive", action="store_true",
                    help="also search sub-folders")
    ap.add_argument("--lang", default=DEFAULT_LANGUAGE,
                    help="OCR language code, e.g. en, de, fr")
    ap.add_argument("--docling-ocr", choices=["auto", "on", "off"], default=DOCLING_OCR,
                    help="Docling page OCR: auto = only for PDFs with scanned pages")
    ap.add_argument("--scan-ocr", choices=["paddle", "docling"], default="paddle",
                    help="scanned pages: paddle = cleaned + PaddleOCR text layer (default), "
                         "docling = cleaned, then Docling's OCR")
    ap.add_argument("--no-scan-cleanup", action="store_true",
                    help="give scans to Docling as they are")
    ap.add_argument("--no-ocr", action="store_true",
                    help="no PaddleOCR on pictures")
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
    if not args.inputs and not INPUT_FOLDER.exists():
        sys.exit(
            f"No input given. Pass PDF files or folders, or put PDFs in '{INPUT_FOLDER}'.")
    pdfs = find_pdfs(args.inputs or [INPUT_FOLDER], args.recursive)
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