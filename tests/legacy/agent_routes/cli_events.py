"""Normalized decoders for Codex and OpenCode JSONL worker output."""

import posixpath

from . import activity, reports, workspace
from .acp import ProtocolError
from .workspace import worker_root

REPORT_CAP = 128000
MAX_FILES = 12
MAX_PATH = 4096
MAX_CHANGES = 1024
MAX_TOOLS = 128
MAX_ID = 512
MAX_TOKENS = (1 << 63) - 1

KINDS = frozenset({"codex", "opencode"})
TERMINAL = frozenset({"completed", "failed"})
FILE_TOOLS = frozenset({"read", "edit", "write", "delete", "move"})
TOKEN_SUBSETS = {
    "input_tokens": "cached_input_tokens",
    "output_tokens": "reasoning_output_tokens",
}

STATUS_MAP = {
    "completed": "completed",
    "in_progress": "in_progress",
    "running": "in_progress",
    "pending": "in_progress",
    "failed": "failed",
    "cancelled": "failed",
}
STATUS_ALIASES = {"declined": "failed"}

CODEX_TOOLS = {
    "file_change": "edit",
    "command_execution": "execute",
    "mcp_tool_call": "mcp",
    "web_search": "search",
}

OPENCODE_TOOLS = {
    "read": "read",
    "edit": "edit",
    "multiedit": "edit",
    "multi_edit": "edit",
    "patch": "edit",
    "apply_patch": "edit",
    "write": "write",
    "delete": "delete",
    "move": "move",
    "execute": "execute",
    "bash": "execute",
    "shell": "execute",
    "search": "search",
    "grep": "search",
    "glob": "search",
    "list": "search",
    "ls": "search",
    "websearch": "search",
    "web_search": "search",
    "codesearch": "search",
    "code_search": "search",
    "fetch": "fetch",
    "webfetch": "fetch",
    "web_fetch": "fetch",
    "lsp": "search",
    "mcp": "mcp",
}


def _token(value, cap: int) -> str:
    if not isinstance(value, str) or len(value) > 256:
        return ""
    return " ".join(activity.clean(value, cap).lower().split())


def _call_id(value) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= MAX_ID else None


def _status(raw, default: str) -> str:
    token = _token(raw, 28)
    if not token:
        return default
    canonical = STATUS_ALIASES.get(token) or activity.tool_status(token)
    return STATUS_MAP.get(canonical, default)


def _opencode_tool(raw) -> str | None:
    token = _token(raw, 64)
    if not token:
        return None
    if token == "mcp" or token.startswith(("mcp_", "mcp-", "mcp:", "mcp/")):
        return "mcp"
    return OPENCODE_TOOLS.get(token)


def _safe_files(raw_paths) -> list[str]:
    files: list[str] = []
    prefix = worker_root.get() + "/"
    for path in raw_paths:
        if (
            not isinstance(path, str)
            or not path
            or len(path) > MAX_PATH
            or not path.isprintable()
            or "\\" in path
            or path.endswith("/")
            or path == "~"
            or path.startswith("~/")
            or "://" in path
            or (len(path) >= 2 and path[1] == ":")
        ):
            continue
        parts = path.split("/")
        if ".." in parts or parts[-1] == ".":
            continue
        if path.startswith("/"):
            if not path.startswith(prefix):
                continue
            norm = posixpath.normpath(path)
        else:
            norm = posixpath.normpath(posixpath.join(worker_root.get(), path))
        if not norm.startswith(prefix):
            continue
        rel = norm[len(prefix) :]
        if not rel or not workspace.safe(rel):
            continue
        name = activity.basename(rel)
        if name and name not in files:
            files.append(name)
            if len(files) >= MAX_FILES:
                break
    return files


def _codex_files(changes) -> list[str]:
    if not isinstance(changes, list):
        return []
    return _safe_files(
        entry.get("path") for entry in changes[:MAX_CHANGES] if isinstance(entry, dict)
    )


def token_counts(usage) -> dict[str, int]:
    """Keep only recognized nonnegative i64 counts, including explicit zeroes."""
    if not isinstance(usage, dict):
        return {}
    counters: dict[str, int] = {}
    for total, subset in TOKEN_SUBSETS.items():
        value = usage.get(total)
        if type(value) is int and 0 <= value <= MAX_TOKENS:
            counters[total] = value
        part = usage.get(subset)
        if type(part) is int and 0 <= part <= counters.get(total, MAX_TOKENS):
            counters[subset] = part
    return counters


