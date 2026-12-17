"""JobManager (5.2, 5.7, 5.8): the queue, job states, one Docling worker process, memory gate and
monitoring, cancellation and recycling. One loop thread does the work; API calls share its lock."""
import json
import multiprocessing as mp
import shutil
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import psutil

from ui import config
from ui.server import memory
from ui.server.estimate import Estimate
from ui.server.worker import worker_main

TERMINAL = {"done", "failed", "cancelled"}


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def has_files(folder):
    return bool(folder) and Path(folder).is_dir() and any(p.is_file() for p in Path(folder).rglob("*"))


def kill_tree(proc_or_pid, wait=None):
    """Children first, then the process: terminate, wait, kill."""
    wait = config.TERMINATE_WAIT_S if wait is None else wait
    pid = getattr(proc_or_pid, "pid", proc_or_pid)
    try:
        root = psutil.Process(pid)
        procs = root.children(recursive=True) + [root]
    except psutil.NoSuchProcess:
        return
    for p in procs:
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(procs, timeout=wait)
    for p in alive:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(alive, timeout=wait)


def models_used(settings):
    used = []
    if settings.get("llm"):
        used.append(settings["text_model"])
    if (settings.get("vision") or settings.get("table_llm", "off") != "off") and settings["vision_model"] not in used:
        used.append(settings["vision_model"])
    return used


class Conflict(Exception):
    pass


