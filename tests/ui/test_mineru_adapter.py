"""8.7 adapter tests: MinerU raw output -> the Docling folder shape. Committed fixture, no MinerU needed.
The fixture is MinerU 4.4.6 `parse --tier basic -f zip` on Doc/sample-tables.pdf, unpacked."""
import csv
import json
from pathlib import Path

from tests.ui.helpers import SAMPLE
from ui.engines import mineru_adapter as adapter

RAW = Path(__file__).parent / "fixtures" / "mineru" / "sample-tables"


def test_fixture_becomes_the_docling_folder_shape(tmp_path):
    out = tmp_path / "doc_mineru"
    doc = adapter.convert(RAW, out, SAMPLE, "basic")
    doc = adapter.add_quality(RAW, out, SAMPLE)
    assert doc["engine"] == "mineru" and doc["mineruVersion"] == "4.4.6" and doc["tier"] == "basic"
    assert len(doc["tables"]) == 29 and doc["charts"] == [] and len(doc["images"]) == 29
    assert (out / "document.md").read_text(encoding="utf-8").startswith("# Design and build accessible PDF tables")
    assert json.loads((out / "document.json").read_text(encoding="utf-8"))["quality"]["textRetention"] > 99
    for t in doc["tables"]:
        tj = json.loads((out / t["json"]).read_text(encoding="utf-8"))
        assert tj["source"] == "mineru" and tj["confidence"] is None and tj["flags"] == []
        assert len(tj["data"]) == t["rows"] == tj["parts"][0]["rowCount"]
        with open(out / t["csv"], encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        assert rows[0] == tj["columns"] and len(rows) == len(tj["data"]) + 1
        assert t["bbox"][0] < t["bbox"][2] <= 612 and t["bbox"][1] < t["bbox"][3] <= 792   # points, letter page
    for im in doc["images"]:
        assert (out / im["file"]).is_file()
    assert [p["page"] for p in doc["quality"]["pages"]] == list(range(1, 12))


def test_spans_are_kept_and_the_grid_is_rectangular():
    t = adapter.parse_table(
        "<table><tr><td colspan='2'>Head &amp; more</td><td>2010</td></tr>"
        "<tr><td rowspan='2'>Group</td><td>a</td><td>1</td></tr><tr><td>b</td><td>2</td></tr></table>")
    assert [c for c in t["cells"] if c["colspan"] == 2][0] == {
        "row": 0, "col": 0, "rowspan": 1, "colspan": 2, "text": "Head & more", "header": False}
    assert t["spans"] == [[0, 0, 1, 2], [1, 0, 2, 1]]
    assert t["grid"] == [["Head & more", "Head & more", "2010"], ["Group", "a", "1"], ["Group", "b", "2"]]
    assert {len(r) for r in t["grid"]} == {3}
    assert t["spanFill"] == [[0, 1], [2, 0]]
    assert t["headerRows"] == 1 and t["headerFrom"] == "first row"
    th = adapter.parse_table("<table><thead><tr><th>A</th><th>B</th></tr></thead><tr><td>1</td><td>2<sup>3</sup></td></tr></table>")
    assert th["headerRows"] == 1 and th["headerFrom"] == "th" and th["grid"][1] == ["1", "2 [3]"]


def test_bbox_scales_to_pdf_points():
    assert adapter.to_points([100, 200, 500, 800], 612, 792, 1000.0) == [61.2, 158.4, 306.0, 633.6]
    assert adapter.to_points([0.1, 0.2, 0.5, 0.8], 612, 792, 1.0) == [61.2, 158.4, 306.0, 633.6]
    assert adapter.bbox_scale([{"bbox": [0.1, 0.2, 0.9, 0.95]}]) == 1.0
    assert adapter.bbox_scale([{"bbox": [100, 200, 900, 950]}]) == 1000.0
