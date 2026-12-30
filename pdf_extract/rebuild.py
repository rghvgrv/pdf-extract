"""Rebuild the PDF from what was extracted (text items, tables and field lists, pictures) and
compare each page with the original: words missing, extra or moved, a score per page, and a
picture of where the ink differs. Reads only the run folder, so an older run can be rebuilt too."""
import json
import re
from pathlib import Path

import numpy as np
import pymupdf

from pdf_extract.geometry import item_rect, walk
from pdf_extract.text import fix_chars
from pdf_extract.watermarks import detect_watermarks

LINE_PT = 10           # a word in place: on the same line as in the original (this far up or down)...
ACROSS_PT = 60         # ...and this far across at most (cells align their text left, right or centred)
DIFF_ZOOM = 1.5        # render scale of the difference pictures
INK = 200              # grey level below which a pixel is ink
LIST_MAX = 50          # words listed per page and kind
FIELD_RE = re.compile(r"RECOVEREDTABLE\d+X")     # placeholders put in the document for recovered tables
# The built-in Helvetica has only Latin-1 (no ₹, € or ≥): text it cannot draw uses the first of
# these system fonts that exists.
UNICODE_FONTS = [r"C:\Windows\Fonts\arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/Library/Fonts/Arial Unicode.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"]
UNI = next(({"fontname": "uni", "fontfile": f} for f in UNICODE_FONTS if Path(f).is_file()), {"fontname": "helv"})


def _font(text):
    return {"fontname": "helv"} if all(ord(c) < 256 for c in text) else UNI


