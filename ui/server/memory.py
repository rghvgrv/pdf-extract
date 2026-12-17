"""Memory estimates, the memory gate, memory states and per-job diagnostics (5.7).
Estimates guide decisions; they are never guarantees."""
import shutil
import time

import psutil

from ui import config

GB = 1024 ** 3


# ---------------------------------------------------------------- probes (tests replace these)

def available_gb():
    return psutil.virtual_memory().available / GB


def disk_free_gb(path):
    return shutil.disk_usage(path).free / GB


def rss_gb(pid, children=False):
    """RSS of a process (or the sum over its children); None when it is gone."""
    try:
        p = psutil.Process(pid)
        procs = p.children(recursive=True) if children else [p]
        return sum(x.memory_info().rss for x in procs) / GB
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None


def ollama_rss_gb():
    total, found = 0, False
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower().startswith("ollama"):
                total += p.memory_info().rss
                found = True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return total / GB if found else "unknown"


# ---------------------------------------------------------------- estimates

def estimate_gb(settings, scanned_pages=0, engine="docling", tier=None):
    """GB a job needs: its Docling part, or its MinerU part, or the larger of the two (Both)."""
    need = config.MEMORY_NEED_GB
    docling = need["docling"] + config.MEMORY_MARGIN_GB
    if scanned_pages or settings.get("ocr"):
        docling += need["ocr"]
    if settings.get("llm"):
        docling += need["text_llm"]
    if settings.get("vision"):
        docling += need["vision_llm"]
    mineru = need[f"mineru_{tier or config.MINERU_DEFAULT_TIER}"] + config.MEMORY_MARGIN_GB
    return round({"docling": docling, "mineru": mineru, "both": max(docling, mineru)}[engine], 2)


def calibrated(estimate, peaks):
    """1.2 x the highest recorded peak of the last 5 similar jobs, once 3 have finished."""
    if len(peaks) < config.CALIBRATE_MIN_JOBS:
        return estimate
    return round(config.CALIBRATE_FACTOR * max(peaks[-config.CALIBRATE_LAST_JOBS:]), 2)


def job_peak(diag):
    """Worker + children + Ollama growth of a finished job, from its diagnostics."""
    if not diag:
        return None
    worker = (diag.get("worker_rss_gb") or {}).get("peak") or 0
    ollama = diag.get("ollama_rss_gb_peak")
    start = diag.get("ollama_rss_gb_start")
    growth = ollama - start if isinstance(ollama, (int, float)) and isinstance(start, (int, float)) else 0
    return worker + (diag.get("children_rss_gb_peak") or 0) + max(growth, 0) or None


# ---------------------------------------------------------------- states

class MemoryStates:
    """normal / low / critical, changed only after MEMORY_SUSTAIN_S (a short dip changes nothing)."""

    def __init__(self):
        self.state, self.available = "normal", None
        self._since = {}        # condition -> first time it held without a break

    def _held(self, key, cond, now):
        if not cond:
            self._since.pop(key, None)
            return False
        return now - self._since.setdefault(key, now) >= config.MEMORY_SUSTAIN_S

    def update(self, available, job_running, now=None):
        """Feed one sample; returns the new state when it changed, else None."""
        now = time.time() if now is None else now
        self.available = available
        low = self._held("low", available < config.LOW_MEMORY_GB, now)
        critical = self._held("critical", job_running and available < config.CRITICAL_MEMORY_GB, now)
        normal = self._held("normal", available >= config.LOW_MEMORY_GB, now)
        new = self.state
        if critical:
            new = "critical"
        elif low and self.state == "normal":
            new = "low"
        elif normal:
            new = "normal"
        if new == self.state:
            return None
        self.state = new
        return new


# ---------------------------------------------------------------- diagnostics

class JobDiagnostics:
    """Samples of one job; stage values taken from the latest sample at each step_start / step_end."""

    def __init__(self, estimate, below_estimate):
        self.estimate, self.below = estimate, below_estimate
        self.samples, self.last, self.stages, self.states = 0, None, {}, []
        self.avail, self.worker, self.children, self.ollama = [], [], [], []
        self.worker_info = {}

    def sample(self, worker_pid):
        s = {"available": available_gb(), "worker": rss_gb(worker_pid) if worker_pid else None,
             "children": rss_gb(worker_pid, children=True) if worker_pid else None, "ollama": ollama_rss_gb()}
        self.samples += 1
        self.last = s
        self.avail.append(s["available"])
        if s["worker"] is not None:
            self.worker.append(s["worker"])
        if s["children"] is not None:
            self.children.append(s["children"])
        if isinstance(s["ollama"], float):
            self.ollama.append(s["ollama"])
        return s

    def stage(self, event, engine="docling"):
        if self.last is None or event.get("step") is None:
            return
        st = self.stages.setdefault((engine, event["step"]), {"engine": engine, "step": event["step"]})
        when = "before" if event["type"] == "step_start" else "after"
        st[f"available_{when}"] = round(self.last["available"], 3)
        st[f"worker_rss_{when}"] = round(self.last["worker"], 3) if self.last["worker"] is not None else None
        if event["type"] == "step_end":
            st["seconds"] = event.get("seconds")

    def state(self, ts, state, available):
        self.states.append({"ts": ts, "state": state, "available_gb": round(available, 3)})

    def summary(self):
        def r(v):
            return round(v, 3) if isinstance(v, (int, float)) else v

        def span(xs):
            return {"start": r(xs[0]), "min" if xs is self.avail else "peak": r(min(xs) if xs is self.avail
                                                                                  else max(xs)),
                    "end": r(xs[-1])} if xs else None
        return {"estimate_gb": self.estimate, "started_below_estimate": self.below,
                "available_gb": span(self.avail), "worker_rss_gb": span(self.worker),
                "children_rss_gb_peak": r(max(self.children)) if self.children else 0,
                "ollama_rss_gb_peak": r(max(self.ollama)) if self.ollama else "unknown",
                "ollama_rss_gb_start": r(self.ollama[0]) if self.ollama else "unknown",
                "stages": [self.stages[k] for k in sorted(self.stages, key=lambda k: (k[0] != "docling", k[1]))],
                "memory_states": self.states, "worker": self.worker_info,
                "samples": self.samples, "interval_s": config.MONITOR_INTERVAL_S}
