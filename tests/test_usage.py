"""Synthetic transport payloads and an isolated relay, without provider calls."""

import asyncio
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_routes import config, jobs, relay, usage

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
