"""A job-scoped, one-endpoint Unix socket. The real provider key stays outside."""

import hmac
import http.client
import json
import os
import re
import socketserver
import ssl
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from dotenv import dotenv_values


def provider(profile, model):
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
    if endpoint.scheme != "https" or not endpoint.hostname or endpoint.username or not token:
        raise ValueError("Hermes needs an HTTPS base URL and a profile key variable")
    tls = ssl.create_default_context()
    if entry.get("ssl_ca_cert"):
        tls.load_verify_locations(cafile=str(Path(expand(entry["ssl_ca_cert"])).expanduser()))
    return endpoint, token, tls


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
        if self.path != "/v1/chat/completions" or not 0 < size <= 32 * 1024**2:
            return self.send_error(403)
        data = json.loads(self.rfile.read(size))
        if data.get("model") != self.server.model:
            return self.send_error(403)
        if self.server.level != "default":
            data["reasoning_effort"] = self.server.level
        endpoint, token, context = self.server.credentials
        conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, context=context, timeout=180)
        try:
            conn.request(
                "POST",
                endpoint.path.rstrip("/") + "/chat/completions",
                json.dumps(data).encode(),
                {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
            )
            result = conn.getresponse()
            if result.status != 200:
                return self.send_error(502, f"Provider status {result.status}")
            self.send_response(200)
            self.send_header("Content-Type", result.getheader("Content-Type", "application/json"))
            self.send_header("Connection", "close")
            self.end_headers()
            while chunk := result.read1(65536):
                self.wfile.write(chunk)
        except OSError:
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
    with _serve(server, credentials, model, level):
        yield server.server_address[1]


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
