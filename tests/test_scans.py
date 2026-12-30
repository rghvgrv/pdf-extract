"""Scanned pages: a bad page does not cost the PDF, nothing read is lost silently, light text on
dark banners survives the clean-up. The OCR engine is a stand-in, no model is loaded."""
from types import SimpleNamespace

import numpy as np
import pymupdf
import pytest

from pdf_extract import scans
from pdf_extract.config import Settings
from pdf_extract.runlog import Cancelled, Run


class Ocr:
    """Reads the given [(text, score, (x0, y0, x1, y1) in PDF points)] on every 300 dpi page."""

    def __init__(self, lines):
        self.lines = lines

    def __call__(self, image, use_cls, **switches):
        k = 300 / 72
        return SimpleNamespace(txts=[t for t, _, _ in self.lines], scores=[s for _, s, _ in self.lines],
                               boxes=[[(a * k, b * k), (c * k, b * k), (c * k, d * k), (a * k, d * k)]
                                      for _, _, (a, b, c, d) in self.lines])


class Models:
    def __init__(self, lines):
        self.engine = Ocr(lines)

    def ocr(self, run):
        return self.engine


GOOD = [(f"Line {i} of the scanned letter", 0.98, (50, 60 + 20 * i, 300, 72 + 20 * i)) for i in range(9)]


def prepare(tmp_path, lines=GOOD, pages=1, scanned=(1,), run=None, models=None):
    pdf = pymupdf.open()
    for n in range(pages):
        # each page its own size: the order can be checked
        pdf.new_page(width=400 + 10 * n, height=600).insert_text((50, 72), f"page {n + 1}")
    pdf.save(tmp_path / "in.pdf")
    run = run or Run("test")
    out, report = scans.prepare_scans(tmp_path / "in.pdf", list(scanned), tmp_path / "out.pdf",
                                      models or Models(lines), Settings(), run)
    return pymupdf.open(out), report, run


@pytest.mark.parametrize("broken", ["scan_image", "ocr layer"])
def test_a_failing_page_keeps_the_original(tmp_path, monkeypatch, broken):
    """Whether it fails before or after its new page was begun."""
    if broken == "scan_image":
        real = scans.scan_image

        def scan_image(page):
            if page.number == 1:
                raise ValueError("bad image")
            return real(page)
        monkeypatch.setattr(scans, "scan_image", scan_image)
    else:
        real = pymupdf.Page.insert_image

        def insert_image(page, *args, **kwargs):
            if page.rect.width == 410:
                raise ValueError("bad image")
            return real(page, *args, **kwargs)
        monkeypatch.setattr(pymupdf.Page, "insert_image", insert_image)
    pdf, report, run = prepare(tmp_path, pages=4, scanned=(1, 2, 3))
    assert [round(p.rect.width) for p in pdf] == [400, 410, 420, 430]
    assert "page 2" in pdf[1].get_text() and not pdf[1].get_images()         # the original page
    assert "Line 3" in pdf[2].get_text() and pdf[2].get_images()             # the others are cleaned
    assert [e["page"] for e in report] == [1, 2, 3]
    assert report[1]["toCheck"] and not report[0].get("toCheck")
    assert any("page 2" in i["message"] and i["level"] == "WARNING" for i in run.issues)


def test_cancel_still_stops(tmp_path):
    with pytest.raises(Cancelled):
        prepare(tmp_path, run=Run("test", should_stop=lambda: "cancel"))


def test_dropped_lines_are_counted_and_flagged(tmp_path):
    bad = [("smudged words nobody can read", 0.3, (50, 300 + 20 * i, 300, 312 + 20 * i)) for i in range(3)]
    pdf, (entry,), _ = prepare(tmp_path, GOOD + bad)
    assert entry["droppedLines"] == 3 and entry["ocrLinesKept"] == 9
    assert "3 unreadable OCR lines" in entry["toCheck"][0]
    assert "smudged" not in pdf[0].get_text()


def test_a_few_specks_are_not_flagged(tmp_path):
    _, (entry,), _ = prepare(tmp_path, GOOD + [("'", 0.2, (10, 10, 12, 12)), (".,", 0.3, (380, 10, 384, 12))])
    assert entry["droppedLines"] == 2 and "toCheck" not in entry


