"""What the clean-up was not sure about is listed in quality.toCheck of document.json.
Docling's result is made by hand, no model is loaded."""
import json
from types import SimpleNamespace

import pymupdf
from docling_core.types.doc import DoclingDocument, Size

from pdf_extract import scans
from pdf_extract.config import Settings
from pdf_extract.pipeline import process_pdf


class Models:
    classifier_ok, ocr_unavailable = True, None

    def ocr(self, run):
        return None

    def convert(self, path, do_ocr, run):
        doc = DoclingDocument(name="x")
        with pymupdf.open(path) as pdf:
            for page in pdf:
                doc.add_page(page_no=page.number + 1, size=Size(width=page.rect.width, height=page.rect.height))
        return SimpleNamespace(status="SUCCESS", document=doc)


def test_failed_scan_and_grey_badge_are_listed(tmp_path, monkeypatch):
    def broken(page):
        raise ValueError("bad image")
    monkeypatch.setattr(scans, "scan_image", broken)
    pdf = pymupdf.open()
    page = pdf.new_page()                       # page 1: text and a grey badge
    for i in range(5):
        page.insert_text((50, 60 + 16 * i), "The goods are delivered within thirty days of the order.")
    page.insert_text((450, 300), "PAID", color=(0.75, 0.75, 0.75))
    scan = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 80), False)
    scan.clear_with(200)
    page = pdf.new_page()                       # page 2: a picture and no text = a scan
    page.insert_image(page.rect, stream=scan.tobytes("png"))
    pdf.save(tmp_path / "in.pdf")
    process_pdf(tmp_path / "in.pdf", tmp_path / "run", Settings(llm=False, vision=False, ocr=False, table_llm="off"),
                Models())
    out, = (tmp_path / "run").glob("*/document.json")
    result = json.loads(out.read_text(encoding="utf-8"))
    checks = [(c["what"], c["why"]) for c in result["quality"]["toCheck"]]
    assert ("page 2", "scan clean-up failed, the original page is used") in checks, checks
    assert ("page 1", "faint text that could be a watermark, kept: 'PAID'") in checks, checks
    assert not result["watermarks"] and result["file"]["pageCount"] == 2
