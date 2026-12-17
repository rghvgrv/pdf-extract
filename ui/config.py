"""Every UI tunable in one place: limits, memory, worker, cancellation. Restart the app after a change."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "ui_data"              # uploads, events, diagnostics, jobs.sqlite
WEB_DIST = ROOT / "ui" / "web" / "dist"  # built frontend

HOST = "127.0.0.1"                       # local only, never 0.0.0.0
PORT = 8765
# the ollama client reads OLLAMA_HOST too; localhost by default
OLLAMA_HOST = os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
if "://" not in OLLAMA_HOST:
    OLLAMA_HOST = "http://" + OLLAMA_HOST
MAX_UPLOAD_MB = 200
DEFAULT_ENGINE = "docling"

# ---- memory (5.7); GB ----
MEMORY_NEED_GB = {"docling": 2.0, "ocr": 1.0, "text_llm": 5.0, "vision_llm": 6.0,
                  "mineru_basic": 2.0, "mineru_standard": 8.0}
MEMORY_MARGIN_GB = 0.5
LOW_MEMORY_GB = 1.5
CRITICAL_MEMORY_GB = 0.75
MEMORY_SUSTAIN_S = 20
MONITOR_INTERVAL_S = 2.0
DISK_MIN_FREE_GB = 5
DISK_WARN_GB = 20
CALIBRATE_MIN_JOBS = 3                   # finished jobs before recorded peaks replace the estimate
CALIBRATE_LAST_JOBS = 5
CALIBRATE_FACTOR = 1.2
WAITING_RECHECK_S = 10

# ---- worker (5.2) ----
WORKER_MAX_JOBS = 10
WORKER_RSS_GROWTH_GB = 1.0
REUSE_MIN_FREE_GB = 2.0
WORKER_IDLE_STOP_MIN = 10
WORKER_EXIT_WAIT_S = 10
OLLAMA_UNLOAD_TIMEOUT_S = 5

# ---- cancellation and health (5.8) ----
HEARTBEAT_INTERVAL_S = 5
HEARTBEAT_STALE_S = 120
CANCEL_GRACE_S = 20
TERMINATE_WAIT_S = 5

# ---- events and estimate (5.6) ----
SSE_KEEPALIVE_S = 15
STAGE_WEIGHTS = [0.35, 0.05, 0.15, 0.20, 0.05, 0.15, 0.05]
ESTIMATE_MIN_JOBS = 3

# ---- system check (5.5) ----
PROBE_TIMEOUT_S = 5

# ---- MinerU (8) ----
MINERU_BIN = ROOT / ".mineru" / ("Scripts/mineru-kit.exe" if sys.platform == "win32" else "bin/mineru-kit")
MINERU_TIMEOUT_MIN = 60
MINERU_DEFAULT_TIER = "basic"
MINERU_TIERS = ("flash", "basic", "standard", "advanced")
MINERU_MODEL_TIERS = ("basic", "standard")          # tiers `models verify` knows; flash needs no models
# rule 5: no telemetry, no update check against PyPI, never the remote parse service (no --remote)
MINERU_ENV = {"MINERU_TELEMETRY_DISABLED": "1", "MINERU_UPDATE_CHECK_ENABLED": "false",
              "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
MINERU_INSTALL = ["uv venv .mineru --python 3.12",
                  'uv pip install --python .mineru "mineru==4.4.6"',  # tested version (README)
                  f"{Path('.mineru') / ('Scripts' if sys.platform == 'win32' else 'bin') / 'mineru-kit'} models download --tier basic",
                  f"{Path('.mineru') / ('Scripts' if sys.platform == 'win32' else 'bin') / 'mineru-kit'} models verify --tier basic"]
MINERU_TO_CHECK_PCT = 95                             # pages under this text-kept share are listed to check

# ---- table comparison (8.6) ----
CONTINUATION_MIN = 0.6
MATCH_MIN = 0.45
MATCH_REVIEW_BAND = (0.45, 0.6)
MATCH_WEIGHTS = {"page": 0.1, "box": 0.2, "header": 0.2, "content": 0.3, "structure": 0.1, "order": 0.1}
GROUP_MIN_GAIN = 0.05
ROW_PAIR_MIN = 0.5
CONTINUATION_EDGE = 0.3                              # bottom / top share of the page text area
COLUMN_X_OVERLAP_MIN = 0.7
