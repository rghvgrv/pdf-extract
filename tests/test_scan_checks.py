"""What the clean-up was not sure about is listed in quality.toCheck of document.json.
Docling's result is made by hand, no model is loaded."""
import json
from types import SimpleNamespace

import pymupdf
import pytest
from docling_core.types.doc import BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size
from docling_core.types.doc.document import ImageRef, PictureClassificationClass, PictureClassificationData
from PIL import Image

from pdf_extract import pipeline, scans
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


@pytest.mark.parametrize("cut", [False, True])
def test_doubts_about_a_page_reach_its_chunks(tmp_path, monkeypatch, cut):
    """Formulas, a table and a chart kept as pictures, a possible watermark: each on its page's chunk
    only. A damaged file: on every chunk."""
    def lines(n):                               # enough for a chunk of its own
        return [f"Page {n}, line {i}: the goods named in the order are delivered to the address of the buyer "
                f"within {n}{i} working days." for i in range(22)]

    class WithPictures(Models):
        def convert(self, path, do_ocr, run):
            result = super().convert(path, do_ocr, run)
            for n in range(1, 6):
                at = [ProvenanceItem(page_no=n, charspan=(0, 0), bbox=BoundingBox(
                    l=50, t=t, r=350, b=b, coord_origin=CoordOrigin.TOPLEFT)) for t, b in ((50, 280), (300, 500))]
                result.document.add_text(label=DocItemLabel.TEXT, text=" ".join(lines(n)), prov=at[0])
                if kind := {3: "table", 4: "bar_chart"}.get(n):
                    image = Image.effect_noise((300, 200), 60 * n).convert("RGB")
                    item = result.document.add_picture(prov=at[1], image=ImageRef.from_pil(image, dpi=72))
                    item.annotations.append(PictureClassificationData(provenance="test", predicted_classes=[
                        PictureClassificationClass(class_name=kind, confidence=0.99)]))
            return result
    monkeypatch.setattr(pipeline, "formulas_as_text", lambda doc: {2: 1})
    pdf = pymupdf.open()
    for n in range(1, 6):
        page = pdf.new_page()
        for i, line in enumerate(lines(n)):
            page.insert_text((50, 60 + 10 * i), line, fontsize=7)
        if n == 5:
            page.insert_text((450, 300), "PAID", color=(0.75, 0.75, 0.75))
    data = pdf.tobytes()
    (tmp_path / "in.pdf").write_bytes(data[:-300] if cut else data)
    process_pdf(tmp_path / "in.pdf", tmp_path / "run", Settings(llm=False, vision=False, ocr=False, table_llm="off"),
                WithPictures())
    out, = (tmp_path / "run").glob("*/text_chunks.jsonl")
    chunks = [json.loads(line)["metadata"] for line in open(out, encoding="utf-8")]
    assert {c["pages"] for c in chunks} == set("12345"), chunks
    why = {n: " ".join(w for c in chunks if c["pages"] == str(n) for w in c.get("toCheck", [])) for n in range(1, 6)}
    for n, words in ((2, "kept as plain text"), (3, "a table kept as a picture"), (4, "no data could be read"), (5, "watermark, kept: 'PAID'")):
        assert [m for m in why if words in why[m]] == [n], why
    assert [n for n in why if "repaired" in why[n]] == ([1, 2, 3, 4, 5] if cut else []), why
