"""Model choices for one editor context. Only an explicit refresh may run a client."""

import asyncio
import json
import os
import re
import signal
import tempfile
from contextlib import suppress

import yaml

from . import __version__, agy_probe, clients, config, discovery, jsonc, relay

ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, yaml.YAMLError)
LEVELS = ("low", "medium", "high", "xhigh", "max")
DEADLINE = 9


def _choice(value, source, name=None, levels=()):
    if not isinstance(value, str) or not re.fullmatch(r"[\w./:+-]{1,100}", value):
        raise ValueError("Invalid model ID")
    if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name) <= 160:
        name = value
    return {"id": value, "name": name, "source": source, "levels": list(levels)}


async def _catalogue(process):
    async def send(**frame):
        process.stdin.write(json.dumps(frame).encode() + b"\n")
        await process.stdin.drain()

    async def request(number, method, **params):
        await send(id=number, method=method, params=params)
        for _ in range(100):
            frame = json.loads(await process.stdout.readline())
            if frame.get("id") == number and "method" not in frame:
                if not isinstance(frame.get("result"), dict):
                    raise ValueError("Unsupported app server")
                return frame["result"]
        raise ValueError("Missing response")

    await request(1, "initialize", clientInfo={"name": "agent-routes", "version": __version__})
    await send(method="initialized", params={})
    cursor = None
    seen, choices = set(), {}
    for page in range(20):
        data = await request(2 + page, "model/list", limit=100, cursor=cursor)
        if not isinstance(data["data"], list) or len(data["data"]) > 100:
            raise ValueError("Unexpected model page")
        for model in data["data"]:
            if not isinstance(model, dict):
                continue
            value = model.get("model") or model.get("id")
            options = model.get("supportedReasoningEfforts") or []
            if not isinstance(options, list):
                options = []
            levels = [x.get("reasoningEffort") if isinstance(x, dict) else x for x in options]
            try:
                choices[value] = _choice(value, "listing", model.get("displayName"),
                                         [x for x in ("none", "minimal", *LEVELS) if x in levels])
            except ValueError:
                continue
        cursor = data.get("nextCursor")
        if cursor is None:
            return list(choices.values())
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise ValueError("Invalid model cursor")
        seen.add(cursor)
    raise ValueError("Model list too long")


async def _codex():
    # Keep the CLI's existing login in place. Never call login, auth export or thread/start.
    with tempfile.TemporaryDirectory() as cwd:
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "USER", "TMPDIR") if k in os.environ}
        env["CODEX_HOME"] = str(clients.codex_home())
        async with asyncio.timeout(DEADLINE):
            process = await asyncio.create_subprocess_exec(
                discovery.command("codex"), "app-server", cwd=cwd, env=env, start_new_session=True,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=1024 * 1024,
            )
            try:
                return await _catalogue(process)
            finally:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                # Resume a paused stdout pipe if a malformed client flooded it.
                with suppress(TimeoutError):
                    async with asyncio.timeout(1):
                        while await process.stdout.read(65536):
                            pass
                        await process.wait()


def _hermes(profile):
    if not re.fullmatch(config.SLUG, profile):
        raise ValueError("Invalid profile")
    root = discovery.hermes_profile(config.HOME, profile)
    data = yaml.safe_load((root / "config.yaml").read_text())
    selected = data["model"]
    default = selected.get("default")
    candidates = [default]
    if not relay.uses_openai_responses(selected):
        entry = data["providers"][selected["provider"].removeprefix("custom:")]
        candidates.extend([entry.get("model"), *entry.get("models", {})])
    for value in dict.fromkeys(candidates):
        try:
            row = _choice(value, "saved" if value == default else "listing")
            responses = relay.provider_metadata(data, value) is None
            if responses and value in ("gpt-5.2", "gpt-5.2-2025-12-11"):
                row["levels"] = list(LEVELS[:-1])
            yield row
        except ERRORS:
            continue


def _opencode(kind):
    path = clients.opencode_path()
    data = jsonc.loads(path.read_text()) if path.is_file() else {}
    saved = data.get("model")
    for provider, entry in data.get("providers", {}).items():
        if not isinstance(entry, dict) or not isinstance(entry.get("models"), dict):
            continue
        for model, meta in entry["models"].items():
            value = f"{provider}/{model}"
            try:
                target = config.Target(name="Choice", kind=kind, model=value)
                clients.provider_settings(target)
                name = meta.get("name") if isinstance(meta, dict) else None
                yield _choice(value, "saved" if value == saved else "listing", name,
                              ["default"] if kind == "zai" else [])
            except ERRORS:
                continue


def discover(kind, *, profile="default", codex_login=False, google_login=False, refresh=False):
    """No cross-account cache. Each call reads the current profile or global configuration."""
    rows, reason = {}, ""
    try:
        if kind == "codex" or kind == "hermes" and codex_login:
            if value := clients.suggestion("codex"):
                rows[value] = _choice(value, "saved")
            if refresh:
                found = asyncio.run(_codex())
                if not found:
                    reason = "The Codex app server returned no models. Check the CLI login or enter an ID manually."
                rows.update((row["id"], row) for row in found)
        elif kind == "hermes":
            rows = {r["id"]: r for r in _hermes(profile)}
        elif kind in ("zai", "opencode"):
            rows = {r["id"]: r for r in _opencode(kind)}
        elif kind == "agy" and refresh:
            return agy_probe.discover(google_login)
        elif kind != "agy":
            raise ValueError("Unknown client")
        if not rows and kind in ("agy", "zai"):
            value = clients.suggestion(kind)
            rows[value] = _choice(value, "example", levels=["default"] if kind == "zai" else [])
    except ERRORS:
        reason = "Could not read model choices. Check the selected profile or client version, or enter an ID manually."
    if not rows and not reason:
        reason = "No local models found. Check the client settings or enter an ID manually."
    return {"choices": list(rows.values()), "reason": reason}
