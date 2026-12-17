"""8.7 MinerU integration: real MinerU (basic tier) through the API. Skipped when MinerU is missing.
Each test runs MinerU on CPU and takes about a minute; the Both test runs Docling first (2-3 min)."""
import time

import psutil
import pytest

from tests.ui.helpers import EMBEDDED, SAMPLE, upload, wait
from ui import config
from ui.server import setup_check

pytestmark = [pytest.mark.mineru,
              pytest.mark.skipif(not setup_check.mineru_status()["models_ok"].get("basic"),
                                 reason="MinerU with basic models is not installed (.mineru, 8.1)")]


def test_mineru_job_finishes(client):
    job = upload(client, pdfs=(EMBEDDED,), engine="mineru")[0]
    end = wait(client, job["id"], timeout=900)
    assert end["status"] == "done", end["error"]
    s = end["mineru_summary"]
    assert s["mineruVersion"].startswith("4.") and s["tier"] == "basic" and s["tables"] >= 1
    assert end["summary"] == s and end["output_dir"] is None
    doc = client.get(f"/api/jobs/{job['id']}/document?engine=mineru").json()
    assert doc["engine"] == "mineru" and doc["quality"]["textRetention"] is not None
    steps = [e["title"] for e in client.app.state.manager.events_for(job["id"]) if e["type"] == "step_start"]
    assert steps == ["1/3 Parse (MinerU)", "2/3 Normalize", "3/3 Accuracy check"]


def test_cancel_during_parse_removes_the_mineru_tree(client):
    job = upload(client, pdfs=(SAMPLE,), engine="mineru")[0]
    mgr = client.app.state.manager
    end = time.time() + 120
    while time.time() < end:
        with mgr.lock:
            a = mgr.active
            cli = a and a["diag"].worker_info.get("mineru_cli_pid")
        if cli:
            break
        time.sleep(0.2)
    time.sleep(3)                                         # MinerU is loading its models now
    tree = [cli] + [p.pid for p in psutil.Process(cli).children(recursive=True)] + [a["diag"].worker_info["mineru_pid"]]
    start = time.time()
    client.post(f"/api/jobs/{job['id']}/cancel")
    final = wait(client, job["id"], timeout=120)
    assert final["status"] == "cancelled"
    while any(psutil.pid_exists(p) for p in tree) and time.time() - start < config.CANCEL_GRACE_S:
        time.sleep(0.2)
    assert not any(psutil.pid_exists(p) for p in tree)
    assert time.time() - start < config.CANCEL_GRACE_S
    nxt = upload(client, pdfs=(EMBEDDED,))[0]              # the next job runs
    assert wait(client, nxt["id"], timeout=900)["status"] == "done"


def test_both_on_sample_tables_matches_or_lists_every_table(client):
    job = upload(client, pdfs=(SAMPLE,), engine="both")[0]
    end = wait(client, job["id"], timeout=1500)
    assert end["status"] == "done", end["error"]
    assert end["summary"]["tables"] == 29 and end["mineru_summary"]["tables"] >= 1
    cmp = client.get(f"/api/jobs/{job['id']}/compare").json()
    for side, n in (("docling", end["summary"]["tables"]), ("mineru", end["mineru_summary"]["tables"])):
        seen = [i for m in cmp["matches"] for i in m[side]] + [u["id"] for u in cmp["unmatched"][side]]
        assert sorted(seen) == sorted(f"t{k}" for k in range(1, n + 1))
    assert client.get(f"/api/jobs/{job['id']}/document?engine=mineru").status_code == 200
    engines = {e.get("engine", "docling") for e in client.app.state.manager.events_for(job["id"])
               if e["type"] == "step_start"}
    assert engines == {"docling", "mineru"}
