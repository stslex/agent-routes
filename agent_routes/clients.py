"""Non-interactive clients. Read only the chosen provider from global settings."""

import json
import os
import re
import ssl
import subprocess
from urllib.parse import urlsplit

import tomllib

from . import config, jsonc
from .acp import ProtocolError

ZAI = {
    "zai": "https://api.z.ai/api/paas/v4",
    "zai-coding-plan": "https://api.z.ai/api/coding/paas/v4",
}
COMPATIBLE = "@opencode/ai/providers/openai-compatible"


def opencode_path():
    root = (config.env_path("XDG_CONFIG_HOME") or config.HOME / ".config") / "opencode"
    if override := config.env_path("OPENCODE_CONFIG"):
        return override
    paths = [root / name for name in ("opencode.jsonc", "opencode.json")]
    if all(p.exists() for p in paths):
        raise ValueError("Choose one global OpenCode configuration")
    return paths[1] if paths[1].exists() else paths[0]


def codex_home():
    return config.env_path("CODEX_HOME") or config.HOME / ".codex"


def suggestion(kind):
    """Offer model IDs only. Never return credentials or whole config sections to Qt."""
    if kind == "agy":
        return "gemini-4-neon"
    if kind == "zai":
        return "zai-coding-plan/glm-5.4"
    try:
        if kind == "opencode":
            model = jsonc.loads(opencode_path().read_text()).get("model")
        elif kind == "codex":
            model = tomllib.loads((codex_home() / "config.toml").read_text()).get("model")
        else:
            return ""
        if isinstance(model, str):
            return config.Target(name="Suggested", kind=kind, model=model).model
    except (OSError, ValueError, RecursionError):
        pass
    return ""


def _mapping(value):
    if isinstance(value, dict):
        return value
    raise ValueError("Check the structure of the selected OpenCode provider and account")


def _key(provider):
    data = config.env_path("XDG_DATA_HOME") or config.HOME / ".local/share"
    # OpenCode 2 stores sign-ins in its database. Ask the CLI for precisely one
    # integration, in a neutral cwd, and keep the result in the parent process.
    if (data / "opencode/opencode.db").is_file() and re.fullmatch(r"[a-zA-Z0-9][\w.-]*", provider):
        env = os.environ.copy()
        for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "OPENCODE_CONFIG"):
            if not config.env_path(name):
                env.pop(name, None)
        try:
            result = subprocess.run(
                ["opencode", "auth", "export", provider, "--standalone"],
                cwd="/",
                env=env,
                timeout=15,
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            accounts = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ValueError(
                "Check the selected OpenCode account with opencode auth list"
            ) from None
        if not isinstance(accounts, list):
            raise ValueError("Unexpected OpenCode account list. Check the client version.")
        for row in accounts:
            account = _mapping(row)
            if account.get("integrationID") == provider and account.get("active") is True:
                value = _mapping(account.get("value", {}))
                return value.get("key") if value.get("type") == "key" else None
        return None
    path = data / "opencode/auth.json"
    if path.is_file():
        record = _mapping(jsonc.loads(path.read_text()).get(provider, {}))
        if record.get("type") == "api":
            return record.get("key")


def credentials(target):
    provider, model = target.model.split("/", 1)
    tls = ssl.create_default_context()
    if target.kind == "zai":
        base = ZAI[provider]
        token = os.environ.get("ZAI_API_KEY") or _key(provider)
    else:
        path = opencode_path()
        settings = jsonc.loads(path.read_text()) if path.is_file() else {}
        entry = _mapping(_mapping(settings.get("providers", {})).get(provider, {}))
        models = _mapping(entry.get("models", {}))
        if entry.get("package") != COMPATIBLE or model not in models:
            raise ValueError("Choose a global OpenCode 2 OpenAI-compatible provider and model")
        model_settings = _mapping(models[model])
        if (
            model_settings.get("modelID", model) != model
            or model_settings.get("package", COMPATIBLE) != COMPATIBLE
        ):
            raise ValueError("Select a model without protocol or model ID overrides")
        opts = _mapping(entry.get("settings", {}))
        base = opts.get("baseURL", "")
        token = opts.get("apiKey") or _key(provider)
        if not isinstance(base, str) or token is not None and not isinstance(token, str):
            raise ValueError("Check the OpenCode provider base URL and API key")
        match = re.fullmatch(r"\{env:([A-Za-z_]\w*)\}", token or "")
        if match:
            token = os.getenv(match[1])
        if ca := os.getenv("AGENT_ROUTES_OPENCODE_CA") or os.getenv("NODE_EXTRA_CA_CERTS"):
            tls.load_verify_locations(cafile=ca)
    if not isinstance(token, str) or not token or token.startswith(("{", "$")):
        raise ValueError(
            "Missing API key. Sign in with OpenCode or check the provider environment."
        )
    try:
        endpoint = urlsplit(base)
        port = endpoint.port
    except ValueError:
        raise ValueError("Check the OpenCode provider URL and port") from None
    if (
        endpoint.scheme != "https"
        or port == 0
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.query
        or endpoint.fragment
    ):
        raise ValueError("Choose an HTTPS Chat Completions base URL without credentials or query")
    return endpoint, token, tls


def isolated_settings(model, editable):
    actions = ["read", "glob", "grep"]
    if editable:
        actions.append("edit")
    return {
        "model": "route/" + model,
        "share": "disabled",
        "providers": {
            "route": {
                "package": COMPATIBLE,
                "name": "Route",
                "models": {model: {"name": model}},
                "settings": {"baseURL": "http://127.0.0.1:8123/v1", "apiKey": "local-relay"},
            }
        },
        "permissions": [{"action": "*", "resource": "*", "effect": "deny"}]
        + [{"action": action, "resource": "*", "effect": "allow"} for action in actions],
    }


async def run(proc, kind, prompt, emit):
    from .cli_events import Decoder

    decoder = Decoder("codex" if kind == "codex" else "opencode", emit)
    emit("state", state="working")
    # Keep the task out of process arguments and local shell history.
    try:
        proc.stdin.write(prompt.encode())
        await proc.stdin.drain()
        proc.stdin.close()
        async for line in proc.stdout:
            if not line.strip():
                continue
            frame = json.loads(line)
            if not isinstance(frame, dict):
                raise ProtocolError("Malformed worker event")
            decoder.feed(frame)
    except (BrokenPipeError, ConnectionResetError):
        raise ProtocolError("Worker closed its input. Check client version and login.") from None
    except (ValueError, RecursionError):
        raise ProtocolError("Invalid or oversized worker JSON output") from None
    if await proc.wait():
        raise ProtocolError("Worker stopped. Check client version, login, model and provider.")
    return decoder.finish()
