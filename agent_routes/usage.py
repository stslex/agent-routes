"""Observe provider counters without changing forwarded bytes or retaining response bodies."""

import asyncio
import json
import threading

from .accounting import SERVICE_TIERS
from .cli_events import token_counts

MAX_FRAME = 1024 * 1024


def _counts(usage, responses):
    incoming, outgoing = ("input", "output") if responses else ("prompt", "completion")

    def detail(key, name):
        values = usage.get(key + "_tokens_details")
        return values.get(name) if isinstance(values, dict) else None

    return token_counts(
        {
            "input_tokens": usage.get(incoming + "_tokens"),
            "output_tokens": usage.get(outgoing + "_tokens"),
            "cached_input_tokens": detail(incoming, "cached_tokens"),
            "reasoning_output_tokens": detail(outgoing, "reasoning_tokens"),
        }
    )


class UsageReader:
    """One HTTP response. Stream frames give a final reading, never additive deltas."""

    def __init__(self, responses, content_type):
        self.responses = responses
        self.stream = (
            content_type.partition(";")[0].strip().lower() == "text/event-stream"
        )
        self.buffer = bytearray()
        self.skip = False
        self.counts = None

    def feed(self, chunk):
        if not self.stream:
            self._append(chunk)
            return
        parts = chunk.split(b"\n")
        for line in parts[:-1]:
            self._append(line)
            self._frame()
        self._append(parts[-1])

    def _append(self, data):
        if len(self.buffer) + len(data) > MAX_FRAME:
            self.skip = True
            self.buffer.clear()
        if not self.skip:
            self.buffer.extend(data)

    def _frame(self):
        raw, self.buffer = self.buffer, bytearray()
        if self.skip:
            self.skip = False
            return
        if self.stream:
            if not raw.startswith(b"data:") or b'"usage"' not in raw:
                return
            raw = raw[5:]
        try:
            frame = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(frame, dict):
            return
        if self.stream and self.responses:
            if frame.get("type") not in (
                "response.completed",
                "response.incomplete",
                "response.failed",
            ):
                return
            frame = frame.get("response")
        elif self.stream:
            # Some compatible servers include running usage alongside deltas.
            # Accept a separate final usage chunk or a terminal choice only.
            choices = frame.get("choices")
            if not isinstance(choices, list) or any(
                not isinstance(item, dict) or not item.get("finish_reason")
                for item in choices
            ):
                return
        usage = frame.get("usage") if isinstance(frame, dict) else None
        if isinstance(usage, dict) and (counts := _counts(usage, self.responses)):
            if frame.get("service_tier") in SERVICE_TIERS:
                counts["service_tier"] = frame["service_tier"]
            self.counts = counts

    def finish(self):
        if self.buffer:
            self._frame()
        return self.counts or {}


class Meter:
    """Serialize relay threads onto the supervisor's single status writer."""

    def __init__(self, emit):
        self.emit = emit
        self.loop = asyncio.get_running_loop()
        self.lock = threading.Lock()
        self.pending = {}
        self.turn = 0
        self.closed = False

    def begin(self):
        request = object()
        with self.lock:
            if not self.closed:
                self.pending[request] = {}
        return request

    def observe(self, request, counts):
        # A client may exit on the terminal SSE frame before upstream EOF.
        with self.lock:
            if request in self.pending:
                self.pending[request] = counts

    def finish(self, request, counts):
        with self.lock:
            if request not in self.pending:
                return
            self.pending[request] = counts
            self.loop.call_soon_threadsafe(self._record, request)

    def _record(self, request):
        with self.lock:
            counts = self.pending.pop(request, None)
        if counts is not None:
            self.turn += 1
            self.emit("tokens", turn=self.turn, **counts)

    def close(self):
        # Flush completed requests and count missing responses as gaps on cancellation.
        with self.lock:
            self.closed = True
            remaining = list(self.pending)
        for request in remaining:
            self._record(request)
