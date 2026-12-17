"""8.7 comparison tests on synthetic tables (tests/ui/fixtures/compare/make.py); no PDFs or MinerU,
except the text-layer test, which writes its own small PDF."""
import copy
import hashlib
import random
import subprocess
import sys
from pathlib import Path

import pymupdf

from tests.ui.fixtures.compare.make import (BOTTOM_BOX, TOP_BOX, merged, page_info, rows, split, table)
from tests.ui.helpers import SAMPLE
from ui.engines import compare, mineru_adapter

HEAD = ["Item", "Q1", "Q2"]


def run(d, m):
    return compare.compare_units(d, m, page_info())


def only(result):
    assert len(result["matches"]) == 1, result["summary"]
    return result["matches"][0]


def test_identical_tables_are_one_to_one_and_all_equal():
    r = rows(8)
    m = only(run([table("docling", "t1", 1, HEAD, r)], [table("mineru", "t1", 1, HEAD, r)]))
    assert m["type"] == "one_to_one" and not m["uncertain"]
    assert m["cells"]["equal"] == 24 and m["cells"]["different"] == m["cells"]["missing"] == m["cells"]["extra"] == 0
    assert m["measures"]["agreement"] == 1.0 and m["measures"]["content"] == 1.0


def test_boxes_that_barely_overlap_still_match():
    r = rows(8, seed=1)
    d = table("docling", "t1", 1, HEAD, r, box=(72, 100, 540, 300))
    m = table("mineru", "t1", 1, HEAD, r, box=(72, 40, 540, 110))       # caption box, mostly above
    assert compare.iou(d["parts"][0]["bbox"], m["parts"][0]["bbox"]) < 0.1
    assert only(run([d], [m]))["type"] == "one_to_one"


def test_split_with_repeated_header_is_one_to_many():
    r = rows(30, seed=2)
    d = merged("docling", "t3", HEAD, r, [(3, 15, BOTTOM_BOX), (4, 15, TOP_BOX)])
    ms = split("mineru", "t", HEAD, r, [(3, 15, BOTTOM_BOX), (4, 15, TOP_BOX)], repeat_header=True, first=5)
    m = only(run([d], ms))
    assert m["type"] == "one_to_many" and m["docling"] == ["t3"] and m["mineru"] == ["t5", "t6"]
    assert m["rows"]["repeated_headers"] == {"docling": 0, "mineru": 1}
    assert m["measures"]["agreement"] == 1.0 and m["pages"] == {"docling": "3-4", "mineru": "3-4"}


def test_continuation_without_repeated_header_is_found_from_types_and_position():
    r = rows(30, seed=3)
    d = merged("docling", "t1", HEAD, r, [(3, 15, BOTTOM_BOX), (4, 15, TOP_BOX)])
    ms = split("mineru", "t", HEAD, r, [(3, 15, BOTTOM_BOX), (4, 15, TOP_BOX)], repeat_header=False)
    links = compare.hints(ms, page_info())
    assert links["t1"]["to"] == "t2" and links["t1"]["kind"] == "no_header"
    m = only(run([d], ms))
    assert m["type"] == "one_to_many" and m["measures"]["agreement"] == 1.0
    assert m["rows"]["repeated_headers"] == {"docling": 0, "mineru": 0}


def test_docling_split_and_mineru_merged_is_many_to_one():
    r = rows(30, seed=4)
    ds = split("docling", "t", HEAD, r, [(3, 15, BOTTOM_BOX), (4, 15, TOP_BOX)])
    m = merged("mineru", "t1", HEAD, r, [(3, 15, BOTTOM_BOX), (4, 15, TOP_BOX)])
    x = only(run(ds, [m]))
    assert x["type"] == "many_to_one" and x["docling"] == ["t1", "t2"] and x["measures"]["agreement"] == 1.0
    assert x["rows"]["repeated_headers"]["docling"] == 1


