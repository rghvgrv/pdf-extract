"""Text helpers: character fixes, normalising, word recall, token estimate."""
import hashlib
import html
import json
import re
from collections import Counter
from pathlib import Path

import pymupdf

from pdf_extract.config import CHARS_PER_TOKEN


# ======================================================================
# TEXT HELPERS
# ======================================================================

# Characters that break search and comparison: ligatures, invisible
# characters, odd spaces, Word's private-use bullets.
CHAR_FIXES = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
              "\ufb05": "st", "\ufb06": "st", "\u00ad": "-", "\u200b": "", "\u200c": "",
              "\u200d": "", "\u2060": "", "\ufeff": "", "\u00a0": " ", "\u2007": " ",
              "\u2009": " ", "\u202f": " ", "\u3000": " ", "\uf0b7": "•", "\uf0a7": "▪",
              "\uf0d8": "➢", "\uf076": "❖", "\uf0fc": "✓",
              "\uf0fb": "✗", "\uf0fd": "☒", "\uf0fe": "☑"}  # Wingdings ballot marks
MATH_FONT_RE = re.compile(r"Ma?thSy|MathSymbol|CMSY", re.I)
UNIT_END_RE = re.compile(r"(?:^|[/(·\s])(?:[kcmdnµμ]?m|ft|in|s|sec)$")
# (a character with no letter, NUL for one, is nothing to read, and a CSV file cannot hold it)
CHAR_FIXES.update({chr(c): "" for c in (*range(9), 11, 12, *range(14, 32), 127)})
CHAR_FIX_RE = re.compile("|".join(map(re.escape, CHAR_FIXES)))
# 4+ single letters separated by single spaces: "R E P O R T"
LETTER_SPACED_RE = re.compile(r"(?<!\S)(?:[^\W\d_] ){3,}[^\W\d_](?!\S)")


# a word cut at a line end and joined with a space: "docu\u00ad ment"
SOFT_BREAK_RE = re.compile(r"(?<=[^\W\d_])\u00ad[ \u00a0]+(?=[^\W\d_])")


def fix_chars(text):
    """Odd characters replaced. A soft hyphen in a PDF is a printed one (some fonts give every
    hyphen that code: "M\u00ad112", "\u00ad500.00"), so it stays as "-", except where it cut a word."""
    text = SOFT_BREAK_RE.sub("", text) if text else text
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
