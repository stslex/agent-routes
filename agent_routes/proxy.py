"""Per-integration HTTP CONNECT settings for HTTPS requests made by the relay."""

import os
import re
from urllib.request import getproxies_environment, proxy_bypass_environment

Address = tuple[str, int]
_NAME = re.compile(r"@[a-z][a-z0-9-]{0,39}")
_LOCAL = re.compile(r"http://(127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?/?", re.ASCII | re.IGNORECASE)


class ProxyError(ValueError):
    """Fixed messages only. The supplied URL may contain private data."""


def _address(value: str, *, implicit_port=False) -> Address:
    match = _LOCAL.fullmatch(value)
    if match and (match[2] or implicit_port):
        port = int(match[2] or 80)
        if 1 <= port <= 65535:
            return match[1].lower().strip("[]"), port
    raise ProxyError("Use a loopback HTTP proxy with a valid port and no credentials, or @name.")


def validate(value: str):
    if value not in ("default", "direct") and not _NAME.fullmatch(value):
        _address(value)


def openai_proxy() -> Address | None:
    """Preserve the existing default only for Hermes using OpenAI Responses."""
    env = getproxies_environment()
    if not env.get("https") or proxy_bypass_environment("api.openai.com", env):
        return None
    return _address(env["https"], implicit_port=True)


def resolve(value: str, *, responses=False) -> Address | None:
    if value == "default":
        return openai_proxy() if responses else None
    if value == "direct":
        return None
    if _NAME.fullmatch(value):
        key = "AGENT_ROUTES_PROXY_" + value[1:].upper().replace("-", "_")
        try:
            return _address(os.environ.get(key, ""))
        except ProxyError:
            raise ProxyError("Named proxy missing or invalid in this process. Check the launcher.") from None
    return _address(value)
