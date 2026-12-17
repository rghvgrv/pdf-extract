"""M0 preflight: check the machine before building the UI (standard library only).

Runs checks 1 to 11 of IMPLEMENTATION_PLAN.md section 1.1, prints a PASS / WARN / FAIL
table and writes it to ui/NOTES.md under "Preflight". Exit code 1 if any check is not PASS.
Ollama, models, Node and MinerU are optional at run time, so they report WARN; the rest FAIL.
"""
import ast
import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOTES = ROOT / "ui" / "NOTES.md"
MIN_DISK_GB = 20


def run(cmd, timeout=60):
    """(exit code, combined output); exit code None when the command is not found."""
    if shutil.which(cmd[0]) is None:
        return None, f"{cmd[0]}: command not found"
    # output to a file, not a pipe: `ollama` may start a background server that inherits
    # the handle, and reading a pipe would then wait for that server to exit
    with tempfile.TemporaryFile() as f:
        try:
            p = subprocess.run(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.STDOUT, timeout=timeout)
        except subprocess.TimeoutExpired:
            return -1, f"timed out after {timeout} s"
        f.seek(0)
        return p.returncode, f.read().decode("utf-8", "replace").strip()


def last_line(text):
    return text.strip().splitlines()[-1] if text.strip() else ""


def config_models():
    """TEXT_MODEL and VISION_MODEL from pdf_extract/config.py, read without importing it."""
    tree = ast.parse((ROOT / "pdf_extract" / "config.py").read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id in ("TEXT_MODEL", "VISION_MODEL"):
                    found[t.id] = node.value.value
    return [found["TEXT_MODEL"], found["VISION_MODEL"]]


def check_python():
    fix = "`uv python install 3.12`, then `uv sync`"
    here = f"{platform.python_version()} {platform.architecture()[0]}"
    code, out = run(["uv", "run", "python", "-c",
                     "import platform,struct;print(platform.python_version(), struct.calcsize('P')*8)"],
                    timeout=300)
    if code != 0:
        return "FAIL", f"python {here}; uv run python: {last_line(out)}", fix
    ver, bits = last_line(out).split()
    ok = tuple(map(int, ver.split(".")[:2])) >= (3, 10) and bits == "64"
    return ("PASS" if ok else "FAIL"), f"python {here}; uv run python {ver} {bits}-bit", fix


def check_uv():
    fix = "Install uv from its official installer"
    code, out = run(["uv", "--version"])
    if code != 0:
        return "FAIL", out, fix
    if not (ROOT / "uv.lock").is_file():
        return "FAIL", f"{out}; uv.lock missing", fix
    code2, out2 = run(["uv", "lock", "--check"], timeout=120)
    return ("PASS" if code2 == 0 else "FAIL"), f"{out}; uv lock --check: {last_line(out2) or 'ok'}", fix


def check_sync():
    code, out = run(["uv", "sync", "--locked"], timeout=900)
    return ("PASS" if code == 0 else "FAIL"), f"exit {code}: {last_line(out)}", \
        "Report the error; do not edit `uv.lock` to force it"


def check_tests():
    code, out = run(["uv", "run", "python", "test_extract_pdfs.py"], timeout=1800)
    ok = code == 0 and "all checks passed" in out
    return ("PASS" if ok else "FAIL"), f"exit {code}: {last_line(out)}", \
        "Stop: the repo fails before any change, so no later result can be trusted"


def check_ollama_installed():
    code, out = run(["ollama", "--version"])
    return ("PASS" if code == 0 else "WARN"), last_line(out), "Install Ollama for Windows or Linux"


def check_ollama_running():
    fix = "Start Ollama (`ollama serve`, or the Ollama app on Windows)"
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as r:
            n = len(json.load(r).get("models", []))
        return "PASS", f"answered, {n} models", fix
    except Exception as e:
        return "WARN", f"no answer: {e}", fix


def check_models():
    wanted = config_models()
    code, out = run(["ollama", "list"], timeout=30)
    if code != 0:
        return "WARN", f"ollama list: {last_line(out)}", "Start Ollama, then `ollama pull " + "`, `ollama pull ".join(wanted) + "`"
    have = {line.split()[0] for line in out.splitlines()[1:] if line.strip()}
    missing = [m for m in wanted if m not in have and f"{m}:latest" not in have]
    fix = "; ".join(f"`ollama pull {m}`" for m in missing) or "-"
    status = "PASS" if not missing else "WARN"
    return status, "missing: " + ", ".join(missing) if missing else "found: " + ", ".join(wanted), fix


def check_node():
    fix = "Install Node.js LTS (20 or newer)"
    code, node = run(["node", "--version"])
    if code != 0:
        return "WARN", node, fix
    code2, npm = run(["npm.cmd" if sys.platform == "win32" else "npm", "--version"])
    major = int(re.match(r"v?(\d+)", node).group(1))
    ok = major >= 20 and code2 == 0
    return ("PASS" if ok else "WARN"), f"node {node}; npm {last_line(npm)}", fix


def check_disk():
    free = shutil.disk_usage(ROOT).free / 1024 ** 3
    return ("PASS" if free >= MIN_DISK_GB else "FAIL"), f"{free:.0f} GB free on {ROOT.anchor}", "Free up space"


def check_git():
    fix = "Commit or stash; create a branch (`git switch -c ui-build`)"
    code, status = run(["git", "status", "--porcelain"])
    if code != 0:
        return "FAIL", status, fix
    _, branch = run(["git", "branch", "--show-current"])
    code, head = run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    default = head.split("/", 1)[1] if code == 0 else "main"
    dirty = [line for line in status.splitlines() if line.strip()]
    problems = []
    if dirty:
        problems.append(f"{len(dirty)} uncommitted: " + ", ".join(l[3:] for l in dirty[:5]))
    if branch == default:
        problems.append(f"on default branch `{branch}`")
    return ("FAIL" if problems else "PASS"), "; ".join(problems) or f"clean, on `{branch}`", fix


def check_mineru():
    fix = "Install as in IMPLEMENTATION_PLAN.md 8.1 (uv venv .mineru --python 3.12, then mineru>=4.0,<5)"
    exe = ROOT / ".mineru" / ("Scripts/mineru-kit.exe" if sys.platform == "win32" else "bin/mineru-kit")
    if not exe.exists():
        return "WARN", f"{exe.relative_to(ROOT)} not found", fix
    code, out = run([str(exe), "version", "--json"])
    if code != 0:
        return "WARN", last_line(out), fix
    version = json.loads(out[out.index("{"):])["mineru_version"]
    return ("PASS" if version.startswith("4.") else "WARN"), f"MinerU {version}", fix


CHECKS = [
    ("Python", check_python), ("uv", check_uv), ("Project environment", check_sync),
    ("Baseline tests", check_tests), ("Ollama installed", check_ollama_installed),
    ("Ollama running", check_ollama_running), ("Models", check_models),
    ("Node.js", check_node), ("Disk", check_disk), ("Git", check_git), ("MinerU", check_mineru),
]


def cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def write_notes(table):
    section = (f"## Preflight\n\nRun {datetime.now():%Y-%m-%d %H:%M} by `tools/preflight.py` "
               f"on {platform.platform()}.\n\n{table}\n")
    text = NOTES.read_text(encoding="utf-8") if NOTES.exists() else "# UI build notes\n\n"
    # replace an earlier Preflight table, up to the next heading of any level (notes under it stay)
    text, n = re.subn(r"## Preflight\n.*?(?=^#{2,} |\Z)", lambda _: section + "\n", text,
                      flags=re.S | re.M)
    if not n:
        text = text.rstrip() + "\n\n" + section
    NOTES.parent.mkdir(exist_ok=True)
    NOTES.write_text(text.rstrip() + "\n", encoding="utf-8")


def main():
    rows = []
    for i, (name, fn) in enumerate(CHECKS, 1):
        print(f"[{i}/{len(CHECKS)}] {name} ...", flush=True)
        try:
            status, found, fix = fn()
        except Exception as e:
            status, found, fix = "FAIL", f"check crashed: {e!r}", "Report the error"
        rows.append((i, name, status, found, fix if status != "PASS" else "-"))
    table = "| # | Check | Result | Found | Fix |\n| --- | --- | --- | --- | --- |\n" + \
        "\n".join("| " + " | ".join(cell(c) for c in r) + " |" for r in rows)
    print("\n" + table)
    write_notes(table)
    print(f"\nwritten to {NOTES.relative_to(ROOT)}")
    return 0 if all(r[2] == "PASS" for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
