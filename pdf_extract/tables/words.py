"""Layer 3: words with position and style."""
import re
from dataclasses import dataclass

import pymupdf

from pdf_extract.config import TABLE_FAINT_CONTRAST, TABLE_PHRASE_GAP
from pdf_extract.text import MATH_FONT_RE, UNIT_END_RE, fix_chars, rawdict
from pdf_extract.watermarks import _char_key
from pdf_extract.tables.lines import BOLD_FONT_RE, _centre_in


# ----------------------------------------------------------------------
# Layer 3: words with position and style
# ----------------------------------------------------------------------

MARK_RE = re.compile("[☐☑☒]|____")


@dataclass
class TWord:
    text: str
    rect: object            # pymupdf.Rect
    size: float
    bold: bool


def _lum(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def table_words(page, box, wm=None, fills=None, boxes=()):
    """Every word whose centre lies in box: text, position, font size, bold.
    Left out: watermark letters, rotated text, and faint text - text barely
    darker or lighter than what is under it (a slogan or logo text behind the
    table); white text on a dark header stays. boxes: the page's checkboxes
    (check_boxes), each a word of its own: ☑ or ☐."""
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
            b = base[0].rect            # on the line of the word it is raised beside
            w.rect = pymupdf.Rect(w.rect.x0, b.y0, w.rect.x1, b.y1)
    if boxes:                       # what is typed in a box is its tick
        words = [w for w in words if not any(_centre_in(w.rect, r) for r, _ in boxes)]
        words += [TWord(t, r, r.height, False) for r, t in boxes if _centre_in(r, box)]
    return [w for w in words if w.text]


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
            if MARK_RE.search(p.text + w.text):         # a checkbox or a blank is a word of its own
                merged.append(w)
            elif gap < 0.08 * max(p.size, 1) or (p.text in ("−", "-", "+", "±") and w.text[:1].isdigit()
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
