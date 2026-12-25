"""Per-integration transport tests with temporary catalogs and no external network."""

import http.client
import json
import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from agent_routes import (
    clients,
    config,
    discovery,
    grants,
    history,
    identity,
    jobs,
    panel,
    permissions,
    presets,
    proxy,
    relay,
    server,
)


class ProxyTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.multiple(config, HOME=self.home, CONFIG=self.home / "routes.json")
        )
        self.enterContext(patch.object(history, "RUNS", self.home / "runs"))
        self.enterContext(
            patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:8120"}, clear=True)
        )
        self.enterContext(patch.object(discovery, "which", return_value="/mock/client"))
        self.enterContext(patch.object(jobs.sandbox, "backend"))
        self.enterContext(patch.object(jobs, "launch_cli"))
        self.project = str(self.home / "project")
        (self.home / "project/.git").mkdir(parents=True)
        for profile in ("default", "work"):
            directory = discovery.hermes_profile(self.home, profile)
            directory.mkdir(parents=True, exist_ok=True)
            data = (
                {
                    "model": {
                        "provider": "openai-api",
                        "api_mode": "codex_responses",
                        "default": "demo",
                        "base_url": relay.OPENAI_API,
                    }
                }
                if profile == "default"
                else {
                    "model": {"provider": "custom:test", "default": "demo"},
                    "providers": {
                        "test": {
                            "base_url": "https://office.invalid:9443/private",
                            "key_env": "TEST_KEY",
                        }
                    },
                }
            )
            config.write_json(directory / "config.yaml", data)
            (directory / ".env").write_text(
                "TEST_KEY=work-secret\nOPENAI_API_KEY=personal-secret\n"
            )
        self.work = config.Target(
            name="Work", kind="hermes", model="demo", profile="work"
        )
        self.api = config.Target(
            name="API", kind="hermes", model="demo", profile="default"
        )
        self.catalog = config.Settings(
            targets={"work": self.work, "api": self.api},
            routes={"pair": config.Route(name="Pair", members=["work", "api"])},
            projects={self.project: False},
            access={self.project: ["codex"]},
        )
        self.args = ("pair", self.project, "review", [jobs.Task(goal="check")])
        config.save(self.catalog)

    def test_existing_defaults_and_explicit_connections_remain_independent(self):
        self.assertNotIn('"proxy"', config.CONFIG.read_text())
        self.assertEqual(permissions.resolve("work", self.work).network, "Direct")
        self.assertEqual(permissions.resolve("api", self.api).network, "Local proxy")
        self.api.proxy = "direct"
        self.work.proxy = "http://[::1]:9090"
        os.environ["NO_PROXY"] = "*"
        self.assertIsNone(
            permissions.resolve("api", self.api, prepare=True).credentials.proxy
        )
        self.assertEqual(
            permissions.resolve("work", self.work, prepare=True).credentials.proxy,
            ("::1", 9090),
        )
        del os.environ["NO_PROXY"]
        self.assertIsNone(
            permissions.resolve("api", self.api, prepare=True).credentials.proxy
        )
        self.assertEqual(os.environ["HTTPS_PROXY"], "http://127.0.0.1:8120")
        config.save(self.catalog)
        self.assertEqual(config.load(), self.catalog)
        with self.assertRaisesRegex(ValueError, "Update the panel"):
            config.edit_entry(
                self.catalog, "targets", "api", "api", self.api.worker_settings()
            )

    def test_invalid_proxy_or_unsupported_client(self):
        for value in (
            "",
            "auto",
            "@",
            "@Work",
            "http://proxy.invalid:8080",
            "http://localhost:0",
            "http://localhost:65536",
            "http://localhost",
            "http://localhost:80/path",
            "http://localhost:1234?key",
            "http://user:pass@127.0.0.1:3128",
            "http://127.0.0.1:3128#key",
            "https://localhost:1234",
            "socks5://localhost:1080",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config.Target(name="test", kind="hermes", model="demo", proxy=value)
        for kind in ("codex", "agy"):
            with self.assertRaisesRegex(ValueError, "relayed"):
                config.Target(name="test", kind=kind, model="demo", proxy="direct")
        for value in ("", "http://user:private@localhost:3128"):
            os.environ["AGENT_ROUTES_PROXY_WORK_NET"] = value
            self.work.proxy = "@work-net"
            record = permissions.resolve("work", self.work, prepare=True)
            self.assertFalse(record.fingerprint)
            self.assertIsNone(record.credentials)
            self.assertIn("Named proxy", record.issue)
            self.assertNotIn("private", record.issue)

    def test_invalid_catalog_does_not_echo_proxy_credentials_in_mcp_errors(self):
        data = json.loads(config.CONFIG.read_text())
        data["targets"]["work"] = {
            "proxy": "http://u:SECRET@localhost:3128",
            **data["targets"]["work"],
        }
        config.write_json(config.CONFIG, data)
        for call in (server.routes_list, lambda: server.routes_preview(*self.args)):
            with self.assertRaisesRegex(ValueError, "loopback") as error:
                call()
            self.assertNotIn("SECRET", str(error.exception))
            self.assertNotIn("input_value", str(error.exception))

    def test_legacy_pins_only_survive_for_unambiguous_transports(self):
        for key, target in self.catalog.targets.items():
            endpoint = (
                [relay.OPENAI_API, None, "openai-api", "responses"]
                if key == "api"
                else ["https://office.invalid:9443/private", None]
            )
            previous = permissions.digest(
                [key, "hermes", "demo", target.profile, False, sys.platform, endpoint]
            )
            for bypass in ("*", ""):
                os.environ["NO_PROXY"] = bypass
                current = permissions.resolve(key, target)
                self.assertEqual(current.fingerprint == previous, key == "work")

    def test_preview_pins_and_history_bind_network_without_disclosing_addresses(self):
        self.work.proxy = "@work-net"
        self.api.proxy = "http://127.0.0.1:8144"
        config.save(self.catalog)
        blocked = server.routes_preview(*self.args)
        self.assertFalse(blocked["allowed"])
        with self.assertRaisesRegex(permissions.PlanError, "Named proxy"):
            jobs.start(*self.args)
        os.environ["AGENT_ROUTES_PROXY_WORK_NET"] = "http://localhost:8191"
        first = server.routes_preview(*self.args)
        self.assertTrue(first["allowed"], first)
        self.assertEqual(
            [w["network"] for w in first["workers"]], ["Local proxy", "Local proxy"]
        )
        for phase in ("review", "implement"):
            local = panel.preview(self.project, "pair", "codex", phase)["summary"]
            self.assertIn("Local proxy · @work-net → localhost:8191", local)
        choices = permissions.recipients(self.catalog)
        self.assertIn("@work-net → localhost:8191", choices["work"]["label"])
        follow = server.routes_preview(
            "pair",
            self.project,
            "implement",
            [jobs.Task(goal="edit", paths=["file"])],
            members=["api"],
        )
        self.assertEqual(follow["follow_up"]["reviewers"][0]["network"], "Local proxy")
        run = jobs.start(*self.args, preview_id=first["preview_id"])
        retained = "\n".join(
            p.read_text() for p in jobs.directory(run["id"]).rglob("*.json")
        )
        public = json.dumps(
            [first, follow, server.routes_list(), presets.export(self.catalog, "pair")]
        )
        for marker in (
            "@work-net",
            "127.0.0.1",
            "localhost",
            "office.invalid",
            "work-secret",
            "personal-secret",
        ):
            self.assertNotIn(marker, public)
            self.assertNotIn(marker, retained)
        fp = permissions.resolve("work", self.work).fingerprint
        os.environ["AGENT_ROUTES_PROXY_WORK_NET"] = "http://localhost:8192"
        with self.assertRaises(permissions.PlanError):
            jobs.start(*self.args, preview_id=first["preview_id"])
        self.assertNotEqual(fp, permissions.resolve("work", self.work).fingerprint)
        self.catalog.policies[self.project] = config.ProjectPolicy(
            hosts=["codex"], workers={"work": fp}
        )
        config.save(self.catalog)
        self.assertFalse(server.routes_preview(*self.args, members=["work"])["allowed"])

    def test_changing_default_proxy_invalidates_preview_and_queued_identity(self):
        first = server.routes_preview(*self.args)
        run = jobs.start(*self.args, preview_id=first["preview_id"])
        info = history.read_json(jobs.directory(run["id"]) / "run.json")
        folders = [jobs.directory(run["id"], i) for i in (1, 2)]
        workers = jobs._prepare_group(info, folders)
        config.write_json(folders[1] / "identity.json", workers[1]["identity"])
        os.environ["NO_PROXY"] = "api.openai.com"
        with self.assertRaisesRegex(permissions.PlanError, "plan changed"):
            jobs._refresh(folders[1], workers[1])
        with self.assertRaises(permissions.PlanError):
            jobs._prepare_group(info, folders)
        current = identity.record(
            info,
            workers[1]["spec"],
            permissions.resolve("api", self.api),
            self.catalog,
            folders[1].parent,
        )
        self.assertNotEqual(
            workers[1]["identity"]["recipient_fingerprint"],
            current["recipient_fingerprint"],
        )

    def test_bulk_access_review_requires_the_same_proxy_at_commit(self):
        self.work.proxy = "@work"
        self.catalog.projects.clear()
        self.catalog.access.clear()
        config.save(self.catalog)
        os.environ["AGENT_ROUTES_PROXY_WORK"] = "http://127.0.0.1:8121"
        session = grants.Session()
        selection = {
            "roots": [self.project],
            "hosts": ["codex"],
            "workers": ["work"],
            "mode": "grant",
            "allow_unverified": True,
        }
        with patch.object(grants, "_repository", return_value=(1, 2)):
            plan = session.preview(self.catalog, selection)
            self.assertIn("@work → 127.0.0.1:8121", plan["summary"])
            self.assertTrue(plan["token"])
            os.environ["AGENT_ROUTES_PROXY_WORK"] = "http://127.0.0.1:8122"
            with self.assertRaisesRegex(ValueError, "destinations changed"):
                session.commit(self.catalog, plan["token"])
        self.assertEqual(config.load(), self.catalog)

    def test_hermes_codex_login_can_use_a_proxy_without_changing_the_account(self):
        config.write_json(
            clients.codex_home() / "auth.json",
            {"tokens": {"access_token": "fixture", "account_id": "account"}},
        )
        target = config.Target(
            name="Mac",
            kind="hermes",
            model="demo",
            codex_login=True,
            proxy="http://[::1]:3128",
        )
        with patch.object(sys, "platform", "darwin"):
            item = permissions.resolve("mac", target, prepare=True)
            self.assertEqual(
                item.credentials, relay.CodexLogin("fixture", "account", ("::1", 3128))
            )
            self.assertEqual(item.local_network, "Local proxy · [::1]:3128")
            self.assertNotIn("3128", repr(item))
            self.assertEqual(
                item.fingerprint, permissions.resolve("mac", target).fingerprint
            )

    def test_opencode_and_zai_are_independent_of_openai_environment(self):
        entry = {
            "package": clients.COMPATIBLE,
            "models": {"demo": {}},
            "settings": {
                "baseURL": "https://office.invalid/v1",
                "apiKey": "work-secret",
            },
        }
        config.write_json(clients.opencode_path(), {"providers": {"office": entry}})
        os.environ["ZAI_API_KEY"] = "fixture"
        for kind, model in (("opencode", "office/demo"), ("zai", "zai/demo")):
            target = config.Target(name=kind, kind=kind, model=model)
            self.assertEqual(permissions.resolve("test", target).network, "Direct")
            target.proxy = "http://localhost:3128"
            prepared = permissions.resolve("test", target, prepare=True)
            self.assertEqual(prepared.credentials.proxy, ("localhost", 3128))
            self.assertEqual(
                prepared.fingerprint, permissions.resolve("test", target).fingerprint
            )

    def test_gateway_tunnel_preserves_tls_destination_and_port_and_does_not_fall_back(
        self,
    ):
        self.work.proxy = "http://localhost:3128"
        credential = permissions.resolve("work", self.work, prepare=True).credentials
        with patch.object(http.client, "HTTPSConnection") as https:
            https.return_value.request.side_effect = ConnectionRefusedError()
            with (
                self.assertRaisesRegex(relay.ProviderError, "proxy refused"),
                relay.local(credential, "demo", "high", "local") as port,
                closing(
                    http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                ) as client,
            ):
                client.request(
                    "POST",
                    "/v1/chat/completions",
                    '{"model":"demo"}',
                    {"Authorization": "Bearer local"},
                )
                self.assertEqual(client.getresponse().status, 502)
                raise jobs.ProtocolError("session/prompt: failed")
            https.assert_called_once_with(
                "localhost", 3128, context=credential.upstream[2], timeout=180
            )
            https.return_value.set_tunnel.assert_called_once_with(
                "office.invalid", 9443
            )
            https.return_value.request.assert_called_once()
            self.assertNotIn("work-secret", repr(credential))
            self.assertIsNone(proxy.resolve("direct"))
