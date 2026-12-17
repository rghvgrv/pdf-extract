"""5.7 memory gate, states, recycling and diagnostics (fake memory probe; real worker where stated)."""
import ollama
import pytest

from ui import config
from ui.server import memory
from tests.ui.helpers import EMBEDDED, SAMPLE, events, on_event, upload, wait


@pytest.fixture
def quick(monkeypatch):
    """Short timers so the tests do not wait for the production values."""
    monkeypatch.setattr(config, "CANCEL_GRACE_S", 2)
    monkeypatch.setattr(config, "WAITING_RECHECK_S", 0.5)
    monkeypatch.setattr(config, "MONITOR_INTERVAL_S", 0.1)


def run_span(evs):
    """(ts running, ts finished) of a job from its `job` events."""
    states = [(e["ts"], e["job"]["status"]) for e in evs if e["type"] == "job"]
    start = next(ts for ts, s in states if s == "running")
    end = next(ts for ts, s in states if s in ("done", "failed", "cancelled"))
    return start, end


def test_gate_409_and_force(client, fake_memory, quick):
    fake_memory.available = 4.0
    r = client.post("/api/jobs", files=[("files", (EMBEDDED.name, EMBEDDED.read_bytes(), "application/pdf"))],
                    data={"settings": '{"preset": "standard"}'})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["needs_confirm"] and detail["suggested_preset"] == "fast" and "GB available" in detail["message"]
    fake_memory.available = 2.0
    detail = upload(client, expect=409)["detail"]
    assert detail["suggested_preset"] == "fast" and detail["suggested_overrides"] == {"ocr": False}
    job = upload(client, force=True)[0]
    assert job["forced"]
    wait(client, job["id"], check=lambda j: (j["current_step"] or 0) >= 1)
    client.post(f"/api/jobs/{job['id']}/cancel")
    wait(client, job["id"])
    assert client.get(f"/api/jobs/{job['id']}/diagnostics").json()["started_below_estimate"] is True


def test_disk_507(client, fake_memory):
    fake_memory.disk = 1.0
    r = client.post("/api/jobs", files=[("files", (EMBEDDED.name, EMBEDDED.read_bytes(), "application/pdf"))],
                    data={"settings": '{"preset": "fast", "force": true}'})
    assert r.status_code == 507


def test_waits_while_memory_low_then_starts(client, fake_memory, quick):
    fake_memory.manager = 2.0                     # the submit gate sees 16 GB, dispatch sees 2 GB
    job = upload(client)[0]
    held = wait(client, job["id"], check=lambda j: j["waiting_reason"])
    assert held["status"] == "queued" and "2.0 GB available" in held["waiting_reason"]
    fake_memory.manager = None
    running = wait(client, job["id"], until={"running", "done"})
    assert running["waiting_reason"] is None
    client.post(f"/api/jobs/{job['id']}/cancel")
    wait(client, job["id"])


def test_short_dip_changes_nothing(monkeypatch):
    monkeypatch.setattr(config, "MEMORY_SUSTAIN_S", 20)
    m = memory.MemoryStates()
    assert m.update(1.0, False, now=0) is None
    assert m.update(1.0, False, now=15) is None
    assert m.update(3.0, False, now=16) is None          # back up before 20 s: nothing happened
    assert m.update(1.0, False, now=17) is None
    assert m.update(1.0, False, now=36) is None          # the dip restarted at 17
    assert m.update(1.0, False, now=37.5) == "low"
    assert m.update(0.5, False, now=60) is None          # critical only while a job runs
    assert m.update(0.5, True, now=61) is None
    assert m.update(0.5, True, now=81) == "critical"
    assert m.update(1.0, True, now=90) is None           # stays until memory is back for 20 s
    assert m.update(3.0, True, now=91) is None
    assert m.update(3.0, True, now=111) == "normal"