def test_unrelated_tables_on_consecutive_pages_are_not_grouped():
    a, b = rows(10, seed=5), [[f"Name {i}", f"City {i}", f"Role {i}"] for i in range(10)]
    other = ["Person", "Town", "Job"]
    d = [table("docling", "t1", 3, HEAD, a, BOTTOM_BOX), table("docling", "t2", 4, other, b, TOP_BOX)]
    m = [table("mineru", "t1", 3, HEAD, a, BOTTOM_BOX), table("mineru", "t2", 4, other, b, TOP_BOX)]
    res = run(d, m)
    assert [x["type"] for x in res["matches"]] == ["one_to_one", "one_to_one"]
    assert [(x["docling"], x["mineru"]) for x in res["matches"]] == [(["t1"], ["t1"]), (["t2"], ["t2"])]
    assert "t1" not in compare.hints(d, page_info())               # header and column types disagree


def test_missing_rows_in_the_middle_and_at_a_page_boundary():
    r = rows(30, seed=6)
    d = merged("docling", "t1", HEAD, r, [(3, 15, BOTTOM_BOX), (4, 15, TOP_BOX)])
    m1 = table("mineru", "t1", 3, HEAD, r[:7] + r[8:15], BOTTOM_BOX)            # row 7 missing
    m2 = table("mineru", "t2", 4, HEAD, r[16:], TOP_BOX)                       # row 15, first of page 4, missing
    m = only(run([d], [m1, m2]))
    assert m["type"] == "one_to_many"
    assert m["rows"]["missing_in_mineru"] == [7, 15]
    gaps = m["rows"]["page_boundary_gaps"]
    assert [(g["row"], g["pages"]) for g in gaps] == [(15, [3, 4])]
    assert gaps[0]["text"] == "rows missing between pages 3 and 4"


def test_extra_and_shifted_columns():
    r = rows(8, seed=7)
    d = table("docling", "t1", 1, HEAD, r)
    m = table("mineru", "t1", 1, ["Code"] + HEAD, [[f"X{i}"] + row for i, row in enumerate(r)])
    x = only(run([d], [m]))
    assert x["columns"]["mapping"] == [[0, 1], [1, 2], [2, 3]]
    assert x["columns"]["extra"] == [0] and x["columns"]["missing"] == []
    assert x["columns"]["shifted"] is True and "column shift" in x["structure"]["alignment"]
    assert x["cells"]["equal"] == 24 and x["cells"]["extra"] == 8


def test_merged_cells_on_one_side_and_unknown_spans():
    body = [["Group A", "x", "1"], ["Group A", "y", "2"], ["Group B", "z", "3"]]
    head = ["Group", "Name", "Value"]
    d = table("docling", "t1", 1, head, body, spans=[[1, 0, 2, 1]])       # grid row 1 = first body row
    m = table("mineru", "t1", 1, head, body, spans=[])
    x = only(run([d], [m]))
    assert x["spans"]["only_docling"] == [[0, 0, 2, 1]] and x["spans"]["only_mineru"] == []
    assert x["measures"]["agreement"] == 1.0                    # the span's copy is compared once, as its anchor
    u = only(run([d], [table("mineru", "t1", 1, head, body, spans=None)]))
    assert u["spans"]["unknown"] == ["mineru"] and u["structure"]["merged_cells"] == [1, "unknown"]


def test_number_formats():
    assert compare.cell_kind("1,234.50", "1234.5") == "number_format"
    assert compare.cell_kind("(12)", "-12") == "number_format"
    assert compare.cell_kind("−12", "-12") == "number_format"
    assert compare.cell_kind("$1,000", "1000") == "number_format"
    assert compare.cell_kind("50%", "0.5") == "different"
    assert compare.cell_kind("1.234,5", "1234.5", d_comma=True) == "number_format"
    assert compare.cell_kind(" Total  ", "Total") == "whitespace"
    comma = [["a", "1.234,5"], ["b", "12,5"], ["c", "3,25"]]
    point = [["a", "1234.5"], ["b", "12.5"], ["c", "3.25"]]
    x = only(run([table("docling", "t1", 1, ["K", "V"], comma)], [table("mineru", "t1", 1, ["K", "V"], point)]))
    assert x["cells"]["number_format"] == 3 and x["cells"]["different"] == 0


