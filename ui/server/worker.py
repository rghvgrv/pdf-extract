"""The Docling worker process (5.2, 5.8): loads models once, runs one job at a time, sends events
and a heartbeat. Started with the spawn method; never imported by the app's own threads."""
import gc
import os
import threading
import time
from pathlib import Path

import psutil

TEST_HOOKS = "PDF_UI_TEST_HOOKS"


def kill_children():
    for child in psutil.Process().children(recursive=True):
        try:
            child.kill()
        except psutil.NoSuchProcess:
            pass


def worker_main(jobs_in, out, cancel_target, low_memory, ollama_host, heartbeat_s):
    os.environ["OLLAMA_HOST"] = ollama_host        # before pdf_extract imports the ollama client
    from dataclasses import fields

    from pdf_extract.config import Settings
    from pdf_extract.models import Models
    from pdf_extract.pipeline import process_pdf
    from pdf_extract.runlog import Cancelled, LowMemoryStop

    me = psutil.Process()
    current = {"job_id": None}

    def beat():
        while True:
            out.put({"type": "heartbeat", "job_id": current["job_id"], "ts": time.time()})
            time.sleep(heartbeat_s)

    threading.Thread(target=beat, daemon=True).start()
    out.put({"type": "worker_ready", "pid": os.getpid(), "rss": me.memory_info().rss})
    models, language, served = None, None, 0
    names = {f.name for f in fields(Settings)}
    while True:
        job = jobs_in.get()
        if job is None:
            break
        job_id = job["id"]
        current["job_id"] = job_id

        block = job.get("test_block_s") if os.environ.get(TEST_HOOKS) == "1" else None

        def send(event, job_id=job_id):
            out.put({"type": "event", "job_id": job_id, "event": event})
            if block and event["type"] == "step_start" and event["step"] == job.get("test_block_step", 4):
                time.sleep(block)          # test only: a blocking call with no checkpoint

        def should_stop(job_id=job_id):
            if cancel_target.value.decode() == job_id:
                return "cancel"
            return "low_memory" if low_memory.is_set() else None

        reply = {"job_id": job_id}
        try:
            settings = Settings(**{k: v for k, v in job["settings"].items() if k in names})
            if models is None or language != settings.language:
                models, language = Models(settings), settings.language
            run_dir = Path(job["run_dir"])
            run_dir.mkdir(parents=True, exist_ok=True)
            summary = process_pdf(Path(job["pdf"]), run_dir, settings, models,
                                  on_event=send, should_stop=should_stop)
            reply.update(type="job_done", summary=summary)
        except Cancelled:
            reply.update(type="job_stopped", stop_reason="cancel")
        except LowMemoryStop:
            reply.update(type="job_stopped", stop_reason="low_memory")
        except Exception as ex:
            reply.update(type="job_failed", error=f"{type(ex).__name__}: {ex}")
        kill_children()
        gc.collect()
        served += 1
        current["job_id"] = None
        reply.update(rss=me.memory_info().rss, jobs_served=served, pid=os.getpid())
        out.put(reply)
