"""Progress and time left of a running job from its events (5.6)."""
import statistics
import time

from ui import config


def stage_weights(settings, history=()):
    """Weights of stages 1-7. After ESTIMATE_MIN_JOBS done jobs of the same preset: median seconds
    per page per stage from their processing.steps (history = [(pages, steps dict)]), else the defaults."""
    if len(history) >= config.ESTIMATE_MIN_JOBS:
        per_page = []
        for n in range(1, 8):
            vals = [s["seconds"] / max(pages, 1) for pages, steps in history
                    for title, s in steps.items() if title.startswith(f"{n}/")]
            per_page.append(statistics.median(vals) if vals else 0.0)
        weights, calibrated = per_page, True
    else:
        weights, calibrated = list(config.STAGE_WEIGHTS), False
    if not settings.get("llm"):
        weights[5] = 0.0
    return weights, calibrated


class Estimate:
    def __init__(self, settings, pages, history=()):
        self.weights, self.calibrated = stage_weights(settings, history)
        self.pages, self.finished, self.current, self.fraction = pages, set(), None, 0.0
        self.started = time.time()

    def event(self, e):
        if e["type"] == "step_start":
            self.current, self.fraction = e["step"], 0.0
        elif e["type"] == "step_end":
            self.finished.add(e["step"])
            self.current, self.fraction = None, 0.0
        elif e["type"] == "progress" and e.get("total"):
            self.fraction = min(1.0, e["done"] / e["total"])

    def progress(self):
        total = sum(self.weights) or 1.0
        done = sum(self.weights[s - 1] for s in self.finished if 1 <= s <= 7)
        if self.current and self.current not in self.finished:
            done += self.weights[self.current - 1] * self.fraction
        return round(min(done / total, 1.0), 4)

    def eta_seconds(self, now=None):
        elapsed = (now or time.time()) - self.started
        if self.calibrated:          # seconds per page per stage x pages
            return max(0, round(sum(self.weights) * self.pages - elapsed))
        p = self.progress()          # ponytail: no history yet, extrapolate from progress
        return max(0, round(elapsed * (1 - p) / p)) if p >= 0.05 else None
