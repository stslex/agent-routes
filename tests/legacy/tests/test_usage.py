"""Synthetic transport payloads and an isolated relay, without provider calls."""

import asyncio
import http.client
import io
import json
import socket
import ssl
import tempfile
import threading
import unittest
from contextlib import asynccontextmanager, closing
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import urlsplit

from agent_routes import acp, clients, config, jobs, relay, usage

RESPONSE = {
    "input_tokens": 20,
    "input_tokens_details": {"cached_tokens": 8},
    "output_tokens": 7,
    "output_tokens_details": {"reasoning_tokens": 4},
    "total_tokens": 27,
    "private": "SECRET",
}
EXPECTED = {
    "input_tokens": 20,
    "cached_input_tokens": 8,
    "output_tokens": 7,
    "reasoning_output_tokens": 4,
}
CHAT = {
    "prompt_tokens": 20,
    "prompt_tokens_details": {"cached_tokens": 8},
    "completion_tokens": 7,
    "completion_tokens_details": {"reasoning_tokens": 4},
}


def sse(data):
    return b"data: " + json.dumps(data).encode() + b"\r\n\r\n"


class UsageTest(unittest.TestCase):
    def test_only_known_response_tiers_reach_the_journal_and_never_the_worker_counts(self):
        for tier in ("priority", "private-string", ["private"]):
            reader = usage.UsageReader(True, "application/json")
            reader.feed(json.dumps({"usage": RESPONSE, "service_tier": tier}).encode())
            status = {}
            delta = jobs._record_tokens(status, dict(turn=1, **reader.finish()))
            self.assertEqual(delta.get("service_tier"), tier if tier == "priority" else None)
            self.assertNotIn("service_tier", status["tokens"])
            self.assertNotIn("private", repr(delta))

    def test_terminal_usage_survives_empty_trailer_and_incomplete_response(self):
        reader = usage.UsageReader(False, "text/event-stream")
        reader.feed(sse({"choices": [{"finish_reason": "stop"}], "usage": CHAT}))
        reader.feed(sse({"choices": [], "usage": {}}))
        self.assertEqual(reader.finish(), EXPECTED)
        reader = usage.UsageReader(True, "text/event-stream")
        reader.feed(
            sse({"type": "response.incomplete", "response": {"usage": RESPONSE}})
        )
        self.assertEqual(reader.finish(), EXPECTED)

    def test_sse_boundaries_and_duplicate_final_reading(self):
        for responses in (True, False):
            reader = usage.UsageReader(responses, "text/event-stream; charset=utf-8")
            final = (
                {"type": "response.completed", "response": {"usage": RESPONSE}}
                if responses
                else {"usage": CHAT, "choices": []}
            )
            stream = (
                b"event: sample\n"
                + sse({"usage": None})
                + sse(final) * 2
                + b"data: [DONE]"
            )
            for byte in stream:
                reader.feed(bytes([byte]))
            self.assertEqual(reader.finish(), EXPECTED)
            self.assertFalse(reader.buffer)
            self.assertNotIn("SECRET", repr(reader.__dict__))

    def test_json_and_chat_subsets_and_missing_counters(self):
        for responses, raw in ((True, RESPONSE), (False, CHAT)):
            reader = usage.UsageReader(responses, "application/json")
            body = json.dumps({"usage": raw}).encode()
            reader.feed(body[:7])
            reader.feed(body[7:])
            self.assertEqual(reader.finish(), EXPECTED)
        for value in (
            None,
            {},
            {"used": 60, "size": 80},
            {"prompt_tokens": True},
            {"prompt_tokens": -1},
            {"prompt_tokens": 2**63},
        ):
            reader = usage.UsageReader(False, "application/json")
            reader.feed(json.dumps({"usage": value}).encode())
            self.assertEqual(reader.finish(), {})
        reader = usage.UsageReader(False, "application/json")
        reader.feed(
            b'{"usage":{"prompt_tokens":0,"prompt_tokens_details":{"cached_tokens":9}}}'
        )
        self.assertEqual(reader.finish(), {"input_tokens": 0})

    def test_malformed_and_oversized_frames_do_not_poison_next_event(self):
        reader = usage.UsageReader(False, "text/event-stream")
        reader.feed(b"data: " + b"a" * (usage.MAX_FRAME + 1))
        self.assertLessEqual(len(reader.buffer), usage.MAX_FRAME)
        reader.feed(b'\n\ndata: {"usage":\n\n' + sse({"usage": CHAT, "choices": []}))
        self.assertEqual(reader.finish(), EXPECTED)
        reader = usage.UsageReader(True, "application/json")
        reader.feed(b"x" * (usage.MAX_FRAME + 1))
        reader.feed(json.dumps({"usage": RESPONSE}).encode())
        self.assertEqual(reader.finish(), {})

    def test_intermediate_chat_usage_is_not_a_final_reading(self):
        for reason in (None, "stop"):
            reader = usage.UsageReader(False, "text/event-stream")
            reader.feed(sse({"choices": [{"finish_reason": reason}], "usage": CHAT}))
            self.assertEqual(reader.finish(), EXPECTED if reason else {})


