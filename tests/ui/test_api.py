"""5.9: the API with the real worker, Fast preset, Doc/embedded-images-tables.pdf."""
import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import psutil
import pymupdf
import pytest

from pdf_extract import config as pconfig
from ui import config
from tests.ui.helpers import EMBEDDED, events, upload, wait
from ui.server.app import inspect_pdf


def sse(client, job_id, last=None):
    headers = {"Last-Event-ID": str(last)} if last is not None else {}
    out, cur = [], {}
    with client.stream("GET", f"/api/jobs/{job_id}/events", headers=headers) as r:
        for line in r.iter_lines():
            if line.startswith("id: "):
                cur["id"] = int(line[4:])
            elif line.startswith("event: "):
                cur["event"] = line[7:]
            elif line.startswith("data: "):
                cur["data"] = json.loads(line[6:])
            elif not line and cur:
                out.append(cur)
                cur = {}
    return out


def test_run_stream_and_export(client):
    job = upload(client)[0]
    assert job["status"] == "queued"
    seen = set()
    done = wait(client, job["id"], check=lambda j: seen.add(j["status"]) and False)
    assert {"running"} <= seen | {done["status"]} and done["status"] == "done", done
    assert done["summary"]["tables"] == 1
    # the event stream: step_start 1-7 in order, ending with the job done
    stream = sse(client, job["id"])
    starts = [e["data"]["step"] for e in stream if e["event"] == "step_start"]
    assert starts == list(range(1, 8))
    assert stream[-1]["event"] == "job" and stream[-1]["data"]["job"]["status"] == "done"
    ids = [e["id"] for e in stream]
    assert ids == sorted(set(ids))
    again = sse(client, job["id"], last=ids[len(ids) // 2])
    assert [e["id"] for e in again] == ids[len(ids) // 2 + 1:]
    assert sse(client, job["id"], last=ids[-1]) == []
    # export
    r = client.get(f"/api/jobs/{job['id']}/export.zip")
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "document.md" in names and "document.json" in names
    assert any(n.startswith("tables/") for n in names) and "diagnostics.json" in names
    # files: inside the output folder only
    assert client.get(f"/api/jobs/{job['id']}/files/document.md").status_code == 200
    for bad in ("../../x", "..%2F..%2Fx", "%2E%2E/%2E%2E/jobs.sqlite"):
        assert client.get(f"/api/jobs/{job['id']}/files/{bad}").status_code == 404, bad
    assert client.get(f"/api/jobs/{job['id']}/document").json()["tables"][0]["rows"] > 0
    listed = client.get(f"/api/jobs/{job['id']}/files").json()
    assert "document.md" in listed and "tables/table_1.csv" in listed
    assert client.get("/api/limits").json()["cancel_grace_s"] == config.CANCEL_GRACE_S
    assert client.get("/api/nothing-here").status_code == 404           # unknown API paths are not the SPA
    # the same file and settings again: the finished job, not a new run
    dup = upload(client)[0]
    assert dup["duplicate_of"] == job["id"]
    # ...but only while its output is still there: without document.json it runs fresh
    out = Path(done["output_dir"]) / "document.json"
    out.rename(out.with_suffix(".gone"))
    fresh = upload(client)[0]
    assert "duplicate_of" not in fresh and fresh["id"] != job["id"]
    client.post(f"/api/jobs/{fresh['id']}/cancel")
    wait(client, fresh["id"])


def test_cancel_then_next_job_runs(client):
    first, second = upload(client, pdfs=(EMBEDDED, EMBEDDED))
    wait(client, first["id"], until={"running"})
    wait(client, first["id"], check=lambda j: (j["current_step"] or 0) >= 1)
    assert client.post(f"/api/jobs/{first['id']}/cancel").status_code == 202
    assert wait(client, first["id"])["status"] == "cancelled"
    assert wait(client, second["id"])["status"] == "done"


def test_killed_worker_fails_job_and_queue_continues(client):
    first, second = upload(client, pdfs=(EMBEDDED, EMBEDDED))
    wait(client, first["id"], check=lambda j: (j["current_step"] or 0) >= 1)
    psutil.Process(client.app.state.manager.worker["pid"]).kill()
    failed = wait(client, first["id"])
    assert failed["status"] == "failed" and failed["stop_reason"] == "worker_crash", failed
    assert "worker stopped unexpectedly" in failed["error"]
    assert wait(client, second["id"])["status"] == "done"


def test_pdf_with_bytes_before_its_header_is_accepted():
    # some exporters put bytes before %PDF-; readers look for it in the first 1024 bytes
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "hello")
    assert inspect_pdf("x.pdf", b"\xac\xed\x00\x05ur\x00\x13[Ljava.lang.Object;" + doc.tobytes())[0] == 1


def test_bad_uploads_get_422(client, tmp_path, monkeypatch):
    r = client.post("/api/jobs", files=[("files", ("x.pdf", b"hello", "application/pdf"))])
    assert r.status_code == 422 and "cannot be read" in r.text
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "secret")
    locked = tmp_path / "locked.pdf"
    doc.save(locked, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    r = client.post("/api/jobs", files=[("files", ("locked.pdf", locked.read_bytes(), "application/pdf"))])
    assert r.status_code == 422 and "password protected" in r.text
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 0.01)
    r = client.post("/api/jobs", files=[("files", (EMBEDDED.name, EMBEDDED.read_bytes(), "application/pdf"))])
    assert r.status_code == 422 and "larger than" in r.text
    assert client.get("/api/jobs").json() == []


class Tags(BaseHTTPRequestHandler):
    models = []

    def do_GET(self):
        body = json.dumps({"models": [{"name": m} for m in self.models]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def ollama_stub(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), Tags)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "OLLAMA_HOST", f"http://127.0.0.1:{server.server_port}")
    yield Tags
    server.shutdown()


def test_setup_check(client, ollama_stub, monkeypatch, fake_memory):
    fake_memory.available = 15
    ollama_stub.models = [pconfig.TEXT_MODEL, pconfig.VISION_MODEL]
    r = client.get("/api/setup").json()
    assert r["ollama"]["running"] and r["recommended"]["preset"] == "full" and r["pull_commands"] == []
    ollama_stub.models = [pconfig.VISION_MODEL]
    r = client.get("/api/setup").json()
    assert r["recommended"]["preset"] == "fast" and r["pull_commands"] == [f"ollama pull {pconfig.TEXT_MODEL}"]
    monkeypatch.setattr(config, "OLLAMA_HOST", "http://127.0.0.1:9")       # nothing listens there
    r = client.get("/api/setup").json()
    assert not r["ollama"]["running"] and r["recommended"]["preset"] == "fast"
    assert any("ollama serve" in w for w in r["warnings"])
    assert set(r["system"]) >= {"os", "cpu_name", "cores", "threads", "ram_total_gb", "ram_available_gb",
                                "gpus", "nvidia", "disk_free_gb", "on_battery"}


@pytest.mark.parametrize("scans, shown", [([], b"upright"), ([{"rotatedQuarterTurns": 0}], b"upright"),
                                          ([{"rotatedQuarterTurns": 1}], b"scans_cleaned")])
def test_the_viewer_gets_the_pages_as_the_run_turned_them(client, tmp_path, scans, shown):
    folder = tmp_path / "run"
    folder.mkdir()
    for name in ("upright", "scans_cleaned"):
        (folder / f"{name}.pdf").write_bytes(name.encode())
    (folder / "document.json").write_text(json.dumps({"scans": scans}))
    client.app.state.store.insert({"id": "j", "filename": "a.pdf", "status": "done", "output_dir": str(folder)})
    assert client.get("/api/jobs/j/pdf").content == shown
