"""Portable discovery and platform boundaries, without installed clients."""

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from agent_routes import (
    __main__,
    clients,
    config,
    discovery,
    history,
    hosts,
    jobs,
    sandbox,
)


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, {"HOME": str(self.home), "PATH": ""}, clear=True)
        )
        self.enterContext(
            patch.multiple(config, HOME=self.home, CONFIG=self.home / "config.json")
        )
        self.enterContext(patch.object(history, "RUNS", self.home / "runs"))

    def test_client_and_installer_share_search_order(self):
        os.environ["XDG_CONFIG_HOME"] = str(self.home / "Config Directory")
        expected = self.home / "Config Directory/opencode/opencode.jsonc"
        self.assertEqual(clients.opencode_path(), expected)
        self.assertFalse(expected.parent.exists())
        plain = expected.with_suffix(".json")
        config.write_json(plain, {"model": "demo/a"})
        self.assertEqual(clients.opencode_path(), plain)
        self.assertEqual(hosts.detect("/app")[2]["path"], str(plain))
        expected.symlink_to("missing")
        self.assertEqual(hosts.detect("/app")[2]["state"], "conflict")
        with self.assertRaisesRegex(ValueError, "Choose one"):
            clients.opencode_path()
        os.environ["OPENCODE_CONFIG"] = str(plain)
        self.assertEqual(clients.suggestion("opencode"), "demo/a")
        self.assertEqual(hosts.detect("/app")[2]["state"], "available")

    def test_reject_relative_or_traversing_roots(self):
        for raw in ("", "relative", "/unsafe/../ignored", "/bad\nname"):
            with patch.dict(
                os.environ,
                {
                    k: raw
                    for k in (
                        "XDG_STATE_HOME",
                        "XDG_CONFIG_HOME",
                        "XDG_DATA_HOME",
                        "CODEX_HOME",
                    )
                },
            ):
                self.assertEqual(
                    discovery.state_home(self.home), self.home / ".local/state"
                )
                self.assertEqual(
                    discovery.config_home(self.home), self.home / ".config"
                )
                self.assertEqual(
                    discovery.data_home(self.home), self.home / ".local/share"
                )
                self.assertEqual(clients.codex_home(), self.home / ".codex")

    def test_stable_symlink_and_portable_fallback(self):
        os.environ["XDG_STATE_HOME"] = str(self.home / "State")
        cli = self.home / "agent-routes"
        cli.touch(mode=0o700)
        os.environ["PATH"] = str(self.home)
        self.assertEqual(hosts.launcher(), str(cli))
        os.environ["AGENT_ROUTES_BIN"] = "/app/bin/agent-routes"
        self.assertEqual(hosts.launcher(), "/app/bin/agent-routes")
        stable = self.home / "State/agent-routes/current/bin/agent-routes"
        stable.parent.mkdir(parents=True)
        stable.symlink_to(cli)
        self.assertEqual(hosts.launcher(), str(stable))
        os.environ["PATH"] = str(stable.parent)
        self.assertEqual(discovery.command(cli.name), str(stable))
        self.assertEqual(discovery.binary(cli.name), str(cli))

    def test_without_worker_backend_can_inspect_but_never_start(self):
        settings = config.defaults()
        settings.projects[str(self.home)] = False
        config.save(settings)
        with (
            patch.object(sys, "platform", "unsupported"),
            patch.object(jobs, "launch_cli") as launch,
        ):
            with (
                patch.object(sys, "argv", ["agent-routes", "doctor"]),
                redirect_stdout(io.StringIO()) as out,
            ):
                __main__.main()
            self.assertIn("Worker isolation is unavailable on unsupported", out.getvalue())
            self.assertNotIn("bwrap", out.getvalue())
            self.assertEqual(len(hosts.detect("/app")), 4)
            self.assertEqual(history.recent(), [])
            with self.assertRaisesRegex(ValueError, "Worker isolation"):
                jobs.start(
                    "work-glm", self.home, "investigate", [jobs.Task(goal="check")]
                )
            with self.assertRaisesRegex(ValueError, "Worker isolation"):
                sandbox.launch(None, None, None, False, None)
            self.assertFalse(history.RUNS.exists())
            launch.assert_not_called()
