"""Chunk loading and nearest-vector search for rag/embed.py (no Ollama needed)."""
import json

import numpy as np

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
