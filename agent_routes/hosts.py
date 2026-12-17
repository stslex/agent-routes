"""Safe, idempotent detection and registration for local MCP hosts."""

import json
import math
import os
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import tomllib

from . import config, jsonc

HostId = Literal["codex", "agy", "opencode", "zcode"]
State = Literal["installed", "available", "conflict", "missing", "disabled", "managed"]
Issue = tuple[State, str]

SERVER = "agent-routes"
MAX_BYTES = 2 * 1024**2
MANAGED_ROOTS = (Path("/nix/store"), Path("/gnu/store"))


@dataclass(frozen=True)
class _Spec:
    id: HostId
    name: str
    binary: str
    key_path: tuple[str, ...]

    def entry(self, executable: str) -> dict:
        if self.id == "codex":
            return {"command": executable, "args": ["mcp"]}
        if self.id in ("agy", "zcode"):
            return {"command": executable, "args": ["mcp", "--host", self.id]}
        return {"type": "local", "command": [executable, "mcp", "--host", "opencode"]}


@dataclass(frozen=True)
class _Snapshot:
    dev: int
    ino: int
    size: int
    mtime_ns: int
    text: str


@dataclass(frozen=True)
class _Inspection:
    row: dict
    snap: _Snapshot | None = None
    sibling: Path | None = None
    data: dict | None = None


SPECS: tuple[_Spec, ...] = (
    _Spec("codex", "Codex", "codex", ("mcp_servers", SERVER)),
    _Spec("agy", "Antigravity", "agy", ("mcpServers", SERVER)),
    _Spec("opencode", "OpenCode 2", "opencode", ("mcp", "servers", SERVER)),
    _Spec("zcode", "ZCode · Z.ai", "zcode", ("mcp", "servers", SERVER)),
)
BY_ID: dict[str, _Spec] = {spec.id: spec for spec in SPECS}


def launcher() -> str:
    state = config.env_path("XDG_STATE_HOME") or config.HOME / ".local/state"
    stable = state / "agent-routes/current/bin/agent-routes"
    if stable.is_absolute() and stable.is_file() and os.access(stable, os.X_OK):
        return str(stable)
    command = os.getenv("AGENT_ROUTES_BIN") or shutil.which(SERVER) or sys.argv[0]
    return str(Path(command).absolute())


def _has_bad_chars(value: str) -> bool:
    return any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)


def _valid_executable(executable: object) -> bool:
    if (
        not isinstance(executable, str)
        or not executable.strip()
        or executable != executable.strip()
    ):
        return False
    if _has_bad_chars(executable) or executable.endswith("/"):
        return False
    path = Path(executable)
    return path.is_absolute() and ".." not in path.parts


def _home() -> Path:
    home = Path(config.HOME)
    if not home.is_absolute() or ".." in home.parts or _has_bad_chars(str(home)):
        raise ValueError("Home directory must be an absolute path.")
    return home


def _check_directory(directory: Path, home: Path, name: str) -> Issue | None:
    managed = ("managed", f"{name} configuration is managed or read-only.")
    if any(directory.is_relative_to(root) for root in MANAGED_ROOTS):
        return managed
    nearest = home if directory.is_relative_to(home) else Path("/")
    for part in directory.relative_to(nearest).parts:
        candidate = nearest / part
        try:
            mode = candidate.lstat().st_mode
        except FileNotFoundError:
            break
        except OSError:
            return managed
        if stat.S_ISLNK(mode):
            return managed
        if not stat.S_ISDIR(mode):
            return "conflict", f"{name} configuration path is blocked by a file."
        nearest = candidate
    try:
        if not (nearest.stat().st_mode & 0o222 and os.access(nearest, os.W_OK | os.X_OK)):
            return managed
        if os.statvfs(nearest).f_flag & os.ST_RDONLY:
            return managed
    except OSError:
        return managed
    return None


def _read_snapshot(path: Path, name: str) -> tuple[Issue | None, _Snapshot | None]:
    managed = ("managed", f"{name} configuration is managed or read-only.")
    try:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            return managed, None
        if not stat.S_ISREG(info.st_mode):
            return ("conflict", f"{name} configuration must be a regular file."), None
        if not info.st_mode & 0o222 or not os.access(path, os.W_OK):
            return managed, None
        if info.st_size > MAX_BYTES:
            return ("conflict", f"{name} configuration is too large."), None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as file:
            st = os.fstat(fd)
            if not os.path.samestat(info, st):
                return ("conflict", f"{name} configuration changed. Retry."), None
            raw = file.read(MAX_BYTES + 1)
        if len(raw) != st.st_size or len(raw) > MAX_BYTES:
            return ("conflict", f"{name} configuration changed. Retry."), None
        return None, _Snapshot(
            st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, raw.decode("utf-8")
        )
    except FileNotFoundError:
        return None, None
    except (OSError, UnicodeError):
        return ("conflict", f"Cannot read {name} configuration as UTF-8."), None


