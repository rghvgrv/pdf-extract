"""The MinerU part of a job (8.3), in a short-lived spawn process started by the JobManager, so
everything it used is freed when it exits. Stages: 1 Parse (MinerU), 2 Normalize, 3 Accuracy check,
and 4 Compare for Both jobs. Messages use the Docling worker's format, events carry engine "mineru"."""
import os
import threading
import time
from pathlib import Path

import psutil

TEST_HOOKS = "PDF_UI_TEST_HOOKS"


def mineru_main(job, out, cancel_target, low_memory, heartbeat_s, bin_cmd, timeout_s):
    from pdf_extract.runlog import Cancelled, LowMemoryStop
    from ui.engines import compare, mineru_adapter, mineru_runner

    job_id = job["id"]
    me = psutil.Process()
    if os.environ.get(TEST_HOOKS) == "1" and job.get("test_mineru_cmd"):
        bin_cmd = job["test_mineru_cmd"]          # test only: a fake MinerU binary (5.8)

    def beat():
        while True:
            out.put({"type": "heartbeat", "job_id": job_id, "ts": time.time()})
            time.sleep(heartbeat_s)

    threading.Thread(target=beat, daemon=True).start()

    def send(event):
        out.put({"type": "event", "job_id": job_id, "event": {**event, "engine": "mineru", "ts": time.time()}})

    def should_stop():
        if cancel_target.value.decode() == job_id:
            return "cancel"
        return "low_memory" if low_memory.is_set() else None

    total = 4 if job.get("docling_dir") else 3
    state = {"step": None}

    def step(n, title, fn):
        stop = should_stop()
        if stop == "cancel":
            raise Cancelled()
        if stop == "low_memory":
            raise LowMemoryStop()
        state["step"] = n
        name = f"{n}/{total} {title}"
        send({"type": "step_start", "step": n, "title": name})
        start = time.time()
        result = fn()
        seconds = round(time.time() - start, 2)
        send({"type": "step_end", "step": n, "title": name, "seconds": seconds, "result": result or ""})
        return seconds

    run_dir, pdf, tier = Path(job["run_dir"]), Path(job["pdf"]), job["tier"]
    out_dir = Path(job["out_dir"])
    raw_dir = out_dir / "raw"
    found = {}
    reply = {"job_id": job_id}
    started = time.time()
    try:
        def parse():
            log = lambda line: send({"type": "log", "step": 1, "message": line})
            mineru_runner.run(bin_cmd, pdf, raw_dir, tier, log, should_stop, timeout_s,
                              on_start=lambda pid: out.put({"type": "mineru_started", "job_id": job_id, "pid": pid}))
            return f"tier {tier}"

        def normalize():
            found["doc"] = mineru_adapter.convert(raw_dir, out_dir, pdf, tier, job.get("mineru_version"))
            d = found["doc"]
            return f"{len(d['tables'])} tables, {len(d['images'])} images"

        def accuracy():
            found["doc"] = mineru_adapter.add_quality(raw_dir, out_dir, pdf)
            q = found["doc"]["quality"]
            return f"text kept {q['textRetention']} %; {len(q['toCheck'])} pages to check"

        def compare_step():
            result = compare.compare_folders(job["docling_dir"], out_dir, pdf)
            compare.save(result, run_dir / "compare.json")
            s = result["summary"]
            return f"{s['matched']} matched, {s['only_docling']} only Docling, {s['only_mineru']} only MinerU"

        step(1, "Parse (MinerU)", parse)
        step(2, "Normalize", normalize)
        step(3, "Accuracy check", accuracy)
        if job.get("docling_dir"):
            step(4, "Compare", compare_step)
        d, q = found["doc"], found["doc"]["quality"]
        reply.update(type="job_done", summary={
            "file": pdf.name, "engine": "mineru", "mineruVersion": d["mineruVersion"], "tier": tier,
            "textRetention": q["textRetention"], "toCheck": len(q["toCheck"]), "tables": len(d["tables"]),
            "charts": 0, "images": len(d["images"]), "issues": 0,
            "timeSeconds": round(time.time() - started, 2), "output": str(out_dir)})
    except Cancelled:
        reply.update(type="job_stopped", stop_reason="cancel")
    except LowMemoryStop:
        reply.update(type="job_stopped", stop_reason="low_memory")
    except Exception as ex:
        send({"type": "error", "step": state["step"], "message": f"{type(ex).__name__}: {ex}"})
        reply.update(type="job_failed", error=f"{type(ex).__name__}: {ex}")
    reply.update(rss=me.memory_info().rss, jobs_served=1, pid=os.getpid())
    out.put(reply)
