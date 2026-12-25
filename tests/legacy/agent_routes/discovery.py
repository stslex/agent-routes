"""Read-only local client discovery. Standard library only, no client subprocesses."""

import os
import shutil
import sys
from pathlib import Path
from typing import Literal

HostId = Literal["codex", "agy", "opencode", "zcode"]


def env_path(name: str) -> Path | None:
    raw = os.getenv(name)
    if not raw or not raw.isprintable():
        return None
    path = Path(raw)
    return path if path.is_absolute() and ".." not in path.parts else None


def config_home(home: Path) -> Path:
    return env_path("XDG_CONFIG_HOME") or home / ".config"


def state_home(home: Path) -> Path:
    return env_path("XDG_STATE_HOME") or home / ".local/state"


def data_home(home: Path) -> Path:
    return env_path("XDG_DATA_HOME") or home / ".local/share"


def codex_home(home: Path) -> Path:
    return env_path("CODEX_HOME") or home / ".codex"


def hermes_profile(home: Path, profile: str) -> Path:
    # Hermes reserves "default" for its root. Never fall back for a missing named profile.
    if profile == "default":
        return home / ".hermes"
    return home / ".hermes/profiles" / profile


def shared_servers(home: Path) -> Path:
    return home / ".agents/mcp.json"


def host_files(host: HostId, home: Path) -> tuple[Path, Path | None]:
    """Return the chosen file and any competing file the installer must recheck."""
    if host == "codex":
        return codex_home(home) / "config.toml", None
    if host == "agy":
        return home / ".gemini/config/mcp_config.json", None
    if host == "zcode":
        return home / ".zcode/cli/config.json", None
    if host != "opencode":
        raise ValueError("Unknown MCP host.")
    if override := env_path("OPENCODE_CONFIG"):
        return override, None
    directory = config_home(home) / "opencode"
    jsonc, plain = directory / "opencode.jsonc", directory / "opencode.json"
    # Count dangling links too. Never silently create a second configuration.
    if os.path.lexists(plain) and not os.path.lexists(jsonc):
        return plain, jsonc
    return jsonc, plain


def which(name: str) -> str | None:
    found = shutil.which(name)
    if found or sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return found
    if name == "codex":
        for path in (
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
            "/Applications/Codex.app/Contents/Resources/codex",
        ):
            if os.access(path, os.X_OK):
                return path
    return None


def installed(name: str) -> bool:
    if which(name):
        return True
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return False
    bundle = {"agy": "Antigravity", "opencode": "OpenCode", "zcode": "ZCode"}.get(name)
    return bool(bundle and any((p / f"{bundle}.app").is_dir() for p in (
        Path("/Applications"), Path.home() / "Applications"
    )))


def command(name: str) -> str:
    """Find a CLI before changing its working directory. Retain launcher symlinks."""
    exe = which(name)
    if not exe:
        raise ValueError(f"{name} not found on PATH")
    return str(Path(exe).absolute())


def binary(name: str) -> str:
    """Resolve the actual executable for a worker's restricted filesystem."""
    return str(Path(command(name)).resolve())


def launcher(stable: Path | None = None) -> str:
    """Keep deployment symlinks intact so MCP clients survive upgrades."""
    if (
        stable
        and stable.is_absolute()
        and stable.is_file()
        and os.access(stable, os.X_OK)
    ):
        return str(stable)
    command = os.getenv("AGENT_ROUTES_BIN") or which("agent-routes") or sys.argv[0]
    return str(Path(command).absolute())
