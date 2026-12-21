"""Chunk loading, nearest-vector search and the answer check in rag/ (no Ollama needed)."""
import json

import numpy as np

from rag.ask import check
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