def test_vertical_text_is_kept(tmp_path):
    box = (370, 100, 382, 330)
    pdf, (entry,), _ = prepare(tmp_path, GOOD + [("Reference 2024-118 archived", 0.97, box)])
    assert entry["ocrLinesKept"] == 10
    line = [ln for b in pdf[0].get_text("dict")["blocks"] for ln in b.get("lines", []) if abs(ln["dir"][1]) > 0.9]
    assert ["".join(s["text"] for s in ln["spans"]) for ln in line] == ["Reference 2024-118 archived"]
    assert all(abs(a - b) < 5 for a, b in zip(line[0]["bbox"], box)), line[0]["bbox"]


def test_vertical_text_read_upside_down(tmp_path):
    """Bottom-to-top text comes back as a doubtful misreading: read again turned, or flagged - never inserted."""
    class Turned(Ocr):
        def __call__(self, image, use_cls, **switches):
            if image.shape[0] < 100:                 # the line's own crop, turned upright
                return SimpleNamespace(txts=[again], scores=[score], boxes=[[(0, 0), (900, 0), (900, 40)]])
            return super().__call__(image, use_cls)
    lines = GOOD + [("efc o", 0.72, (370, 100, 382, 330))]
    for again, score in (("Reference 2024-118", 0.99), ("0 c13", 0.7)):
        models = Models(lines)
        models.engine = Turned(lines)
        pdf, (entry,), _ = prepare(tmp_path, models=models)
        text = pdf[0].get_text()
        pdf.close()
        assert "efc o" not in text
        assert ("Reference 2024-118" in text) == (score > 0.9)
        assert entry.get("toCheck") == (None if score > 0.9 else ["1 line of vertical text not read reliably"])
        # counted as used, not as first read
        assert entry["lowConfidenceLines"] == (0 if score > 0.9 else 1)
        assert entry["ocrConfidence"] == scans.mean_confidence(GOOD + [(again, score, None)] if score > 0.9 else lines)


@pytest.mark.parametrize("box", [(370, 100, 382, 330), (405, 100, 417, 200)])      # the second: outside the page
def test_a_line_that_cannot_be_read_again_does_not_cost_the_page(tmp_path, box):
    class Failing(Ocr):
        def __call__(self, image, use_cls, **switches):
            if image.shape[0] < 100:
                raise RuntimeError("crop too small")
            return super().__call__(image, use_cls)
    lines = GOOD + [("efc o", 0.72, box)]
    models = Models(lines)
    models.engine = Failing(lines)
    pdf, (entry,), _ = prepare(tmp_path, models=models)
    assert "failed" not in entry and entry["ocrLinesKept"] == 9 and "Line 3" in pdf[0].get_text()
    assert entry["toCheck"] == ["1 line of vertical text not read reliably"]


@pytest.mark.parametrize("dark", [30, 90, 140])
def test_light_text_on_a_dark_banner_survives(dark):
    """Text and banner keep their contrast everywhere, also at the ends of the lines."""
    page = pymupdf.open().new_page()
    page.draw_rect(pymupdf.Rect(0, 80, 595, 200), fill=[dark / 255] * 3, color=None)
    for y in (107, 143, 179):
        page.insert_text((60, y), "INVOICE 20418 Total due 9,310.55", fontsize=20, color=(1, 1, 1))
    for y in range(400, 760, 16):
        page.insert_text((60, y), "Goods are delivered within thirty days of the order date", fontsize=10)
    before, _ = scans.scan_image(page)
    after, done = scans.clean_scan(before)
    assert done["backgroundFlattened"]
    contrast = []
    for y in range(340, 820, 25):
        for x in range(240, 1700, 100):
            a, b = before[y:y + 25, x:x + 100], after[y:y + 25, x:x + 100]
            text, ground = a > 250, a < dark + 5
            if text.sum() > 100 and ground.sum() > 100:
                contrast.append(float(np.median(b[text])) - float(np.median(b[ground])))
    assert len(contrast) > 50 and min(contrast) > 0.7 * (255 - dark), min(contrast)


def test_a_page_of_light_text_on_dark_is_turned_over():
    page = pymupdf.open().new_page()
    for y in range(60, 400, 16):
        page.insert_text((60, y), "Goods are delivered within thirty days of the order date", fontsize=10)
    gray, _ = scans.scan_image(page)
    light, dark = scans.clean_scan(gray), scans.clean_scan(255 - gray)
    assert dark[1]["inverted"] and "inverted" not in light[1] and np.array_equal(light[0], dark[0])
    photo = np.tile(np.linspace(0, 160, 800), (600, 1)).astype(np.uint8)        # dark, but of many tones
    assert "inverted" not in scans.clean_scan(photo)[1]