def test_critical_in_stage_3_stops_at_next_stage(client, fake_memory, quick, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_SUSTAIN_S", 0)
    first, second = upload(client, pdfs=(SAMPLE, EMBEDDED))
    fired = []

    def squeeze(mgr, job_id):
        if not fired:
            fired.append(job_id)
            fake_memory.available = 0.5
    on_event(monkeypatch, client, "step_start", 3, squeeze)
    stopped = wait(client, first["id"])
    assert stopped["status"] == "failed" and stopped["stop_reason"] == "low_memory", stopped
    steps = [(e["type"], e["step"]) for e in events(client, first["id"]) if e["type"].startswith("step_")]
    assert steps[-1] == ("step_end", 3) and ("step_start", 4) not in steps
    assert stopped["partial"] and stopped["diagnostics"]["memory_states"][-1]["state"] == "critical"
    assert client.get(f"/api/jobs/{first['id']}/diagnostics").json()["stages"]
    held = wait(client, second["id"], check=lambda j: j["waiting_reason"])
    assert held["status"] == "queued" and client.get("/api/memory").json()["queue_paused"]
    fake_memory.available = 16.0
    assert wait(client, second["id"])["status"] == "done"


def test_five_jobs_reuse_diagnostics_and_one_at_a_time(client):
    jobs = upload(client, pdfs=[EMBEDDED] * 5)
    done = [wait(client, j["id"]) for j in jobs]
    assert all(j["status"] == "done" for j in done), [j["error"] for j in done]
    workers = [j["diagnostics"]["worker"] for j in done]
    recycled = any(w["recycled_after"] for w in workers)
    rss1, rss5 = workers[0]["rss_gb_after"], workers[4]["rss_gb_after"]
    assert recycled or rss5 <= rss1 + config.WORKER_RSS_GROWTH_GB, workers
    for j in done:                                       # before and after values for all 7 stages
        stages = j["diagnostics"]["stages"]
        assert [s["step"] for s in stages] == list(range(1, 8))
        assert all(s.get(k) is not None for s in stages
                   for k in ("available_before", "available_after", "worker_rss_before", "worker_rss_after"))
    spans = sorted(run_span(events(client, j["id"])) for j in jobs)
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), spans


def test_worker_max_jobs(client, monkeypatch):
    monkeypatch.setattr(config, "WORKER_MAX_JOBS", 2)
    done = [wait(client, j["id"]) for j in upload(client, pdfs=[EMBEDDED] * 3)]
    pids = [j["diagnostics"]["worker"]["pid"] for j in done]
    assert pids[0] == pids[1] != pids[2], pids
    assert done[1]["diagnostics"]["worker"]["recycled_after"]


def test_recycle_when_free_memory_low(client, monkeypatch):
    monkeypatch.setattr(config, "REUSE_MIN_FREE_GB", 100)    # above the fake 16 GB
    done = [wait(client, j["id"]) for j in upload(client, pdfs=[EMBEDDED] * 2)]
    first, second = (j["diagnostics"]["worker"] for j in done)
    assert first["recycled_after"] and second["recycled_after"] and first["pid"] != second["pid"]
    assert second["rss_gb_start"] < first["rss_gb_after"]


def test_ollama_unload(client, monkeypatch):
    calls = []

    class Client:
        def __init__(self, host, timeout):
            self.host = host

        def generate(self, model, keep_alive):
            calls.append((model, keep_alive))
            if model == "broken":
                raise ConnectionError("refused")
    monkeypatch.setattr(ollama, "Client", Client)
    mgr = client.app.state.manager
    mgr.unload_models("job-x", {"llm": True, "vision": True, "table_llm": "auto",
                                "text_model": "t-model", "vision_model": "v-model"})
    assert calls == [("t-model", 0), ("v-model", 0)]
    mgr.unload_models("job-y", {"llm": True, "vision": False, "table_llm": "off",
                                "text_model": "broken", "vision_model": "v-model"})
    warnings = [e for e in mgr.events_for("job-y") if e["type"] == "warning"]
    assert len(warnings) == 1 and "could not unload broken" in warnings[0]["message"]
    calls.clear()
    mgr.unload_models("job-z", {"llm": False, "vision": False, "table_llm": "off",
                                "text_model": "t", "vision_model": "v"})
    assert calls == []