def text_items(doc, pdf):
    """[{page, bbox, size, label, text}] of every text item with a position (body and page
    furniture; text drawn on a picture stays with the picture). size: the median font size of
    the PDF spans in the box, None on a scan."""
    from docling_core.types.doc import ContentLayer, TextItem
    spans = {}

    def sizes(n):
        if n not in spans:
            spans[n] = [(pymupdf.Rect(s["bbox"]), s["size"]) for b in pdf[n - 1].get_text("dict")["blocks"]
                        for ln in b.get("lines", []) for s in ln["spans"] if s["text"].strip()]
        return spans[n]
    out = []
    for item, _ in walk(doc, traverse_pictures=False, layers={ContentLayer.BODY, ContentLayer.FURNITURE}):
        text = (getattr(item, "text", "") or "").strip()
        if not isinstance(item, TextItem) or not text or FIELD_RE.fullmatch(text):
            continue
        for k in range(len(item.prov)):
            n, r = item_rect(item, doc, k)
            if r is None or not 1 <= n <= len(pdf):
                continue
            inside = sorted(s for rr, s in sizes(n) if r.contains((rr.tl + rr.br) / 2))
            out.append({"page": n, "bbox": [round(v, 1) for v in r], "size": inside[len(inside) // 2] if inside else None,
                        "label": str(item.label.value), "text": text, **({"part": k} if len(item.prov) > 1 else {})})
    return out


def _fit(page, rect, text, size):
    """Text in the box at its size, smaller until it fits (never invisible)."""
    size = size or max(4.0, min(12.0, rect.height * 0.8))
    font = _font(text)
    while size > 2:
        # a text box is as tight as its glyphs: room below for line spacing; a little more width
        # only when the text does not fit as wide as the original (another font)
        for wider in (0, 0.25):
            room = pymupdf.Rect(rect.x0, rect.y0, min(page.rect.x1 - 2, max(rect.x1, rect.x1 + wider * rect.width)),
                                rect.y1 + size)
            # (no room: the box of a damaged page can lie past the page's edge)
            if not room.is_empty and page.insert_textbox(room, text, fontsize=size, **font) >= 0:
                return
        size *= 0.85
    page.insert_text((rect.x0, rect.y1 - 1), text, fontsize=2, **font)


def _split(text, parts):
    """A paragraph laid over several boxes: its words shared out by box area."""
    words, areas = text.split(), [max(r.get_area(), 1) for r in parts]
    out, start = [], 0
    for k, a in enumerate(areas):
        end = len(words) if k == len(areas) - 1 else start + round(len(words) * a / sum(areas))
        out.append(" ".join(words[start:end]))
        start = end
    return out


def rebuild_pdf(src, out_dir):
    """rebuilt.pdf in out_dir, from document.json and the files next to it."""
    out_dir = Path(out_dir)
    doc = json.loads((out_dir / "document.json").read_text(encoding="utf-8"))
    new = pymupdf.open()
    with pymupdf.open(src) as pdf:
        for p in pdf:
            new.new_page(width=p.rect.width, height=p.rect.height)
    pages = len(new)

    def page(n):
        return new[n - 1] if 1 <= n <= pages else None
    texts = doc.get("texts", [])
    k = 0
    while k < len(texts):                   # a paragraph over several boxes comes as parts 0, 1, ...
        n = 1
        while texts[k].get("part") == 0 and k + n < len(texts) and texts[k + n].get("part") == n:
            n += 1
        boxes = texts[k:k + n]
        chunks = _split(boxes[0]["text"], [pymupdf.Rect(t["bbox"]) for t in boxes]) if n > 1 else [boxes[0]["text"]]
        for t, chunk in zip(boxes, chunks):
            if page(t["page"]) is not None and chunk:
                _fit(page(t["page"]), pymupdf.Rect(t["bbox"]), chunk, t["size"])
        k += n
    col_x = doc.get("tableColumnX") or []
    for i, t in enumerate(doc.get("tables", [])):
        data = json.loads((out_dir / t["json"]).read_text(encoding="utf-8"))
        rows = [list(r.values()) for r in data["data"]]
        generic = all(re.fullmatch(r"Column \d+", c) for c in data["columns"])
        grouped = data["columns"][:1] == ["Group"]
        cols = data["columns"][1:] if grouped else data["columns"]
        head = [] if data.get("layout") == "key-value" or generic else [cols]
        for k, part in enumerate(t.get("parts") or []):
            pg, box = page(part["page"]), part.get("bbox")
            if pg is None or not box:
                continue
            body = rows[part["rowStart"]:part["rowStart"] + part["rowCount"]]
            if grouped:                     # as printed: a heading row where the group changes
                out, last = [], None
                for row in body:
                    if row[0] and row[0] != last:
                        out.append([row[0]])
                    last = row[0]
                    out.append(row[1:])
                body = out
            body = (head if k == 0 else []) + body
            xs_known = col_x[i] if i < len(col_x) else []
            if data.get("layout") == "key-value" and len(xs_known) >= 4 and len(xs_known) % 2 == 0:
                per = len(xs_known) // 2          # a form's pairs side by side, as printed
                body = [sum(body[j:j + per], []) for j in range(0, len(body), per)]
            if not body:
                continue
            box = pymupdf.Rect(box)
            n_cols = max(len(r) for r in body)
            xs = col_x[i] if i < len(col_x) and len(col_x[i]) == n_cols else \
                [box.x0 + j * box.width / n_cols for j in range(n_cols)]      # equal columns when unknown
            xs = [max(box.x0, min(x, box.x1)) for x in xs] + [box.x1]
            h = box.height / len(body)
            pg.draw_rect(box, width=0.5)
            for r, row in enumerate(body):
                for j, value in enumerate(row):
                    right = xs[-1] if len(row) == 1 else xs[j + 1]          # a heading row spans the table
                    cell = pymupdf.Rect(xs[j], box.y0 + r * h, right, box.y0 + (r + 1) * h)
                    pg.draw_rect(cell, width=0.3)
                    if str(value).strip():
                        _fit(pg, cell + (1, 0.5, -1, 0), str(value), min(9.0, h * 0.75))
    for im in doc.get("images", []):
        f = out_dir / (im.get("file") or "")
        if im.get("status") == "ok" and im.get("bbox") and f.is_file() and page(im["page"]) is not None:
            try:
                page(im["page"]).insert_image(pymupdf.Rect(im["bbox"]), filename=str(f), keep_proportion=False)
            except Exception:
                pass                                # an image format PyMuPDF can't place
    new.subset_fonts()                      # keep only the glyphs used, not the whole font file
    new.save(out_dir / "rebuilt.pdf", garbage=3, deflate=True)
    new.close()
    return out_dir / "rebuilt.pdf"


def _words(page, skip=()):
    """(word, x, y) of the page's words; words on watermark letters (skip: their boxes) left out."""
    out = []
    for x0, y0, x1, y1, w, *_ in page.get_text("words"):
        w = re.sub(r"^\W+|\W+$", "", fix_chars(w)).lower()
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if w and not any(r.x0 - 1 <= cx <= r.x1 + 1 and r.y0 - 1 <= cy <= r.y1 + 1 for r in skip):
            out.append((w, (x0 + x1) / 2, (y0 + y1) / 2))
    return out


def word_diff(a, b):
    """Words of the original page (a) against the rebuilt one (b): in place, moved, missing, extra."""
    pool = {}
    for k, (w, x, y) in enumerate(b):
        pool.setdefault(w, []).append(k)
    used, in_place, moved, missing = set(), 0, [], []
    for w, x, y in a:
        cands = [k for k in pool.get(w, []) if k not in used]
        if not cands:
            missing.append(w)
            continue
        k = min(cands, key=lambda k: abs(b[k][1] - x) + 4 * abs(b[k][2] - y))      # the same line first
        used.add(k)
        if abs(b[k][2] - y) <= LINE_PT and abs(b[k][1] - x) <= ACROSS_PT:
            in_place += 1
        else:
            moved.append(w)
    extra = [b[k][0] for k in range(len(b)) if k not in used]
    return in_place, moved, missing, extra


def _grey(page):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(DIFF_ZOOM, DIFF_ZOOM), colorspace=pymupdf.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]


