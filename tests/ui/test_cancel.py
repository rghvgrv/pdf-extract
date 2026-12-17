"""5.8 cancellation and worker health."""
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ui import config
from ui.server.estimate import Estimate
from ui.server.memory import JobDiagnostics
from ui.server.worker import TEST_HOOKS
from tests.ui.helpers import EMBEDDED, SAMPLE, events, on_event, upload, wait


def job_states(client, job_id):
    return [e["job"]["status"] for e in events(client, job_id) if e["type"] == "job"]


def test_cancel_queued_job(client):
    first, second = upload(client, pdfs=(EMBEDDED, EMBEDDED))
    r = client.post(f"/api/jobs/{second['id']}/cancel")
    assert r.status_code == 202 and r.json()["status"] == "cancelled"
    client.post(f"/api/jobs/{first['id']}/cancel")
    wait(client, first["id"])
    assert not [e for e in events(client, second["id"]) if e["type"] != "job"]   # never reached the worker


def test_cancel_in_stage_3_is_cooperative(client, monkeypatch):
    job = upload(client, pdfs=(SAMPLE,))[0]
    on_event(monkeypatch, client, "step_start", 3, lambda mgr, job_id: mgr.cancel(job_id))
    end = wait(client, job["id"])
    assert end["status"] == "cancelled" and end["cancel_forced"] is False and end["stop_reason"] == "cancel"
    assert ("step_start", 4) not in [(e["type"], e.get("step")) for e in events(client, job["id"])]


def test_forced_cancel_of_a_blocking_stage(make_client, monkeypatch):
    monkeypatch.setenv(TEST_HOOKS, "1")
    monkeypatch.setattr(config, "CANCEL_GRACE_S", 3)
    client = make_client()
    earlier = wait(client, upload(client)[0]["id"])
    assert earlier["status"] == "done"
    # other settings than `earlier`, so neither upload is answered as a duplicate of it
    blocking = upload(client, test_block_s=600, test_block_step=4, overrides={"clean_scans": False})[0]
    after = upload(client, overrides={"ocr": False})[0]
    running = wait(client, blocking["id"], check=lambda j: j["current_step"] == 4)
    pid = client.app.state.manager.worker["pid"]
    asked = time.time()
    first = client.post(f"/api/jobs/{blocking['id']}/cancel")
    second = client.post(f"/api/jobs/{blocking['id']}/cancel")
    assert first.status_code == second.status_code == 202 and second.json()["status"] == "cancelling"
    end = wait(client, blocking["id"], timeout=config.CANCEL_GRACE_S + 10)
    assert time.time() - asked <= config.CANCEL_GRACE_S + 10
    assert end["status"] == "cancelled" and end["cancel_forced"] and end["partial"], end
    assert job_states(client, blocking["id"]).count("cancelling") == 1
    mgr = client.app.state.manager
    assert Path(running["output_dir"]).is_dir()
    assert (mgr.dirs["events"] / f"{blocking['id']}.jsonl").exists()
    assert (mgr.dirs["diagnostics"] / f"{blocking['id']}.json").exists()
    nxt = wait(client, after["id"])
    assert nxt["status"] == "done" and nxt["diagnostics"]["worker"]["pid"] != pid
    again = client.get(f"/api/jobs/{earlier['id']}").json()
    assert again["status"] == "done" and again["summary"] == earlier["summary"]
    assert Path(again["output_dir"], "document.json").exists()
    # cancel after done: 409, still done
    r = client.post(f"/api/jobs/{earlier['id']}/cancel")
    assert r.status_code == 409 and r.json()["status"] == "done"
    assert client.get(f"/api/jobs/{earlier['id']}").json()["status"] == "done"


class FakeProc:
    def __init__(self, pid):
        self.pid, self.exitcode = pid, None

    def is_alive(self):
        return True

    def join(self, timeout=None):
        pass


class FakeQueue:
    def get(self, timeout=None):
        time.sleep(timeout or 0)
        raise Exception("empty")

    get_nowait = get

    def put(self, item):
        pass


