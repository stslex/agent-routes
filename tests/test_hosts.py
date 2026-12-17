"""Tests for safe, idempotent local MCP host detection and registration."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tomllib

from agent_routes import config, hosts, jsonc


class HostsTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.exe = "/usr/local/bin/agent-routes"
        self.enterContext(patch.multiple(config, HOME=self.home, CONFIG=self.home / "config.json"))
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("CODEX_HOME", "XDG_CONFIG_HOME", "OPENCODE_CONFIG")
        }
        env["HOME"] = str(self.home)
        env["PATH"] = ""
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.enterContext(patch.object(hosts.discovery, "which", return_value=None))

    def by_id(self, executable: str | None = None) -> dict[str, dict]:
        rows = hosts.detect(self.exe if executable is None else executable)
        return {row["id"]: row for row in rows}

    def write(self, rel: str, text: str) -> Path:
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_detect_missing_and_no_writes(self):
        with patch.object(config, "atomic") as atomic:
            rows = hosts.detect(self.exe)
        atomic.assert_not_called()
        self.assertEqual([r["id"] for r in rows], ["codex", "agy", "opencode", "zcode"])
        expected_paths = {
            "codex": str(self.home / ".codex/config.toml"),
            "zcode": str(self.home / ".zcode/cli/config.json"),
            "agy": str(self.home / ".gemini/config/mcp_config.json"),
            "opencode": str(self.home / ".config/opencode/opencode.jsonc"),
        }
        expected_names = {
            "codex": "Codex",
            "agy": "Antigravity",
            "opencode": "OpenCode 2",
            "zcode": "ZCode · Z.ai",
        }
        for row in rows:
            self.assertEqual(set(row), {"id", "name", "path", "detected", "state", "message"})
            self.assertEqual(row["name"], expected_names[row["id"]])
            self.assertEqual(row["path"], expected_paths[row["id"]])
            self.assertTrue(Path(row["path"]).is_absolute())
            self.assertIs(row["detected"], False)
            self.assertEqual(row["state"], "missing")
            self.assertIsInstance(row["message"], str)
            self.assertTrue(row["message"])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_zcode_global_and_shared_preservation(self):
        path = self.write(".zcode/cli/config.json", '{"hooks":{"enabled":false}}')
        shared = self.write(".agents/mcp.json", '{"mcpServers":{"other":{}}}')
        with self.assertRaises(ValueError):
            hosts.install("zcode", self.exe)
        self.assertEqual(self.by_id()["zcode"]["state"], "conflict")
        shared.unlink()
        hosts.install("zcode", self.exe)
        parsed = json.loads(path.read_bytes())
        self.assertEqual(
            parsed["mcp"]["servers"]["agent-routes"],
            {"command": self.exe, "args": ["mcp", "--host", "zcode"]},
        )
        self.assertFalse(parsed["hooks"]["enabled"])
        self.assertEqual(self.by_id()["zcode"]["state"], "installed")

    def test_zcode_fallback_conflicts_only_after_detection(self):
        shared = self.write(".agents/mcp.json", '{"mcpServers":{"other":{}}}')
        row = self.by_id()["zcode"]
        self.assertFalse(row["detected"])
        self.assertEqual(row["state"], "missing")
        with self.assertRaises(ValueError):
            hosts.install("zcode", self.exe)
        native = self.write(".zcode/cli/config.json", "{broken")
        self.assertIn("malformed", self.by_id()["zcode"]["message"])
        native.write_text("{}")
        shared.unlink()
        insert = jsonc.insert

        def race(text, keys, value):
            shared.write_text('{"mcpServers":{"other":{}}}')
            return insert(text, keys, value)

        with patch.object(jsonc, "insert", side_effect=race), self.assertRaises(ValueError):
            hosts.install("zcode", self.exe)
        self.assertEqual(native.read_text(), "{}")

    def test_detect_via_which(self):
        with patch.object(
            hosts.discovery, "which", side_effect=lambda b: f"/usr/bin/{b}" if b == "codex" else None
        ):
            rows = self.by_id()
        self.assertTrue(rows["codex"]["detected"])
        self.assertEqual(rows["codex"]["state"], "available")
        self.assertFalse(rows["agy"]["detected"])
        self.assertEqual(rows["agy"]["state"], "missing")
        self.assertFalse(rows["opencode"]["detected"])
        self.assertEqual(rows["opencode"]["state"], "missing")
        self.assertEqual(list(self.home.iterdir()), [])

    def test_env_overrides_and_relative_ignored(self):
        with patch.dict(
            os.environ,
            {
                "CODEX_HOME": "relative-codex",
                "XDG_CONFIG_HOME": "relative-xdg",
                "OPENCODE_CONFIG": "relative-opencode.json",
            },
        ):
            rows = self.by_id()
            self.assertEqual(rows["codex"]["path"], str(self.home / ".codex/config.toml"))
            self.assertEqual(
                rows["opencode"]["path"], str(self.home / ".config/opencode/opencode.jsonc")
            )
            with (
                patch.object(config, "register", wraps=config.register) as register,
                patch.object(config, "atomic", wraps=config.atomic) as atomic,
            ):
                hosts.install("codex", self.exe)
            register.assert_not_called()
            self.assertEqual(atomic.call_args[0][0], self.home / ".codex/config.toml")

        (self.home / ".codex/config.toml").unlink()
        with (
            patch.dict(os.environ, {"CODEX_HOME": ""}),
            patch.object(config, "register", wraps=config.register) as register,
        ):
            hosts.install("codex", self.exe)
        register.assert_not_called()
        self.assertTrue((self.home / ".codex/config.toml").is_file())

        with patch.dict(os.environ, {"OPENCODE_CONFIG": str(self.home / "a/../b/oc.json")}):
            self.assertEqual(
                self.by_id()["opencode"]["path"],
                str(self.home / ".config/opencode/opencode.jsonc"),
            )

        codex_dir = self.home / "custom-codex"
        xdg_dir = self.home / "custom-xdg"
        with patch.dict(
            os.environ, {"CODEX_HOME": str(codex_dir), "XDG_CONFIG_HOME": str(xdg_dir)}
        ):
            rows = self.by_id()
            self.assertEqual(rows["codex"]["path"], str(codex_dir / "config.toml"))
            self.assertEqual(rows["opencode"]["path"], str(xdg_dir / "opencode/opencode.jsonc"))
            self.assertEqual(rows["agy"]["path"], str(self.home / ".gemini/config/mcp_config.json"))
            hosts.install("codex", self.exe)
            self.assertTrue((codex_dir / "config.toml").is_file())

        override = self.home / "explicit.json"
        self.write("explicit.jsonc", "{}\n")
        with patch.dict(
            os.environ,
            {"XDG_CONFIG_HOME": str(xdg_dir), "OPENCODE_CONFIG": str(override)},
        ):
            self.assertEqual(self.by_id()["opencode"]["path"], str(override))
            self.assertFalse(self.by_id()["opencode"]["detected"])
            hosts.install("opencode", self.exe)
            self.assertTrue(override.is_file())
            self.assertEqual(self.by_id()["opencode"]["state"], "installed")

    def test_install_fresh_and_idempotent(self):
        with patch.object(hosts.discovery, "which", side_effect=lambda b: f"/usr/bin/{b}"):
            hosts.install("codex", self.exe)
            hosts.install("agy", self.exe)
            hosts.install("opencode", self.exe)

            codex_path = self.home / ".codex/config.toml"
            agy_path = self.home / ".gemini/config/mcp_config.json"
            oc_path = self.home / ".config/opencode/opencode.jsonc"
            self.assertFalse((self.home / ".config/opencode/opencode.json").exists())

            self.assertEqual(
                tomllib.loads(codex_path.read_text("utf-8"))["mcp_servers"]["agent-routes"],
                {"command": self.exe, "args": ["mcp"]},
            )
            self.assertEqual(
                json.loads(agy_path.read_text("utf-8")),
                {
                    "mcpServers": {
                        "agent-routes": {"command": self.exe, "args": ["mcp", "--host", "agy"]}
                    }
                },
            )
            self.assertEqual(
                jsonc.loads(oc_path.read_text("utf-8")),
                {
                    "mcp": {
                        "servers": {
                            "agent-routes": {
                                "type": "local",
                                "command": [self.exe, "mcp", "--host", "opencode"],
                            }
                        }
                    }
                },
            )
            rows = self.by_id()
            for host_id in ("codex", "agy", "opencode"):
                self.assertTrue(rows[host_id]["detected"])
                self.assertEqual(rows[host_id]["state"], "installed")

            before = {p: (p.read_bytes(), p.stat().st_ino) for p in (codex_path, agy_path, oc_path)}
            with patch.object(config, "atomic") as atomic:
                for host_id in ("codex", "agy", "opencode"):
                    self.assertIsNone(hosts.install(host_id, self.exe))
            atomic.assert_not_called()
            for p, expected in before.items():
                self.assertEqual((p.read_bytes(), p.stat().st_ino), expected)

    def test_install_when_undetected_creates_config(self):
        self.assertEqual(self.by_id()["agy"]["state"], "missing")
        hosts.install("agy", self.exe)
        row = self.by_id()["agy"]
        self.assertTrue(row["detected"])
        self.assertEqual(row["state"], "installed")

    def test_preserves_content_comments_and_existing_opencode_json(self):
        codex_initial = '# keep codex\n[mcp_servers.other]\ncommand = "other"\nthreshold = nan\n'
        codex_path = self.write(".codex/config.toml", codex_initial)
        hosts.install("codex", self.exe)
        self.assertTrue(codex_path.read_text("utf-8").startswith(codex_initial))

        agy_initial = (
            '{\n  // keep agy\n  "mcpServers": {\n    "other": {"command": "/bin/other"}\n  }\n}\n'
        )
        agy_path = self.write(".gemini/config/mcp_config.json", agy_initial)
        hosts.install("agy", self.exe)
        agy_after = agy_path.read_text("utf-8")
        self.assertIn("// keep agy", agy_after)
        self.assertEqual(
            jsonc.loads(agy_after)["mcpServers"],
            {
                "other": {"command": "/bin/other"},
                "agent-routes": {"command": self.exe, "args": ["mcp", "--host", "agy"]},
            },
        )

        oc_jsonc_initial = '{\n  // keep line\n  /* keep block */\n  "theme": "dark"\n}\n'
        oc_jsonc = self.write(".config/opencode/opencode.jsonc", oc_jsonc_initial)
        hosts.install("opencode", self.exe)
        oc_after = oc_jsonc.read_text("utf-8")
        self.assertIn("// keep line", oc_after)
        self.assertIn("/* keep block */", oc_after)
        parsed = jsonc.loads(oc_after)
        self.assertEqual(parsed["theme"], "dark")
        self.assertEqual(
            parsed["mcp"]["servers"]["agent-routes"],
            {"type": "local", "command": [self.exe, "mcp", "--host", "opencode"]},
        )
        oc_jsonc.unlink()

        oc_json = self.write(
            ".config/opencode/opencode.json",
            json.dumps({"mcp": {"servers": {"other": {"type": "local", "command": ["x"]}}}}) + "\n",
        )
        self.assertEqual(self.by_id()["opencode"]["path"], str(oc_json))
        hosts.install("opencode", self.exe)
        self.assertFalse(oc_jsonc.exists())
        self.assertIn("agent-routes", jsonc.loads(oc_json.read_text("utf-8"))["mcp"]["servers"])
        self.assertIn("other", jsonc.loads(oc_json.read_text("utf-8"))["mcp"]["servers"])
        self.assertEqual(self.by_id()["opencode"]["state"], "installed")

    def test_opencode_ambiguous_files_and_legacy_entry(self):
        a = self.write(".config/opencode/opencode.jsonc", "{}\n")
        b = self.write(".config/opencode/opencode.json", "{}\n")
        row = self.by_id()["opencode"]
        self.assertTrue(row["detected"])
        self.assertEqual(row["state"], "conflict")
        with self.assertRaises(ValueError):
            hosts.install("opencode", self.exe)
        self.assertEqual(a.read_text("utf-8"), "{}\n")
        self.assertEqual(b.read_text("utf-8"), "{}\n")

        b.unlink()
        legacy = '{"mcp": {"agent-routes": {"type": "local", "command": ["/bin/x"]}}}\n'
        a.write_text(legacy, encoding="utf-8")
        self.assertEqual(self.by_id()["opencode"]["state"], "conflict")
        with self.assertRaises(ValueError):
            hosts.install("opencode", self.exe)
        self.assertEqual(a.read_text("utf-8"), legacy)

    def test_conflicts_and_collisions(self):
        hosts.install("codex", self.exe)
        hosts.install("agy", self.exe)
        hosts.install("opencode", self.exe)
        for host_id in ("codex", "agy", "opencode"):
            self.assertEqual(self.by_id("/usr/bin/other")[host_id]["state"], "conflict")
            with self.assertRaises(ValueError):
                hosts.install(host_id, "/usr/bin/other")

        cases = [
            (
                ".codex/config.toml",
                "codex",
                (
                    f'[mcp_servers.agent-routes]\ncommand = "{self.exe}"\n'
                    'args = ["mcp", "--host", "codex"]\n'
                ),
            ),
            (".codex/config.toml", "codex", 'mcp_servers = { other = { command = "x" } }\n'),
            (".codex/config.toml", "codex", 'mcp_servers = "bad"\n'),
            (
                ".codex/config.toml",
                "codex",
                (
                    f'[mcp_servers.agent-routes]\ncommand = "{self.exe}"\n'
                    'args = ["mcp"]\nenv = { TOKEN = "example" }\n'
                ),
            ),
            (
                ".gemini/config/mcp_config.json",
                "agy",
                json.dumps(
                    {"mcpServers": {"agent-routes": {"command": self.exe, "args": ["mcp"]}}}
                ),
            ),
            (
                ".gemini/config/mcp_config.json",
                "agy",
                '{"mcpServers": {"Agent-Routes": {"command": "/bin/x"}}}\n',
            ),
            (".gemini/config/mcp_config.json", "agy", '{"mcpServers": []}\n'),
            (".gemini/config/mcp_config.json", "agy", '{"mcpServers": {"agent-routes": "bad"}}\n'),
            (
                ".config/opencode/opencode.jsonc",
                "opencode",
                json.dumps(
                    {
                        "mcp": {
                            "servers": {
                                "agent-routes": {"command": [self.exe, "mcp", "--host", "opencode"]}
                            }
                        }
                    }
                ),
            ),
            (".config/opencode/opencode.jsonc", "opencode", '{"mcp": {"servers": []}}\n'),
        ]
        for rel, host_id, content in cases:
            with self.subTest(host=host_id, content=content):
                path = self.write(rel, content)
                row = self.by_id()[host_id]
                self.assertEqual(row["state"], "conflict")
                self.assertNotIn("example", row["message"])
                with self.assertRaises(ValueError) as ctx:
                    hosts.install(host_id, self.exe)
                self.assertNotIn("example", str(ctx.exception))
                self.assertEqual(path.read_text("utf-8"), content)

    def test_disabled_and_explicit_enabled(self):
        disabled_cases = [
            (
                ".codex/config.toml",
                "codex",
                f'[mcp_servers.agent-routes]\ncommand = "{self.exe}"\nargs = ["mcp"]\nenabled = false\n',
            ),
            (
                ".gemini/config/mcp_config.json",
                "agy",
                json.dumps(
                    {
                        "mcpServers": {
                            "agent-routes": {
                                "command": self.exe,
                                "args": ["mcp", "--host", "agy"],
                                "disabled": True,
                            }
                        }
                    }
                ),
            ),
            (
                ".config/opencode/opencode.jsonc",
                "opencode",
                json.dumps(
                    {
                        "mcp": {
                            "servers": {
                                "agent-routes": {
                                    "type": "local",
                                    "command": [self.exe, "mcp", "--host", "opencode"],
                                    "enabled": False,
                                }
                            }
                        }
                    }
                ),
            ),
        ]
        for rel, host_id, content in disabled_cases:
            path = self.write(rel, content)
            self.assertEqual(self.by_id()[host_id]["state"], "disabled")
            with self.assertRaises(ValueError):
                hosts.install(host_id, self.exe)
            self.assertEqual(path.read_text("utf-8"), content)

        self.write(
            ".gemini/config/mcp_config.json",
            json.dumps(
                {
                    "mcpServers": {
                        "agent-routes": {
                            "command": self.exe,
                            "args": ["mcp", "--host", "agy"],
                            "disabled": "yes",
                        }
                    }
                }
            ),
        )
        self.assertEqual(self.by_id()["agy"]["state"], "conflict")

        self.write(
            ".codex/config.toml",
            f'[mcp_servers.agent-routes]\ncommand = "{self.exe}"\nargs = ["mcp"]\nenabled = true\n',
        )
        self.assertEqual(self.by_id()["codex"]["state"], "installed")
        with patch.object(config, "atomic") as atomic:
            hosts.install("codex", self.exe)
        atomic.assert_not_called()

    def test_malformed_and_no_secrets_in_errors(self):
        secret = "test-value"
        codex_path = self.write(".codex/config.toml", f'api_key = "{secret}"\n[broken\n')
        row = self.by_id()["codex"]
        self.assertEqual(row["state"], "conflict")
        self.assertNotIn(secret, row["message"])
        with self.assertRaises(ValueError) as ctx:
            hosts.install("codex", self.exe)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertIsNone(ctx.exception.__context__)
        self.assertIn(secret, codex_path.read_text("utf-8"))

        agy_path = self.write(".gemini/config/mcp_config.json", "{broken")
        self.assertEqual(self.by_id()["agy"]["state"], "conflict")
        with self.assertRaises(ValueError):
            hosts.install("agy", self.exe)
        self.assertEqual(agy_path.read_text("utf-8"), "{broken")

        self.write(".gemini/config/mcp_config.json", "[]")
        self.assertEqual(self.by_id()["agy"]["state"], "conflict")

        agy_path.write_bytes(b"\xff\xfe")
        self.assertEqual(self.by_id()["agy"]["state"], "conflict")
        with self.assertRaises(ValueError):
            hosts.install("agy", self.exe)
        self.assertEqual(agy_path.read_bytes(), b"\xff\xfe")

        agy_path.write_text('{"keep": 1}\n', encoding="utf-8")
        with patch.object(jsonc, "loads", side_effect=ValueError(f"bad token={secret}")):
            self.assertNotIn(secret, self.by_id()["agy"]["message"])
            with self.assertRaises(ValueError) as ctx:
                hosts.install("agy", self.exe)
            self.assertNotIn(secret, str(ctx.exception))
            self.assertIsNone(ctx.exception.__context__)

        with patch.object(jsonc, "insert", side_effect=ValueError(f"bad token={secret}")):
            with self.assertRaises(ValueError) as ctx:
                hosts.install("agy", self.exe)
            self.assertNotIn(secret, str(ctx.exception))
            self.assertIsNone(ctx.exception.__context__)

        with patch.object(config, "atomic", side_effect=OSError(f"disk {secret}")):
            with self.assertRaises(ValueError) as ctx:
                hosts.install("agy", self.exe)
            self.assertNotIn(secret, str(ctx.exception))
            self.assertIsNone(ctx.exception.__context__)

        codex_path.unlink()
        with patch.object(config, "atomic", side_effect=ValueError(f"raw {secret}")):
            with self.assertRaises(ValueError) as ctx:
                hosts.install("codex", self.exe)
            self.assertNotIn(secret, str(ctx.exception))
            self.assertIsNone(ctx.exception.__context__)

        dropped = json.dumps(
            {
                "mcpServers": {
                    "agent-routes": {"command": self.exe, "args": ["mcp", "--host", "agy"]}
                }
            }
        )
        with patch.object(jsonc, "insert", return_value=dropped), self.assertRaises(ValueError):
            hosts.install("agy", self.exe)
        self.assertEqual(agy_path.read_text("utf-8"), '{"keep": 1}\n')

    def test_symlinks_managed_and_special_files(self):
        target = self.write("source.toml", "# managed\n")
        codex_path = self.home / ".codex/config.toml"
        codex_path.parent.mkdir(parents=True)
        codex_path.symlink_to(target)
        row = self.by_id()["codex"]
        self.assertTrue(row["detected"])
        self.assertEqual(row["state"], "managed")
        with self.assertRaises(ValueError):
            hosts.install("codex", self.exe)
        self.assertEqual(target.read_text("utf-8"), "# managed\n")

        codex_path.unlink()
        codex_path.symlink_to(self.home / "missing-target.toml")
        self.assertTrue(self.by_id()["codex"]["detected"])
        self.assertEqual(self.by_id()["codex"]["state"], "managed")
        with self.assertRaises(ValueError):
            hosts.install("codex", self.exe)

        real_dir = self.home / "real-gemini"
        real_dir.mkdir()
        (self.home / ".gemini").symlink_to(real_dir)
        self.assertEqual(self.by_id()["agy"]["state"], "managed")
        with self.assertRaises(ValueError):
            hosts.install("agy", self.exe)
        self.assertEqual(list(real_dir.iterdir()), [])

        ro_file = self.write(".config/opencode/opencode.jsonc", "{}\n")
        ro_file.chmod(0o444)
        self.addCleanup(lambda: ro_file.exists() and ro_file.chmod(0o600))
        self.assertEqual(self.by_id()["opencode"]["state"], "managed")
        with self.assertRaises(ValueError):
            hosts.install("opencode", self.exe)
        self.assertEqual(ro_file.read_text("utf-8"), "{}\n")
        ro_file.chmod(0o600)
        ro_file.unlink()

        ro_dir = self.home / ".config/opencode"
        ro_dir.chmod(0o500)
        self.addCleanup(lambda: ro_dir.exists() and ro_dir.chmod(0o700))
        self.assertEqual(self.by_id()["opencode"]["state"], "managed")
        with self.assertRaises(ValueError):
            hosts.install("opencode", self.exe)
        ro_dir.chmod(0o700)

        with patch.dict(os.environ, {"OPENCODE_CONFIG": "/nix/store/demo/opencode.jsonc"}):
            self.assertEqual(self.by_id()["opencode"]["state"], "managed")
            with self.assertRaises(ValueError):
                hosts.install("opencode", self.exe)

        (self.home / ".gemini").unlink()
        (self.home / ".gemini/config/mcp_config.json").mkdir(parents=True)
        self.assertEqual(self.by_id()["agy"]["state"], "conflict")
        with self.assertRaises(ValueError):
            hosts.install("agy", self.exe)

        blocker = self.write("blocker", "file")
        with patch.dict(os.environ, {"CODEX_HOME": str(blocker)}):
            self.assertEqual(self.by_id()["codex"]["state"], "conflict")
            with self.assertRaises(ValueError):
                hosts.install("codex", self.exe)

        big = self.write(".config/opencode/opencode.jsonc", "{}\n")
        big.write_bytes(b" " * (hosts.MAX_BYTES + 1))
        self.assertEqual(self.by_id()["opencode"]["state"], "conflict")
        with self.assertRaises(ValueError):
            hosts.install("opencode", self.exe)
        big.unlink()

        if hasattr(os, "mkfifo"):
            fifo = self.home / ".config/opencode/opencode.jsonc"
            os.mkfifo(fifo)
            self.assertEqual(self.by_id()["opencode"]["state"], "conflict")
            with self.assertRaises(ValueError):
                hosts.install("opencode", self.exe)

    def test_concurrent_changes_refused(self):
        codex_path = self.write(".codex/config.toml", "# aaa\n")
        real_toml = tomllib.loads
        mutated = [False]

        def mutate_codex(text: str):
            if "[mcp_servers.agent-routes]" in text and not mutated[0]:
                mutated[0] = True
                codex_path.write_text("# bbb\n", encoding="utf-8")
            return real_toml(text)

        with (
            patch.object(tomllib, "loads", side_effect=mutate_codex),
            self.assertRaises(ValueError),
        ):
            hosts.install("codex", self.exe)
        self.assertEqual(codex_path.read_text("utf-8"), "# bbb\n")

        codex_path.unlink()
        created = [False]

        def create_codex(text: str):
            if "[mcp_servers.agent-routes]" in text and not created[0]:
                created[0] = True
                codex_path.write_text("# new\n", encoding="utf-8")
            return real_toml(text)

        with (
            patch.object(tomllib, "loads", side_effect=create_codex),
            self.assertRaises(ValueError),
        ):
            hosts.install("codex", self.exe)
        self.assertEqual(codex_path.read_text("utf-8"), "# new\n")

        agy_path = self.write(".gemini/config/mcp_config.json", '{"a": 1}\n')
        real_insert = jsonc.insert

        def mutate_agy(text, path, value):
            agy_path.write_text('{"a": 2}\n', encoding="utf-8")
            return real_insert(text, path, value)

        with patch.object(jsonc, "insert", side_effect=mutate_agy), self.assertRaises(ValueError):
            hosts.install("agy", self.exe)
        self.assertEqual(agy_path.read_text("utf-8"), '{"a": 2}\n')

        target = self.write("target.json", '{"a": 1}\n')

        def symlink_agy(text, path, value):
            agy_path.unlink()
            agy_path.symlink_to(target)
            return real_insert(text, path, value)

        with patch.object(jsonc, "insert", side_effect=symlink_agy), self.assertRaises(ValueError):
            hosts.install("agy", self.exe)
        self.assertTrue(agy_path.is_symlink())
        self.assertEqual(target.read_text("utf-8"), '{"a": 1}\n')

        oc_jsonc = self.write(".config/opencode/opencode.jsonc", '{"theme": "dark"}\n')
        oc_json = self.home / ".config/opencode/opencode.json"

        def add_sibling(text, path, value):
            oc_json.write_text('{"theme": "light"}\n', encoding="utf-8")
            return real_insert(text, path, value)

        with patch.object(jsonc, "insert", side_effect=add_sibling), self.assertRaises(ValueError):
            hosts.install("opencode", self.exe)
        self.assertEqual(oc_jsonc.read_text("utf-8"), '{"theme": "dark"}\n')

    def test_invalid_arguments(self):
        for bad_host in ("claude", "", None):
            with self.assertRaises(ValueError):
                hosts.install(bad_host, self.exe)  # type: ignore[arg-type]
        for bad_exe in (
            "",
            "   ",
            "agent-routes",
            "./agent-routes",
            "/bin/agent-routes\n",
            "/bin/agent-routes\x00",
            "/bin/agent-routes/",
            "/bin/../bin/agent-routes",
            " /bin/agent-routes",
            "/bin/agent-routes ",
            None,
        ):
            with self.assertRaises(ValueError):
                hosts.install("agy", bad_exe)  # type: ignore[arg-type]
        hosts.install("agy", self.exe)
        self.assertEqual(self.by_id("")["agy"]["state"], "conflict")
        self.assertEqual(self.by_id("relative")["agy"]["state"], "conflict")
        with patch.object(config, "HOME", Path("relative-home")):
            with self.assertRaises(ValueError):
                hosts.detect(self.exe)
            with self.assertRaises(ValueError):
                hosts.install("agy", self.exe)


if __name__ == "__main__":
    unittest.main()
