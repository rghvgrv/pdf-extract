"""Text watermarks: detection and removal."""
import math
import re
from collections import Counter

import pymupdf
from docling_core.types.doc import ContentLayer, TableItem, TextItem

from pdf_extract.config import (PAGE_BAND_SHARE, PUNCT, WATERMARK_LIGHT_LUMINANCE, WATERMARK_MAX_CHARS, WATERMARK_MAX_OPACITY,
    WATERMARK_MIN_ANGLE, WATERMARK_REPEAT_SHARE, WATERMARK_SIZE_RATIO, WATERMARK_WORDS_RE)
from pdf_extract.text import fix_chars, normalize_text, rawdict, tokenize
from pdf_extract.geometry import item_rect, overlap_share, walk


# ======================================================================
# WATERMARKS
# ======================================================================

class Watermarks:
    """Text watermarks of one PDF: the exact box of each watermark word."""

    def __init__(self):
        self.words = {}      # page -> [(Rect, word)]
        self.chars = {}      # page -> [(Rect, character)]
        self.found = []      # [{text, pages, signals}]
        self.doubtful = []   # [(page, text)]: faint watermark words left in the text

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
    tiles, by_band = Counter(), {}         # by_band: (page, 20 pt band) -> spans, for dense pages

    def bands(page_no, rect):
        return [(page_no, b) for b in range(int(rect[1] // 20), int(rect[3] // 20) + 1)]

    for page_no, height, d, span, text, chars in spans:
        tiles[(page_no, frozenset(tokenize(text)))] += 1
        for band in bands(page_no, span["bbox"]):
            by_band.setdefault(band, []).append((span["bbox"], normalize_text(text)))

    def overlaps_text(page_no, rect, text):
        t = normalize_text(text)
        x0, y0, x1, y1 = rect
        return any(a < x1 and x0 < c and b < y1 and y0 < d and o != t and overlap_share(rect, (a, b, c, d)) >= 0.3
                   for band in bands(page_no, rect) for (a, b, c, d), o in by_band.get(band, []))

    candidates, places = [], {}
    for page_no, height, d, span, text, chars in spans:
        if not re.search(r"[^\W\d_]", text):
            continue
        words = tokenize(text)
        # a long line is a watermark only as a phrase tiled over and over
        # ("Do Not Pay - Sample Do Not Pay - Sample ...")
        phrase = len(words) >= 6 and len(set(words)) <= 0.4 * len(words)
        if len(text) > WATERMARK_MAX_CHARS and not phrase:
            continue
        rect = pymupdf.Rect(span["bbox"])
        angle = abs(math.degrees(math.atan2(d[1], d[0]))) % 180
        alpha = span.get("alpha")
        seen = alpha != 0           # invisible = the OCR layer of a scan: says nothing about how the text looks
        lum = _luminance(span.get("color", 0) or 0)
        s = {"rotated": seen and WATERMARK_MIN_ANGLE <= angle <= 180 - WATERMARK_MIN_ANGLE,
             "large": bool(body) and span["size"] >= body * WATERMARK_SIZE_RATIO,
             "faint": seen and (WATERMARK_LIGHT_LUMINANCE <= lum < 0.97
                                or (alpha is not None and alpha / 255 <= WATERMARK_MAX_OPACITY)),
             "known word": bool(WATERMARK_WORDS_RE.search(text)),
             "in margin band": rect.y1 <= height * PAGE_BAND_SHARE or rect.y0 >= height * (1 - PAGE_BAND_SHARE),
             "tiled": tiles[(page_no, frozenset(tokenize(text)))] >= 3}
        s["tiled"] = s["tiled"] or (phrase and s["known word"])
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
            (s["faint"] and (s["tiled"] or s["on other text"] or (s["known word"] and s["repeated"])))
        if is_wm:
            confirmed.add(normalize_text(text))
        marked.append((is_wm, page_no, text, rect, s, chars))
    found, doubtful = {}, {}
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
        elif s["faint"] and s["known word"]:        # a grey PAID badge looks the same: kept, to check
            doubtful.setdefault((page_no, normalize_text(text)), text)      # once a page
    wm.doubtful = [(n, text) for (n, _), text in doubtful.items()]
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


def letters_in(wm, page_no, rect):
    """How often each watermark letter lies in rect. A big rotated watermark's box covers
    half the page: only its letters tell what it is printed on."""
    x0, y0, x1, y1 = rect
    return Counter(c for r, c in wm.chars.get(page_no, [])
                   if x0 <= (r.x0 + r.x1) / 2 <= x1 and y0 <= (r.y0 + r.y1) / 2 <= y1)


def made_of(text, letters):
    """Every letter of text is one of these watermark letters."""
    return not Counter(re.sub(r"[\W\d_]", "", text)) - letters


def trim_residue(text, near_words, letters=None):
    """What a removed tiled watermark leaves at the start or end of an item: its dashes
    and the letters of a word cut at the line end ("- - - - - Samp PART C" -> "PART C").
    letters: the watermark letters on this item (letters_in); a word of other letters stays."""
    def residue(token):
        w = token.strip(PUNCT + "-\u2013\u2014")
        # ponytail: a real first / last word that is the start or end of a watermark word
        # ("No" before "Not") would go too; only items lying on watermark words get here
        # a whole watermark word is strip_words' job: it keeps a real "Pay" once the page's count is used up
        return not w or ((letters is None or made_of(w, letters))
                         and any(m != w and (m.startswith(w) or m.endswith(w)) for m in near_words))
    tokens = text.split()
    while tokens and residue(tokens[0]):
        tokens.pop(0)
    while tokens and residue(tokens[-1]):
        tokens.pop()
    return " ".join(tokens)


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
                        on_cell = letters_in(wm, page_no, cr)
                        eligible = Counter(
                            w for r, w in near if r.intersects(cr) and made_of(w, on_cell))
                    cell.text, k = strip_words(cell.text, budget, eligible)
                    removed += k
                continue
            on_item = letters_in(wm, page_no, item_rect(item, doc)[1])
            new, k = strip_words(
                item.text, budget, Counter(w for _, w in near if made_of(w, on_item)))
            trimmed = trim_residue(new, {w for _, w in near}, on_item)
            k += trimmed != new
            new = trimmed
            letters = re.sub(r"[\W\d_]", "", item.text or "")
            # rotated text sometimes comes out letter by letter ("C", "ON")
            fragment = 0 < len(letters) <= 3 and made_of(letters, on_item)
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