def _near(ink, r=2):
    """Ink grown by r pixels: small shifts between two renderings are not differences."""
    ink = np.pad(ink, r)            # an empty border: np.roll would carry ink over to the opposite edge
    out = ink.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            out |= np.roll(np.roll(ink, dy, 0), dx, 1)
    return out[r:-r, r:-r]


def ink_diff(pa, pb, path):
    """A picture of both pages: the original faint, red where only the original has ink,
    blue where only the rebuilt page has; returns the share of ink both have."""
    a, b = _grey(pa), _grey(pb)
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    a, b = a[:h, :w], b[:h, :w]
    ia, ib = a < INK, b < INK
    only_a, only_b = ia & ~_near(ib), ib & ~_near(ia)
    rgb = np.repeat((255 - (255 - a.astype(np.int16)) // 4).astype(np.uint8)[:, :, None], 3, axis=2)
    rgb[only_a] = (220, 38, 38)
    rgb[only_b] = (37, 99, 235)
    pymupdf.Pixmap(pymupdf.csRGB, w, h, np.ascontiguousarray(rgb).tobytes(), False).save(path)
    union = int((ia | ib).sum())
    return round(100 * (union - int(only_a.sum()) - int(only_b.sum())) / union, 1) if union else 100.0


def compare(src, out_dir, wm=None):
    """rebuild.json and rebuild/page_N.png in out_dir: per page, the word score (words of the
    original found in place on the rebuilt page; watermark words left out), moved, missing and
    extra words, and the ink match. wm: the watermarks of src when already detected."""
    out_dir = Path(out_dir)
    (out_dir / "rebuild").mkdir(exist_ok=True)
    pages = []
    with pymupdf.open(src) as pa, pymupdf.open(out_dir / "rebuilt.pdf") as pb:
        wm = wm or detect_watermarks(pa)      # the extraction leaves watermarks out on purpose
        for n in range(1, len(pa) + 1):
            a, b = _words(pa[n - 1], [r for r, _ in wm.chars.get(n, [])]), _words(pb[n - 1])
            in_place, moved, missing, extra = word_diff(a, b)
            png = f"rebuild/page_{n}.png"
            ink = ink_diff(pa[n - 1], pb[n - 1], out_dir / png)
            pages.append({"page": n, "score": round(100 * in_place / len(a), 1) if a else None,
                          "words": len(a), "inPlace": in_place, "moved": len(moved), "missing": len(missing),
                          "extra": len(extra), "inkMatch": ink, "diff": png,
                          "movedWords": moved[:LIST_MAX], "missingWords": missing[:LIST_MAX],
                          "extraWords": extra[:LIST_MAX]})
    words = sum(p["words"] for p in pages)
    report = {"score": round(100 * sum(p["inPlace"] for p in pages) / words, 1) if words else None,
              "linePt": LINE_PT, "acrossPt": ACROSS_PT, "pages": pages}
    (out_dir / "rebuild.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def rebuild_and_compare(src, out_dir, wm=None):
    rebuild_pdf(src, out_dir)
    return compare(src, out_dir, wm)


if __name__ == "__main__":                      # rebuild an earlier run: rebuild.py <pdf> <run output folder>
    import sys
    r = rebuild_and_compare(sys.argv[1], sys.argv[2])
    print(f"score {r['score']} %: " + ", ".join(f"p{p['page']} {p['score']}" for p in r["pages"]))
