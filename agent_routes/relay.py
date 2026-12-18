"""One local endpoint per job. Provider credentials stay in the supervisor."""

import hashlib
import hmac
import http.client
import json
import os
import re
import socketserver
import ssl
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import getproxies_environment, proxy_bypass_environment

import yaml
from dotenv import dotenv_values

from .usage import Meter, UsageReader


@dataclass(frozen=True, repr=False)
class CodexLogin:
    access: str
    account: str


@dataclass(frozen=True, repr=False)
class OpenAIResponses:
    key: str
    context: ssl.SSLContext
    proxy: tuple[str, int] | None = None


OPENAI_API = "https://api.openai.com/v1"


def openai_proxy():
    """Use a configured local HTTP CONNECT proxy without exposing the API key to it."""
    proxies = getproxies_environment()
    if not proxies.get("https") or proxy_bypass_environment("api.openai.com", proxies):
        return None
    url = urlsplit(proxies["https"])
    if (
        url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1", "localhost")
        or url.username is not None or url.path not in ("", "/") or url.query or url.fragment
        or url.port == 0
    ):
        raise ValueError("Expected a loopback HTTP proxy")
    return url.hostname, url.port or 80


def codex_login(path):
    """Read the selected file-backed ChatGPT login in the supervisor only."""
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError
        return chatgpt_login(json.loads(path.read_bytes()))
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("Sign in to ChatGPT with Codex CLI before using Hermes") from None


def chatgpt_login(auth):
    try:
        tokens = auth["tokens"]
        login = CodexLogin(tokens["access_token"], tokens["account_id"])
        if not all(
            isinstance(s, str) and s and s.isascii() and s.isprintable()
            for s in (login.access, login.account)
        ):
            raise ValueError
        return login
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("Sign in to ChatGPT with Codex CLI before using Hermes") from None


def transport(ca, *, prepare=True):
    """Validate and bind any explicit CA bundle to the same bytes used for TLS."""
    tls = ssl.create_default_context() if prepare or ca else None
    if not ca:
        return tls, None
    data = Path(ca).read_bytes()
    tls.load_verify_locations(cadata=data.decode("ascii"))
    return tls, hashlib.sha256(data).hexdigest()


def uses_openai_responses(selected):
    return selected.get("provider") == "openai-api" and selected.get("api_mode") == "codex_responses"


def provider_metadata(config, model):
    """Validate a model against profile metadata without resolving secrets."""
    selected = config["model"]
    if uses_openai_responses(selected):
        if selected["base_url"].rstrip("/") != OPENAI_API or selected["default"] != model:
            raise ValueError("Check the OpenAI API endpoint and Hermes model")
        return None
    entry = config["providers"][selected["provider"].removeprefix("custom:")]
    if entry.get("api_mode", "chat_completions") != "chat_completions":
        raise ValueError("Hermes integration needs a custom Chat Completions provider")
    if model not in {selected.get("default"), entry.get("model"), *entry.get("models", {})}:
        raise ValueError("Model is not in this Hermes profile")
    if not entry.get("key_env") or not isinstance(entry.get("base_url"), str):
        raise ValueError("Check the profile key variable and URL")
    if "${" not in entry["base_url"]:
        _check_endpoint(urlsplit(entry["base_url"]))
    return entry


def _check_endpoint(endpoint):
    if (
        endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
        or endpoint.query or endpoint.fragment or endpoint.port == 0
    ):
        raise ValueError("Hermes needs an HTTPS base URL and a profile key variable")


def provider_settings(profile, model):
    entry = provider_metadata(yaml.safe_load((profile / "config.yaml").read_text()), model)
    if entry is None:
        # A profile's API key must never be forwarded to a configurable gateway.
        values = dotenv_values(profile / ".env", interpolate=False)
        key = values.get("OPENAI_API_KEY", os.getenv("OPENAI_API_KEY"))
        if key and key.startswith(("$", "{")):
            raise ValueError("Unresolved OpenAI API key")
        return urlsplit(OPENAI_API), key, None, True
    variables = {**os.environ, **dotenv_values(profile / ".env", interpolate=False)}

    def expand(s):
        return re.sub(r"\$\{(?:env:)?(\w+)\}", lambda m: variables.get(m[1]) or "", s)

    endpoint = urlsplit(expand(entry["base_url"]))
    token = variables.get(entry["key_env"])
    _check_endpoint(endpoint)
    ca = Path(expand(entry["ssl_ca_cert"])).expanduser() if entry.get("ssl_ca_cert") else None
    return endpoint, token, ca, False