class JobManager:
    def __init__(self, store, data_dir, output_root):
        self.store, self.output_root = store, Path(output_root)
        self.dirs = {k: Path(data_dir) / k for k in ("uploads", "events", "diagnostics")}
        for d in self.dirs.values():
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.ctx = mp.get_context("spawn")
        self.cancel_target = self.ctx.Array("c", 32)
        self.low_memory = self.ctx.Event()
        self.queue, self.events, self.extra = deque(), {}, {}
        self.worker = self.active = None
        self.mem = memory.MemoryStates()
        self.last_sample = self.next_gate = 0.0
        self.idle_since = time.time()
        self.stopping = False
        self.thread = None

    # ------------------------------------------------------------ lifecycle

    def start(self):
        for job in reversed(self.store.all()):             # oldest first
            if job["status"] == "queued":
                self.queue.append(job["id"])
            elif job["status"] in ("running", "cancelling"):
                partial = has_files(job["output_dir"])
                if job["status"] == "running":
                    self.store.update(job["id"], status="failed", error="app restarted", partial=partial,
                                      finished_at=now_iso())
                else:
                    self.store.update(job["id"], status="cancelled", partial=partial, finished_at=now_iso())
        self.thread = threading.Thread(target=self._loop, name="job-manager", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping = True
        if self.thread:
            self.thread.join(timeout=5)
        with self.lock:
            if self.worker:
                kill_tree(self.worker["proc"].pid)
                self.worker = None

    # ------------------------------------------------------------ events and states

    def events_for(self, job_id):
        with self.lock:
            if job_id not in self.events:
                path = self.dirs["events"] / f"{job_id}.jsonl"
                self.events[job_id] = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] \
                    if path.exists() else []
            return list(self.events[job_id])

    def emit(self, job_id, event):
        with self.lock:
            self.events_for(job_id)                      # loads the job's events once
            evs = self.events[job_id]
            event = {**event, "ts": event.get("ts", time.time()), "id": len(evs)}
            evs.append(event)
            with open(self.dirs["events"] / f"{job_id}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    def view(self, job):
        if job and self.active and self.active["id"] == job["id"]:
            stale = self.active.get("stale", False)
            w = self.worker
            silent = round(time.time() - w["heartbeat"]) if stale and w else None
            job = {**job, "worker_not_responding": stale, "worker_silent_s": silent}
        return job

    def transition(self, job_id, **fields):
        """Every job change: database row and `job` event together. Terminal jobs never move."""
        with self.lock:
            job = self.store.get(job_id)
            if job is None:
                return None
            if job["status"] in TERMINAL and "status" in fields:
                return job
            self.store.update(job_id, **fields)
            job = self.view(self.store.get(job_id))
            self.emit(job_id, {"type": "job", "job": job})
            return job

    def create(self, job, test_opts=None):
        with self.lock:
            self.store.insert({**job, "status": "queued", "created_at": now_iso()})
            if test_opts:
                self.extra[job["id"]] = test_opts
            self.queue.append(job["id"])
            self.next_gate = 0.0
            self.emit(job["id"], {"type": "job", "job": self.store.get(job["id"])})
            return self.store.get(job["id"])

    def cancel(self, job_id):
        with self.lock:
            job = self.store.get(job_id)
            if job is None:
                return None
            if job["status"] == "queued":
                self.queue.remove(job_id)
                return self.transition(job_id, status="cancelled", stop_reason="cancel", waiting_reason=None,
                                       cancel_requested_at=now_iso(), finished_at=now_iso())
            if job["status"] == "running":
                self.cancel_target.value = job_id.encode()
                self.active["cancel_at"] = time.time()
                return self.transition(job_id, status="cancelling", cancel_requested_at=now_iso())
            if job["status"] == "cancelling":
                return self.view(job)
            raise Conflict(job["status"])

    def force_start(self, job_id):
        with self.lock:
            job = self.store.get(job_id)
            if job and job["status"] == "queued":
                self.next_gate = 0.0
                return self.transition(job_id, forced=True)
            return job

    def delete_files(self, job):
        shutil.rmtree(self.dirs["uploads"] / job["id"], ignore_errors=True)
        for f in (self.dirs["events"] / f"{job['id']}.jsonl", self.dirs["diagnostics"] / f"{job['id']}.json"):
            f.unlink(missing_ok=True)
        run = self.run_root(job["output_dir"])
        if run is not None:
            shutil.rmtree(run, ignore_errors=True)
        self.events.pop(job["id"], None)

    def run_root(self, folder):
        """The ui_* run folder directly under OUTPUT_ROOT that holds folder; None outside it."""
        if not folder:
            return None
        folder, root = Path(folder).resolve(), self.output_root.resolve()
        if not folder.is_relative_to(root) or folder == root:
            return None
        while folder.parent != root:
            folder = folder.parent
        return folder if folder.name.startswith("ui_") else None

    # ------------------------------------------------------------ worker processes

    def _start_worker(self, language):
        jobs_in, out = self.ctx.Queue(), self.ctx.Queue()
        proc = self.ctx.Process(target=worker_main, name="pdf-worker",
                                args=(jobs_in, out, self.cancel_target, self.low_memory,
                                      config.OLLAMA_HOST, config.HEARTBEAT_INTERVAL_S))
        proc.start()
        self.worker = {"proc": proc, "pid": proc.pid, "in": jobs_in, "out": out, "language": language,
                       "served": 0, "baseline_rss": None, "start_rss": None, "last_rss": None,
                       "heartbeat": time.time(), "started": time.time()}

    def _stop_worker(self, graceful=True):
        w, self.worker = self.worker, None
        if w is None:
            return
        if graceful:
            try:
                w["in"].put(None)
            except Exception:
                pass
            w["proc"].join(config.WORKER_EXIT_WAIT_S)
        if w["proc"].is_alive():
            kill_tree(w["proc"].pid)
        w["proc"].join(1)

    def _reuse(self, job_status, next_language):
        w = self.worker
        gb = memory.GB
        reasons = []
        if w["served"] >= config.WORKER_MAX_JOBS:
            reasons.append("served WORKER_MAX_JOBS jobs")
        if w["baseline_rss"] and w["last_rss"] and (w["last_rss"] - w["baseline_rss"]) / gb >= config.WORKER_RSS_GROWTH_GB:
            reasons.append("RSS grew by WORKER_RSS_GROWTH_GB")
        if memory.available_gb() < config.REUSE_MIN_FREE_GB:
            reasons.append("available RAM below REUSE_MIN_FREE_GB")
        if job_status != "done":
            reasons.append(f"job ended {job_status}")
        if next_language and next_language != w["language"]:
            reasons.append("next job uses another OCR language")
        return not reasons, reasons

    # ------------------------------------------------------------ loop

    def _loop(self):
        while not self.stopping:
            try:
                msgs = []
                w = self.worker
                if w is not None:
                    try:
                        msgs.append(w["out"].get(timeout=0.2))
                        while True:
                            msgs.append(w["out"].get_nowait())
                    except Exception:
                        pass
                else:
                    time.sleep(0.2)
                with self.lock:
                    if w is not None and w is self.worker:
                        for m in msgs:
                            self._handle(m)
                    self._check_worker()
                    self._check_cancel()
                    self._sample()
                    self._dispatch()
                    self._idle()
            except Exception as ex:                 # the loop must survive any one bad message
                print(f"job manager: {type(ex).__name__}: {ex}", flush=True)

    def _handle(self, m):
        a, w = self.active, self.worker
        kind = m.get("type")
        if kind == "heartbeat":
            w["heartbeat"] = m["ts"]
            if a:
                a["stale"] = False
            return
        if kind == "worker_ready":
            w["start_rss"] = m["rss"]
            return
        if a is None or m.get("job_id") != a["id"]:
            return                                   # a late message for a job no longer active
        if kind == "event":
            self._event(a, m["event"])
        elif kind in ("job_done", "job_failed", "job_stopped"):
            self._finish(a, m)

    def _event(self, a, e):
        if e["type"] in ("step_start", "step_end"):
            a["diag"].sample(self.worker["pid"])
            a["diag"].stage(e)
        self.emit(a["id"], e)
        if e["type"] in ("step_start", "step_end", "progress"):
            a["estimate"].event(e)
            fields = {"progress": round(a["estimate"].progress(), 4), "eta_seconds": a["estimate"].eta_seconds()}
            if e["type"] == "step_start":
                fields["current_step"] = e["step"]
            self.transition(a["id"], **fields)
        if e["type"] in ("step_start", "step_end"):
            self._write_diag(a)

    def _write_diag(self, a):
        summary = a["diag"].summary()
        (self.dirs["diagnostics"] / f"{a['id']}.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
        return summary

    def unload_models(self, job_id, settings):
        """Unload every Ollama model the job used; a connection error is only a warning."""
        import ollama
        for name in models_used(settings):
            try:
                ollama.Client(host=config.OLLAMA_HOST, timeout=config.OLLAMA_UNLOAD_TIMEOUT_S).generate(
                    model=name, keep_alive=0)
            except Exception as ex:
                self.emit(job_id, {"type": "warning", "step": None,
                                   "message": f"could not unload {name} from Ollama: {ex}"})

    def _outcome(self, job, m):
        """Final status and fields from the worker's last message."""
        cancelling = job["status"] == "cancelling"
        kind = m["type"]
        fields = {"finished_at": now_iso(), "waiting_reason": None}
        if kind == "job_done":
            return "done", fields
        if kind == "job_stopped" and m["stop_reason"] == "cancel":
            return "cancelled", {**fields, "stop_reason": "cancel"}
        if kind == "job_stopped":
            return ("cancelled" if cancelling else "failed"), {
                **fields, "stop_reason": "cancel" if cancelling else "low_memory",
                "error": None if cancelling else "stopped for low memory"}
        return ("cancelled" if cancelling else "failed"), {
            **fields, "stop_reason": "cancel" if cancelling else "error", "error": m["error"]}

    def _end(self, a, status, fields):
        if status != "done":
            fields["partial"] = has_files(a["run_dir"])
        self.cancel_target.value = b""
        self.active = None
        self.idle_since = time.time()
        fields["diagnostics"] = self._write_diag(a)
        self.transition(a["id"], status=status, **fields)

    def _finish(self, a, m):
        """The job ended."""
        job = self.store.get(a["id"])
        w = self.worker
        w["served"], w["last_rss"] = m["jobs_served"], m["rss"]
        if w["baseline_rss"] is None:
            w["baseline_rss"] = m["rss"]
        status, fields = self._outcome(job, m)
        if status == "done":
            fields.update(summary=m["summary"], output_dir=m["summary"]["output"], progress=1.0, eta_seconds=0)
        if models_used(job["settings"]):
            self.unload_models(job["id"], job["settings"])
        nxt = self.store.get(self.queue[0]) if self.queue else None
        reuse, reasons = self._reuse(status, nxt and nxt["settings"].get("language"))
        a["diag"].worker_info.update(pid=w["pid"], jobs_served=w["served"], recycled_after=not reuse,
                                     recycle_reasons=reasons, rss_gb_after=round(m["rss"] / memory.GB, 3),
                                     rss_gb_start=round((w["start_rss"] or 0) / memory.GB, 3))
        if not reuse:
            self._stop_worker()
        self._end(a, status, fields)

    def _crash_or_kill(self, status, **fields):
        a, self.active = self.active, None
        self.cancel_target.value = b""
        self.idle_since = time.time()
        a["diag"].worker_info.update(pid=a["pid"], recycled_after=True)
        fields["diagnostics"] = self._write_diag(a)
        self.transition(a["id"], status=status, partial=has_files(a["run_dir"]), finished_at=now_iso(), **fields)

    def _lost(self, code):
        """The worker exited without its last message."""
        job = self.store.get(self.active["id"])
        if job["status"] == "cancelling":
            self._crash_or_kill("cancelled", stop_reason="cancel")
        else:
            self._crash_or_kill("failed", stop_reason="worker_crash",
                                error=f"worker stopped unexpectedly (exit code {code})")

    def _check_worker(self):
        w, a = self.worker, self.active
        if w and a and w["proc"].is_alive() and time.time() - w["heartbeat"] > config.HEARTBEAT_STALE_S:
            if not a.get("stale"):
                a["stale"] = True
                a["diag"].worker_info["not_responding_at"] = now_iso()
                self.transition(a["id"])
        if w is None or w["proc"].is_alive():
            return
        try:                                        # messages sent just before it exited
            while True:
                self._handle(w["out"].get_nowait())
        except Exception:
            pass
        if self.worker is not w:
            return                                  # its last message already ended the job
        self.worker = None
        if self.active:
            self._lost(w["proc"].exitcode)

    def _check_cancel(self):
        a = self.active
        if a and a.get("cancel_at") and time.time() - a["cancel_at"] > config.CANCEL_GRACE_S:
            self._stop_worker(graceful=False)
            self._crash_or_kill("cancelled", stop_reason="cancel", cancel_forced=True)

    def _sample(self):
        now = time.time()
        if now - self.last_sample < config.MONITOR_INTERVAL_S or not (self.active or self.queue):
            return
        self.last_sample = now
        a = self.active
        w = self.worker
        avail = a["diag"].sample(w["pid"] if w else None)["available"] if a else memory.available_gb()
        new = self.mem.update(avail, job_running=a is not None, now=now)
        if new is None:
            return
        if new == "critical":
            self.low_memory.set()
        elif new == "normal":
            self.low_memory.clear()
        if a:
            a["diag"].state(now, new, avail)
        event = {"type": "memory", "state": new, "available_gb": round(avail, 2)}
        for job_id in ([a["id"]] if a else []) + list(self.queue):
            self.emit(job_id, event)

    def estimate_for(self, job):
        est = memory.estimate_gb(job["settings"], job["scanned_pages"] or 0)
        peaks = [p for j in reversed(self.store.all("WHERE status = 'done' AND preset = ?", (job["preset"],)))
                 if (p := memory.job_peak(j["diagnostics"])) is not None]
        return memory.calibrated(est, peaks)

    def _history(self, job):
        out = []
        for j in self.store.all("WHERE status = 'done' AND preset = ?", (job["preset"],)):
            try:
                doc = json.loads((Path(j["output_dir"]) / "document.json").read_text(encoding="utf-8"))
                out.append((j["pages"] or 1, doc["processing"]["steps"]))
            except Exception:
                continue
        return out

    def _dispatch(self):
        if self.active or not self.queue or time.time() < self.next_gate:
            return
        job = self.store.get(self.queue[0])
        est = self.estimate_for(job)
        avail = memory.available_gb()
        if not job["forced"]:
            reason = None
            if self.mem.state != "normal":
                reason = f"memory is {self.mem.state} ({avail:.1f} GB available); the queue is paused"
            elif avail < est:
                reason = f"{avail:.1f} GB available, needs about {est} GB"
            if reason:
                self.next_gate = time.time() + config.WAITING_RECHECK_S
                if reason != job["waiting_reason"]:
                    self.transition(job["id"], waiting_reason=reason)
                return
        self.queue.popleft()
        language = job["settings"].get("language")
        if self.worker and self.worker["language"] != language:
            self._stop_worker()
        if self.worker is None:
            self._start_worker(language)
        run_dir = self.output_root / f"ui_{datetime.now():%Y-%m-%d_%H-%M-%S}_{job['id'][:8]}"
        diag = memory.JobDiagnostics(est, below_estimate=avail < est)
        self.cancel_target.value = b""
        self.active = {"id": job["id"], "run_dir": str(run_dir), "pid": self.worker["pid"],
                       "diag": diag, "test": self.extra.pop(job["id"], {}),
                       "estimate": Estimate(job["settings"], job["pages"] or 1, self._history(job))}
        diag.sample(self.worker["pid"])
        self.transition(job["id"], status="running", started_at=now_iso(), output_dir=str(run_dir),
                        waiting_reason=None, progress=0.0, current_step=None)
        upload = next((self.dirs["uploads"] / job["id"]).glob("*.pdf"))
        self.worker["in"].put({"id": job["id"], "pdf": str(upload), "run_dir": str(run_dir),
                               "settings": job["settings"], **self.active["test"]})

    def _idle(self):
        if self.worker and not self.active and not self.queue \
                and time.time() - self.idle_since > config.WORKER_IDLE_STOP_MIN * 60:
            self._stop_worker()
