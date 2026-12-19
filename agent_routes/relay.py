"""One local endpoint per job. Provider credentials stay in the supervisor."""

import asyncio
import hashlib
import hmac
import http.client
import json
import os
import re
import socket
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

from .acp import ProtocolError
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


class ProviderError(ValueError):
    """Only locally generated hints are safe to copy into history and a retry preview."""


# Never pass provider messages, keys, IDs or arbitrary parameter names to the host.
_API_HINTS = {
    "credit_balance_exhausted": "Prepaid credits exhausted. Check the API billing balance.",
    "insufficient_quota": "Insufficient API quota. Check project billing and usage limits.",
    "billing_hard_limit_reached": "Check the API billing limit.",
    "project_spend_limit_exceeded": "Check the project's spending limit.",
    "api_key_spend_limit_exceeded": "Check the API key's spending limit.",
    "organization_spend_limit_exceeded": "Check the organization's spending limit.",
    "organization_usage_limit_exceeded": "Check the organization's usage limit.",
    "rate_limit_exceeded": "Rate limit reached. Wait before retrying.",
    "slow_down": "Reduce the request rate before retrying.",
    "invalid_api_key": "Check the API key in the selected profile.",
    "model_not_found": "Check the model ID and this project's access to it.",
    "unsupported_country_region_territory": "Check API region availability.",
    "context_length_exceeded": "Reduce the request context.",
    "insufficient_permissions": "Check project and API key permissions.",
}


def _api_hint(response, sock):
    """Best-effort classification of small JSON rejections from the fixed OpenAI endpoint."""
    limit = 8192
    content = response.getheader("Content-Type", "")
    if (sock is None or not isinstance(content, str)
            or content.partition(";")[0].strip().lower() != "application/json"):
        return ""
    if isinstance(response.length, int) and response.length > limit:
        return ""
    try:
        # The rejection can already be returned. Never wait for more bytes
        # just to improve the hint. The connection is discarded after this.
        sock.setblocking(False)
        data = response.read(limit + 1)
        if not data or len(data) > limit or response.length:
            return ""
        body = json.loads(data)
    except (OSError, ValueError, TypeError, RecursionError, http.client.HTTPException):
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return ""
    code = error.get("code") or error.get("type")
    if isinstance(code, str) and code in _API_HINTS:
        return f"{code}. {_API_HINTS[code]}"
    param = error.get("param")
    if response.status == 400 and param in (
        "reasoning.effort", "reasoning.summary", "service_tier", "tools", "model",
        "temperature", "store", "input", "include", "max_output_tokens", "previous_response_id",
    ):
        return f"Check the {param} parameter for this model."
    return ""


@dataclass
class RequestStatus:
    status: int | None = None
    failure: str = ""
    usage: bool = False
    hint: str = ""

    def diagnostic(self, source, phase):
        if self.hint:
            action = self.hint
        elif self.failure == "timeout":
            action = "Timed out. Check network and provider availability."
        elif self.failure == "stream":
            action = "Stream interrupted. Check client and connection."
        elif self.failure == "connection":
            action = "Connection failed. Check network and CA settings."
        elif self.status in (401, 403):
            action = "Check credentials and model access."
        elif self.status == 429:
            action = "Check rate limits and credit balance before retrying."
        elif self.status is None:
            action = "No successful response. Check client and connectivity."
        elif self.status >= 500:
            action = "Upstream failure. Check provider status."
        elif self.status == 200:
            action = "Check the client and the response stream."
        else:
            action = "Check model and request settings."
        http = f"HTTP {self.status}" if self.status is not None else "no HTTP status observed"
        usage = "reported" if self.usage else "unknown"
        return f"{phase} · {source} · {http}. {action} Usage {usage}. Billing unknown."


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
        # An older handler finishing late must not overwrite a newer request's failure.
        trace = RequestStatus()
        self.server.latest = trace
        reader = None
        try:
            conn.request(
                "POST",
                endpoint.path.rstrip("/") + path,
                json.dumps(data).encode(),
                headers,
            )
            # HTTPConnection detaches its socket on Connection: close. The
            # response still owns a readable file on the same descriptor.
            sock = conn.sock
            result = conn.getresponse()
            trace.status = result.status
            if result.status != 200:
                # Preserve client errors to avoid retrying a rejected API request as a gateway failure.
                if isinstance(credentials, OpenAIResponses) and 400 <= result.status < 500:
                    trace.hint = _api_hint(result, sock)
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
                        trace.usage = True
                        meter.observe(request, reader.counts)
                try:
                    self.wfile.write(chunk)
                except OSError:
                    # Clients may close immediately after a terminal SSE frame.
                    # A downstream disconnect says nothing about upstream health.
                    return
            if isinstance(result.length, int) and result.length > 0:
                # read1 can end quietly before the announced Content-Length.
                trace.failure = "stream"
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, TimeoutError):
                trace.failure = "timeout"
            elif trace.status == 200:
                trace.failure = "stream"
            elif trace.status is None:
                trace.failure = "connection"
                if isinstance(exc, ssl.SSLCertVerificationError):
                    trace.hint = "TLS certificate verification failed. Check the CA trust store."
                elif isinstance(exc, socket.gaierror):
                    trace.hint = "DNS lookup failed. Check name resolution."
                elif isinstance(exc, ConnectionRefusedError):
                    trace.hint = ("Local proxy refused the connection." if
                                  isinstance(credentials, OpenAIResponses) and credentials.proxy
                                  else "Connection refused. Check the network.")
            if trace.status is None:
                self.send_error(502, "Provider unreachable. Check network and CA settings")
        finally:
            conn.close()
            if meter:
                counts = reader.finish() if reader else {}
                trace.usage = bool(counts)
                meter.finish(request, counts)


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
        server.latest = RequestStatus()
        source = ("Codex" if isinstance(credentials, CodexLogin) else
                  "OpenAI API" if isinstance(credentials, OpenAIResponses) else "Provider")
        server.model = model
        server.level = level
        server.meter = Meter(emit) if emit else None
        thread = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield
        except (asyncio.CancelledError, TimeoutError):
            # The supervisor converts the outer deadline into a TimeoutError after
            # this context has unwound. Preserve cancellation semantics meanwhile.
            if emit and (server.latest.status is not None or server.latest.failure):
                emit("relay_interrupted", hint=server.latest.diagnostic(source, "Relay interrupted"))
            raise
        except ProtocolError as exc:
            # CLI decoders and ACP share ProtocolError. A completed HTTP exchange
            # must not hide a local safety check, stop reason or missing result.
            if str(exc).startswith("session/prompt:"):
                phase = "ACP session/prompt failed"
            elif server.latest.failure or server.latest.status not in (None, 200):
                phase = "Worker failed"
            else:
                raise
            raise ProviderError(server.latest.diagnostic(source, phase)) from exc
        finally:
            server.shutdown()
            thread.join()
            if server.meter:
                server.meter.close()
    if isinstance(credentials, (CodexLogin, OpenAIResponses)) and (
        server.latest.status != 200 or server.latest.failure
    ):
        raise ProviderError(server.latest.diagnostic(source, "Relay failed"))
