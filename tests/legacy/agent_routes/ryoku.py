"""Optional Linux shell palette. All other desktops can use Qt's palette."""

import json
from pathlib import Path

from . import discovery


def _read(path):
    try:
        if not path.is_file() or path.stat().st_size > 2 * 1024**2:
            return {}
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def palette(home: Path) -> dict:
    settings = discovery.config_home(home) / "ryoku"
    cache = (discovery.env_path("XDG_CACHE_HOME") or home / ".cache") / "ryoku"
    colors = _read(settings / "shell.json").get("themePalette")
    if not colors and _read(settings / "theme.json").get("followWallpaper", True):
        colors = _read(cache / "colors.json")
    return colors if isinstance(colors, dict) else {}
