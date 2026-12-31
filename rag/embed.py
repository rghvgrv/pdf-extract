"""Embed the RAG chunks of an extraction run, and search them.

    .venv\\Scripts\\python.exe -m rag.embed output\\<run>               writes rag_index.npy + rag_index.jsonl there
    .venv\\Scripts\\python.exe -m rag.embed output\\<run> "a question"  the chunks closest to the question

<run> is a run folder (every PDF in it) or one PDF's folder. Chunks are read from
text_chunks.jsonl and table_chunks.jsonl; the vectors come from a local Ollama
embedding model.
"""
import json
import sys
from pathlib import Path

import numpy as np
import ollama

EMBED_MODEL = "nomic-embed-text"
# nomic-embed-text was trained with these task prefixes; it finds less without them
DOC_PREFIX, QUERY_PREFIX = "search_document: ", "search_query: "
TOP_K = 5
BATCH = 32


def load_chunks(run):
    return [json.loads(line) for name in ("text_chunks.jsonl", "table_chunks.jsonl")
            for f in sorted(Path(run).rglob(name)) for line in open(f, encoding="utf-8")]


def embed(texts):
    """Unit vectors, one row per text, so a dot product is the cosine similarity."""
    rows = []
    for i in range(0, len(texts), BATCH):
        rows += ollama.embed(model=EMBED_MODEL, input=texts[i:i + BATCH])["embeddings"]
    v = np.array(rows, dtype=np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def build(run):
    chunks = load_chunks(run)
    if not chunks:
        sys.exit(f"no text_chunks.jsonl or table_chunks.jsonl under {run}")
    np.save(Path(run) / "rag_index.npy", embed([DOC_PREFIX + c["text"] for c in chunks]))
    with open(Path(run) / "rag_index.jsonl", "w", encoding="utf-8") as f:       # row i of the vectors
        f.writelines(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks)
    return chunks


def top(vectors, query, k=TOP_K):
    """Row numbers of the k vectors closest to query, closest first, with their scores."""
    scores = vectors @ query
    rows = np.argsort(-scores)[:k]
    return [(int(r), float(scores[r])) for r in rows]


def search(run, question, k=TOP_K):
    vectors = np.load(Path(run) / "rag_index.npy")
    chunks = [json.loads(line) for line in open(Path(run) / "rag_index.jsonl", encoding="utf-8")]
    return [(score, chunks[r]) for r, score in top(vectors, embed([QUERY_PREFIX + question])[0], k)]


if __name__ == "__main__":
    if len(sys.argv) == 2:
        chunks = build(sys.argv[1])
        print(f"{len(chunks)} chunks embedded with {EMBED_MODEL} -> {Path(sys.argv[1]) / 'rag_index.npy'}")
    elif len(sys.argv) == 3:
        for score, c in search(sys.argv[1], sys.argv[2]):
            print(f"\n{score:.3f}  {c['id']}  (page {c['metadata']['pages']})\n{c['text'][:300]}")
            for why in c["metadata"].get("toCheck", []):
                print(f"CHECK THE PDF: {why}")
    else:
        sys.exit(__doc__)
