"""Rebuild and compare (pdf_extract/rebuild.py) on a small PDF made here: no Docling, no models."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pymupdf
from docling_core.types.doc import DoclingDocument, Size

from pdf_extract import pipeline, rebuild
from pdf_extract.config import Settings
from pdf_extract.rebuild import _near, rebuild_and_compare


def make_run(tmp_path, drop_last=False):
    src = tmp_path / "in.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    lines = ["Quarterly report", "Sales rose in every region", "Costs stayed flat"]
    for k, text in enumerate(lines):
        page.insert_text((20, 30 + 20 * k), text, fontsize=10, fontname="helv")
    page.insert_text((20, 120), "Item", fontsize=9, fontname="helv")
    page.insert_text((120, 120), "Amount", fontsize=9, fontname="helv")
    page.insert_text((20, 135), "Rent", fontsize=9, fontname="helv")
    page.insert_text((120, 135), "1,200", fontsize=9, fontname="helv")
    doc.save(src)
    out = tmp_path / "run"
    (out / "tables").mkdir(parents=True)
    texts = [{"page": 1, "bbox": [19, 20 + 20 * k, 280, 34 + 20 * k], "size": 10.0, "label": "text", "text": t}
             for k, t in enumerate(lines[:-1] if drop_last else lines)]
    (out / "tables" / "table_1.json").write_text(json.dumps(
        {"layout": "grid", "columns": ["Item", "Amount"], "data": [{"Item": "Rent", "Amount": "1,200"}]}))
    table = {"tableNumber": 1, "json": "tables/table_1.json",
             "parts": [{"page": 1, "bbox": [18, 110, 220, 140], "rowStart": 0, "rowCount": 1}]}
    (out / "document.json").write_text(json.dumps({"texts": texts, "tables": [table], "images": []}))
    return src, out


def test_rebuild_matches_the_original(tmp_path):
    src, out = make_run(tmp_path)
    r = rebuild_and_compare(src, out)
    assert (out / "rebuilt.pdf").exists() and (out / "rebuild.json").exists() and (out / "rebuild" / "page_1.png").exists()
    p = r["pages"][0]
    assert p["words"] == 14 and p["missing"] == 0 and p["extra"] == 0, p
    assert p["score"] >= 90 and r["score"] == p["score"], p
    assert json.loads((out / "rebuild.json").read_text())["pages"][0]["diff"] == "rebuild/page_1.png"


def test_rebuild_counts_lost_words(tmp_path):
    src, out = make_run(tmp_path, drop_last=True)
    p = rebuild_and_compare(src, out)["pages"][0]
    assert p["missing"] == 3 and set(p["missingWords"]) == {"costs", "stayed", "flat"}, p
    assert p["score"] <= 80, p


def test_ink_does_not_wrap_round_the_page_edges():
    for edge, opposite in [(np.s_[:, 0], np.s_[:, -1]), (np.s_[0, :], np.s_[-1, :])]:
        for a, b in [(edge, opposite), (opposite, edge)]:
            ink = np.zeros((20, 30), bool)
            ink[a] = True
            near = _near(ink)
            assert near.shape == ink.shape and near[a].all() and not near[b].any()
    ink = np.zeros((20, 30), bool)
    ink[10, 10] = True
    assert _near(ink).sum() == 25 and _near(ink)[8:13, 8:13].all()


def test_watermarks_are_searched_once_unless_the_scans_were_cleaned(tmp_path, monkeypatch):
    """process_pdf with an empty Docling document: the rebuild uses the watermarks of step 2 when both
    read the same PDF, and searches the original itself when step 2 read a copy with cleaned scans."""
    src, _ = make_run(tmp_path)
    copy = tmp_path / "cleaned.pdf"
    copy.write_bytes(src.read_bytes())
    searched = []
    for module in (pipeline, rebuild):
        def detect(pdf, real=module.detect_watermarks):
            searched.append(Path(pdf.name).name)
            return real(pdf)
        monkeypatch.setattr(module, "detect_watermarks", detect)

    def convert(path, do_ocr, run):
        doc = DoclingDocument(name="in")
        doc.add_page(page_no=1, size=Size(width=300, height=200))
        return SimpleNamespace(status=SimpleNamespace(name="SUCCESS"), document=doc)
    models = SimpleNamespace(convert=convert, classifier_ok=True, ocr_unavailable=True)
    settings = Settings(ocr=False, vision=False, llm=False, table_llm="off")
    out = pipeline.process_pdf(src, tmp_path / "a", settings, models)["output"]
    assert searched == ["in.pdf"] and (Path(out) / "rebuild.json").exists()
    searched.clear()
    monkeypatch.setattr(pipeline, "prepare_scans", lambda *a: (copy, []))
    pipeline.process_pdf(src, tmp_path / "b", settings, models)
    assert searched == ["cleaned.pdf", "in.pdf"]