def _opencode_files(tool_input) -> list[str]:
    if not isinstance(tool_input, dict):
        return []
    for key in ("filePath", "file_path", "path"):
        value = tool_input.get(key)
        if isinstance(value, str):
            return _safe_files((value,))
    return []


class Decoder:
    """Decode Codex or OpenCode JSONL frames into normalized worker events."""

    def __init__(self, kind: str, emit) -> None:
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("Unsupported CLI worker kind")
        self.kind = kind
        self.emit = emit
        self._report: str | None = None
        self._error: str | None = None
        self._tools: dict[str, tuple[str, tuple[str, ...]]] = {}
        self._turns = 0

    def feed(self, frame: dict) -> None:
        """Consume one decoded JSON line."""
        if self._error is not None:
            return
        if not isinstance(frame, dict):
            self._error = "Worker returned an invalid event frame"
            return
        event_type = frame.get("type")
        if not isinstance(event_type, str):
            return
        if self.kind == "codex":
            self._feed_codex(event_type, frame)
        else:
            self._feed_opencode(event_type, frame)

    def finish(self) -> str:
        """Return the cleaned final report or raise ProtocolError on failure."""
        if self._error is not None:
            raise ProtocolError(self._error)
        if self._report is None:
            raise ProtocolError("Worker returned no final message")
        return self._report

    def _set_report(self, value) -> None:
        if not isinstance(value, str):
            return
        cleaned = reports.clean_report(value, REPORT_CAP)
        if cleaned.strip():
            self._report = cleaned

    def _track(self, call_id: str | None, tool: str, status: str, files: list[str]) -> None:
        if not call_id:
            return
        self._tools.pop(call_id, None)
        if status not in TERMINAL:
            self._tools[call_id] = (tool, tuple(files))
            if len(self._tools) > MAX_TOOLS:
                self._tools.pop(next(iter(self._tools)))

    def _feed_codex(self, event_type: str, frame: dict) -> None:
        if event_type == "turn.failed":
            self._error = "Worker turn failed"
            return
        if event_type == "error":
            self._error = "Worker reported an error"
            return
        if event_type == "turn.completed":
            # One exec stream per worker. Codex reports per-turn deltas without
            # a required turn ID, so even an empty completion takes an ordinal.
            self._turns += 1
            self.emit("tokens", turn=self._turns, **token_counts(frame.get("usage")))
            return
        if event_type not in ("item.started", "item.completed"):
            return
        item = frame.get("item")
        if not isinstance(item, dict):
            return
        item_type = item.get("type")
        if item_type == "agent_message":
            if event_type == "item.completed":
                self._set_report(item.get("text"))
            return
        call_id = _call_id(item.get("id"))
        if call_id and event_type == "item.completed":
            prev_tool, prev_files = self._tools.get(call_id, (None, ()))
        else:
            prev_tool, prev_files = None, ()
        parsed = CODEX_TOOLS.get(item_type) if isinstance(item_type, str) else None
        if parsed is None:
            if item_type is not None or prev_tool is None:
                return
            tool = prev_tool
        else:
            tool = parsed
        default = "completed" if event_type == "item.completed" else "in_progress"
        status = _status(item.get("status"), default)
        files = _codex_files(item.get("changes")) if item_type == "file_change" else []
        if not files and prev_files and tool == "edit":
            files = list(prev_files)
        self._track(call_id, tool, status, files)
        self.emit("tool", tool=tool, status=status, files=files)

    def _feed_opencode(self, event_type: str, frame: dict) -> None:
        if event_type == "error":
            self._error = "Worker reported an error"
            return
        part = frame.get("part")
        if not isinstance(part, dict):
            return
        if event_type == "text":
            self._set_report(part.get("text"))
            return
        if event_type != "tool_use":
            return
        call_id = _call_id(part.get("callID")) or _call_id(part.get("id"))
        prev_tool, prev_files = self._tools.get(call_id, (None, ())) if call_id else (None, ())
        raw_tool = part.get("tool")
        parsed = _opencode_tool(raw_tool)
        if (
            parsed is None
            and prev_tool is None
            and not (isinstance(raw_tool, str) and raw_tool.strip())
        ):
            return
        tool = "mcp" if prev_tool == "mcp" else (parsed or prev_tool or "tool")
        state = part.get("state")
        if not isinstance(state, dict):
            state = {}
        status = _status(state.get("status"), "in_progress")
        files = _opencode_files(state.get("input")) if tool in FILE_TOOLS else []
        if not files and prev_files and tool == prev_tool and tool in FILE_TOOLS:
            files = list(prev_files)
        self._track(call_id, tool, status, files)
        self.emit("tool", tool=tool, status=status, files=files)