@pytest.mark.parametrize("darkest", [0.65, 0.4])
def test_shadow_is_still_flattened(darkest):
    page = pymupdf.open().new_page()
    for y in range(60, 780, 16):
        page.insert_text((60, y), "Goods are delivered within thirty days of the order date", fontsize=10)
    gray, _ = scans.scan_image(page)
    shadow = (gray * np.linspace(1, darkest, gray.shape[1])).astype(np.uint8)
    after, done = scans.clean_scan(shadow)
    assert done["backgroundFlattened"]
    margin = after[60:200]                       # above the text: bare paper, white from side to side
    assert np.percentile(margin, 5) > 245


def scanned_form():
    """A form as a cleaned scan: (greyscale image, pixels per point)."""
    p = pymupdf.open().new_page(width=300, height=200)
    p.insert_text((20, 40), "Name:", fontsize=10)
    p.draw_line((52, 42), (200, 42), width=0.6)
    for x, ticked in ((20, True), (80, False)):
        r = pymupdf.Rect(x, 61, x + 10, 71)
        p.draw_rect(r, width=0.8)
        if ticked:
            p.draw_line(r.tl, r.br)
            p.draw_line(r.tr, r.bl)
        p.insert_text((x + 14, 70), "HOB DO", fontsize=10)
    for x in (20, 120, 220):
        p.draw_line((x, 100), (x, 160), width=0.6)
    for y in (100, 130, 160):
        p.draw_line((20, y), (220, y), width=0.6)
    p.insert_text((25, 120), "Underlined", fontsize=10)
    p.draw_line((25, 122), (75, 122), width=0.6)
    pix = p.get_pixmap(dpi=300, colorspace=pymupdf.csGRAY)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width).copy(), 300 / 72


def test_marks_seen_in_a_scan():
    image, k = scanned_form()
    boxes, blanks, rules = scans.page_marks(image, k)
    assert sorted((round((b[0] + b[2]) / 2 / k), b[4]) for b in boxes) == [(25, True), (85, False)]
    assert [v / k for b in blanks for v in b] == pytest.approx([52, 42, 200], abs=1)
    assert sorted(round(x / k) for x, _, _ in rules["v"]) == [20, 120, 220]
    assert {100, 130, 160} <= {round(y / k) for y, _, _ in rules["h"]}


def test_a_line_is_read_again_beside_its_marks():
    """The line is cut at the box and the blank; what is read is what stands between them."""
    image, k = scanned_form()
    read = []

    def ocr(crop, **switches):
        assert switches == {"use_det": False, "use_cls": False, "use_rec": True}
        read.append(round(crop.shape[1] / k))
        return SimpleNamespace(txts=("piece",), scores=(0.9,))
    line = ("Name: agreed", 0.95, (20 * k, 30 * k, 240 * k, 44 * k))
    other = ("Text", 0.95, (20 * k, 110 * k, 80 * k, 122 * k))
    out = scans.split_at_marks(ocr, image, [line, other], [], [(52 * k, 42 * k, 200 * k)])
    assert [t for t, _, _ in out] == ["piece", "Text"] and read == [32]      # (nothing is written after the blank)


def test_borders_found_in_part_are_not_used():
    """A photo's slanted border can be missed: the ones found would put two columns into one."""
    image, k = scanned_form()
    image[int(99 * k):int(161 * k), int(218 * k):int(222 * k)] = 255
    assert scans.page_marks(image, k)[2]["v"] == []


def test_docling_reads_only_the_gaps():
    read = {"page": 1, "ocrLines": 9, "droppedLines": 0}
    assert not scans.has_gaps([read, {"page": 2, "ocrLines": 0}])        # (the second is an empty sheet)
    for gap in ({"droppedLines": 2}, {"failed": "bad image"}, {"toCheck": [scans.HARDLY_READ]}):
        assert scans.has_gaps([read, read | gap])


@pytest.mark.parametrize("again, text", [("Alpha4 The chair", "Alpha4 The chair"), ("Alpha4 The chain", "Alpha4The chair")])
def test_words_read_as_one(again, text):
    """The second reading is used for its spaces only."""
    def ocr(image, use_det, use_cls, use_rec):
        return SimpleNamespace(txts=["Alpha4The chair" if use_det else again], scores=[0.9],
                               boxes=[[(10, 10), (90, 10), (90, 20), (10, 20)]])
    assert [t for t, _, _ in scans.ocr_lines(ocr, np.full((40, 120), 255, np.uint8))] == [text]
