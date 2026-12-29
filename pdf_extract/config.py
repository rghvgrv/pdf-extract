"""Every tunable value in one place, and the per-run Settings."""
import re
from dataclasses import dataclass, field
from pathlib import Path

from docling_core.types.doc import DocItemLabel


# ======================================================================
# CONFIG - every tunable value in one place
# ======================================================================

# default input / output: next to this script, so the project runs from any folder or machine
HERE = Path(__file__).resolve().parent.parent
INPUT_FOLDER = HERE / "Doc"
# one PDF to run when no path is given on the command line; None = every PDF in INPUT_FOLDER.
# Paste the full path between the quotes; keep the r in front (backslashes stay as typed).
INPUT_PDF = r"D:\PythonProjects\PDF_Extract\Doc\table_structures_test.pdf"
OUTPUT_ROOT = HERE / "output"
# OCR language code: en, de, fr, es, it...
DEFAULT_LANGUAGE = "en"
# oneDNN (MKL-DNN) CPU acceleration in PaddleOCR. Off: PaddlePaddle 3.x with the new
# PIR executor fails on it ("ConvertPirAttribute2RuntimeAttribute not support").
# Slower on CPU but correct; turn on only with a Paddle build where it works.
PADDLE_ONEDNN = False
# PP-OCRv6 small, run by RapidOCR on PyTorch, reads Latin-script languages, Chinese and Japanese:
# 14-18 s a page on CPU, where PaddlePaddle without oneDNN took minutes. Other scripts: PaddleOCR.
# Our language code -> PaddleOCR's.
OTHER_SCRIPTS = {code: code for code in "ru uk be bg mk mn kk ky tg tt ar fa ur ug ps sd korean el th hi mr ne sa ta te ka".split()} | {
    "ko": "korean", "sr": "rs_cyrillic", "cyrillic": "ru", "arabic": "ar", "devanagari": "hi"}

# ---- Ollama models ----
TEXT_MODEL = "qwen2.5:7b"
VISION_MODEL = "qwen2.5vl:7b"
# Ollama's default (2-4k) silently cuts prompts
LLM_CONTEXT_TOKENS = 8192
LLM_ANSWER_TOKENS = 1500
VISION_ANSWER_TOKENS = 2000       # chart data can be long
LLM_TEMPERATURE = 0               # same input -> same output
# answers of the analysis and picture calls, kept by model + prompt + picture + options:
# a re-run asks nothing again (table-layout answers: TABLE_LLM_CACHE). Delete it to ask afresh.
LLM_CACHE = OUTPUT_ROOT / ".llm_cache"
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
SCAN_BANNER_SHARE = 0.6           # background darker than this share of the paper = a dark banner, not flattened
SCAN_DENOISE = True               # strength is set per page from its measured noise
SCAN_JPEG_QUALITY = 90            # cleaned page images in scans_cleaned.pdf
SCAN_MIN_LINE_CONFIDENCE = 0.5    # OCR lines below this are left out (noise)
SCAN_DROPPED_SHARE = 0.1          # this share of a page's OCR characters left out -> "check this page"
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
DIAGRAM_KINDS = {"flow_chart", "engineering_drawing", "electrical_diagram", "cad_drawing"}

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
TABLE_LLM_PROMPT_VERSION = "4"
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
    # Ollama models; read from TEXT_MODEL / VISION_MODEL when the Settings is built
    text_model: str = field(default_factory=lambda: TEXT_MODEL)
    vision_model: str = field(default_factory=lambda: VISION_MODEL)
