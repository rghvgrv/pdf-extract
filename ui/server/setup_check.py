"""Machine profile, Ollama check and recommended settings (5.5). Every probe fails soft to "unknown"."""
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request

import psutil

from pdf_extract import config as pconfig
from ui import config
from ui.server import memory, presets

UNKNOWN = "unknown"


def run(cmd):
    """Output of a command, or None. Output goes to a file, not a pipe: `ollama` can start a
    background server that inherits the handle, and reading a pipe would wait for it to exit."""
    if shutil.which(cmd[0]) is None:
        return None
    with tempfile.TemporaryFile() as f:
        try:
            p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.DEVNULL,
                               timeout=config.PROBE_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            return None
        f.seek(0)
        out = f.read().decode("utf-8", "replace").strip()
    return out if p.returncode == 0 and out else None


def soft(fn):
    try:
        value = fn()
        return UNKNOWN if value is None else value
    except Exception:
        return UNKNOWN


def powershell(query):
    return run(["powershell", "-NoProfile", "-Command", query])


def cpu_name():
    if sys.platform == "win32":
        return powershell("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name")
    with open("/proc/cpuinfo", encoding="utf-8") as f:
        return next((ln.split(":", 1)[1].strip() for ln in f if ln.startswith("model name")), None)


def gpus():
    if sys.platform == "win32":
        out = powershell("(Get-CimInstance Win32_VideoController).Name")
        return [x.strip() for x in out.splitlines() if x.strip()] if out else None
    out = run(["lspci"])
    return [ln.split(": ", 1)[-1] for ln in out.splitlines()
            if any(k in ln for k in ("VGA", "3D controller", "Display"))] if out else None


def nvidia():
    """[{name, memory_gb}], [] when there is no nvidia-smi (= no NVIDIA GPU)."""
    out = run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    if out is None:
        return []
    found = []
    for ln in out.splitlines():
        name, mem = [x.strip() for x in ln.rsplit(",", 1)]
        found.append({"name": name, "memory_gb": round(float(mem) / 1024, 1)})
    return found


def battery():
    """True on battery, False plugged in, None on a desktop (no battery), "unknown" if unreadable."""
    try:
        b = psutil.sensors_battery()
    except Exception:
        return UNKNOWN
    return None if b is None else not b.power_plugged


def hardware():
    """Read once at app start."""
    return {
        "os": soft(lambda: f"{platform.system()} {platform.release()} ({platform.version()})"),
        "cpu_name": soft(cpu_name), "cores": soft(lambda: psutil.cpu_count(logical=False)),
        "threads": soft(psutil.cpu_count),
        "ram_total_gb": soft(lambda: round(psutil.virtual_memory().total / memory.GB, 1)),
        "gpus": soft(gpus), "nvidia": soft(nvidia),
    }


def ollama_status(host=None):
    host = host or config.OLLAMA_HOST
    try:
        with urllib.request.urlopen(f"{host.rstrip('/')}/api/tags", timeout=2) as r:
            models = [m.get("name") or m.get("model") for m in json.load(r).get("models", [])]
        return {"running": True, "host": host, "models": models}
    except Exception as ex:
        return {"running": False, "host": host, "models": [], "error": str(ex),
                "how_to_start": "Start Ollama: run `ollama serve`, or open the Ollama app on Windows."}


MINERU_PROBE_TIMEOUT_S = 60
_mineru = {}


