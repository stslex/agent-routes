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
        self.enterContext(patch.multiple(config, HOME=self.home, CONFIG=self.home / "config.json"))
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

    def test_member_refresh_replaces_cached_listing_only_for_selected_login(self):
        session = panel.Session()
        session.catalog = config.Settings(routes={}, targets={
            "one": config.Target(name="First", kind="codex", model="pinned"),
            "two": config.Target(name="Second", kind="codex"),
            "other": config.Target(name="Other", kind="agy"),
            "profile": config.Target(name="Separate", kind="hermes", codex_login=True),
        })
        old = models._choice("stale", "listing")
        fresh = models._choice("fresh", "listing", levels=["low"])
        with patch.object(models, "_codex", side_effect=[[old], [fresh]]) as codex, \
                patch.object(models.agy_probe, "discover") as agy:
            models.discover("codex", refresh=True)
            local = session.handle({"action": "modelOptions"})
            self.assertIn(old, local["one"]["choices"])
            codex.assert_awaited_once()
            updated = session.handle({"action": "modelOptions", "refresh": "one"})
            self.assertEqual(set(updated), {"one", "two"})
            for result in updated.values():
                self.assertIn(fresh, result["choices"])
                self.assertNotIn(old, result["choices"])
                self.assertIn("pinned", [r["id"] for r in result["choices"]])
            self.assertEqual(codex.await_count, 2)
            agy.assert_not_called()

    def test_member_probe_preserves_fresh_cache_on_failure_and_respects_newer_refresh(self):
        target = config.Target(name="Account", kind="codex")
        settings = config.Settings(routes={}, targets={"one": target})
        old = models._choice("old", "listing", levels=["medium"])
        new = models._choice("new", "listing", levels=["high"])
        with patch.object(models, "_codex", side_effect=[[old], []]):
            models.discover("codex", refresh=True)
            failed = models.catalog(settings, refresh="one")["one"]
            self.assertTrue(failed["reason"])
            self.assertIn(old, failed["choices"])
            self.assertEqual(models.discover("codex")["cache"], "fresh")

        read = models._read

        def delayed(*args, **kwargs):
            if not kwargs["refresh"]:
                return read(*args, **kwargs)
            with patch.object(models, "_read", return_value={"choices": [new], "reason": ""}):
                models.discover("codex", refresh=True)
            return {"choices": [old], "reason": ""}

        with patch.object(models, "_read", side_effect=delayed):
            choices = models.catalog(settings, refresh="one")["one"]["choices"]
        self.assertIn(new, choices)
        self.assertNotIn(old, choices)
        self.assertIn(new, models.discover("codex")["choices"])

    def test_codex_local_hints_before_first_refresh_are_not_evidence(self):
        root = clients.codex_home()
        auth = root / "auth.json"
        config.write_json(auth, {"OPENAI_API_KEY": "fixture"})
        source = root / "models_cache.json"
        config.write_json(source, {"models": [
            {"slug": "one", "display_name": "Fast", "visibility": "list", "levels": ["high"]},
            {"slug": "two", "visibility": "hide"}, {"slug": "bad id", "visibility": "list"},
            {"slug": "saved-id", "visibility": "list"}, None,
        ]})
        with patch.object(models, "_codex") as app:
            rows = models.discover("codex")["choices"]
            self.assertEqual([r["id"] for r in rows], ["saved-id", "one"])
            self.assertEqual(rows[1], models._choice("one", "hint", "Fast"))
            target = config.Target(kind="codex", name="One", model="one")
            self.assertEqual(models.evidence("one", target)[0], {})
            settings = config.Settings(routes={}, targets={"one": target})
            self.assertEqual(models.catalog(settings)["one"]["choices"][0]["id"], "one")
            with patch.object(models, "_codex", return_value=[]):
                failed = models.catalog(settings, refresh="one")["one"]
                self.assertTrue(failed["reason"])
                self.assertEqual(failed["choices"][0]["id"], "one")
                self.assertEqual(models.discover("codex", refresh=True)["choices"], rows)
            (root / "config.toml").write_text('model_provider = "private"')
            self.assertFalse(models.discover("codex")["choices"])
            (root / "config.toml").write_text("")
            os.utime(auth, (source.stat().st_mtime + 2,) * 2)
            self.assertFalse(models.discover("codex")["choices"])
            app.assert_not_called()

    def fake(self, code):
        path = self.home / "fake"
        path.write_text(f"#!{sys.executable}\nimport sys, json, os, time\n" + code)
        path.chmod(0o700)
        return patch.object(models.discovery, "command", return_value=str(path))

    def test_paged_codex_and_duplicate_names_only_send_metadata(self):
        (clients.codex_home() / "auth.json").write_text('{"OPENAI_API_KEY":"fixture"}')
        with self.fake("""
assert not os.path.exists(".git")
assert not os.path.exists(os.path.join(os.environ["CODEX_HOME"], "config.toml"))
assert os.path.exists(os.path.join(os.environ["CODEX_HOME"], "auth.json"))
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

    def test_picker_cache_survives_sessions_and_invalidates_by_login(self):
        auth = clients.codex_home() / "auth.json"
        auth.write_text('{"OPENAI_API_KEY":"private-fixture"}')
        row = models._choice("listed", "listing", levels=["low"])
        with patch.object(models, "_codex", return_value=[row]) as app:
            models.discover("codex", refresh=True)
            result = panel.Session().handle({"action": "models", "kind": "codex"})
            self.assertEqual(result["cache"], "fresh")
            self.assertEqual(result["choices"][-1], row)
            target = config.Target(name="Saved", kind="codex", model="listed")
            self.assertEqual(models.evidence("saved", target), (row, "fresh", "listed"))
            self.assertNotIn("cache", models.discover("hermes", codex_login=True))
            with patch("time.time", return_value=1):
                expired = models.discover("codex")
                self.assertEqual(expired["cache"], "expired")
                self.assertFalse(expired["choices"][-1]["levels"])
                self.assertEqual(models.evidence("saved", target)[-1], "unknown")
            auth.write_text('{"OPENAI_API_KEY":"other"}')
            self.assertNotIn("cache", models.discover("codex"))
            app.assert_awaited_once()
        for path in (self.home / "model-cache-v1").iterdir():
            self.assertNotIn("private-fixture", path.read_text())

    def test_failed_refresh_retains_ids_only_and_success_replaces_them(self):
        row = models._choice("first", "listing", levels=["medium"])
        with patch.object(models.agy_probe, "discover", return_value={"choices": [row], "reason": ""}):
            models.discover("agy", refresh=True)
        with patch.object(models.agy_probe, "discover", return_value={"choices": [], "reason": "Timeout"}):
            result = models.discover("agy", refresh=True)
        self.assertIn("Timeout", result["reason"])
        self.assertEqual(result["cache"], "expired")
        self.assertEqual(models.discover("agy")["choices"], [{**row, "levels": []}])
        self.assertNotIn("cache", models.discover("agy", google_login=True))
        other = models._choice("second", "listing")
        with patch.object(models.agy_probe, "discover", return_value={"choices": [other], "reason": ""}):
            models.discover("agy", refresh=True)
        self.assertEqual(models.discover("agy")["choices"], [other])
        for path in (self.home / "model-cache-v1").iterdir():
            path.write_text('{"time":0,"rows":[{}]}')
        self.assertNotIn("cache", models.discover("agy"))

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
