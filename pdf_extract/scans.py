"""Scanned pages: clean the image, OCR it into an invisible text layer."""
import unicodedata

import pymupdf

from pdf_extract.config import (SCAN_BANNER_SHARE, SCAN_DENOISE, SCAN_DPI, SCAN_DROPPED_SHARE,
    SCAN_JPEG_QUALITY, SCAN_LOW_CONFIDENCE, SCAN_MAX_SKEW, SCAN_MIN_LINE_CONFIDENCE, SCAN_ROTATION_RETRY,
    SCAN_SKEW_WORK_WIDTH, SCAN_UNEVEN_BACKGROUND)
from pdf_extract.runlog import plural
from pdf_extract.text import fix_chars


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
        # a far darker area is a banner when what stands out in it is lighter (light text on a dark
        # ground): left as it is, or the text is eaten. Dark text on dark paper is a shadow: flattened
        top = np.percentile(paper, 95)
        n, areas = cv2.connectedComponents((paper < SCAN_BANNER_SHARE * top).astype(np.uint8))
        for k in range(1, n):
            inside = (areas == k).astype(np.float32)
            around = cv2.GaussianBlur(small * inside, (0, 0), 8) / np.maximum(cv2.GaussianBlur(inside, (0, 0), 8), 1e-3)
            if np.cbrt(np.mean((small - around)[areas == k] ** 3)) > 5:     # its detail is lighter (skewness)
                paper[areas == k] = top
        paper = cv2.resize(
            paper, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_LINEAR)
        gray = cv2.normalize(255 - cv2.subtract(paper, gray),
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
    """[(text, confidence, (x0, y0, x1, y1))] from RapidOCR or PaddleOCR (3.x or 2.x).
    image: a file path or a numpy array (greyscale or BGR)."""
    import numpy as np
    if hasattr(ocr, "read_lines"):                                            # PaddleOCR, in its own process
        return ocr.read_lines(image)
    if not isinstance(image, str):
        import cv2
        if image.ndim == 2:
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    lines = []

    def box(poly):
        pts = np.array(poly, dtype=float).reshape(-1, 2)
        return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())

    if hasattr(ocr, "text_rec"):                                         # RapidOCR
        # without its turned-line check, which would hide that a page is upside down
        res = ocr(image, use_cls=False)
        for text, score, poly in zip(res.txts or (), res.scores or (), res.boxes if res.boxes is not None else ()):
            if text.strip():
                lines.append((fix_chars(text), float(score), box(poly)))
    elif hasattr(ocr, "predict"):                                        # 3.x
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


def is_vertical(line):
    """The line's box is upright: text turned by 90 degrees."""
    text, _, (x0, y0, x1, y1) = line
    return len(text) > 2 and y1 - y0 > 1.5 * (x1 - x0)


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
        scores[k] = sum(ln[1] * len(ln[0]) for ln in lines if not is_vertical(ln))
    best = max(scores, key=scores.get)
    return best if best and scores[best] > 1.2 * scores[0] else 0


OTHER_SCRIPT = ("hardly any text could be read: if it is Russian, Arabic, Korean, Hindi or another script, "
                "run it again with its language (--lang ru, ar, ko, hi...)")


def lay_text(page, font, text, r, vertical):
    """A line of invisible text over the box r. Is there anything to lay?"""
    # vertical text is laid in turned, bottom to top (the box does not tell which way it runs)
    thick, long = (r.width, r.height) if vertical else (r.height, r.width)
    size = max(1.0, thick * 0.8)
    width = font.text_length(text, fontsize=size)
    if width <= 0:
        return False
    origin = pymupdf.Point(r.x1 if vertical else r.x0, r.y1) - \
        (pymupdf.Point(thick * 0.2, 0) if vertical else pymupdf.Point(0, thick * 0.2))
    stretch = pymupdf.Matrix(1, long / width) if vertical else pymupdf.Matrix(long / width, 1)
    if vertical or all(font.has_glyph(ord(c)) for c in text if not c.isspace()):
        page.insert_font(fontname="ocrtext", fontbuffer=font.buffer)
        page.insert_text(origin, text, fontsize=size, fontname="ocrtext", render_mode=3,
                         rotate=90 if vertical else 0, morph=(origin, stretch))
    else:                       # letters the font does not have (Arabic, Hindi, Thai...): a writer takes them from others
        writer = pymupdf.TextWriter(page.rect)
        writer.append(origin, text, font=font, fontsize=size,
                      right_to_left=any(unicodedata.bidirectional(c) in ("R", "AL") for c in text))
        writer.write_text(page, render_mode=3, morph=(origin, stretch))
    return True


