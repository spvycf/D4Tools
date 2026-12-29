"""Load and save persistent user preferences for D4Tools."""
import json
import logging
import tempfile
from pathlib import Path

CAPTURE_SCHEME_AUTO = "auto"
CAPTURE_SCHEME_GDI = "gdi"
CAPTURE_SCHEME_DXGI = "dxgi"
CAPTURE_SCHEME_DXGI_GPU = "dxgi_gpu"
CAPTURE_SCHEME_DXGI_CPU = "dxgi_cpu"
CAPTURE_SCHEMES = (
    CAPTURE_SCHEME_AUTO,
    CAPTURE_SCHEME_GDI,
    CAPTURE_SCHEME_DXGI,
    CAPTURE_SCHEME_DXGI_GPU,
    CAPTURE_SCHEME_DXGI_CPU,
)
DXGI_CAPTURE_SCHEMES = frozenset((
    CAPTURE_SCHEME_AUTO,
    CAPTURE_SCHEME_DXGI,
    CAPTURE_SCHEME_DXGI_GPU,
    CAPTURE_SCHEME_DXGI_CPU,
))

DEFAULTS = {
    "capture_scheme": CAPTURE_SCHEME_AUTO,
    "worms_enabled": True,
    "chest_mystery_enabled": True,
    "chest_steel_enabled": True,
    "helltide_events_enabled": True,
    "rituals_enabled": True,
    "active_zone_only": True,
    "world_events_enabled": False,
    "cellars_enabled": False,
    "build_hud_enabled": False,
    "hud_enabled": True,
    "timers_enabled": True,
    "timer_helltide": True,
    "timer_boss": True,
    "timer_legion": True,
    "bag_grid_enabled": True,
    "sidebar_build_enabled": True,
    "sidebar_affix_enabled": True,
    "gear_compare_enabled": False,
    "close_action": "",
    "hotkeys_enabled": True,
    "hotkey_toggle_overlay": "ctrl+shift+h",
    "hotkey_toggle_map": "ctrl+shift+m",
    "section_features_expanded": True,
    "section_layers_expanded": True,
    "section_hotkeys_expanded": True,
}


def load_settings(path):
    """Read settings JSON from disk, falling back to defaults."""
    settings = dict(DEFAULTS)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return settings
    except (OSError, ValueError):
        logging.warning("Could not read settings from %s", path, exc_info=True)
        return settings
    if isinstance(data, dict):
        for key, default in DEFAULTS.items():
            if isinstance(data.get(key), type(default)):
                settings[key] = data[key]
        if isinstance(data.get("language"), str):
            settings["language"] = data["language"]
        scheme = data.get("capture_scheme")
        settings["capture_scheme"] = scheme if scheme in CAPTURE_SCHEMES else CAPTURE_SCHEME_AUTO
        for key in ("hotkey_toggle_overlay", "hotkey_toggle_map"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                settings[key] = value.strip().lower()
    return settings


def save_settings(path, settings):
    """Persist settings JSON to disk atomically (temp file + replace)."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(settings, ensure_ascii=False, indent=2)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(payload)
            temporary = Path(handle.name)
        temporary.replace(path)
    except OSError:
        logging.warning("Could not save settings to %s", path, exc_info=True)
