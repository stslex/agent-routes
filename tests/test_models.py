"""Model discovery never needs a real client account for verification."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from agent_routes import clients, config, models, panel, relay


class ModelDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(config, "HOME", self.home))
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(self.home / ".codex")}))
        clients.codex_home().mkdir()
        (clients.codex_home() / "config.toml").write_text('model = "saved-id"\n')

    def test_local_open_never_launches_client(self):
        with patch.object(models, "_codex") as app, patch.object(models.agy_probe, "discover") as agy:
            self.assertEqual(models.discover("codex"), panel.Session().handle(
                {"action": "models", "kind": "hermes", "codex_login": True}))
            self.assertEqual(models.discover("agy")["choices"][0]["source"], "example")
            self.assertEqual(models.discover("codex")["choices"][0]["source"], "saved")
            app.assert_not_called()
            agy.assert_not_called()

    def fake(self, code):
        path = self.home / "fake"
        path.write_text(f"#!{sys.executable}\nimport sys, json, os, time\n" + code)
        path.chmod(0o700)
        return patch.object(models.discovery, "command", return_value=str(path))

    def test_paged_codex_and_duplicate_names_only_send_metadata(self):
        with self.fake("""
assert not os.path.exists(".git")
for line in sys.stdin:
    call = json.loads(line)
    assert call["method"] in ("initialize", "initialized", "model/list")
    if call["method"] == "initialized": continue
    result = {}
    if call["method"] == "model/list":
        first = call["params"]["cursor"] is None
        row = {"model": "exact" if first else "other", "displayName": "Duplicate",
               "supportedReasoningEfforts": [{"reasoningEffort": "medium"}]}
        result = {"data": [None, {"model": "bad id"}, row, {"id": "x"*101}],
                  "nextCursor": "next" if first else None}
    print(json.dumps({"id": call["id"], "result": result}), flush=True)
"""):
            result = models.discover("hermes", codex_login=True, refresh=True)
        self.assertEqual([x["id"] for x in result["choices"]], ["saved-id", "exact", "other"])
        self.assertEqual(result["choices"][1]["levels"], ["medium"])
        self.assertEqual(result["reason"], "")

    def test_redacted_absent_legacy_timeout_malformed_and_empty(self):
        for code in ('print("fixture-secret")', 'print("{}")', 'time.sleep(3)',
                     'print(\'{"id":1,"result":{}}\'); print(\'{"id":2,"result":{"data":[]}}\')'):
            with self.fake(code), patch.object(models, "DEADLINE", 0.4):
                result = models.discover("codex", refresh=True)
            self.assertTrue(result["reason"])
            self.assertNotIn("fixture-secret", json.dumps(result))
            self.assertEqual(result["choices"][0]["id"], "saved-id")
        with patch.object(models.discovery, "command", side_effect=ValueError("private")):
            self.assertNotIn("private", str(models.discover("codex", refresh=True)))

    def test_hermes_profile_and_provider_switches(self):
        self.enterContext(patch.object(relay, "dotenv_values", side_effect=AssertionError("read secrets")))
        for name, path in (("default", ".hermes"), ("custom", ".hermes/profiles/custom")):
            root = self.home / path
            root.mkdir(parents=True)
            selected = {"provider": "openai-api", "api_mode": "codex_responses",
                        "default": "exact", "base_url": relay.OPENAI_API}
            if name == "custom":
                selected = {"provider": "custom:test", "default": "primary"}
            data = {"model": selected, "providers": {"test": {
                "models": {"nested/id": {}, "bad value": {}}, "model": "another",
                "key_env": "NO_KEY", "base_url": "https://example.invalid",
            }}}
            (root / "config.yaml").write_text(yaml.safe_dump(data))
        for profile, expected in (("default", ["exact"]), ("custom", ["primary", "another", "nested/id"]),
                                  ("absent", []), ("../default", [])):
            self.assertEqual([x["id"] for x in models.discover("hermes", profile=profile)["choices"]], expected)

    def test_literal_ids_and_catalog_compatibility(self):
        with self.assertRaises(ValueError):
            config.Target(name="Worker", kind="codex", model="listed ")
        with patch.object(config, "CONFIG", self.home / "config.json"):
            catalog = config.defaults()
            config.save(catalog)
            self.assertNotIn("google_login", config.CONFIG.read_text())
            catalog.targets["neon"].google_login = True
            config.save(catalog)
            self.assertTrue(config.load().targets["neon"].google_login)

    def test_opencode_uses_relay_rules_and_separates_zai_billing(self):
        path = self.home / "opencode.json"
        entry = {"package": clients.COMPATIBLE, "settings": {"baseURL": "https://example.invalid"},
                 "models": {"vendor/one": {}, "alias": {"modelID": "override"}}}
        path.write_text(json.dumps({"model": "provider/vendor/one", "providers": {
            "provider": entry, "zai": {"models": {"exact": {}}}, "zai-coding-plan": {"models": {"exact": {}}},
        }}))
        with patch.object(clients, "opencode_path", return_value=path):
            self.assertEqual([x["id"] for x in models.discover("opencode")["choices"]], ["provider/vendor/one"])
            self.assertEqual([x["id"] for x in models.discover("zai")["choices"]],
                             ["zai/exact", "zai-coding-plan/exact"])
