"""A fake MinerU binary for the 5.8 cancel test: starts a child process, writes both pids to
<raw_dir>/pids.json and sleeps. Called as: fake_mineru.py parse <pdf> -o <raw_dir> ..."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

if __name__ == "__main__":
    raw = Path(sys.argv[sys.argv.index("-o") + 1])
    raw.mkdir(parents=True, exist_ok=True)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    (raw / "pids.json").write_text(json.dumps([os.getpid(), child.pid]))
    print("fake MinerU parsing", flush=True)
    time.sleep(600)
