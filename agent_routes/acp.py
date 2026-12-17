"""ACP v1 over stdio. Never persist raw RPC frames, tool input or private thoughts."""

import asyncio
import json
import re
from contextlib import suppress

REDACT = re.compile(
    r"(?i)(?:bearer\s+\S+|(?:password|api[_-]?key|token|secret)\s*[:=]\s*\S+|(?:gh[pousr]_|sk-|AIza)[\w-]{15,})"
)


def clean(value, cap):
    return REDACT.sub(
        "[redacted]", "".join(c for c in str(value)[:cap] if c in "\n\t" or c.isprintable())
    )


class ProtocolError(Exception):
    pass


class Agent:
    def __init__(self, process, emit):
        self.p = process
        self.emit = emit
        self.sid = None
        self.seq = 0
        self.response = []
        self.selected = {}
        self.options = []
        self.usage = {}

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
            event = {
                "tool": clean(msg.get("kind") or "tool", 32),
                "status": clean(msg.get("status", "running"), 28),
            }
            locations = [l.get("path", "") for l in msg.get("locations", [])]
            event["files"] = [clean(p[9:], 160) for p in locations if p.startswith("/project/")][:12]
            self.emit("tool", **event)
        elif kind == "config_option_update":
            self.check_selection(msg.get("configOptions", []))
        elif kind == "usage_update":
            self.usage.update({k: msg[k] for k in ("used", "size") if type(msg.get(k)) is int})
            self.emit("usage", **self.usage)

    def check_selection(self, options):
        for opt in options:
            key = opt["id"]
            if key in self.selected and opt["currentValue"] != self.selected[key]:
                raise ProtocolError(f"Unexpected {key} change. Session stopped.")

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
                    await self.send(id=frame["id"], error={"code": -32601, "message": "Unsupported"})
            elif frame.get("id") == self.seq:
                if "error" in frame:
                    err = frame["error"]
                    detail = (
                        "Sign in with the native client."
                        if err.get("code") == -32000
                        else clean(err.get("message", ""), 200)
                    )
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
            self.options = result.get("configOptions", [])
            current = next((i.get("currentValue") for i in self.options if i["id"] == key), None)
            if current != value:
                raise ProtocolError(f"{category} selection unconfirmed. Expected {value}")
        self.selected[key] = value
        self.check_selection(self.options)

    async def connect(self, target, level, editable):
        init = await self.call(
            "initialize",
            protocolVersion=1,
            clientCapabilities={},
            clientInfo={"name": "agent-routes", "version": "0.1.0"},
        )
        if init.get("protocolVersion") != 1:
            raise ProtocolError("ACP protocol v1 is required")
        s = await self.call("session/new", cwd="/project", mcpServers=[])
        self.sid = s["sessionId"]
        self.options = s.get("configOptions", [])
        model = target.model if target.kind == "agy" else "custom:route:" + target.model
        await self.choose("model", model)
        await self.choose("thought_level", level)
        if editable:
            await self.choose("mode", "accept-edits" if target.kind == "agy" else "workspace_session")
        self.emit("ready", model=target.model, effort=level)

    async def prompt(self, text):
        result = await self.call(
            "session/prompt", sessionId=self.sid, prompt=[{"type": "text", "text": text}]
        )
        if result.get("stopReason") != "end_turn":
            raise ProtocolError("Agent stopped: " + clean(result.get("stopReason"), 60))
        if not self.response:
            raise ProtocolError("Agent returned no final message")
        return clean("".join(self.response), 128000)

    async def close(self):
        if self.p.returncode is not None:
            return
        with suppress(Exception):
            async with asyncio.timeout(1):
                if self.sid:
                    await self.send(method="session/cancel", params={"sessionId": self.sid})
                self.p.stdin.close()
                await self.p.wait()
        if self.p.returncode is None:
            with suppress(ProcessLookupError):
                self.p.kill()
            await self.p.wait()