class Relay(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def handle_error(self, *args):
        pass  # Never include request headers or provider exceptions in logs.


class Completions(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        key = getattr(self.server, "key", None)
        if key and not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + key):
            return self.send_error(403)
        size = int(self.headers.get("Content-Length", 0))
        credentials = self.server.credentials
        responses = isinstance(credentials, (CodexLogin, OpenAIResponses))
        path = "/responses" if responses else "/chat/completions"
        if self.path != "/v1" + path or not 0 < size <= 32 * 1024**2:
            return self.send_error(403)
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict) or data.get("model") != self.server.model:
            return self.send_error(403)
        headers = {"Content-Type": "application/json"}
        if responses:
            tools = data.get("tools", [])
            if not isinstance(tools, list) or any(
                not isinstance(tool, dict) or tool.get("type") != "function" for tool in tools
            ):
                return self.send_error(403)
            if isinstance(credentials, OpenAIResponses):
                endpoint = urlsplit(OPENAI_API)
                token, context = credentials.key, credentials.context
            else:
                endpoint = urlsplit("https://chatgpt.com/backend-api/codex")
                token = credentials.access
                context = ssl.create_default_context(cafile="/private/etc/ssl/cert.pem")
                headers["ChatGPT-Account-ID"] = credentials.account
                headers["originator"] = "hermes-agent"
                headers["User-Agent"] = "HermesAgent/1 (Agent Routes)"
            data["store"] = False
            if not isinstance(data.setdefault("reasoning", {}), dict):
                return self.send_error(403)
            data["reasoning"]["effort"] = self.server.level
        else:
            if self.server.level != "default":
                data["reasoning_effort"] = self.server.level
            endpoint, token, context = credentials
        headers["Authorization"] = "Bearer " + token
        if isinstance(credentials, OpenAIResponses) and credentials.proxy:
            conn = http.client.HTTPSConnection(*credentials.proxy, context=context, timeout=180)
            conn.set_tunnel(endpoint.hostname, 443)
        else:
            conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, context=context, timeout=180)
        meter = self.server.meter
        request = meter.begin() if meter else None
        reader = None
        try:
            conn.request(
                "POST",
                endpoint.path.rstrip("/") + path,
                json.dumps(data).encode(),
                headers,
            )
            result = conn.getresponse()
            self.server.provider_status = result.status
            if result.status != 200:
                # Preserve client errors to avoid retrying a rejected API request as a gateway failure.
                if isinstance(credentials, OpenAIResponses) and 400 <= result.status < 500:
                    return self.send_error(result.status, f"Provider status {result.status}")
                return self.send_error(502, f"Provider status {result.status}")
            self.send_response(200)
            content_type = result.getheader("Content-Type", "application/json")
            self.send_header("Content-Type", content_type)
            self.send_header("Connection", "close")
            self.end_headers()
            if meter:
                reader = UsageReader(responses, content_type)
            while chunk := result.read1(65536):
                if reader:
                    previous = reader.counts
                    reader.feed(chunk)
                    if reader.counts is not previous:
                        meter.observe(request, reader.counts)
                self.wfile.write(chunk)
        except OSError:
            self.server.provider_status = None
            self.send_error(502, "Provider unreachable. Check network and CA settings")
        finally:
            conn.close()
            if meter:
                meter.finish(request, reader.finish() if reader else {})


@contextmanager
def serve(path, credentials, model, level, *, emit=None):
    with _serve(Relay(str(path), Completions), credentials, model, level, emit):
        yield


class Loopback(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    handle_error = Relay.handle_error


@contextmanager
def local(credentials, model, level, key, *, emit=None):
    server = Loopback(("127.0.0.1", 0), Completions)
    server.key = key
    with _serve(server, credentials, model, level, emit):
        yield server.server_address[1]


@contextmanager
def _serve(server, credentials, model, level, emit):
    with server:
        server.credentials = credentials
        server.provider_status = None
        server.model = model
        server.level = level
        server.meter = Meter(emit) if emit else None
        thread = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()
            if server.meter:
                server.meter.close()
    if isinstance(credentials, (CodexLogin, OpenAIResponses)) and server.provider_status != 200:
        source = "Codex" if isinstance(credentials, CodexLogin) else "OpenAI API"
        if server.provider_status in (401, 403):
            raise ValueError(f"Check your {source} credentials and model access")
        raise ValueError(f"No successful response from {source}. Check the model, network and quota.")
