"""Fast / Standard / Full -> Settings (5.3)."""
from dataclasses import asdict, fields

from pdf_extract.config import Settings

PRESETS = {
    "fast": {"llm": False, "vision": False, "table_llm": "off", "full_analysis": True},
    "standard": {"llm": True, "vision": False, "table_llm": "off", "full_analysis": True},
    "full": {"llm": True, "vision": True, "table_llm": "auto", "full_analysis": True},
}
ORDER = ["full", "standard", "fast"]           # heaviest first
FIXED = {"text_model", "vision_model"}         # models come from pdf_extract/config.py only (4.4)


def build(preset, overrides=None):
    """(Settings, stored preset name). Overrides that change a value make the preset "custom"."""
    if preset not in PRESETS:
        raise ValueError(f"unknown preset '{preset}' (fast, standard or full)")
    overrides = dict(overrides or {})
    names = {f.name for f in fields(Settings)}
    bad = sorted(set(overrides) - names) + sorted(set(overrides) & FIXED)
    if bad:
        raise ValueError(f"these settings cannot be set: {', '.join(bad)}")
    base = asdict(Settings(**PRESETS[preset]))
    settings = Settings(**{**base, **overrides})
    if not settings.vision and settings.table_llm != "off":
        raise ValueError("table_llm needs the vision model: set table_llm to off when vision is off")
    return settings, preset if asdict(settings) == base else "custom"


def preset_settings():
    return {name: asdict(build(name)[0]) for name in PRESETS}