def _resolve_target(spec: _Spec, home: Path) -> tuple[Path, Path | None, bool, Issue | None]:
    sibling = None
    if spec.id == "codex":
        path = (config.env_path("CODEX_HOME") or home / ".codex") / "config.toml"
    elif spec.id == "agy":
        path = home / ".gemini/config/mcp_config.json"
    elif spec.id == "zcode":
        path = home / ".zcode/cli/config.json"
    elif override := config.env_path("OPENCODE_CONFIG"):
        path = override
    else:
        base = (config.env_path("XDG_CONFIG_HOME") or home / ".config") / "opencode"
        path, sibling = base / "opencode.jsonc", base / "opencode.json"
        if os.path.lexists(sibling):
            if os.path.lexists(path):
                return (
                    path,
                    sibling,
                    True,
                    ("conflict", "Both opencode.jsonc and opencode.json exist."),
                )
            path, sibling = sibling, path
    return path, sibling, os.path.lexists(path), _check_directory(path.parent, home, spec.name)


def _parse(spec: _Spec, text: str) -> tuple[dict | None, Issue | None]:
    try:
        data = tomllib.loads(text) if spec.id == "codex" else jsonc.loads(text)
    except (ValueError, RecursionError):
        return None, ("conflict", f"{spec.name} configuration is malformed or ambiguous.")
    if not isinstance(data, dict):
        return None, ("conflict", f"{spec.name} configuration must be an object.")
    return data, None


def _codex_block(executable: str) -> str:
    return (
        "\n[mcp_servers.agent-routes]\ncommand = " + json.dumps(executable) + '\nargs = ["mcp"]\n'
    )


def _has_name_collision(mapping: dict) -> bool:
    return any(isinstance(k, str) and k != SERVER and k.lower() == SERVER for k in mapping)


def _entry_state(spec: _Spec, data: dict, executable: object) -> Issue:
    if spec.id == "opencode":
        mcp = data.get("mcp")
        if isinstance(mcp, dict) and any(isinstance(k, str) and k.lower() == SERVER for k in mcp):
            return (
                "conflict",
                "OpenCode 2 has an ambiguous agent-routes entry outside mcp.servers.",
            )
    container = data
    for key in spec.key_path[:-1]:
        if key not in container:
            return "available", f"Ready to install in {spec.name}."
        child = container[key]
        if not isinstance(child, dict):
            return "conflict", f"{spec.name} configuration section has an unexpected type."
        container = child
    if _has_name_collision(container):
        return "conflict", f"{spec.name} has a conflicting agent-routes entry name."
    if SERVER not in container:
        return "available", f"Ready to install in {spec.name}."
    entry = container[SERVER]
    if not isinstance(entry, dict):
        return "conflict", f"{spec.name} already has a conflicting agent-routes entry."
    enabled = entry.get("enabled", True)
    disabled = entry.get("disabled", False)
    if not isinstance(enabled, bool) or not isinstance(disabled, bool):
        return "conflict", f"{spec.name} entry for agent-routes has an invalid enabled flag."
    if not enabled or disabled:
        return "disabled", f"agent-routes is disabled in {spec.name}."
    if not isinstance(executable, str) or not _valid_executable(executable):
        return "conflict", f"{spec.name} already has a different agent-routes entry."
    expected = spec.entry(executable)
    if set(entry) - set(expected) - {"enabled", "disabled"}:
        return "conflict", f"{spec.name} already has a customized agent-routes entry."
    if any(entry.get(k) != v for k, v in expected.items()):
        return "conflict", f"{spec.name} already has a different agent-routes entry."
    return "installed", f"Installed in {spec.name}."


