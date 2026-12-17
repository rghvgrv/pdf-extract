"""5.5 system check and recommended settings, on fake profiles (no real probes)."""
import pytest

from pdf_extract import config as pconfig
from tests.ui.helpers import upload
from ui.server import setup_check

TEXT, VISION = pconfig.TEXT_MODEL, pconfig.VISION_MODEL
RUNNING = {"running": True, "models": [TEXT, VISION]}


def laptop(available, **extra):
    return {"ram_total_gb": 15.5, "ram_available_gb": available, "nvidia": [], "disk_free_gb": 232,
            "on_battery": False, **extra}


def test_reference_laptop_gets_fast_with_memory_warning():
    r = setup_check.recommend(laptop(2.6), RUNNING)
    assert r["recommended"] == {"engine": "docling", "preset": "fast", "mineru_tier": "basic"}
    assert "Very little free memory; close other apps." in r["warnings"]
    standard = setup_check.estimates()["standard"]
    assert any("Standard" in x and f"{standard} GB" in x for x in r["reasons"]), r["reasons"]


@pytest.mark.parametrize("available,preset", [(9, "standard"), (15, "full")])
def test_more_memory_gets_heavier_presets(available, preset):
    assert setup_check.recommend(laptop(available), RUNNING)["recommended"]["preset"] == preset


def test_missing_text_model():
    r = setup_check.recommend(laptop(15), {"running": True, "models": [VISION]})
    assert r["recommended"]["preset"] == "fast"
    assert r["pull_commands"] == [f"ollama pull {TEXT}"]
    assert r["models"]["text"] == {"name": TEXT, "installed": False}


def test_model_name_comes_from_pdf_extract_config(monkeypatch):
    monkeypatch.setattr(pconfig, "TEXT_MODEL", "other-model:3b")
    r = setup_check.recommend(laptop(15), RUNNING)
    assert r["models"]["text"]["name"] == "other-model:3b"
    assert "ollama pull other-model:3b" in r["pull_commands"]


def test_ollama_not_running():
    down = {"running": False, "models": [], "how_to_start": "Start Ollama: run `ollama serve`."}
    r = setup_check.recommend(laptop(15), down)
    assert r["recommended"]["preset"] == "fast"
    assert down["how_to_start"] in r["warnings"]


def test_big_machine_with_nvidia():
    prof = {"ram_total_gb": 32, "ram_available_gb": 20, "nvidia": [{"name": "RTX", "memory_gb": 12}],
            "disk_free_gb": 500, "on_battery": None}
    r = setup_check.recommend(prof, RUNNING)
    assert r["recommended"]["preset"] == "full" and r["recommended"]["mineru_tier"] == "standard"


def test_every_probe_failing(monkeypatch):
    monkeypatch.setattr(setup_check.shutil, "which", lambda name: None)     # no powershell, nvidia-smi, lspci

    def broken(*a, **k):
        raise OSError("no access")
    monkeypatch.setattr(setup_check.psutil, "cpu_count", broken)
    monkeypatch.setattr(setup_check.psutil, "virtual_memory", broken)
    monkeypatch.setattr(setup_check.psutil, "sensors_battery", broken)
    monkeypatch.setattr(setup_check.memory, "available_gb", broken)
    monkeypatch.setattr(setup_check.memory, "disk_free_gb", broken)
    hw = setup_check.hardware()
    prof = setup_check.profile(hw)
    for key in ("cores", "threads", "ram_total_gb", "gpus", "ram_available_gb", "disk_free_gb", "on_battery"):
        assert prof[key] == "unknown", key
    assert prof["nvidia"] == []                     # no nvidia-smi = no NVIDIA GPU
    r = setup_check.recommend(prof, {"running": False, "models": []})
    assert r["recommended"]["preset"] == "fast"


def test_without_mineru_setup_shows_install_commands_and_mineru_jobs_are_refused(client, monkeypatch):
    from ui import config
    from ui.server import setup_check
    monkeypatch.setattr(config, "MINERU_BIN", config.ROOT / ".no-mineru" / "mineru-kit.exe")
    monkeypatch.setattr(setup_check, "_mineru", {})
    m = client.get("/api/setup?recheck=true").json()["mineru"]
    assert m["installed"] is False and m["version"] is None
    assert m["install_commands"][0] == "uv venv .mineru --python 3.12"
    for engine in ("mineru", "both"):
        r = upload(client, engine=engine, expect=422)
        assert "MinerU is not installed" in r["detail"] and "uv venv .mineru" in r["detail"]
    assert upload(client, engine="nope", expect=422)["detail"].startswith("engine must be")
    monkeypatch.setattr(setup_check, "_mineru", {})
