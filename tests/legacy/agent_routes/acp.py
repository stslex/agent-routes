"""ACP v1 over stdio. Never persist raw RPC frames, tool input or private thoughts."""

import asyncio
import json
import posixpath
import sys
from contextlib import suppress

from . import __version__, reports
from .activity import clean, tool_status
from .workspace import worker_root

MAX_TOOLS = 128
TERMINAL = frozenset({"completed", "failed", "cancelled"})


def _token(value, cap):
    return " ".join(clean(value, cap).lower().split()) if isinstance(value, str) else ""


def _tool_kind(msg):
    kind = _token(msg.get("kind"), 32)
    if kind == "mcp" or kind.startswith(("mcp_", "mcp-", "mcp:", "mcp/")):
        return "mcp"
    title = msg.get("title")
    if isinstance(title, str) and title.lstrip().lower().startswith(("mcp__", "mcp:")):
        return "mcp"
    if kind in {
        "read",
        "edit",
        "write",
        "delete",
        "move",
        "search",
        "execute",
        "think",
        "fetch",
        "switch_mode",
        "other",
    }:
        return kind
    return None


def _tool_files(raw):
    if not isinstance(raw, list):
        return []
    files = []
    for item in raw:
        path = item.get("path") if isinstance(item, dict) else None
        if (
            not isinstance(path, str)
            or not path.startswith(worker_root.get() + "/")
            or any(ord(c) < 32 for c in path)
        ):
            continue
        norm = posixpath.normpath(path)
        if not norm.startswith(worker_root.get() + "/"):
            continue
        rel = clean(norm.removeprefix(worker_root.get() + "/"), 160)
        if (
            rel
            and rel != "."
            and not rel.startswith("/")
            and ".." not in rel.split("/")
            and rel not in files
        ):
            files.append(rel)
            if len(files) >= 12:
                break
    return files


class ProtocolError(Exception):
    pass