def mineru_probe(args):
    """(exit code, output) of `mineru-kit <args>`, through a file (see run); None when it cannot run."""
    from ui.engines.mineru_runner import environment
    with tempfile.TemporaryFile() as f:
        try:
            p = subprocess.run([str(config.MINERU_BIN), *args], stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.STDOUT, env=environment(), timeout=MINERU_PROBE_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            return None
        f.seek(0)
        return p.returncode, f.read().decode("utf-8", "replace")


def mineru_status(refresh=False):
    """MinerU binary, version and models per tier (8.5). The probes take a few seconds, so the answer
    is kept until a Recheck."""
    if _mineru and not refresh:
        return _mineru["status"]
    from concurrent.futures import ThreadPoolExecutor
    status = {"installed": False, "version": None, "models_ok": {t: False for t in config.MINERU_MODEL_TIERS},
              "bin": str(config.MINERU_BIN), "install_commands": config.MINERU_INSTALL}
    if config.MINERU_BIN.exists():
        with ThreadPoolExecutor(1 + len(config.MINERU_MODEL_TIERS)) as pool:
            version = pool.submit(mineru_probe, ["version", "--json"])
            models = {t: pool.submit(mineru_probe, ["models", "verify", "--tier", t]) for t in config.MINERU_MODEL_TIERS}
            v = version.result()
            if v and v[0] == 0:
                try:
                    status["version"] = json.loads(v[1][v[1].index("{"):])["mineru_version"]
                    status["installed"] = True
                except (ValueError, KeyError):
                    pass
            status["models_ok"] = {t: bool(f.result() and f.result()[0] == 0) for t, f in models.items()}
    if status["installed"] and not status["models_ok"].get(config.MINERU_DEFAULT_TIER):
        status["install_commands"] = config.MINERU_INSTALL[2:]
    elif status["installed"]:
        status["install_commands"] = []
    _mineru["status"] = status
    return status


def profile(hw):
    """Hardware plus the values read again when the New run page opens and at Start."""
    return {**hw, "ram_available_gb": soft(lambda: round(memory.available_gb(), 1)),
            "disk_free_gb": soft(lambda: round(memory.disk_free_gb(pconfig.OUTPUT_ROOT), 1)),
            "on_battery": battery()}


def installed(name, models):
    return name in models or f"{name}:latest" in models


def estimates():
    gb = {name: memory.estimate_gb(s) for name, s in presets.preset_settings().items()}
    gb.update({f"mineru_{t}": memory.estimate_gb({}, engine="mineru", tier=t) for t in ("basic", "standard")})
    return gb


def recommend(prof, ollama, gb=None):
    """{recommended, reasons, warnings, models, pull_commands} from a profile and the Ollama status."""
    gb = gb or estimates()
    have = ollama["models"] if ollama.get("running") else []
    text, vision = pconfig.TEXT_MODEL, pconfig.VISION_MODEL
    models = {"text": {"name": text, "installed": installed(text, have)},
              "vision": {"name": vision, "installed": installed(vision, have)}}
    avail = prof.get("ram_available_gb")
    fits = isinstance(avail, (int, float))
    needs = {"full": [text, vision], "standard": [text], "fast": []}
    reasons, warnings, preset = [], [], "fast"
    for name in presets.ORDER:
        missing = [m for m in needs[name] if not installed(m, have)]
        if missing:
            why = "Ollama is not running" if not ollama.get("running") else f"{', '.join(missing)} not installed"
            reasons.append(f"{name.title()} not recommended: {why}")
            continue
        if name != "fast" and not (fits and avail >= gb[name]):
            reasons.append(f"{name.title()} not recommended: {avail} GB available, it needs about {gb[name]} GB")
            continue
        preset = name
        reasons.append(f"{name.title()}: " + (f"{avail} GB available, needs about {gb[name]} GB" if fits
                                              else "available memory unknown"))
        break
    if not ollama.get("running"):
        warnings.append(ollama.get("how_to_start") or "Ollama is not running.")
    if fits and avail < gb["fast"]:
        warnings.append("Very little free memory; close other apps.")
    disk = prof.get("disk_free_gb")
    if isinstance(disk, (int, float)) and disk < config.DISK_WARN_GB:
        warnings.append(f"Only {disk} GB free on the output drive.")
    if prof.get("on_battery") is True:
        warnings.append("Plug in for full speed.")
    gpu = prof.get("nvidia") if isinstance(prof.get("nvidia"), list) else []
    total = prof.get("ram_total_gb")
    standard_tier = any(g.get("memory_gb", 0) >= 8 for g in gpu) and isinstance(total, (int, float)) \
        and total >= 16 and fits and avail >= gb["mineru_standard"]
    tier = "standard" if standard_tier else "basic"
    reasons.append(f"MinerU {tier}: " + ("NVIDIA GPU with 8 GB or more and enough memory" if standard_tier
                                         else "needs an NVIDIA GPU with 8 GB or more for standard"))
    return {"recommended": {"engine": config.DEFAULT_ENGINE, "preset": preset, "mineru_tier": tier},
            "reasons": reasons, "warnings": warnings, "models": models,
            "pull_commands": [f"ollama pull {m['name']}" for m in models.values() if not m["installed"]]}


def setup_report(hw, recheck=False):
    prof = profile(hw)
    ollama = ollama_status()
    gb = estimates()
    return {"system": prof, "ollama": ollama, "mineru": mineru_status(recheck), "estimates": gb,
            **recommend(prof, ollama, gb)}
