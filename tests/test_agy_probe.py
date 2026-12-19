import asyncio
import json
import sys
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

from agent_routes import acp, agy_probe, config, permissions


class Probes(unittest.TestCase):
    def setUp(self):
        self.target = config.defaults().targets["neon"]
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(patch.object(agy_probe.sandbox, "backend", return_value=object()))

    @staticmethod
    @asynccontextmanager
    async def launch(job, target, level, editable, emit):
        assert not editable and not list((job / "workspace").iterdir())
        yield Mock(returncode=0)

    def test_selects_without_prompt(self):
        with patch.object(agy_probe.sandbox, "launch", self.launch):
            for supported in (True, False):
                options = [{"id": "m", "category": "model", "currentValue": self.target.model}]
                if supported:
                    options.append({"id": "e", "category": "thought_level", "currentValue": self.target.effort})
                calls = AsyncMock(side_effect=[{"protocolVersion": 1}, {"sessionId": "s", "configOptions": options}])
                with patch.object(acp.Agent, "call", calls):
                    result = agy_probe.probe(self.target, confirm=True)
                self.assertEqual([x.args[0] for x in calls.call_args_list], ["initialize", "session/new"])
                self.assertEqual(bool(result["choices"]), supported)
                if supported:
                    self.assertEqual(result["choices"][0]["source"], "confirmed")
                else:
                    self.assertIn("GEMINI_API_KEY", result["reason"])

    def test_implementation_override_and_missing_prior_selector(self):
        self.target.phase_effort = {"implement": "low"}
        model = {"id": "m", "category": "model", "currentValue": self.target.model}
        effort = {"id": "e", "category": "thought_level", "currentValue": "high"}
        for keep_model in (True, False):
            updated = [model] if keep_model else []
            updated.append({**effort, "currentValue": "low"})
            calls = AsyncMock(side_effect=[
                {"protocolVersion": 1}, {"sessionId": "s", "configOptions": [model, effort]},
                {"configOptions": updated},
            ])
            with patch.object(agy_probe.sandbox, "launch", self.launch), patch.object(acp.Agent, "call", calls):
                result = agy_probe.probe(self.target, confirm=True)
            self.assertEqual(calls.call_args.kwargs["value"], "low")
            self.assertEqual(bool(result["choices"]), keep_model)
            if keep_model:
                self.assertEqual(result["choices"][0]["levels"], ["low"])

    def test_rpc_failure_cannot_echo_a_private_message(self):
        proc = Mock()
        proc.stdout.readline = AsyncMock(return_value=(
            b'{"id":1,"error":{"code":-32603,"message":"private https://private.invalid/a"}}'
        ))
        agent = acp.Agent(proc, None)
        agent.send = AsyncMock()
        with self.assertRaisesRegex(acp.ProtocolError, "session/new") as caught:
            asyncio.run(agent.call("session/new"))
        self.assertIn("-32603", str(caught.exception))
        self.assertNotIn("private", str(caught.exception))

    def test_auth_failure_and_login_identity(self):
        proc = Mock()
        proc.stdout.readline = AsyncMock(return_value=b'{"id":1,"error":{"code":-32000,"message":"secret"}}')
        agent = acp.Agent(proc, None)
        agent.send = AsyncMock()
        with self.assertRaisesRegex(acp.ProtocolError, "GEMINI_API_KEY") as raised:
            asyncio.run(agent.open_session(self.target))
        self.assertNotIn("secret", str(raised.exception))
        api = permissions.resolve("neon", self.target)
        self.target.google_login = True
        with patch("agent_routes.mac_sandbox.google_paths"):
            google = permissions.resolve("neon", self.target)
        self.assertNotEqual(api.fingerprint, google.fingerprint)
        self.assertNotEqual(api.budget, google.budget)
        self.assertFalse(google.fingerprint)
        settings = config.defaults()
        settings.targets["neon"] = self.target
        settings.policies["/example"] = config.ProjectPolicy(hosts=["codex"], workers={"neon": "0"*64})
        self.assertIn("Cannot verify", permissions.denial(settings, "/example", "neon", google))

    def test_listing_levels_apply_only_to_selected_model(self):
        items = agy_probe._choices([
            {"category": "model", "currentValue": "one", "options": [
                {"options": [{"value": "one"}, {"value": "two"}, {"value": "bad id"}]}
            ]},
            {"category": "thought_level", "options": [{"value": "high"}]},
        ])
        self.assertEqual([i["levels"] for i in items], [["high"], []])
        self.assertNotIn("bad id", json.dumps(items))
