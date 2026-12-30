"""Chunk loading, nearest-vector search and the answer check in rag/ (no Ollama needed)."""
import json

import numpy as np

from pdf_extract.accuracy import mark_chunks
from rag.ask import check, doubts
from rag.embed import load_chunks, top


def test_load_chunks_text_first(tmp_path):
    for pdf, kinds in (("Doc_a", ("text", "table")), ("Doc_b", ("table",))):
        (tmp_path / pdf).mkdir()
        for kind in kinds:
            (tmp_path / pdf / f"{kind}_chunks.jsonl").write_text(
                json.dumps({"id": f"{pdf}-{kind}"}) + "\n", encoding="utf-8")
    assert [c["id"] for c in load_chunks(tmp_path)] == ["Doc_a-text", "Doc_a-table", "Doc_b-table"]
    assert [c["id"] for c in load_chunks(tmp_path / "Doc_b")] == ["Doc_b-table"]


def test_top_closest_first():
    vectors = np.array([[1, 0], [0, 1], [0.6, 0.8]], dtype=np.float32)
    assert [r for r, _ in top(vectors, np.array([0, 1], dtype=np.float32), k=2)] == [1, 2]


def test_check_numbers_against_cited_excerpts():
    excerpts = ["| Compactor | 30 yd | $690.25 |", "| October | 16 | $5,233.10 |"]
    assert check("The compactor costs $690.25 a month [1].", excerpts) == ([1], [])
    assert check("October billed $5,233.10 [1, 2].", excerpts) == ([1, 2], [])
    assert check("October billed $5,233.10 [1].", excerpts) == ([1], ["5233.10"])     # not in the excerpt cited
    assert check("It is $700 [9].", excerpts) == ([], ["700"])                         # no such excerpt


def test_doubts_reach_the_answer(tmp_path):
    """A doubt about a page, table or chart is in the metadata of its chunks only, and is shown when one is cited."""
    def write(name, *metas):
        (tmp_path / name).write_text("".join(json.dumps({"id": str(i), "text": "10²\u2028a", "metadata": m}, ensure_ascii=False) + "\n"
                                             for i, m in enumerate(metas)), encoding="utf-8")
    write("text_chunks.jsonl", {"pages": "1"}, {"pages": "2-4"}, {"pages": "5"}, {"pages": ""})
    write("table_chunks.jsonl", {"pages": "1", "tableNumber": 1}, {"pages": "1", "tableNumber": 2},
          {"pages": "3", "tableNumber": 3}, {"pages": "1", "chartNumber": 2})
    mark_chunks(tmp_path, [{"what": "page 3", "why": "scan", "pages": [3]}, {"what": "table 2", "why": "unsure", "table": 2},
                           {"what": "chart 2", "why": "estimated", "chart": 2}, {"what": "key fact", "why": "not found"}])
    chunks = load_chunks(tmp_path)
    assert [c["metadata"].get("toCheck") for c in chunks] == \
        [None, ["scan"], None, None, None, ["unsure"], ["scan"], ["estimated"]]
    assert chunks[1]["text"] == "10²\u2028a"               # a line separator inside a text does not end its line
    hits = [(0.9, c) for c in chunks]
    assert [(i, why) for i, _, why in doubts(hits, [1, 2, 6])] == [(2, "scan"), (6, "unsure")]
    assert doubts(hits, []) == []
