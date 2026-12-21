"""M1 pipeline hooks: events, cancel / low-memory stops, models from Settings, box metadata.

    uv run pytest tests/test_hooks.py

Runs Docling on Doc/embedded-images-tables.pdf and Doc/sample-tables.pdf (several minutes on CPU).
"""
import json
import socket
from pathlib import Path
from types import SimpleNamespace

import ollama
import pytest

from pdf_extract import config, llm
from pdf_extract.analysis import analyse
from pdf_extract.config import Settings
from pdf_extract.models import Models
from pdf_extract.pipeline import process_pdf
from pdf_extract.runlog import Cancelled, LowMemoryStop, Run
from pdf_extract.tables import meaning
from pdf_extract.tables.merge import merge_tables

DOC = Path(__file__).resolve().parent.parent / "Doc"
EMBEDDED, SAMPLE = DOC / "embedded-images-tables.pdf", DOC / "sample-tables.pdf"
OFF = dict(llm=False, vision=False, table_llm="off")
IGNORED = {"processing", "bbox", "parts", "spans"}


@pytest.fixture(scope="module")
def models():
    return Models(Settings(**OFF))


@pytest.fixture(scope="module")
def runs(models, tmp_path_factory):
    """Per PDF: (events, output folder) of a hooked run whose on_event raises, with
    OLLAMA_HOST on a closed port, and the output folder of a run with no hooks."""
    cache = {}

    def get(pdf):
        if pdf not in cache:
            events = []

            def on_event(e):
                events.append(e)
                raise RuntimeError("a broken listener must not stop the run")

            with socket.socket() as s:          # a port nothing listens on
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            mp = pytest.MonkeyPatch()
            mp.setenv("OLLAMA_HOST", f"127.0.0.1:{port}")
            try:
                hooked = process_pdf(pdf, tmp_path_factory.mktemp("hooked"), Settings(**OFF), models,
                                     on_event=on_event, should_stop=lambda: None)
            finally:
                mp.undo()
            plain = process_pdf(pdf, tmp_path_factory.mktemp("plain"), Settings(**OFF), models)
            cache[pdf] = (events, Path(hooked["output"]), Path(plain["output"]))
        return cache[pdf]
    return get


def strip(x):
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in IGNORED}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


def doc_json(folder):
    return json.loads((folder / "document.json").read_text(encoding="utf-8"))


def steps(events):
    return [(e["type"], e["step"]) for e in events if e["type"] in ("step_start", "step_end")]


# ---------------------------------------------------------------- events

@pytest.mark.parametrize("pdf", [EMBEDDED, SAMPLE], ids=["embedded", "sample"])
def test_steps_in_order(runs, pdf):
    events, _, _ = runs(pdf)
    assert events[0]["type"] == "run_start"
    assert steps(events) == [(t, n) for n in range(1, 8) for t in ("step_start", "step_end")]
    assert all(isinstance(e["ts"], float) for e in events)


@pytest.mark.parametrize("pdf", [EMBEDDED, SAMPLE], ids=["embedded", "sample"])
def test_table_progress(runs, pdf):
    events, _, _ = runs(pdf)
    done = [(e["done"], e["total"]) for e in events if e["type"] == "progress" and e["step"] == 3]
    assert done and done[-1][0] == done[-1][1]
    assert all(a[0] <= b[0] for a, b in zip(done, done[1:]))
    assert all(e["unit"] == "tables" for e in events if e["type"] == "progress" and e["step"] == 3)


def test_raising_on_event_and_closed_ollama_port_do_not_stop_the_run(runs):
    events, hooked, _ = runs(EMBEDDED)          # every on_event call raised
    assert ("step_end", 7) in steps(events)
    models = doc_json(hooked)["processing"]["models"]
    assert models["text"] is None and models["vision"] is None and models["tableStructure"] is None


# ---------------------------------------------------------------- stops

def test_cancel_after_step_2(models, tmp_path):
    events = []
    stop = lambda: "cancel" if ("step_end", 2) in steps(events) else None   # noqa: E731
    with pytest.raises(Cancelled):
        process_pdf(EMBEDDED, tmp_path, Settings(**OFF), models, on_event=events.append, should_stop=stop)
    assert steps(events)[-1] == ("step_end", 2)
    assert ("step_start", 3) not in steps(events)


def test_cancel_in_stage_3_at_next_table(models, tmp_path):
    events = []
    stop = lambda: "cancel" if ("step_start", 3) in steps(events) else None   # noqa: E731
    with pytest.raises(Cancelled):
        process_pdf(SAMPLE, tmp_path, Settings(**OFF), models, on_event=events.append, should_stop=stop)
    progress = [e for e in events if e["type"] == "progress" and e["step"] == 3]
    assert [e["done"] for e in progress] == [1] and progress[0]["total"] > 1
    assert ("step_end", 3) not in steps(events)


def test_low_memory_waits_for_stage_boundary(models, tmp_path):
    events = []
    stop = lambda: "low_memory" if ("step_start", 3) in steps(events) else None   # noqa: E731
    with pytest.raises(LowMemoryStop):
        process_pdf(EMBEDDED, tmp_path, Settings(**OFF), models, on_event=events.append, should_stop=stop)
    progress = [e for e in events if e["type"] == "progress" and e["step"] == 3]
    assert progress and progress[-1]["done"] == progress[-1]["total"]
    assert steps(events)[-1] == ("step_end", 3)


def test_checkpoints_and_except_exception():
    run = Run("checkpoints", should_stop=lambda: "low_memory")
    run.progress(1, 2, "items")                      # ignored inside a stage
    with pytest.raises(LowMemoryStop):
        run.checkpoint(stage_boundary=True)
    run = Run("cancel", should_stop=lambda: "cancel")
    with pytest.raises(Cancelled):
        try:
            run.progress(1, 2, "items")
        except Exception:                            # the pipeline's catch-alls
            pass


