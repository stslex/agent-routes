"""Offline fixtures for Antigravity readiness and its two local entry points."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from agent_routes import (
    __main__,
    config,
    diagnostics,
    hosts,
    mac_sandbox,
    panel,
    permissions,
)


class DiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = str(self.home / "private-project")
        self.launcher = str(self.home / "private-launcher")
        self.settings = config.defaults()
        self.settings.projects[self.project] = True
        self.enterContext(patch.multiple(config, HOME=self.home, CONFIG=self.home / "settings.json"))
        self.enterContext(patch.object(hosts, "launcher", return_value=self.launcher))
        self.enterContext(patch.object(diagnostics, "BWRAP_ROOTS", (self.home,)))
        self.enterContext(patch.dict(os.environ, {"PATH": str(self.home)}, clear=True))
        self.executable = self.home / "agy"
        self.executable.touch(mode=0o700)
        self.registration = self.home / ".gemini/config/mcp_config.json"

    def register_fixture(self):
        self.registration.parent.mkdir(parents=True, exist_ok=True)
        self.registration.write_text(json.dumps({
            "mcpServers": {"agent-routes": hosts.BY_ID["agy"].entry(self.launcher)},
        }))

    def result(self, project=None):
        value = diagnostics.test_connection("neon", project, settings=self.settings)
        self.assertEqual(value["environment"]["scope"], "local")
        self.assertNotIn(str(self.home), json.dumps(value))
        rows = {}
        for row in value["checks"]:
            self.assertEqual(set(row), {"id", "status", "detail", "repair"})
            self.assertIn(row["status"], {"ok", "missing", "failed", "unchecked"})
            self.assertNotIn(row["id"], rows)
            rows[row["id"]] = row
        return rows

    def test_linux_runs_only_isolated_version_and_help(self):
        self.register_fixture()
        (self.home / "bwrap").touch(mode=0o700)
        scope = self.home / ".config/antigravity/credential-user-scope"
        scope.parent.mkdir(parents=True)
        scope.write_text("fixture credential contents")
        fixture = [
            b"Antigravity CLI v1.5.33-beta\nwarning: /private/path fixture-secret\n",
            b"Commands:\n  login [options]\n  acp [options]    Start ACP\n/private/path fixture-secret\n",
        ]
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(Path, "is_socket", return_value=True),
            patch.object(diagnostics, "_probe", side_effect=fixture) as probe,
        ):
            rows = self.result(self.project)
        self.assertEqual(
            {key: row["status"] for key, row in rows.items()},
            dict.fromkeys(("host_registration", "executable", "version", "acp", "auth",
                           "host_grant", "recipient_grant"), "ok"),
        )
        self.assertIn("1.5.33", rows["version"]["detail"])
        self.assertNotIn("beta", json.dumps(rows))
        self.assertNotIn("/private/path", json.dumps(rows))
        self.assertNotIn("fixture-secret", json.dumps(rows))
        self.assertEqual([call.args[0][-1] for call in probe.call_args_list], ["--version", "--help"])
        for call in probe.call_args_list:
            argv = call.args[0]
            self.assertIn("--unshare-all", argv)
            self.assertNotIn("--share-net", argv)
            self.assertNotIn(self.project, argv)

    def test_linux_does_not_run_an_isolator_outside_system_roots(self):
        (self.home / "bwrap").touch(mode=0o700)
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(diagnostics, "BWRAP_ROOTS", (self.home / "system",)),
            patch.object(diagnostics, "_probe") as probe,
        ):
            rows = self.result()
        self.assertEqual(rows["executable"]["status"], "ok")
        self.assertEqual(rows["version"]["status"], "unchecked")
        self.assertEqual(rows["acp"]["status"], "unchecked")
        probe.assert_not_called()

    def test_registration_is_independent_of_cli_and_project(self):
        self.register_fixture()
        self.executable.unlink()
        with patch.object(sys, "platform", "linux"), patch.object(diagnostics, "_probe") as probe:
            rows = self.result()
        self.assertEqual(rows["host_registration"]["status"], "ok")
        self.assertEqual(rows["executable"]["status"], "missing")
        for key in ("version", "acp", "host_grant", "recipient_grant"):
            self.assertEqual(rows[key]["status"], "unchecked")
        probe.assert_not_called()

    def test_macos_sandbox_wrapper_and_selected_auth(self):
        sandbox = self.home / "sandbox-exec"
        sandbox.touch(mode=0o700)
        version = self.home / "Caskroom/antigravity-cli/1.5"
        wrapper = version / ".homebrew-command-wrappers/agy"
        wrapper.parent.mkdir(parents=True)
        wrapper.touch(mode=0o700)
        native = version / "antigravity"
        native.touch(mode=0o700)
        self.executable.unlink()
        self.executable.symlink_to(wrapper)

        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(mac_sandbox, "SANDBOX", str(sandbox)),
            patch.dict(os.environ, {"GEMINI_API_KEY": "fixture-api-key"}),
            patch.object(diagnostics, "_probe", return_value=b"") as probe,
            patch.object(mac_sandbox, "verify_antigravity") as signature,
        ):
            rows = self.result()
            self.assertEqual(rows["auth"]["status"], "ok")
            self.assertEqual(rows["mac_sandbox"]["status"], "ok")
            self.assertEqual(rows["mac_wrapper"]["status"], "ok")
            self.assertEqual(rows["version"]["status"], "failed")
            self.assertEqual(rows["acp"]["status"], "missing")
            self.assertEqual([c.args[0][-1] for c in probe.call_args_list],
                             ["/usr/bin/true", "--version", "--help"])
            for call in probe.call_args_list[1:]:
                self.assertEqual(call.args[0][-2], str(native))
                self.assertNotIn("network", call.args[0][-3])
            signature.assert_not_called()
            self.settings.targets["neon"].google_login = True
            rows = self.result()
            self.assertEqual(rows["auth"]["status"], "missing")
            self.assertEqual(rows["google_signature"]["status"], "ok")
            signature.assert_called_once_with(str(native))
            signature.side_effect = ValueError("private-signature-error")
            for path in (
                self.home / "Library/Application Support/Antigravity/credential-user-scope",
                self.home / "Library/Keychains/login.keychain-db",
            ):
                path.parent.mkdir(parents=True)
                path.touch()
            with patch.dict(os.environ, {"PATH": str(self.home)}, clear=True):
                rows = self.result()
                self.assertEqual(rows["auth"]["status"], "ok")
                self.assertEqual(rows["google_signature"]["status"], "failed")
                self.assertNotIn("private-signature-error", str(rows))
            native.unlink()
            probe.reset_mock()
            rows = self.result()
            self.assertEqual(rows["mac_wrapper"]["status"], "failed")
            self.assertEqual(rows["google_signature"]["status"], "unchecked")
            self.assertEqual(rows["version"]["status"], "unchecked")
            probe.assert_called_once()

    def test_login_override_checks_effective_grant_without_editing_catalog(self):
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(diagnostics, "_mac_prefix", return_value=None),
            patch.object(mac_sandbox, "google_paths", return_value=()) as login,
        ):
            target = self.settings.targets["neon"]
            pin = permissions.resolve("neon", target).fingerprint
            self.settings.policies[self.project] = config.ProjectPolicy(workers={"neon": pin})
            saved = self.settings.model_dump()
            report = diagnostics.test_connection("neon", self.project, settings=self.settings, agy_login="google")
            rows = {row["id"]: row for row in report["checks"]}
            self.assertIn("saved login mode is Gemini API key", rows["login"]["detail"])
            self.assertIn("Checking Google login", rows["login"]["detail"])
            self.assertEqual(rows["auth"]["status"], "ok")
            self.assertEqual(rows["recipient_grant"]["status"], "failed")
            login.assert_called_once()
            self.assertEqual(self.settings.model_dump(), saved)
            self.assertEqual(self.result(self.project)["auth"]["status"], "missing")

    def test_doctor_gemini_override_is_local_only(self):
        self.settings.targets["neon"].google_login = True
        config.save(self.settings)
        saved = config.CONFIG.read_bytes()
        argv = ["agent-routes", "doctor", "--integration", "neon", "--agy-login", "gemini"]
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(diagnostics, "_mac_prefix", return_value=None),
            patch.object(mac_sandbox, "google_paths") as login,
        ):
            for options in ([], ["--json"]):
                with patch.object(sys, "argv", argv + options), redirect_stdout(io.StringIO()) as output:
                    __main__.main()
                self.assertIn("Checking Gemini API key", output.getvalue())
                self.assertIn("GEMINI_API_KEY", output.getvalue())
            login.assert_not_called()
        self.assertEqual(config.CONFIG.read_bytes(), saved)

    def test_macos_never_runs_the_client_when_sandbox_fails(self):
        sandbox = self.home / "sandbox-exec"
        sandbox.touch(mode=0o700)
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(mac_sandbox, "SANDBOX", str(sandbox)),
            patch.object(diagnostics, "_probe", return_value=None) as probe,
        ):
            rows = self.result()
        self.assertEqual(rows["mac_sandbox"]["status"], "failed")
        self.assertEqual(rows["mac_wrapper"]["status"], "ok")
        self.assertEqual(rows["version"]["status"], "unchecked")
        self.assertEqual(rows["acp"]["status"], "unchecked")
        probe.assert_called_once()

    def test_strict_host_grant_and_recipient_pin_are_independent(self):
        with patch.object(sys, "platform", "darwin"):
            pin = permissions.resolve("neon", self.settings.targets["neon"]).fingerprint
            policy = config.ProjectPolicy(workers={"neon": pin})
            self.settings.policies[self.project] = policy
            rows = self.result(self.project)
            self.assertEqual(rows["auth"]["status"], "missing")
            self.assertEqual(rows["host_grant"]["status"], "missing")
            self.assertEqual(rows["recipient_grant"]["status"], "ok")
            policy.hosts.append("agy")
            policy.workers["neon"] = "0" * 64
            rows = self.result(self.project)
            self.assertEqual(rows["host_grant"]["status"], "ok")
            self.assertEqual(rows["recipient_grant"]["status"], "failed")
            policy.workers.clear()
            self.assertEqual(self.result(self.project)["recipient_grant"]["status"], "missing")
            self.assertEqual(self.result(self.project + "/other")["host_grant"]["status"], "missing")

    def test_panel_and_doctor_read_saved_settings_and_agree(self):
        config.write_json(config.CONFIG, self.settings.model_dump())
        request = {"action": "test_connection", "integration": "neon", "project": self.project}
        argv = ["agent-routes", "doctor", "--json", "--integration", "neon", "--project", self.project]
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "argv", argv),
            redirect_stdout(io.StringIO()) as output,
        ):
            session = panel.Session()
            value = session.handle(request)
            __main__.main()
            self.assertEqual(json.loads(output.getvalue()), value)
            self.assertIsNone(session.catalog)
            self.assertNotIn(str(self.home), json.dumps(value))
            invalid = session.handle({**request, "integration": str(self.home)})
            self.assertEqual(invalid["checks"][0]["id"], "integration")
            self.assertNotIn(str(self.home), json.dumps(invalid))

    def test_panel_rejects_changed_saved_login_before_displaying_local_checks(self):
        config.save(self.settings)
        session = panel.Session()
        session.handle({"action": "load"})
        self.settings.targets["neon"].google_login = True
        config.save(self.settings)
        with self.assertRaisesRegex(ValueError, "Reload settings"):
            session.handle({"action": "test_connection", "integration": "neon"})

    def test_invalid_settings_and_indeterminate_help_do_not_leak_details(self):
        config.CONFIG.write_text('{"targets": "fixture-secret"}')
        report = diagnostics.test_connection("neon")
        self.assertEqual(report["checks"][0]["status"], "failed")
        self.assertNotIn("fixture-secret", json.dumps(report))

        (self.home / "bwrap").touch(mode=0o700)
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(diagnostics, "_probe", side_effect=[None, b"Usage: agy [options]\n"]) as probe,
        ):
            rows = self.result()
        self.assertEqual(rows["version"]["status"], "failed")
        self.assertEqual(rows["acp"]["status"], "missing")
        self.assertEqual(probe.call_count, 2)


class ProbeTest(unittest.TestCase):
    def test_local_probe_has_a_neutral_directory_and_clean_environment(self):
        code = ("import os, sys; "
                "print(os.getcwd(), os.getenv('FIXTURE_SECRET'), len(sys.stdin.read()))")
        with patch.dict(os.environ, {"FIXTURE_SECRET": "fixture-value"}):
            self.assertEqual(diagnostics._probe([sys.executable, "-c", code]), b"/ None 0\n")

    def test_probe_rejects_excess_output_and_timeout(self):
        with patch.object(diagnostics, "PROBE_LIMIT", 256):
            self.assertIsNone(diagnostics._probe([sys.executable, "-c", "print('x' * 4096)"]))
        with patch.object(diagnostics, "PROBE_TIMEOUT", 0.1):
            self.assertIsNone(diagnostics._probe([sys.executable, "-c", "import time; time.sleep(5)"]))