def clean_page(page, out, ocr, font, run):
    """One scanned page cleaned and added to `out` with its OCR text layer. Returns its report entry."""
    import cv2
    import numpy as np
    n = page.number + 1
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
            if conf is None or conf < SCAN_ROTATION_RETRY or len(lines) < 3 or \
                    sum(map(is_vertical, lines)) > 0.5 * len(lines):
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
        sx, sy = w / image.shape[1], h / image.shape[0]
        kept, dropped, unread = 0, [], 0
        for i, (text, score, (x0, y0, x1, y1)) in enumerate(lines):
            r = pymupdf.Rect(x0 * sx, y0 * sy, x1 * sx, y1 * sy)
            vertical = r.height > 1.5 * r.width and len(text) > 2
            if vertical and score < SCAN_LOW_CONFIDENCE:
                # PaddleOCR reads text running bottom to top upside down: once more, turned the other way
                crop = image[max(0, int(y0)):max(0, int(y1) + 1), max(0, int(x0)):max(0, int(x1) + 1)]
                try:
                    again = ocr_lines(ocr, np.ascontiguousarray(np.rot90(crop, -1))) if crop.size else []
                except Exception as ex:         # one line must not cost the page
                    run.warn(f"page {n}: a line of vertical text could not be read again: {ex}")
                    again = []
                if (mean_confidence(again) or 0) > score:
                    text, score = " ".join(t for t, _, _ in again), mean_confidence(again)
                    lines[i] = (text, score, (x0, y0, x1, y1))      # the counts below are of what is used
                if score < SCAN_LOW_CONFIDENCE:
                    unread += 1                 # likely misread: left to Docling's OCR
                    continue
            if score < SCAN_MIN_LINE_CONFIDENCE:
                dropped.append(text)
                continue
            kept += lay_text(new, font, text, r, vertical)
        low = sum(1 for _, s, _ in lines if s < SCAN_LOW_CONFIDENCE)
        entry.update(ocrLines=len(lines), ocrLinesKept=kept, lowConfidenceLines=low, droppedLines=len(dropped),
                     ocrConfidence=mean_confidence(lines))
        share = sum(map(len, dropped)) / sum(len(t) for t, _, _ in lines)
        if share >= SCAN_DROPPED_SHARE:
            entry["toCheck"] = [f"{plural(len(dropped), 'unreadable OCR line')} left out "
                                f"({share:.0%} of the text read)"]
        # letters the OCR does not know come out as dots and blanks, with a high score: far fewer
        # letters than the boxes have room for
        level = [(t, x1 - x0, y1 - y0) for t, _, (x0, y0, x1, y1) in lines if x1 - x0 > 5 * (y1 - y0)]
        room = sum(w / h for _, w, h in level)
        if not hasattr(ocr, "read_lines") and room and sum(c.isalnum() for t, _, _ in level for c in t) < 0.5 * room:
            entry.setdefault("toCheck", []).append(OTHER_SCRIPT)
        if unread:
            entry.setdefault("toCheck", []).append(f"{plural(unread, 'line')} of vertical text not read reliably")
    else:
        entry.update(ocrLines=0, ocrConfidence=None)
        if ocr is not None and not hasattr(ocr, "read_lines") and (np.asarray(image) < 128).mean() > 0.001:
            entry["toCheck"] = [OTHER_SCRIPT]
    return entry


def prepare_scans(pdf_path, scanned, out_path, models, settings, run):
    """A copy of the PDF in which every scanned page is cleaned and carries an
    invisible PaddleOCR text layer (like OCRmyPDF). Docling reads that layer
    as text; its own OCR only fills gaps. Returns (path, report per page)."""
    if not scanned or not settings.clean_scans:
        return pdf_path, []
    try:
        import cv2  # noqa: F401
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
            try:
                entry = clean_page(page, out, ocr, font, run)
            except Exception as ex:             # one bad page must not cost the whole PDF
                while len(out) > page.number:
                    out.delete_page(-1)
                out.insert_pdf(src, from_page=page.number, to_page=page.number)
                run.warn(f"page {n}: scan clean-up failed, the original page is used: {ex}")
                entry = {"page": n, "failed": str(ex), "ocrLines": 0, "ocrConfidence": None,
                         "toCheck": ["scan clean-up failed, the original page is used"]}
            report.append(entry)
            run.progress(len(report), len(scanned), "pages")
        out.subset_fonts()
        out.save(out_path, garbage=3, deflate=True)
    return out_path, report