class Agent:
    def __init__(self, process, emit):
        self.p = process
        self.emit = emit
        self.sid = None
        self.seq = 0
        self.response = []
        self.after_tool = 0
        self.selected = {}
        self.effort_sent = False
        self.options = []
        self.usage = {}
        self.tools = {}
        self.auth_help = "Sign in with the native client."

    async def send(self, **msg):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}).encode() + b"\n")
        await self.p.stdin.drain()

    def update(self, msg):
        kind = msg.get("sessionUpdate")
        if kind == "agent_message_chunk":
            data = msg.get("content", {})
            if data.get("type") == "text":
                self.response.append(data["text"])
        elif kind in ("tool_call", "tool_call_update"):
            if kind == "tool_call":
                self.after_tool = len(self.response)
            raw_id = msg.get("toolCallId")
            call_id = raw_id if isinstance(raw_id, str) and 0 < len(raw_id) <= 512 else None
            if call_id and kind == "tool_call_update":
                prev_tool, prev_files = self.tools.get(call_id, (None, ()))
            else:
                prev_tool, prev_files = None, ()
            parsed = _tool_kind(msg)
            tool = "mcp" if prev_tool == "mcp" else (parsed or prev_tool or "tool")
            status = tool_status(_token(msg.get("status"), 28)) or "running"
            files = _tool_files(msg.get("locations")) or list(prev_files)
            if call_id:
                self.tools.pop(call_id, None)
                if status not in TERMINAL:
                    self.tools[call_id] = (tool, tuple(files))
                    if len(self.tools) > MAX_TOOLS:
                        self.tools.pop(next(iter(self.tools)))
            self.emit("tool", tool=tool, status=status, files=files)
        elif kind == "config_option_update":
            self.check_selection(msg.get("configOptions", []))
        elif kind == "usage_update":
            self.usage.update({k: msg[k] for k in ("used", "size") if type(msg.get(k)) is int})
            self.emit("usage", **self.usage)

    def check_selection(self, options):
        for opt in options:
            key = opt["id"]
            if key in self.selected and opt["currentValue"] != self.selected[key]:
                label = key if key in ("model", "mode", "thought_level") else "selection"
                raise ProtocolError(f"Unexpected {label} change. Session stopped.")

    async def call(self, method, **params):
        self.seq += 1
        await self.send(id=self.seq, method=method, params=params)
        while True:
            line = await self.p.stdout.readline()
            if not line:
                raise ProtocolError(f"Agent exited during {method}. Run agent-routes doctor.")
            frame = json.loads(line)
            if frame.get("method") == "session/update":
                if self.sid and frame["params"].get("sessionId") == self.sid:
                    self.update(frame["params"]["update"])
            elif "method" in frame and "id" in frame:
                if frame["method"] == "session/request_permission":
                    # Only the native workspace-edit mode is preselected. Never auto-approve commands.
                    self.emit("permission_denied")
                    options = frame["params"].get("options", [])
                    deny = next((o for o in options if o.get("kind") == "reject_once"), None)
                    result = (
                        {"outcome": "selected", "optionId": deny["optionId"]}
                        if deny
                        else {"outcome": "cancelled"}
                    )
                    await self.send(id=frame["id"], result={"outcome": result})
                else:
                    await self.send(
                        id=frame["id"], error={"code": -32601, "message": "Unsupported"}
                    )
            elif frame.get("id") == self.seq:
                if "error" in frame:
                    err = frame["error"]
                    code = err.get("code") if isinstance(err, dict) else None
                    # The RPC message and data are external text and can contain secrets.
                    detail = self.auth_help if code == -32000 else "ACP request failed"
                    if code != -32000 and type(code) is int and -32768 <= code <= 32767:
                        detail += f" ({code})"
                    raise ProtocolError(f"{method}: {detail}")
                return frame.get("result") or {}

    async def choose(self, category, value):
        opt = next((o for o in self.options if o.get("category") == category), None)
        if not opt:
            raise ProtocolError(f"Missing ACP {category} selector")
        key = opt["id"]
        if opt.get("currentValue") != value:
            result = await self.call(
                "session/set_config_option", sessionId=self.sid, configId=key, value=value
            )
            if category == "thought_level":
                self.effort_sent = True
            self.options = result.get("configOptions", [])
            current = next((i.get("currentValue") for i in self.options if i["id"] == key), None)
            if current != value:
                raise ProtocolError(f"{category} selection unconfirmed. Expected {value}")
        self.selected[key] = value
        if not self.selected.keys() <= {option["id"] for option in self.options}:
            raise ProtocolError("ACP stopped confirming a previously selected option.")
        self.check_selection(self.options)

    async def open_session(self, target):
        if target.kind == "agy" and sys.platform == "darwin":
            self.auth_help = (
                "Check agy login --status and unlock the login keychain."
                if target.google_login else
                "Check GEMINI_API_KEY in the MCP host environment and restart the host."
            )
        init = await self.call(
            "initialize",
            protocolVersion=1,
            clientCapabilities={},
            clientInfo={"name": "agent-routes", "version": __version__},
        )
        if init.get("protocolVersion") != 1:
            raise ProtocolError("ACP protocol v1 is required")
        s = await self.call("session/new", cwd=worker_root.get(), mcpServers=[])
        # Antigravity can return a session before its model catalog is ready.
        # Retry only session creation, before selecting options or sending a prompt.
        if target.kind == "agy" and not any(
            opt.get("category") == "model" for opt in (s.get("configOptions") or [])
        ):
            s = await self.call("session/new", cwd=worker_root.get(), mcpServers=[])
        self.sid = s["sessionId"]
        self.options = s.get("configOptions") or []
        return s

    async def connect(self, target, level, editable):
        s = await self.open_session(target)
        if sys.platform == "darwin" and target.kind == "hermes" and not self.options:
            # Embedded Hermes exposes ACP models/modes instead of configOptions.
            # The generated profile and single-model relay pin effort and model.
            provider = "openai-codex" if target.codex_login else "custom"
            if s.get("models", {}).get("currentModelId") != f"{provider}:{target.model}":
                raise ProtocolError("Hermes did not confirm the requested model")
            if editable:
                modes = s.get("modes", {}).get("availableModes", [])
                if not any(m.get("id") == "accept_edits" for m in modes):
                    raise ProtocolError("Hermes did not offer workspace edits")
                await self.call("session/set_mode", sessionId=self.sid, modeId="accept_edits")
            self.emit("ready", model=target.model, effort=level)
            return
        model = target.model if target.kind == "agy" else "custom:route:" + target.model
        if target.codex_login:
            model = "openai-codex:" + target.model
        await self.choose("model", model)
        await self.choose("thought_level", level)
        if editable:
            await self.choose(
                "mode", "accept-edits" if target.kind == "agy" else "workspace_session"
            )
        self.emit("ready", model=target.model, effort=level)

    async def prompt(self, text, *, review=False):
        result = await self.call(
            "session/prompt", sessionId=self.sid, prompt=[{"type": "text", "text": text}]
        )
        reason = result.get("stopReason")
        if reason != "end_turn":
            # Only known stop codes are safe for the local history.
            if reason not in ("max_tokens", "max_turn_requests", "refusal", "cancelled"):
                reason = "unknown reason"
            raise ProtocolError("Agent stopped: " + reason)
        if not self.response:
            raise ProtocolError("Agent returned no final message")
        if review and self.after_tool:
            final = "".join(self.response[self.after_tool:])
            if reports.parse(final)[0] == "valid":
                return reports.clean_report(final, 128000)
        return reports.clean_report("".join(self.response), 128000)

    async def close(self):
        # Only attempt a graceful protocol shutdown here. The surrounding
        # sandbox owns forced teardown. Killing the macOS guard alone can
        # leave the client holding stdout and Process.wait() blocked forever.
        if self.p.returncode is not None:
            return
        with suppress(Exception):
            async with asyncio.timeout(1):
                if self.sid:
                    await self.send(method="session/cancel", params={"sessionId": self.sid})
                self.p.stdin.close()
                await self.p.wait()
