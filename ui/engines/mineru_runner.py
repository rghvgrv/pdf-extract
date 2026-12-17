"""The MinerU CLI call (8.3): one parse in its own process group; cancel and timeout stop its tree.

Command (MinerU 4.4.6): mineru-kit parse <pdf> -o <raw_dir> --tier <tier> -f zip
The zip holds markdown.md, middle_json.json (docvortex.middle 2.0: blocks with 0-1 boxes and HTML
table bodies), structured_content.json and images/; it is unpacked into raw_dir.
"""
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from collections import deque
from pathlib import Path

from ui import config

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def command(bin_cmd, pdf, raw_dir, tier):
    return [*bin_cmd, "parse", str(pdf), "-o", str(raw_dir), "--tier", tier, "-f", "zip"]


def environment():
    """The app's environment without VIRTUAL_ENV, plus MinerU's switches for rule 5."""
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env.update(config.MINERU_ENV)
    return env


def lines(stream, log, tail):
    for raw in iter(stream.readline, b""):
        for part in ANSI.sub("", raw.decode("utf-8", "replace")).split("\r"):
            part = part.strip()
            if part:
                log(part[:500])
                if tail is not None:
                    tail.append(part[:500])


def run(bin_cmd, pdf, raw_dir, tier, log, should_stop, timeout_s, on_start=None):
    """Parse pdf into raw_dir; returns raw_dir. should_stop() -> "cancel" stops the tree and raises
    Cancelled; a non-zero exit or the timeout raises RuntimeError with the last 20 stderr lines."""
    from pdf_extract.runlog import Cancelled
    from ui.server.jobs import kill_tree

    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" \
        else {"start_new_session": True}
    proc = subprocess.Popen(command(bin_cmd, pdf, raw_dir, tier), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment(), **group)
    if on_start:
        on_start(proc.pid)
    tail = deque(maxlen=20)
    readers = [threading.Thread(target=lines, args=(proc.stdout, log, None), daemon=True),
               threading.Thread(target=lines, args=(proc.stderr, log, tail), daemon=True)]
    for t in readers:
        t.start()
    start = time.time()
    while proc.poll() is None:
        if should_stop() == "cancel":
            kill_tree(proc.pid)
            raise Cancelled()
        if time.time() - start > timeout_s:
            kill_tree(proc.pid)
            raise RuntimeError(f"MinerU timed out after {timeout_s / 60:.0f} min\n" + "\n".join(tail))
        time.sleep(1)
    for t in readers:
        t.join(5)
    if proc.returncode != 0:
        raise RuntimeError(f"MinerU exited with code {proc.returncode}\n" + "\n".join(tail))
    zips = sorted(raw_dir.glob("*.zip"))
    if not zips:
        raise RuntimeError("MinerU finished but wrote no zip file\n" + "\n".join(tail))
    with zipfile.ZipFile(zips[0]) as z:
        z.extractall(raw_dir)
    return raw_dir


def version(bin_cmd):
    """MinerU version from `mineru-kit version --json`, or None."""
    import json
    try:
        p = subprocess.run([*bin_cmd, "version", "--json"], capture_output=True, timeout=60,
                           env=environment(), stdin=subprocess.DEVNULL)
        out = p.stdout.decode("utf-8", "replace")
        return json.loads(out[out.index("{"):])["mineru_version"] if p.returncode == 0 else None
    except Exception:
        return None