def test_inputs_are_not_changed(tmp_path):
    raw = Path(__file__).parent / "fixtures" / "mineru" / "sample-tables"
    for name in ("a", "b"):
        mineru_adapter.convert(raw, tmp_path / name, SAMPLE, "basic")

    def digest():
        return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(tmp_path.rglob("*")) if p.is_file()}
    before = digest()
    res = compare.compare_folders(tmp_path / "a", tmp_path / "b", SAMPLE)
    assert digest() == before and res["summary"]["matched"] == 29
    d, m = [table("docling", "t1", 1, HEAD, rows(5))], [table("mineru", "t1", 1, HEAD, rows(5))]
    d0, m0 = copy.deepcopy(d), copy.deepcopy(m)
    run(d, m)
    assert d == d0 and m == m0


def test_randomized_split_tables_are_grouped():
    rnd = random.Random(20261217)
    right, cases = 0, 200
    for case in range(cases):
        cols = rnd.randint(2, 6)
        head = ["Item"] + [f"Col {c}" for c in range(1, cols)]
        n_pages = rnd.randint(2, 3)
        per = [rnd.randint(3, 15) for _ in range(n_pages)]
        r = rows(sum(per), seed=case, cols=cols)

        def jitter(box):
            return [box[0] + rnd.uniform(-15, 15), box[1] + rnd.uniform(-10, 10),
                    box[2] + rnd.uniform(-15, 15), box[3] + rnd.uniform(-10, 10)]
        boxes = [BOTTOM_BOX] + [TOP_BOX if k == n_pages - 1 else (72, 55, 540, 740) for k in range(1, n_pages)]
        pieces = [(10 + k, per[k], boxes[k]) for k in range(n_pages)]
        d = merged("docling", "t1", head, r, [(p, n, jitter(b)) for p, n, b in pieces])
        ms = split("mineru", "t", head, r, [(p, n, jitter(b)) for p, n, b in pieces],
                   repeat_header=rnd.random() < 0.5)
        res = compare.compare_units([d], ms, page_info())
        ok = len(res["matches"]) == 1 and res["matches"][0]["mineru"] == [u["id"] for u in ms]
        right += ok
    assert right / cases >= 0.95, f"{right} of {cases} grouped right"


def test_runs_without_ollama():
    code = ("import sys; from ui.engines import compare; "
            "from tests.ui.fixtures.compare.make import table, rows, page_info; "
            "r = compare.compare_units([table('docling','t1',1,['A','B','C'],rows(3))], "
            "[table('mineru','t1',1,['A','B','C'],rows(3))], page_info()); "
            "assert r['summary']['matched'] == 1; assert 'ollama' not in sys.modules; print('ok')")
    env = {**__import__("os").environ, "OLLAMA_HOST": "http://127.0.0.1:9"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                         cwd=Path(__file__).resolve().parents[2])
    assert out.stdout.strip() == "ok", out.stderr


def test_text_layer_check(tmp_path):
    pdf = tmp_path / "t.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    for i, row in enumerate([["Name", "Value"], ["alpha", "100"], ["beta", "200"]]):
        page.insert_text((80, 120 + 20 * i), row[0])
        page.insert_text((300, 120 + 20 * i), row[1])
    doc.new_page(width=612, height=792)                          # page 2: no text layer
    doc.save(pdf)
    doc.close()
    info, words = compare.pdf_pages(pdf)
    box = (70, 100, 400, 170)
    d = table("docling", "t1", 1, ["Name", "Value"], [["alpha", "100"], ["beta", "200"]], box)
    m = table("mineru", "t1", 1, ["Name", "Value"], [["alpha", "100"], ["beta", "209"]], box)    # changed
    x = compare.compare_units([d], [m], info, words)["matches"][0]["measures"]["text_layer"]
    assert x == {"docling": 1.0, "mineru": 0.75, "verifiable": True}
    blank = compare.compare_units([table("docling", "t1", 2, ["A"], [["1"]], box)],
                                  [table("mineru", "t1", 2, ["A"], [["1"]], box)], info, words)
    assert blank["matches"][0]["measures"]["text_layer"] == {"docling": None, "mineru": None, "verifiable": False}
