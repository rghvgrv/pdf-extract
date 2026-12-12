"""Signatures - found by where they are, not by how big the picture is."""
import io
import re

import pymupdf

from pdf_extract.config import (PAGE_BAND_SHARE, SIGNATURE_LABEL_DISTANCE, SIGNATURE_LABEL_RE, SIGNATURE_MAX_HEIGHT,
    SIGNATURE_RENDER_MAX_DPI, SIGNATURE_RENDER_MIN_PX, SIGNER_FIELD_RE, SIGNER_KEYS,
    SIGNER_SEARCH_BELOW)
from pdf_extract.text import fix_chars
from pdf_extract.geometry import overlap_share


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