def test_done_right_after_cancel_wins(client, tmp_path, fake_memory):
    """The worker reports done just after a cancel request: the job is done, and the cancel target
    is cleared so it cannot reach the next job."""
    mgr = client.app.state.manager
    fake_memory.manager = 0.1          # the dispatch gate holds the job: no real worker starts
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        job = upload(client, overrides={"ocr": False})[0]
        with mgr.lock:
            mgr.queue.remove(job["id"])
            mgr.worker = {"proc": FakeProc(sleeper.pid), "pid": sleeper.pid, "in": FakeQueue(), "out": FakeQueue(),
                          "language": "en", "served": 0, "baseline_rss": None, "start_rss": None,
                          "last_rss": None, "heartbeat": time.time(), "started": time.time(), "part": "docling"}
            mgr.active = {"id": job["id"], "run_dir": str(tmp_path), "pid": sleeper.pid, "part": "docling",
                          "diag": JobDiagnostics(3.5, False), "estimate": Estimate(job["settings"], 1)}
            mgr.transition(job["id"], status="running")
            assert mgr.cancel(job["id"])["status"] == "cancelling"     # (the endpoint would wait for this lock)
            assert mgr.cancel_target.value.decode() == job["id"]
            mgr._handle({"type": "job_done", "job_id": job["id"], "summary": {"output": str(tmp_path)},
                         "rss": 1, "jobs_served": 1, "pid": sleeper.pid}, mgr.worker)
            assert mgr.cancel_target.value == b""
            mgr._handle({"type": "job_stopped", "job_id": job["id"], "stop_reason": "cancel",
                         "rss": 1, "jobs_served": 1}, mgr.worker)        # late: ignored
            mgr.worker = None
        end = client.get(f"/api/jobs/{job['id']}").json()
        assert end["status"] == "done" and end["cancel_requested_at"]
    finally:
        sleeper.kill()


def test_cancel_for_a_never_stops_b(client, monkeypatch):
    a, b = upload(client, pdfs=(EMBEDDED, EMBEDDED))
    on_event(monkeypatch, client, "step_end", 7, lambda mgr, job_id: job_id == a["id"] and mgr.cancel(job_id))
    end_a, end_b = wait(client, a["id"]), wait(client, b["id"])
    assert end_a["status"] in ("done", "cancelled")       # the cancel raced A's end
    assert end_b["status"] == "done", end_b


def test_silent_worker_keeps_running(client, monkeypatch):
    monkeypatch.setattr(config, "HEARTBEAT_STALE_S", 0.3)    # the worker beats every 5 s
    job = upload(client)[0]
    seen = []
    end = wait(client, job["id"], check=lambda j: seen.append(j.get("worker_not_responding")) and False)
    assert True in seen and end["status"] == "done"


def test_cancel_kills_mineru_and_its_child(make_client, monkeypatch, tmp_path):
    """Fake MinerU binary (a process with a child, both sleeping): cancel stops the whole tree."""
    import json
    import psutil
    monkeypatch.setenv(TEST_HOOKS, "1")
    client = make_client()
    fake = Path(__file__).parent / "fixtures" / "fake_mineru.py"
    job = upload(client, pdfs=(EMBEDDED,), engine="mineru", test_mineru_cmd=[sys.executable, str(fake)])[0]
    end = time.time() + 120
    while not list((tmp_path / "output").rglob("pids.json")) and time.time() < end:
        time.sleep(0.2)
    pids = json.loads(next((tmp_path / "output").rglob("pids.json")).read_text())
    assert all(psutil.pid_exists(p) for p in pids)
    start = time.time()
    assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 202
    final = wait(client, job["id"], timeout=60)
    assert final["status"] == "cancelled" and final["cancel_forced"] is False
    assert time.time() - start < config.CANCEL_GRACE_S
    gone = time.time() + 5
    while any(psutil.pid_exists(p) for p in pids) and time.time() < gone:
        time.sleep(0.2)
    assert not any(psutil.pid_exists(p) for p in pids)
