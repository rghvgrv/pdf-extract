"""Console output and the per-PDF Run (steps, timings, warnings)."""
import re
import time
from contextlib import contextmanager


# ======================================================================
# CONSOLE + PER-PDF RUN STATE (no globals: each PDF has its own Run)
# ======================================================================

BANNER, SEP = "=" * 64, "-" * 64


def log(message=""):
    print(message, flush=True)


def plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}es" if word.endswith(("s", "x", "ch", "sh")) else f"{n} {word}s"


class Stopped(BaseException):
    """A run stopped from outside. BaseException, so the pipeline's
    `except Exception` blocks cannot swallow it."""


class Cancelled(Stopped):
    pass


class LowMemoryStop(Stopped):
    pass


class Run:
    """Timings and warnings of one PDF. on_event(dict) gets every step, progress
    and message; should_stop() returns None, "cancel" or "low_memory"."""

    def __init__(self, title, on_event=None, should_stop=None):
        self.steps, self.issues, self.current = {}, [], None
        self.on_event, self.should_stop, self.step_no = on_event, should_stop, None
        log(f"\n{BANNER}\n {title}\n{BANNER}")
        self.emit({"type": "run_start", "title": title})

    def emit(self, event):
        if self.on_event is not None:
            try:
                self.on_event({**event, "ts": time.time()})
            except Exception:
                pass

    def checkpoint(self, stage_boundary):
        """Cancel stops at any checkpoint; low memory only between stages."""
        stop = self.should_stop() if self.should_stop is not None else None
        if stop == "cancel":
            raise Cancelled()
        if stop == "low_memory" and stage_boundary:
            raise LowMemoryStop()

    def progress(self, done, total, unit):
        self.emit({"type": "progress", "step": self.step_no, "done": done, "total": total, "unit": unit})
        self.checkpoint(stage_boundary=False)

    def each(self, items, unit):
        """enumerate(items, 1), with progress after each item is done."""
        for i, item in enumerate(items, 1):
            yield i, item
            self.progress(i, len(items), unit)

    @contextmanager
    def step(self, title):
        """with run.step("Tables") as notes: ... notes.append("3 tables")"""
        self.checkpoint(stage_boundary=True)
        m = re.match(r"(\d+)/", title)
        self.step_no = int(m.group(1)) if m else None
        self.current, start, notes = title, time.time(), []
        log(f"{SEP}\n[{title}]")
        self.emit({"type": "step_start", "step": self.step_no, "title": title})
        yield notes
        seconds = round(time.time() - start, 2)
        self.steps[title] = {"seconds": seconds, "result": "; ".join(notes)}
        log(f"   done in {seconds:.1f}s" +
            (f" - {'; '.join(notes)}" if notes else ""))
        self.emit({"type": "step_end", "step": self.step_no, "title": title,
                   "seconds": seconds, "result": "; ".join(notes)})

    def info(self, message):
        log(f"   {message}")
        self.emit({"type": "log", "step": self.step_no, "message": str(message)})

    def warn(self, message):
        self.issues.append(
            {"level": "WARNING", "step": self.current, "message": str(message)})
        log(f"   WARNING: {message}")
        self.emit({"type": "warning", "step": self.step_no, "message": str(message)})

    def error(self, message):
        self.issues.append(
            {"level": "ERROR", "step": self.current, "message": str(message)})
        log(f"   ERROR: {message}")
        self.emit({"type": "error", "step": self.step_no, "message": str(message)})
