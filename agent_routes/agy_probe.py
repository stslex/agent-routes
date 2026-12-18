"""Opt-in Antigravity account checks, with the same boundary as a read-only worker."""

import asyncio
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from . import acp, config, diagnostics, discovery, sandbox


def _options(options, category):
    for selector in options:
        if selector.get("category") == category:
            for entry in selector.get("options", []):
                # ACP permits either an array of values or one level of groups.
                yield from entry.get("options", [entry])


def _choices(options):
    levels = list(dict.fromkeys(
        opt["value"] for opt in _options(options, "thought_level")
        if opt.get("value") in ("low", "medium", "high", "xhigh", "max")
    ))
    selected = next((o.get("currentValue") for o in options if o.get("category") == "model"), None)
    choices = {}
    for entry in _options(options, "model"):
        value = entry.get("value")
        if isinstance(value, str) and re.fullmatch(r"[\w./:+-]{1,100}", value):
            label = entry.get("name")
            choices[value] = {
                "id": value, "name": label if isinstance(label, str) and label.isprintable() else value,
                "source": "listing", "levels": levels if value == selected else [],
            }
    return list(choices.values())


def models_supported():
    # Version detection only. The worker's isolated ACP session is authoritative
    # because a bare 'agy models' can select the user's other login.
    try:
        exe = discovery.command("agy")
        if sys.platform == "darwin":
            prefix = diagnostics._mac_prefix(lambda *_: None, exe)
        elif sys.platform == "linux":
            prefix = diagnostics._linux_prefix(exe)
        else:
            return False
        return bool(prefix and b"models" in (diagnostics._probe([*prefix, "models", "--help"]) or b"").lower())
    except (OSError, ValueError):
        return False


async def _connect(target, *, confirm):
    backend = sandbox.backend()
    if hasattr(backend, "preflight"):
        await asyncio.to_thread(backend.preflight, [{"target": target.model_dump()}])
    with tempfile.TemporaryDirectory() as directory:
        job = Path(directory).resolve() / "probe"
        (job / "workspace").mkdir(parents=True)
        level = target.level("implement")
        async with sandbox.launch(job, target, level, False, None) as proc:
            agent = acp.Agent(proc, lambda *args, **kwargs: None)
            try:
                if confirm:
                    await agent.connect(target, level, False)
                    return [{"id": target.model, "name": target.model, "source": "confirmed",
                             "levels": [level]}]
                await agent.open_session(target)
                return _choices(agent.options)
            finally:
                await agent.close()


def probe(target, *, confirm):
    if target.kind != "agy" or target.google_login and sys.platform != "darwin":
        raise ValueError("Choose a supported Antigravity login for this computer.")

    async def bounded():
        async with asyncio.timeout(9):
            return await _connect(target, confirm=confirm)

    try:
        choices = asyncio.run(bounded())
        return {"choices": choices, "reason": "" if choices else "No ACP model IDs. Enter an ID manually."}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, acp.ProtocolError,
            subprocess.SubprocessError, asyncio.IncompleteReadError):
        if sys.platform != "darwin" or target.google_login:
            hint = "Check agy login --status and the system keyring."
        else:
            hint = "Check GEMINI_API_KEY in the MCP host environment and restart the host."
        return {"choices": [], "reason": f"ACP could not verify the selection. {hint} Check the model ID and effort."}


def discover(google_login):
    target = config.Target(name="Antigravity", kind="agy", model="discovery", google_login=google_login)
    supported = models_supported()
    result = probe(target, confirm=False)
    if not supported and result["reason"]:
        result["reason"] = "agy models unavailable. " + result["reason"]
    return result