def _same(left: object, right: object) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, float) and isinstance(right, float):
        return left == right or (math.isnan(left) and math.isnan(right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _same(a, b) for a, b in zip(left, right, strict=True)
        )
    return left == right


def _preserves_existing(before: dict, after: dict, key_path: tuple[str, ...]) -> bool:
    head, *tail = key_path
    for key, value in before.items():
        if key not in after:
            return False
        if key == head:
            if not tail or not isinstance(value, dict) or not isinstance(after[key], dict):
                return False
            if not _preserves_existing(value, after[key], tuple(tail)):
                return False
        elif not _same(value, after[key]):
            return False
    return head in after


def _validate_updated(spec: _Spec, updated: str, executable: str, before: dict | None) -> None:
    parsed, parse_issue = _parse(spec, updated)
    if parse_issue is not None or parsed is None:
        raise ValueError(f"{spec.name} configuration cannot be updated safely.")
    if _entry_state(spec, parsed, executable)[0] != "installed":
        raise ValueError(f"{spec.name} configuration cannot be updated safely.")
    if before is not None:
        try:
            preserved = _preserves_existing(before, parsed, spec.key_path)
        except RecursionError:
            preserved = False
        if not preserved:
            raise ValueError(f"{spec.name} configuration cannot be updated safely.")


def _nested(key_path: tuple[str, ...], value: dict) -> dict:
    node = value
    for part in reversed(key_path):
        node = {part: node}
    return node


def _verify_before_write(
    spec: _Spec,
    path: Path,
    home: Path,
    snap: _Snapshot | None,
    sibling: Path | None,
) -> None:
    changed = f"{spec.name} configuration changed during edit. Retry."
    if _check_directory(path.parent, home, spec.name) is not None:
        raise ValueError(changed)
    if sibling is not None and os.path.lexists(sibling):
        raise ValueError(changed)
    read_issue, current = _read_snapshot(path, spec.name)
    if read_issue is not None:
        raise ValueError(changed)
    if current != snap or (snap is None and os.path.lexists(path)):
        raise ValueError(changed)


def _inspect(spec: _Spec, executable: object, home: Path) -> _Inspection:
    which = bool(shutil.which(spec.binary))
    path, sibling, file_exists, pre_issue = _resolve_target(spec, home)

    def make(state: State, message: str, detected: bool) -> dict:
        return {
            "id": spec.id,
            "name": spec.name,
            "path": str(path),
            "detected": detected,
            "state": state,
            "message": message,
        }

    if pre_issue is not None:
        return _Inspection(make(pre_issue[0], pre_issue[1], which or file_exists))
    read_issue, snap = _read_snapshot(path, spec.name)
    if read_issue is not None:
        return _Inspection(make(read_issue[0], read_issue[1], which or file_exists))
    if snap is None and not which:
        return _Inspection(make("missing", f"{spec.name} was not detected.", False), None, sibling)
    data, parse_issue = _parse(spec, snap.text) if snap else ({}, None)
    if parse_issue is not None or data is None:
        state, msg = parse_issue or ("conflict", f"{spec.name} configuration is malformed.")
        return _Inspection(make(state, msg, True))
    state, message = _entry_state(spec, data, executable)
    if spec.id == "zcode" and state == "available" and not data.get("mcp", {}).get("servers"):
        # A first native server shadows every shared server, even on a later edit.
        sibling = home / ".agents/mcp.json"
        if os.path.lexists(sibling):
            return _Inspection(
                make(
                    "conflict",
                    "ZCode uses ~/.agents/mcp.json. Import shared servers in ZCode first.",
                    True,
                )
            )
    if snap and state == "available" and spec.id == "codex":
        probe = (
            executable
            if isinstance(executable, str) and _valid_executable(executable)
            else "/bin/agent-routes"
        )
        try:
            tomllib.loads(snap.text + _codex_block(probe))
        except (ValueError, RecursionError):
            return _Inspection(
                make("conflict", "Codex configuration cannot safely append agent-routes.", True)
            )
    return _Inspection(make(state, message, True), snap, sibling, data)


def detect(executable: str) -> list[dict]:
    """Inspect supported local MCP hosts without writing to disk."""
    home = _home()
    return [_inspect(spec, executable, home).row for spec in SPECS]


def install(host: str, executable: str) -> None:
    """Safely and idempotently register agent-routes for one MCP host."""
    spec = BY_ID.get(host) if isinstance(host, str) else None
    if spec is None:
        raise ValueError("Unknown MCP host.")
    if not _valid_executable(executable):
        raise ValueError("Executable must be an absolute path.")
    home = _home()
    info = _inspect(spec, executable, home)
    state = info.row["state"]
    if state == "installed":
        return
    if state not in ("available", "missing"):
        raise ValueError(info.row["message"])
    if state == "missing" and host == "zcode":
        info = _Inspection(info.row, sibling=home / ".agents/mcp.json")
    path = Path(info.row["path"])
    original = info.snap.text if info.snap else ""
    try:
        if spec.id == "codex":
            updated = original + _codex_block(executable)
        elif info.snap:
            updated = jsonc.insert(original, spec.key_path, spec.entry(executable))
        else:
            data = _nested(spec.key_path, spec.entry(executable))
            updated = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        _validate_updated(spec, updated, executable, info.data)
        _verify_before_write(spec, path, home, info.snap, info.sibling)
        config.atomic(path, updated)
        return
    except (OSError, ValueError, RecursionError):
        # Never pass parser diagnostics or provider settings through to the UI.
        pass
    raise ValueError(f"Unable to update {spec.name} configuration safely. Refresh and retry.")
