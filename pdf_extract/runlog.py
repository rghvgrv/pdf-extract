"""Console output and the per-PDF Run (steps, timings, warnings)."""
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


class Run:
    """Timings and warnings of one PDF."""

    def __init__(self, title):
        self.steps, self.issues, self.current = {}, [], None
        log(f"\n{BANNER}\n {title}\n{BANNER}")

    @contextmanager
    def step(self, title):
        """with run.step("Tables") as notes: ... notes.append("3 tables")"""
        self.current, start, notes = title, time.time(), []
        log(f"{SEP}\n[{title}]")
        yield notes
        seconds = round(time.time() - start, 2)
        self.steps[title] = {"seconds": seconds, "result": "; ".join(notes)}
        log(f"   done in {seconds:.1f}s" +
            (f" - {'; '.join(notes)}" if notes else ""))

    def info(self, message):
        log(f"   {message}")

    def warn(self, message):
        self.issues.append(
            {"level": "WARNING", "step": self.current, "message": str(message)})
        log(f"   WARNING: {message}")

    def error(self, message):
        self.issues.append(
            {"level": "ERROR", "step": self.current, "message": str(message)})
        log(f"   ERROR: {message}")
