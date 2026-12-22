"""Model choices for one editor context. Client probes run on refresh or when adding a member."""

import asyncio
import json
import os
import re
import signal
import sys
import tempfile
import threading
import time
import tomllib
from contextlib import suppress
from pathlib import Path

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


async def _catalogue(process, *, limits=False):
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
    if limits:
        return await request(2, "account/rateLimits/read", excludeResetCreditDetails=True)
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


async def _codex(*, limits=False, login=None):
    # Worker Codex ignores user config. Use the same provider for model/list, never a
    # custom endpoint, plugin or MCP entry from the coordinator's config.toml.
    with tempfile.TemporaryDirectory() as cwd:
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "USER", "TMPDIR") if k in os.environ}
        isolated = Path(cwd) / ".codex"
        isolated.mkdir(mode=0o700)
        auth = clients.codex_home() / "auth.json"
        if limits:
            if not login:
                raise ValueError("Verified ChatGPT login required.")
            config.atomic(isolated / "auth.json", login)
        elif auth.is_file():
            with os.fdopen(os.open(auth, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                config.atomic(isolated / "auth.json", stream.read())
        env.update(HOME=cwd, CODEX_HOME=str(isolated))
        async with asyncio.timeout(DEADLINE):
            process = await asyncio.create_subprocess_exec(
                discovery.command("codex"), "app-server", cwd=cwd, env=env, start_new_session=True,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, limit=1024 * 1024,
            )
            try:
                return await _catalogue(process, limits=limits)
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


def _read(kind, *, profile="default", codex_login=False, google_login=False, refresh=False):
    """Read the current profile. Only refresh requests can run a client."""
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


TTL = 3600
_cache_write = threading.Lock()


def _identity(path):
    try:
        info = os.stat(path)
        return [str(path), info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size]
    except OSError:
        return [str(path)]


def _listing_path(kind, profile, codex_login, google_login):
    from .permissions import digest

    client = "codex" if codex_login else kind
    context = ["isolated-v1", sys.platform, str(config.HOME), kind, profile if kind == "hermes" else "", codex_login,
               google_login, _identity(discovery.which(client) or "")]
    if client == "codex":
        context.append(_identity(clients.codex_home() / "auth.json"))
    elif sys.platform == "linux":
        context.append(_identity(config.HOME / ".config/antigravity/credential-user-scope"))
    elif google_login:
        context.append(_identity(config.HOME / "Library/Application Support/Antigravity/credential-user-scope"))
        context.append(_identity(config.HOME / "Library/Keychains/login.keychain-db"))
    else:
        # Keep the credential out of the filename, cache payload and response.
        context.append(os.getenv("GEMINI_API_KEY", ""))
    return config.CONFIG.parent / "model-cache-v1" / (digest(context) + ".json")


def _cached(path):
    try:
        if path.is_symlink() or path.stat().st_size > 4_000_000:
            return [], ""
        data = json.loads(path.read_bytes())
        age = time.time() - data["time"]
        rows = []
        for r in data["rows"]:
            if r["source"] not in ("listing", "saved", "confirmed") or not isinstance(r["levels"], list):
                raise ValueError("Malformed catalog")
            rows.append(_choice(r["id"], r["source"], r.get("name"),
                                [v for v in ("none", "minimal", *LEVELS, "default") if v in r["levels"]]))
        return rows, "fresh" if 0 <= age < TTL else "expired"
    except ERRORS:
        return [], ""


def _codex_hints():
    """Use a local client cache as ID hints only, never as capability evidence."""
    root = clients.codex_home()
    path = root / "models_cache.json"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_000_000:
            return
        if (root / "auth.json").stat().st_mtime_ns > path.stat().st_mtime_ns:
            return
        preferences = root / "config.toml"
        if preferences.exists():
            data = tomllib.loads(preferences.read_text())
            if data.get("model_provider", "openai") != "openai":
                return
        rows = json.loads(path.read_bytes())["models"]
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict) or row.get("visibility") != "list" or row.get("hidden"):
                continue
            try:
                yield _choice(row.get("slug"), "hint", row.get("display_name"))
            except ValueError:
                continue
    except ERRORS:
        return


def discover(kind, *, profile="default", codex_login=False, google_login=False, refresh=False, automatic=False):
    """Reuse the last explicit listing across editors. Local files are always read directly."""
    opts = {"profile": profile, "codex_login": codex_login, "google_login": google_login}
    if kind not in ("agy", "codex") and not codex_login:
        return _read(kind, **opts, refresh=refresh)
    path = _listing_path(kind, **opts)
    before = _identity(path) if automatic else None
    result = _read(kind, **opts, refresh=refresh)
    if path != _listing_path(kind, **opts):
        return {"choices": [], "reason": "Login or client changed. Reopen the model list."}
    cached, state = _cached(path)
    if refresh:
        listing = [r for r in result["choices"] if r["source"] in ("listing", "confirmed")]
        success = bool(listing and not result["reason"])
        with _cache_write:
            # An explicit refresh may have finished while an earlier add was in flight.
            if automatic and before != _identity(path):
                return discover(kind, **opts)
            if success or (cached and not automatic):
                try:
                    config.write_json(path, {"time": time.time() if success else -1,
                                             "rows": listing if success else cached})
                except OSError:
                    result["reason"] = "Could not save the model cache."
        if success:
            return {**result, "cache": "refreshed"}
        if not automatic:
            state = "expired"
    if not cached:
        if kind == "codex" or codex_login:
            choices = {row["id"]: row for row in result["choices"]}
            for hint in _codex_hints():
                choices.setdefault(hint["id"], hint)
            if choices:
                return {"choices": list(choices.values()), "reason": result["reason"] if refresh else ""}
        return result
    rows = {r["id"]: r for r in result["choices"] if r["source"] == "saved"}
    for row in cached:
        if row["id"] in rows:
            row["savedDefault"] = True
        if state != "fresh":
            row["levels"] = []
        rows[row["id"]] = row
    return {"choices": list(rows.values()), "reason": result["reason"] if refresh else "", "cache": state}


def _cache_path(key, target):
    from . import permissions

    recipient = permissions.resolve(key, target)
    if not recipient.fingerprint or recipient.issue:
        raise ValueError("Check the integration and its login before refresh.")
    if target.kind in ("codex", "agy") or target.codex_login:
        return _listing_path(target.kind, target.profile, target.codex_login, target.google_login)
    client = discovery.which("opencode" if target.kind == "zai" else target.kind)
    signature = [key, target.model_dump(), recipient.fingerprint, client]
    if target.kind == "hermes":
        signature.append(_identity(discovery.hermes_profile(config.HOME, target.profile) / "config.yaml"))
    else:
        signature.append(_identity(clients.opencode_path()))
    if client and os.path.isfile(client):
        signature.append(os.stat(client).st_mtime_ns)
    return config.CONFIG.parent / "model-cache-v1" / (permissions.digest(signature) + ".json")


def refresh_target(key):
    """User action only. Keep successful catalog absence distinct from probe failure."""
    target = config.load().targets[key]
    if not target.model:
        result = discover(target.kind, profile=target.profile, codex_login=target.codex_login,
                          google_login=target.google_login, refresh=True)
        return {"available": "unknown", "catalog": [r for r in result["choices"] if r["source"] != "example"],
                "reason": result["reason"]}
    path = _cache_path(key, target)
    if target.kind == "agy":
        result = agy_probe.probe(target, confirm=False)
    else:
        result = discover(target.kind, profile=target.profile, codex_login=target.codex_login, refresh=True)
    if path != _cache_path(key, target):
        raise ValueError("Destination changed during discovery.")
    rows = [r for r in result["choices"] if r["source"] != "example"
            and not ((target.kind == "codex" or target.codex_login) and r["source"] == "saved")]
    if result["reason"] or not rows:
        cached, _ = _cached(path)
        if cached:
            config.write_json(path, {"time": -1, "rows": cached})
        return {"available": "unknown", "reason": result["reason"] or "No verified listing"}
    config.write_json(path, {"time": time.time(), "rows": rows})
    return {"catalog": rows, "available": "listed" if target.model in {r["id"] for r in rows} else "absent"}


def evidence(key, target):
    try:
        saved, state = _cached(_cache_path(key, target))
    except ERRORS:
        saved, state = [], ""
    if target.kind == "agy" and (target.google_login or sys.platform == "linux"):
        # A keyring switch can be invisible to the filesystem. Only offer picker hints.
        return {}, "unverified", "unknown"
    if saved and state == "fresh":
        row = next((r for r in saved if r["id"] == target.model), None)
        return row or {}, "fresh", "listed" if row else "absent"
    choices = _read(target.kind, profile=target.profile, codex_login=target.codex_login,
                    google_login=target.google_login)["choices"]
    row = next((r for r in choices if r["id"] == target.model and r["source"] != "example"), {})
    return row, state or "local", "unknown"


def model_context(target):
    return (target.kind, target.profile if target.kind == "hermes" else "default",
            target.codex_login, target.google_login)


def _saved(settings, context, editing=None):
    """Match the client, profile and login. Saved IDs supply no provider evidence."""
    keys = {k for k, t in settings.targets.items() if model_context(t) == context}
    for key, target in settings.targets.items():
        if target.model and key in keys and key != editing:
            yield target.model
    for route in settings.routes.values():
        for key, model in route.member_models.items():
            if key in keys:
                yield model


def editor_choices(settings, listing, kind, profile, codex_login, google_login, editing=None):
    if not settings:
        return listing
    context = (kind, profile if kind == "hermes" else "default", codex_login, google_login)
    rows = {r["id"]: r for r in listing["choices"]}
    for model in _saved(settings, context, editing):
        rows.setdefault(model, _choice(model, "hint"))
    if rows and listing["reason"].startswith("No local models found"):
        listing = {**listing, "reason": "Showing saved IDs. Availability is unverified."}
    return {**listing, "choices": list(rows.values())}


def listing_for(context, *, refresh):
    kind, profile, codex_login, google_login = context
    return discover(kind, profile=profile, codex_login=codex_login, google_login=google_login,
                    refresh=refresh, automatic=refresh)


def context_options(settings, context, listing):
    """Match the current integrations, even if a copy was saved during discovery."""
    listing = editor_choices(settings, listing, *context)
    result = {}
    for key, target in settings.targets.items():
        if model_context(target) != context:
            continue
        rows = {target.model: _choice(target.model, "saved")} if target.model else {}
        for row in listing["choices"]:
            if row["source"] != "example" and not (row["id"] == target.model and row["source"] == "hint"):
                rows[row["id"]] = row
        result[key] = {**listing, "choices": list(rows.values())}
    return result


def catalog(settings, *, refresh=None):
    """Opening is local. Adding a member refreshes only its client and login."""
    targets = settings.targets.values() if refresh is None else [settings.targets[refresh]]
    result = {}
    for context in dict.fromkeys(map(model_context, targets)):
        listing = listing_for(context, refresh=refresh is not None)
        result.update(context_options(settings, context, listing))
    return result
