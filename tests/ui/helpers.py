"""Helpers for the UI backend tests: paths, upload, wait, events, hooks inside the manager."""
import json
import threading
import time
from pathlib import Path

DOC = Path(__file__).resolve().parents[2] / "Doc"
EMBEDDED, SAMPLE = DOC / "embedded-images-tables.pdf", DOC / "sample-tables.pdf"
TERMINAL = {"done", "failed", "cancelled"}


class FakeMemory:
    """available / disk in GB; `manager`, when set, is what the job manager's own thread sees
    (dispatch gate, monitor), so a job can pass the submit gate and then wait at dispatch."""

    def __init__(self):
        self.available, self.disk, self.manager = 16.0, 100.0, None

    def available_gb(self):
        if self.manager is not None and threading.current_thread().name == "job-manager":
            return self.manager
        return self.available


def upload(client, pdfs=(EMBEDDED,), expect=201, **settings):
    settings.setdefault("preset", "fast")
    files = [("files", (p.name, p.read_bytes(), "application/pdf")) for p in pdfs]
    r = client.post("/api/jobs", files=files, data={"settings": json.dumps(settings)})
    assert r.status_code == expect, r.text
    return r.json()


def wait(client, job_id, until=TERMINAL, timeout=600, check=None):
    """Poll a job until its status is in `until` (or check(job) is true); returns the job."""
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in until or (check and check(job)):
            return job
        time.sleep(0.25)
    raise AssertionError(f"job {job_id} still {job['status']} after {timeout} s")


def events(client, job_id):
    return client.app.state.manager.events_for(job_id)


def on_event(monkeypatch, client, step_type, step, action):
    """Call action(manager, job_id) inside the manager the moment the job reports (step_type, step)."""
    mgr = client.app.state.manager
    orig = mgr._event

    def hooked(a, e):
        orig(a, e)
        if e["type"] == step_type and e.get("step") == step:
            action(mgr, a["id"])
    monkeypatch.setattr(mgr, "_event", hooked)
