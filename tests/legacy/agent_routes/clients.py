"""Non-interactive clients. Read only the chosen provider from global settings."""

import json
import os
import re
import subprocess
import sys
import tomllib
from urllib.parse import urlsplit

from . import config, discovery, jsonc, proxy, relay
from .acp import ProtocolError

ZAI = {
    "zai": "https://api.z.ai/api/paas/v4",
    "zai-coding-plan": "https://api.z.ai/api/coding/paas/v4",
}
COMPATIBLE = "@opencode/ai/providers/openai-compatible"


def opencode_path():
    path, sibling = discovery.host_files("opencode", config.HOME)
    if sibling and os.path.lexists(sibling):
        raise ValueError("Choose one global OpenCode configuration")
    return path


def codex_home():
    return discovery.codex_home(config.HOME)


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
    data = discovery.data_home(config.HOME)
    # OpenCode 2 stores sign-ins in its database. Ask the CLI for precisely one
    # integration, in a neutral cwd, and keep the result in the parent process.
    if (data / "opencode/opencode.db").is_file() and re.fullmatch(r"[a-zA-Z0-9][\w.-]*", provider):
        env = os.environ.copy()
        for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "OPENCODE_CONFIG"):
            if not discovery.env_path(name):
                env.pop(name, None)
        try:
            result = subprocess.run(
                [discovery.command("opencode"), "auth", "export", provider, "--standalone"],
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


def provider_settings(target):
    """Resolve the destination locally without invoking the OpenCode account CLI."""
    provider, model = target.model.split("/", 1)
    if target.kind == "zai":
        base = ZAI[provider]
        token = os.environ.get("ZAI_API_KEY")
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
        token = opts.get("apiKey")
        if not isinstance(base, str) or token is not None and not isinstance(token, str):
            raise ValueError("Check the OpenCode provider base URL and API key")
        match = re.fullmatch(r"\{env:([A-Za-z_]\w*)\}", token or "")
        if match:
            token = os.getenv(match[1], "")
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
    return endpoint, token


def provider_key(target, *, preview=False):
    """Check file-based credentials locally. Database lookup needs a CLI at launch."""
    endpoint, token = provider_settings(target)
    if token is None and not (
        preview and (discovery.data_home(config.HOME) / "opencode/opencode.db").is_file()
    ):
        token = _key(target.model.split("/", 1)[0]) or ""
    if token is not None and (not isinstance(token, str) or token.startswith(("{", "$"))):
        raise ValueError("Unsupported API key configuration")
    if not preview and not token:
        raise ValueError(
            "Missing API key. Sign in with OpenCode or check the provider environment."
        )
    ca = os.getenv("AGENT_ROUTES_OPENCODE_CA") or os.getenv("NODE_EXTRA_CA_CERTS")
    return endpoint, token, ca if target.kind != "zai" else None


def credentials(target):
    endpoint, token, ca = provider_key(target)
    tls, _ = relay.transport(ca)
    upstream = endpoint, token, tls
    address = proxy.resolve(target.proxy)
    return relay.ProxiedChat(upstream, address) if address else upstream


def hermes_profile_skills():
    return sys.platform != "darwin" or os.getenv("AGENT_ROUTES_NO_PROFILE_SKILLS") != "1"


def workflow_skills(target):
    """Resolve only a named profile's skills directory, never the surrounding profile."""
    if target.kind != "hermes" or target.codex_login or not hermes_profile_skills():
        raise ValueError("Profile skills require a Hermes profile with skills enabled.")
    folder = discovery.hermes_profile(config.HOME, target.profile) / "skills"
    try:
        if folder.is_dir() and folder.resolve(strict=True) == folder:
            return folder
    except (OSError, RuntimeError):
        pass
    raise ValueError("Check the Hermes profile skills folder. It must exist and cannot be a symlink.")


def worker_skills(target, emit):
    """Managed access comes only from the supervisor's revalidated decision."""
    if getattr(emit, "managed", False) is True:
        return workflow_skills(target) if getattr(emit, "profile_skills", False) is True else None
    return discovery.hermes_profile(config.HOME, target.profile) / "skills"


def hermes_settings(model_id, level, base, *, responses=False, skills=True):
    model = {"provider": "route", "default": model_id, "base_url": base}
    source = {
        "name": "route",
        "model": model_id,
        "base_url": base,
        "key_env": "ROUTE_KEY",
        "api_mode": "codex_responses" if responses else "chat_completions",
        "discover_models": False,
    }
    return {
        "model": model,
        "providers": {"route": source},
        "agent": {"reasoning_effort": level},
        # A disposable ACP session needs no paid title request after its final answer.
        "auxiliary": {"title_generation": {"enabled": False}},
        "platform_toolsets": {
            "acp": ["file", "skills", "no_mcp"] if skills and hermes_profile_skills() else ["file", "no_mcp"]
        },
        "memory": {"memory_enabled": False, "user_profile_enabled": False},
    }


def codex_args(target, level, editable, *, auth_dir, project):
    # Codex itself can authenticate. Its shell gets a smaller filesystem and no network.
    access = "write" if editable else "read"
    permissions = (
        'permissions.worker.filesystem={":root"="read",'
        f'{json.dumps(auth_dir, ensure_ascii=False)}="deny",'
        f'{json.dumps(project, ensure_ascii=False)}="{access}"}}'
    )
    return [
        "exec",
        "--json",
        "--ephemeral",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "-m",
        target.model,
        "-c",
        f'model_reasoning_effort="{level}"',
        "-c",
        'default_permissions="worker"',
        "-c",
        permissions,
        "-c",
        'approval_policy="never"',
        "-c",
        'web_search="disabled"',
        "--disable",
        "multi_agent",
        "--disable",
        "shell_snapshot",
        "--disable",
        "apps",
        "--disable",
        "plugins",
        "--disable",
        "browser_use",
        "-",
    ]


def opencode_args(model):
    return ["run", "--standalone", "-m", "route/" + model, "--format", "json"]


HERMES_ARGS = ("-p", "work", "acp")
ANTIGRAVITY_ARGS = ("acp", "--include-default-customizations=false", "--disable-telemetry")


def isolated_settings(model, editable, *, base, relay_key):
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
                "settings": {"baseURL": base, "apiKey": relay_key},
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