# ---------------------------------------------------------------- output

@pytest.mark.parametrize("pdf", [EMBEDDED, SAMPLE], ids=["embedded", "sample"])
def test_document_json_unchanged_by_hooks(runs, pdf):
    _, hooked, plain = runs(pdf)
    assert strip(doc_json(hooked)) == strip(doc_json(plain))


@pytest.mark.parametrize("pdf", [EMBEDDED, SAMPLE], ids=["embedded", "sample"])
def test_table_boxes(runs, pdf):
    _, hooked, _ = runs(pdf)
    doc = doc_json(hooked)
    for t in doc["tables"]:
        assert t["bbox"] is None or len(t["bbox"]) == 4
        if t["source"] != "docling":
            assert len(t["bbox"]) == 4, t["tableNumber"]
        assert t["parts"] and t["parts"][0]["bbox"] == t["bbox"]
        assert sum(p["rowCount"] for p in t["parts"]) == t["rows"]
    for item in doc["charts"] + doc["images"]:
        assert item["bbox"] is None or len(item["bbox"]) == 4
    assert all(c["bbox"] for c in doc["charts"])


def test_spans_with_unchanged_values(runs):
    _, hooked, plain = runs(SAMPLE)
    with_spans = 0
    for f in sorted((hooked / "tables").glob("table_*.json")):
        new = json.loads(f.read_text(encoding="utf-8"))
        old = json.loads((plain / "tables" / f.name).read_text(encoding="utf-8"))
        if new["grid"].get("mergedCells"):
            assert new["spans"], f.name
            with_spans += 1
        assert new["data"] == old["data"]
        csv = f.with_suffix(".csv").name
        assert (hooked / "tables" / csv).read_bytes() == (plain / "tables" / csv).read_bytes()
    assert with_spans


def piece(page, rows, spans):
    return {"columns": ["Name", "Value"], "rows": rows, "layout": {"layout": "grid", "headerRows": 1},
            "page": page, "pageEnd": page, "grid": {"bbox": [10.0, 20.0, 300.0, 400.0]}, "mergedParts": 1,
            "itemId": page, "confidence": "high", "flags": [], "spans": spans, "gridHeaderRows": 1}


def test_merged_table_parts():
    prev = piece(1, [["a", "1"], ["b", "2"]], [[1, 0, 2, 1]])
    assert merge_tables(prev, piece(2, [["c", "3"], ["d", "4"], ["e", "5"]], [[0, 0, 1, 2], [2, 1, 1, 1]]))
    assert [(p["page"], p["rowStart"], p["rowCount"]) for p in prev["parts"]] == [(1, 0, 2), (2, 2, 3)]
    assert sum(p["rowCount"] for p in prev["parts"]) == len(prev["rows"]) == 5
    # page 2's data row 1 ("d") is grid row 2 there and row 1 + 3 of the merged table
    assert prev["spans"] == [[1, 0, 2, 1], [4, 1, 1, 1]]
    # a split row joined to the row above: the parts still add up, the spans become unknown
    prev = piece(1, [["a", "1"], ["b", "2"]], [])
    assert merge_tables(prev, piece(2, [["", "more"], ["c", "3"]], []))
    assert [(p["rowStart"], p["rowCount"]) for p in prev["parts"]] == [(0, 2), (2, 1)]
    assert prev["rows"][1] == ["b", "2 more"] and prev["spans"] is None


# ---------------------------------------------------------------- models

@pytest.fixture
def fake_chat(monkeypatch, tmp_path):
    sent = []

    def chat(model, messages, **kwargs):
        use = "vision" if messages[0].get("images") else "text"
        sent.append((model, use, messages[0]["content"][:40]))
        return SimpleNamespace(message=SimpleNamespace(content="{}"), prompt_eval_count=1, eval_count=1)

    monkeypatch.setattr(ollama, "chat", chat)
    monkeypatch.setattr(meaning, "TABLE_LLM_CACHE", tmp_path / "table_llm_cache")
    monkeypatch.setattr(llm, "LLM_CACHE", tmp_path / "llm_cache")
    return sent


def test_models_from_settings(models, tmp_path, fake_chat):
    configured = (config.TEXT_MODEL, config.VISION_MODEL)
    for text, vision in (("t-test", "v-test"), ("t-two", "v-two")):
        fake_chat.clear()
        out = process_pdf(EMBEDDED, tmp_path, Settings(table_llm="always", text_model=text, vision_model=vision),
                          models)
        used = {(m, use) for m, use, _ in fake_chat}
        assert (text, "text") in used, used                 # analysis
        assert {m for m, _, _ in fake_chat} == {text, vision}, used
        vision_prompts = [p for m, use, p in fake_chat if use == "vision"]
        assert len(vision_prompts) >= 2, fake_chat          # a picture and a table layout
        assert len(set(vision_prompts)) >= 2, vision_prompts
        doc = doc_json(Path(out["output"]))
        assert doc["processing"]["models"]["text"] == text
        assert doc["processing"]["models"]["tableStructure"] == vision
    assert (config.TEXT_MODEL, config.VISION_MODEL) == configured


def test_settings_defaults_follow_config(monkeypatch, fake_chat):
    s = Settings()
    assert (s.text_model, s.vision_model) == (config.TEXT_MODEL, config.VISION_MODEL)
    monkeypatch.setattr(config, "TEXT_MODEL", "changed-before-settings")
    facts = {"properties": {}, "outline": []}
    analyse({1: "Some text."}, [], facts, Settings(full_analysis=False), Run("defaults"))
    assert [m for m, _, _ in fake_chat] == ["changed-before-settings"]
