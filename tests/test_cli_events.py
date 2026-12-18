"""Unit tests for normalized Codex and OpenCode JSONL event decoders."""

import json
import unittest

from agent_routes import activity
from agent_routes.acp import ProtocolError
from agent_routes.cli_events import Decoder

ALLOWED_STATUSES = {"completed", "in_progress", "failed"}
ALLOWED_TOOLS = activity.ACTIONS | {"tool"}


def make_decoder(kind):
    events = []
    return Decoder(kind, lambda name, **fields: events.append((name, fields))), events


class DecoderTest(unittest.TestCase):
    def assert_valid_events(self, events):
        for name, fields in events:
            self.assertEqual(name, "tool")
            self.assertEqual(set(fields), {"tool", "status", "files"})
            self.assertIn(fields["tool"], ALLOWED_TOOLS)
            self.assertIn(fields["status"], ALLOWED_STATUSES)
            self.assertIsInstance(fields["files"], list)
            self.assertTrue(all(isinstance(f, str) and "/" not in f for f in fields["files"]))

    def test_rejects_unknown_kind(self):
        for bad in ("agy", "hermes", "CODEX", "", None, ["codex"], 1):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Decoder(bad, lambda *a, **k: None)

    def test_codex_tools_sparse_updates_and_latest_report(self):
        dec, events = make_decoder("codex")
        frames = [
            {"type": "thread.started", "thread_id": "t1"},
            {"type": "turn.started"},
            {"type": "item.started", "item": {"id": "m0", "type": "agent_message", "text": "Part"}},
            {
                "type": "item.completed",
                "item": {"id": "m1", "type": "agent_message", "text": "Old"},
            },
            {"type": "item.completed", "item": {"id": "r1", "type": "reasoning", "text": "Hidden"}},
            {"type": "item.completed", "item": {"id": "u1", "type": "todo_list", "text": "Hidden"}},
            {
                "type": "item.started",
                "item": {
                    "id": "fc1",
                    "type": "file_change",
                    "changes": [{"path": "/project/src/a.py"}],
                },
            },
            {
                "type": "item.completed",
                "item": {"id": "fc1", "type": "file_change", "status": "completed"},
            },
            {
                "type": "item.completed",
                "item": {
                    "id": "fc2",
                    "type": "file_change",
                    "changes": [
                        {"path": "pkg/b.py"},
                        {"path": "/project/pkg/b.py"},
                        {"path": "/project/other/c.py"},
                    ],
                    "status": "completed",
                },
            },
            {
                "type": "item.started",
                "item": {"id": "cmd1", "type": "command_execution", "status": "in_progress"},
            },
            {
                "type": "item.completed",
                "item": {"id": "cmd1", "type": "command_execution", "status": "declined"},
            },
            {"type": "item.completed", "item": {"id": "mcp1", "type": "mcp_tool_call"}},
            {"type": "item.completed", "item": {"id": "ws1", "type": "web_search"}},
            {
                "type": "item.completed",
                "item": {"id": "m2", "type": "agent_message", "text": "Final report"},
            },
            {
                "type": "item.completed",
                "item": {"id": "m3", "type": "agent_message", "text": " \n"},
            },
            {"type": "turn.completed", "usage": {"input_tokens": 10}},
        ]
        for frame in frames:
            dec.feed(frame)
        self.assertEqual(dec.finish(), "Final report")
        self.assertEqual(events.pop(), ("tokens", {"turn": 1, "input_tokens": 10}))
        self.assert_valid_events(events)
        self.assertEqual(
            [fields for _, fields in events],
            [
                {"tool": "edit", "status": "in_progress", "files": ["a.py"]},
                {"tool": "edit", "status": "completed", "files": ["a.py"]},
                {"tool": "edit", "status": "completed", "files": ["b.py", "c.py"]},
                {"tool": "execute", "status": "in_progress", "files": []},
                {"tool": "execute", "status": "failed", "files": []},
                {"tool": "mcp", "status": "completed", "files": []},
                {"tool": "search", "status": "completed", "files": []},
            ],
        )

    def test_codex_token_fields_are_optional_and_filtered(self):
        dec, events = make_decoder("codex")
        dec.feed({"type": "turn.completed"})
        dec.feed({"type": "turn.completed", "usage": ["private"]})
        invalid = (True, -1, 2**63, 1.0, "private", None, {"value": 2})
        for bad in invalid:
            usage = {"input_tokens": bad, "output_tokens": 0, "turn": 99, "secret": "private"}
            dec.feed({"type": "turn.completed", "usage": usage})
        self.assertEqual(len(events), len(invalid) + 2)
        self.assertEqual(events[:2], [("tokens", {"turn": 1}), ("tokens", {"turn": 2})])
        for turn, event in enumerate(events[2:], 3):
            self.assertEqual(event, ("tokens", {"turn": turn, "output_tokens": 0}))
        with self.assertRaises(ProtocolError):
            dec.finish()

    def test_only_completed_codex_turns_contribute(self):
        usage = {"input_tokens": 10, "output_tokens": 2}
        dec, events = make_decoder("codex")
        for kind in ("turn.started", "turn.completed", "turn.failed", "turn.completed"):
            dec.feed({"type": kind, "usage": usage})
        self.assertEqual(events, [("tokens", {"turn": 1, **usage})])
        with self.assertRaises(ProtocolError):
            dec.finish()
        other, events = make_decoder("opencode")
        other.feed({"type": "turn.completed", "usage": usage})
        self.assertEqual(events, [])

    def test_opencode_tools_statuses_and_final_text(self):
        dec, events = make_decoder("opencode")
        frames = [
            {"type": "step_start", "part": {"type": "step-start"}},
            {"type": "reasoning", "part": {"text": "PRIVATE_THOUGHT"}},
            {"type": "text", "part": {"text": "Inspecting"}},
            {
                "type": "tool_use",
                "part": {
                    "callID": "c1",
                    "tool": "read",
                    "state": {"status": "pending", "input": {"filePath": "/project/dir/app.py"}},
                },
            },
            {"type": "tool_use", "part": {"callID": "c1", "state": {"status": "running"}}},
            {
                "type": "tool_use",
                "part": {"callID": "c1", "tool": "read", "state": {"status": "completed"}},
            },
            {
                "type": "tool_use",
                "part": {
                    "tool": "bash",
                    "state": {
                        "status": "error",
                        "input": {"command": "false", "filePath": "/project/ignored.py"},
                        "error": "boom",
                    },
                },
            },
            {"type": "tool_use", "part": {"tool": "grep", "state": {"status": "done"}}},
            {"type": "tool_use", "part": {"tool": "webfetch", "state": {"status": "canceled"}}},
            {"type": "tool_use", "part": {"tool": "mcp__docs__get", "state": {"status": "denied"}}},
            {
                "type": "tool_use",
                "part": {"tool": "custom_unlisted", "state": {"status": "rejected"}},
            },
            {"type": "tool_use", "part": {"tool": "write", "state": {"status": "unexpected"}}},
            {"type": "tool_use", "part": {"state": {"status": "completed"}}},
            {"type": "text", "part": {"text": "Final OpenCode report"}},
            {"type": "text", "part": {"text": "   "}},
            {"type": "step_finish", "part": {"reason": "stop"}},
        ]
        for frame in frames:
            dec.feed(frame)
        self.assertEqual(dec.finish(), "Final OpenCode report")
        self.assert_valid_events(events)
        self.assertEqual(
            [fields for _, fields in events],
            [
                {"tool": "read", "status": "in_progress", "files": ["app.py"]},
                {"tool": "read", "status": "in_progress", "files": ["app.py"]},
                {"tool": "read", "status": "completed", "files": ["app.py"]},
                {"tool": "execute", "status": "failed", "files": []},
                {"tool": "search", "status": "completed", "files": []},
                {"tool": "fetch", "status": "failed", "files": []},
                {"tool": "mcp", "status": "failed", "files": []},
                {"tool": "tool", "status": "failed", "files": []},
                {"tool": "write", "status": "in_progress", "files": []},
            ],
        )

    def test_path_filtering_dedup_cap_and_redaction(self):
        marker = "AI" + "za" + "x" * 25
        bad_paths = [
            "/etc/passwd",
            "/project-other/a.py",
            "/project/../etc/passwd",
            "../etc/passwd",
            "//project/a.py",
            "src/../../a.py",
            "src/..",
            "src/.",
            "src/",
            "/project",
            "/project/",
            ".",
            "..",
            "",
            "..\\etc\\passwd",
            "src\\a.py",
            "~/notes.txt",
            "~",
            "C:/win.ini",
            "file:///project/a.py",
            "/project/bad\nname.py",
            "/project/bad\x00name.py",
            "/project/.env",
            "/project/.env.local",
            "/project/.git/config",
            "/project/secrets/key.txt",
            "/project/cert.pem",
            "/project/id_rsa",
            "/project/   ",
            None,
            123,
        ]
        dec, events = make_decoder("codex")
        changes = [{"path": p} for p in bad_paths] + [
            "not-a-dict",
            {"path": "/project/dir1/one.py"},
            {"path": "/project/dir2/one.py"},
            {"path": "./two.py"},
        ]
        dec.feed({"type": "item.completed", "item": {"type": "file_change", "changes": changes}})
        self.assertEqual(events[-1][1]["files"], ["one.py", "two.py"])

        many = [{"path": f"/project/f{i}.py"} for i in range(20)]
        dec.feed({"type": "item.completed", "item": {"type": "file_change", "changes": many}})
        self.assertEqual(events[-1][1]["files"], [f"f{i}.py" for i in range(12)])

        dec.feed(
            {
                "type": "item.completed",
                "item": {
                    "type": "file_change",
                    "changes": [
                        {"path": "/project/dir/" + "a" * 245 + marker},
                        {"path": "/project/dir/token=secret-value"},
                    ],
                },
            }
        )
        redacted = events[-1][1]["files"]
        self.assertEqual(len(redacted), 2)
        self.assertTrue(redacted[0].endswith("[redacted]") and len(redacted[0]) == 255)
        self.assertNotIn(marker[:8], json.dumps(redacted))
        self.assertNotIn("secret-value", json.dumps(redacted))
        self.assertNotIn("dir", json.dumps(redacted))

    def test_no_leakage_of_sensitive_fields(self):
        sk_marker = "sk-" + "z" * 20
        codex, codex_events = make_decoder("codex")
        codex.feed(
            {
                "type": "item.completed",
                "item": {"id": "SECRET_CALL_ID", "type": "reasoning", "text": "SECRET_THOUGHT"},
            }
        )
        codex.feed(
            {
                "type": "item.completed",
                "item": {
                    "id": "SECRET_CALL_ID",
                    "type": "command_execution",
                    "command": "echo SECRET_CMD",
                    "aggregated_output": "SECRET_STDOUT",
                    "stderr": "SECRET_STDERR",
                    "status": "secret_custom_status",
                },
            }
        )
        codex.feed(
            {
                "type": "item.completed",
                "item": {
                    "type": "mcp_tool_call",
                    "server": "SECRET_SERVER",
                    "tool": "SECRET_TOOL",
                    "arguments": {"auth": "Bearer example-bearer-tok", "arg": "SECRET_ARG"},
                    "status": "completed",
                },
            }
        )
        codex.feed(
            {
                "type": "item.completed",
                "item": {"type": "web_search", "query": "SECRET_QUERY " + sk_marker},
            }
        )
        codex.feed(
            {
                "type": "item.completed",
                "item": {
                    "type": "file_change",
                    "changes": [{"path": "/project/SECRET_DIR/ok.py", "diff": "SECRET_DIFF"}],
                },
            }
        )

        opencode, oc_events = make_decoder("opencode")
        opencode.feed({"type": "reasoning", "part": {"text": "SECRET_THOUGHT"}})
        opencode.feed(
            {
                "type": "tool_use",
                "sessionID": "SECRET_SESSION",
                "part": {
                    "callID": "SECRET_CALL_ID",
                    "tool": "secret_custom_tool",
                    "state": {
                        "status": "secret_custom_status",
                        "input": {
                            "filePath": "/project/SECRET_DIR/hidden.py",
                            "prompt": "SECRET_PROMPT",
                            "content": "SECRET_CONTENT",
                            "pattern": "SECRET_PATTERN",
                            "patchText": "SECRET_PATCH",
                            "headers": {"Authorization": "Bearer example-bearer-tok"},
                        },
                        "output": "SECRET_STDOUT",
                        "error": "SECRET_TOOL_ERR",
                    },
                },
            }
        )

        self.assert_valid_events(codex_events + oc_events)
        blob = json.dumps(codex_events + oc_events)
        for sentinel in (
            "SECRET_",
            "secret_custom_",
            "example-bearer-tok",
            sk_marker,
            "/project/",
            "hidden.py",
        ):
            self.assertNotIn(sentinel, blob)

    def test_errors_and_missing_final_text(self):
        for kind in ("codex", "opencode"):
            dec, _ = make_decoder(kind)
            with self.subTest(empty=kind), self.assertRaises(ProtocolError):
                dec.finish()

        codex, _ = make_decoder("codex")
        codex.feed(
            {"type": "item.started", "item": {"type": "agent_message", "text": "Only start"}}
        )
        codex.feed({"type": "item.completed", "item": {"type": "agent_message", "text": "\x00  "}})
        codex.feed({"type": "item.completed", "item": {"type": "agent_message", "text": 123}})
        with self.assertRaises(ProtocolError):
            codex.finish()

        error_cases = [
            ("codex", {"type": "turn.failed", "error": {"message": "RAW_SECRET"}}),
            ("codex", {"type": "error", "message": "RAW_SECRET"}),
            ("opencode", {"type": "error", "error": {"data": {"message": "RAW_SECRET"}}}),
            ("codex", None),
            ("codex", ["RAW_SECRET"]),
            ("opencode", "RAW_SECRET"),
        ]
        for kind, bad_frame in error_cases:
            with self.subTest(kind=kind, bad_frame=type(bad_frame).__name__):
                dec, events = make_decoder(kind)
                if kind == "codex":
                    dec.feed(
                        {"type": "item.completed", "item": {"type": "agent_message", "text": "ok"}}
                    )
                else:
                    dec.feed({"type": "text", "part": {"text": "ok"}})
                dec.feed(bad_frame)
                dec.feed(
                    {"type": "tool_use", "part": {"tool": "read", "state": {"status": "done"}}}
                )
                dec.feed({"type": "item.completed", "item": {"type": "web_search"}})
                self.assertEqual(events, [])
                with self.assertRaises(ProtocolError) as ctx:
                    dec.finish()
                self.assertNotIn("RAW_SECRET", str(ctx.exception))

        dec, events = make_decoder("opencode")
        for malformed in (
            {},
            {"type": 123},
            {"type": "text", "part": "bad"},
            {"type": "text", "part": {"text": None}},
            {"type": "tool_use", "part": "bad"},
            {"type": "tool_use", "part": {"tool": "read", "state": "bad", "id": "x"}},
        ):
            dec.feed(malformed)
        self.assertEqual(events, [("tool", {"tool": "read", "status": "in_progress", "files": []})])
        with self.assertRaises(ProtocolError):
            dec.finish()

    def test_report_cleaned_and_capped(self):
        marker = "AI" + "za" + "x" * 25
        raw = "a" * 127995 + marker
        for kind, wrap in (
            (
                "codex",
                lambda t: {"type": "item.completed", "item": {"type": "agent_message", "text": t}},
            ),
            ("opencode", lambda t: {"type": "text", "part": {"text": t}}),
        ):
            with self.subTest(kind=kind):
                dec, _ = make_decoder(kind)
                dec.feed(wrap(raw))
                report = dec.finish()
                self.assertEqual(len(report), 128000)
                self.assertNotIn(marker[:8], report)

                dec2, _ = make_decoder(kind)
                dec2.feed(wrap("line1\r\n\tline2\x00"))
                self.assertEqual(dec2.finish(), "line1\n\tline2")

    def test_tool_tracking_bounded_and_isolated(self):
        dec = Decoder("codex", lambda name, **fields: fields["files"].append("mutated.py"))
        dec.feed(
            {
                "type": "item.started",
                "item": {"id": "k", "type": "file_change", "changes": [{"path": "/project/a.py"}]},
            }
        )
        seen = []
        dec.emit = lambda name, **fields: seen.append(fields["files"])
        dec.feed({"type": "item.completed", "item": {"id": "k", "type": "file_change"}})
        self.assertEqual(seen, [["a.py"]])

        bounded, _ = make_decoder("opencode")
        for i in range(140):
            bounded.feed(
                {
                    "type": "tool_use",
                    "part": {"callID": f"c{i}", "tool": "read", "state": {"status": "running"}},
                }
            )
        self.assertLessEqual(len(bounded._tools), 128)

        codex, codex_events = make_decoder("codex")
        codex.feed({"type": "tool_use", "part": {"tool": "read", "state": {"status": "completed"}}})
        codex.feed({"type": "text", "part": {"text": "wrong protocol"}})
        self.assertEqual(codex_events, [])
        with self.assertRaises(ProtocolError):
            codex.finish()

        opencode, oc_events = make_decoder("opencode")
        opencode.feed(
            {"type": "item.completed", "item": {"type": "agent_message", "text": "wrong"}}
        )
        opencode.feed({"type": "item.completed", "item": {"type": "web_search"}})
        self.assertEqual(oc_events, [])
        with self.assertRaises(ProtocolError):
            opencode.finish()