class MeterTest(unittest.IsolatedAsyncioTestCase):
    async def test_downstream_close_after_terminal_event_keeps_success(self):
        events = []
        login = relay.OpenAIResponses("private", object())
        server = MagicMock()
        handler = Mock(server=server)
        handler.path = "/v1/responses"
        request = b'{"model":"demo"}'
        handler.rfile = io.BytesIO(request)
        handler.headers = {"Content-Length": str(len(request))}
        handler.wfile.write.side_effect = [None, BrokenPipeError()]
        server.key = None
        frame = sse({"type": "response.completed", "response": {"usage": RESPONSE}})
        with patch.object(http.client, "HTTPSConnection") as https:
            response = https.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "text/event-stream"
            response.read1.side_effect = [frame, b"data: [DONE]\n\n"]
            with relay._serve(handler.server, login, "demo", "high", lambda kind, **data: events.append(data)):
                relay.Completions.do_POST(handler)
        self.assertEqual(events, [dict(turn=1, **EXPECTED)])

    async def test_worker_deadline_keeps_last_status_and_cleans_up(self):
        batch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        job = batch / "1"
        config.write_json(job / "status.json", {"state": "queued"})
        info = {
            "timeout": 1, "phase": "review",
            "spec": {"target": config.defaults().targets["glm"].model_dump(), "level": "high"},
        }

        @asynccontextmanager
        async def launch(job, target, level, editable, emit, **kwargs):
            with relay.local(relay.OpenAIResponses("private", object()), "demo", "high", "local", emit=emit) as port:
                await asyncio.to_thread(self.post, port)
                async with asyncio.timeout(0):
                    await asyncio.sleep(1)
                yield None

        with (
            patch.object(jobs, "_refresh", return_value=None),
            patch.object(jobs.sandbox, "launch", launch),
            patch.object(http.client, "HTTPSConnection") as https,
        ):
            https.return_value.getresponse.return_value.status = 429
            await jobs.supervise(job, info)
        status = jobs.read_json(job / "status.json")
        self.assertEqual(status["state"], "failed")
        self.assertIn("Worker timed out", status["error"])
        self.assertIn("HTTP 429", status["error"])
        self.assertTrue(status["provider_diagnostic"])
        self.assertNotIn("private", (batch / "events.jsonl").read_text())

    @staticmethod
    def post(port, path="/v1/responses"):
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=3)) as client:
            client.request("POST", path, '{"model":"demo"}', {"Authorization": "Bearer local"})
            with client.getresponse() as result:
                return result.status, result.read()

    async def test_error_classes_survive_acp_exception_without_echoing_payload(self):
        login = relay.OpenAIResponses("private", object())
        for status, hint in ((401, "credentials"), (403, "credentials"), (429, "rate limits"),
                             (503, "Upstream failure"), (400, "model and request")):
            with self.subTest(status=status), patch.object(http.client, "HTTPSConnection") as https:
                https.return_value.getresponse.return_value.status = status
                with (
                    self.assertRaises(relay.ProviderError) as caught,
                    relay.local(login, "demo", "high", "local") as port,
                ):
                    code, _ = await asyncio.to_thread(self.post, port)
                    self.assertEqual(code, status if status < 500 else 502)
                    raise jobs.ProtocolError("session/prompt: private error with raw provider text")
                self.assertIsInstance(caught.exception.__cause__, jobs.ProtocolError)
                message = jobs.failure(caught.exception)
                for part in ("session/prompt", f"HTTP {status}", hint, "Billing unknown"):
                    self.assertIn(part, message)
                self.assertNotIn("private", message)
                https.return_value.request.assert_called_once()

    async def test_successful_http_preserves_local_protocol_failures(self):
        agent = acp.Agent(None, lambda *args, **kwargs: None)
        agent.selected = {"model": "demo"}
        for expected, reason in [
            ("Unexpected model change", None),
            ("Agent stopped: max_tokens", "max_tokens"),
            ("Agent stopped: unknown reason", "https://private.invalid/path"),
            ("Agent returned no final message", "end_turn"),
        ]:
            with self.subTest(expected=expected), patch.object(http.client, "HTTPSConnection") as https:
                response = https.return_value.getresponse.return_value
                response.status = 200
                response.getheader.return_value = "application/json"
                response.read1.side_effect = [b"{}", b""]
                with (
                    self.assertRaisesRegex(acp.ProtocolError, expected),
                    relay.local(relay.OpenAIResponses("test", object()), "demo", "high", "local") as port,
                ):
                    self.assertEqual(await asyncio.to_thread(self.post, port), (200, b"{}"))
                    if reason is None:
                        agent.check_selection([{"id": "model", "currentValue": "changed"}])
                    with patch.object(agent, "call", return_value={"stopReason": reason}):
                        await agent.prompt("local")

    async def test_openai_rejections_only_expose_recognized_hints(self):
        cases = [
            (429, {"code": "credit_balance_exhausted"}, "Prepaid credits exhausted"),
            (429, {"type": "insufficient_quota"}, "Insufficient API quota"),
            (429, {"code": "rate_limit_exceeded"}, "Wait before retrying"),
            (429, {"code": "project_spend_limit_exceeded"}, "project's spending limit"),
            (400, {"code": "unsupported_value", "param": "reasoning.effort"}, "reasoning.effort"),
            (403, {"code": "private", "param": "private"}, "Check credentials"),
            (404, {"code": "model_not_found"}, "model ID"),
            (401, {"code": ["private"], "param": {"private": "x"}}, "Check credentials"),
        ]
        for status, error, expected in cases:
            with self.subTest(status=status, expected=expected), patch.object(http.client, "HTTPSConnection") as https:
                response = https.return_value.getresponse.return_value
                response.status = status
                response.getheader.return_value = "application/json; charset=utf-8"
                response.length = None
                response.read.return_value = json.dumps({"error": {**error, "message": "private"}}).encode()
                with (
                    self.assertRaises(relay.ProviderError) as caught,
                    relay.local(relay.OpenAIResponses("private", object()), "demo", "high", "local") as port,
                ):
                    code, body = await asyncio.to_thread(self.post, port)
                    self.assertEqual(code, status)
                    self.assertNotIn(b"private", body)
                    raise jobs.ProtocolError("session/prompt: private")
                message = jobs.failure(caught.exception)
                self.assertIn(expected, message)
                self.assertIn("Billing unknown", message)
                self.assertNotIn("private", message)
                response.read.assert_called_once_with(8193)
                https.return_value.request.assert_called_once()

    def test_api_classification_is_optional_and_bounded(self):
        response = Mock(status=429, length=8193)
        response.getheader.return_value = "application/json"
        self.assertEqual(relay._api_hint(response, Mock()), "")
        response.read.assert_not_called()
        response.length = None
        response.read.side_effect = [TimeoutError("private"), b"{", b"x" * 8193]
        for _ in range(3):
            self.assertEqual(relay._api_hint(response, Mock()), "")

    async def test_close_header_and_unfinished_error_body(self):
        body = b'{"error":{"code":"credit_balance_exhausted"}}'
        for sent in (body, body[:1]):
            with self.subTest(length=len(sent)):
                # Exercise the real HTTP parser, including Connection: close.
                client, provider = socket.socketpair()
                with client, provider, closing(http.client.HTTPConnection("test.invalid")) as conn:
                    conn.sock = client
                    provider.sendall(
                        b"HTTP/1.1 429 Limited\r\nConnection: close\r\nContent-Type: application/json\r\n"
                        + f"Content-Length: {len(body)}\r\n\r\n".encode() + sent
                    )
                    with (
                        patch.object(http.client, "HTTPSConnection", return_value=conn),
                        self.assertRaises(relay.ProviderError) as caught,
                        relay.local(relay.OpenAIResponses("test", object()), "demo", "high", "local") as port,
                    ):
                        status, _ = await asyncio.wait_for(asyncio.to_thread(self.post, port), 1)
                        self.assertEqual(status, 429)
                        raise acp.ProtocolError("session/prompt: failed")
                    self.assertIsNone(conn.sock)
                    self.assertIn("HTTP 429", str(caught.exception))
                    self.assertEqual("credit_balance_exhausted" in str(caught.exception), sent == body)

    async def test_non_acp_failure_retains_provider_status_without_acp_label(self):
        credentials = (urlsplit("https://test.invalid/private"), "test", object())
        process = MagicMock()
        process.stdin.drain = unittest.mock.AsyncMock()
        process.wait = unittest.mock.AsyncMock(return_value=1)
        with (
            patch.object(http.client, "HTTPSConnection") as https,
            self.assertRaises(relay.ProviderError) as caught,
            relay.local(credentials, "demo", "default", "local") as port,
        ):
            https.return_value.getresponse.return_value.status = 429
            self.assertEqual((await asyncio.to_thread(self.post, port, "/v1/chat/completions"))[0], 502)
            await clients.run(process, "opencode", "local", lambda *args, **kwargs: None)
        self.assertIn("Worker stopped", str(caught.exception.__cause__))
        self.assertIn("HTTP 429", str(caught.exception))
        self.assertNotIn("ACP", str(caught.exception))
        self.assertNotIn("private", str(caught.exception))

    async def test_no_status_cancellation_and_network_errors(self):
        login = relay.OpenAIResponses("private", object())
        with (
            self.assertRaisesRegex(relay.ProviderError, "no HTTP status observed"),
            relay.local(login, "demo", "high", "local"),
        ):
            raise jobs.ProtocolError("session/prompt: Internal error")
        with self.assertRaises(asyncio.CancelledError), relay.local(login, "demo", "high", "local"):
            raise asyncio.CancelledError
        for exc, hint in ((TimeoutError, "Timed out"), (ConnectionResetError, "Connection failed"),
                          (ssl.SSLCertVerificationError, "TLS certificate"), (socket.gaierror, "DNS lookup"),
                          (ConnectionRefusedError, "Connection refused"),
                          (http.client.BadStatusLine, "Connection failed")):
            with patch.object(http.client, "HTTPSConnection") as https:
                https.return_value.getresponse.side_effect = exc("private")
                with (
                    self.assertRaisesRegex(relay.ProviderError, hint) as caught,
                    relay.local(login, "demo", "high", "local") as port,
                ):
                    self.assertEqual((await asyncio.to_thread(self.post, port))[0], 502)
                self.assertNotIn("private", str(caught.exception))

    async def test_late_stream_failure_keeps_usage_and_replaces_earlier_success(self):
        events = []
        with patch.object(http.client, "HTTPSConnection") as https:
            response = https.return_value.getresponse.return_value
            response.status = 200
            response.length = None
            response.getheader.return_value = "text/event-stream"
            frame = sse({"type": "response.completed", "response": {"usage": RESPONSE}})
            response.read1.side_effect = [frame, b"", frame, http.client.IncompleteRead(b"private")]
            with (
                self.assertRaisesRegex(relay.ProviderError, "Stream interrupted") as caught,
                relay.local(relay.OpenAIResponses("private", object()), "demo", "high", "local",
                            emit=lambda kind, **data: events.append(data)) as port,
            ):
                for _ in range(2):
                    self.assertEqual(await asyncio.to_thread(self.post, port), (200, frame))
                raise jobs.ProtocolError("session/prompt: Internal error")
            self.assertIn("Usage reported", str(caught.exception))
            self.assertEqual(events, [dict(turn=i, **EXPECTED) for i in (1, 2)])
            self.assertEqual(https.return_value.request.call_count, 2)

    async def test_close_after_final_event_does_not_wait_for_upstream_eof(self):
        events = []
        release = threading.Event()
        frame = sse({"type": "response.completed", "response": {"usage": RESPONSE}})

        def upstream():
            yield frame
            release.wait(5)
            yield b""

        def read_event(port):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request(
                    "POST",
                    "/v1/responses",
                    '{"model":"demo"}',
                    {"Authorization": "Bearer local"},
                )
                with conn.getresponse() as result:
                    return result.read(len(frame))
            finally:
                conn.close()

        with patch.object(http.client, "HTTPSConnection") as https:
            response = https.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "text/event-stream"
            response.read1.side_effect = upstream()
            try:
                with relay.local(
                    relay.OpenAIResponses("private", object()),
                    "demo",
                    "high",
                    "local",
                    emit=lambda kind, **data: events.append(data),
                ) as port:
                    self.assertEqual(await asyncio.to_thread(read_event, port), frame)
                self.assertEqual(events, [dict(turn=1, **EXPECTED)])
            finally:
                release.set()

    async def test_cancel_drain_is_ordered_and_does_not_double_count(self):
        events = []
        meter = usage.Meter(lambda kind, **data: events.append(data))
        slow, fast = meter.begin(), meter.begin()
        meter.finish(fast, EXPECTED)
        await asyncio.sleep(0)
        meter.close()
        meter.finish(slow, EXPECTED)
        meter.finish(meter.begin(), EXPECTED)
        await asyncio.sleep(0)
        self.assertEqual(events, [dict(turn=1, **EXPECTED), {"turn": 2}])

    async def test_relay_preserves_body_and_folds_each_request_once(self):
        job = Path(self.enterContext(tempfile.TemporaryDirectory())) / "1"
        config.write_json(job / "status.json", {"state": "working"})
        frames = [
            sse(
                {
                    "type": "response.completed",
                    "response": {"usage": RESPONSE, "output": "SECRET"},
                }
            ),
            sse({"type": "response.completed", "response": {"usage": RESPONSE}}),
            b"data: [DONE]\n\n",
        ]

        def post(port):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request(
                    "POST",
                    "/v1/responses",
                    '{"model":"demo"}',
                    {"Authorization": "Bearer local"},
                )
                return conn.getresponse().read()
            finally:
                conn.close()

        def emit(kind, **data):
            jobs.event(job, kind, **data)

        with patch.object(http.client, "HTTPSConnection") as https:
            response = https.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "text/event-stream"
            with relay.local(
                relay.OpenAIResponses("private", object()),
                "demo",
                "high",
                "local",
                emit=emit,
            ) as port:
                for frame in frames:
                    response.read1.side_effect = [frame[:9], frame[9:], b""]
                    self.assertEqual(await asyncio.to_thread(post, port), frame)
        jobs.event(job, "state", state="done")
        readings = jobs.read_json(job / "status.json")["tokens"]
        self.assertEqual(
            readings,
            {"turns": 3, "partial": True, "input_tokens": 40, "output_tokens": 14},
        )
        journal = (job.parent / "events.jsonl").read_text()
        self.assertNotIn("SECRET", journal)
        self.assertNotIn("private", journal)
        self.assertEqual(journal.count('"event": "tokens"'), 3)
