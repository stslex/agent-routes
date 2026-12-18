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

import yaml
from dotenv import dotenv_values


@dataclass(frozen=True, repr=False)
class CodexLogin:
    access: str
    account: str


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


def provider_settings(profile, model):
    config = yaml.safe_load((profile / "config.yaml").read_text())
    selected = config["model"]
    name = selected["provider"].removeprefix("custom:")
    entry = config["providers"][name]
    if entry.get("api_mode", "chat_completions") != "chat_completions":
        raise ValueError("Hermes integration needs a custom Chat Completions provider")
    if model not in {selected.get("default"), entry.get("model"), *entry.get("models", {})}:
        raise ValueError("Model is not in this Hermes profile")
    variables = {**os.environ, **dotenv_values(profile / ".env", interpolate=False)}

    def expand(s):
        return re.sub(r"\$\{(?:env:)?(\w+)\}", lambda m: variables.get(m[1]) or "", s)

    endpoint = urlsplit(expand(entry["base_url"]))
    token = variables.get(entry["key_env"])
    if (
        endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
        or endpoint.query or endpoint.fragment or endpoint.port == 0
    ):
        raise ValueError("Hermes needs an HTTPS base URL and a profile key variable")
    ca = Path(expand(entry["ssl_ca_cert"])).expanduser() if entry.get("ssl_ca_cert") else None
    return endpoint, token, ca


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
        responses = isinstance(credentials, CodexLogin)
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
        conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, context=context, timeout=180)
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
                return self.send_error(502, f"Provider status {result.status}")
            self.send_response(200)
            self.send_header("Content-Type", result.getheader("Content-Type", "application/json"))
            self.send_header("Connection", "close")
            self.end_headers()
            while chunk := result.read1(65536):
                self.wfile.write(chunk)
        except OSError:
            self.server.provider_status = None
            self.send_error(502, "Provider unreachable. Check network and CA settings")
        finally:
            conn.close()


@contextmanager
def serve(path, credentials, model, level):
    with _serve(Relay(str(path), Completions), credentials, model, level):
        yield


class Loopback(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    handle_error = Relay.handle_error


@contextmanager
def local(credentials, model, level, key):
    server = Loopback(("127.0.0.1", 0), Completions)
    server.key = key
    server.provider_status = None
    with _serve(server, credentials, model, level):
        yield server.server_address[1]
    if isinstance(credentials, CodexLogin) and server.provider_status != 200:
        if server.provider_status in (401, 403):
            raise ValueError("Check your Codex CLI login and model access")
        raise ValueError("No successful response from Codex. Check the model, network and quota.")


@contextmanager
def _serve(server, credentials, model, level):
    with server:
        server.credentials = credentials
        server.model = model
        server.level = level
        thread = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()
