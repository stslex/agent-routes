"""No login or live model is needed for Codex quota tests."""

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from test_coordination import CoordinationFixture

from agent_routes import (
    config,
    coordinator,
    jobs,
    models,
    ownership,
    permissions,
    quota,
    server,
)
from agent_routes import (
    coordination as co,
)


def windows(reset):
    return {
        "limitId": "codex",
        "primary": {"usedPercent": 100, "windowDurationMins": 17, "resetsAt": reset},
        "secondary": {
            "usedPercent": 15,
            "windowDurationMins": 600,
            "resetsAt": reset + 500,
        },
    }


class QuotaTest(CoordinationFixture):
    def setUp(self):
        super().setUp()
        self.login("fake-account")
        self.policy.groups = {"chatgpt": 2}
        for target in self.policy.targets.values():
            target.group = "chatgpt"
        co.approve(self.project, self.policy)
        value = windows(int(time.time() + 100))
        self.result = {
            "accountId": "fake-account",
            "rateLimits": value,
            "rateLimitsByLimitId": {"codex": value},
        }

    def login(self, name):
        config.write_json(
            self.home / "auth.json",
            {"tokens": {"account_id": name, "access_token": "fake-token"}},
        )

    def fake(self, code):
        path = self.home / "fake-server"
        path.write_text(f"#!{sys.executable}\nimport sys, json, os, time\n" + code)
        path.chmod(0o700)
        original = models.discovery.command
        return patch.object(
            models.discovery,
            "command",
            side_effect=lambda n: str(path) if n == "codex" else original(n),
        )

    def test_login_handoff_before_send(self):
        log = self.home / "fake-requests"
        resolve = permissions.resolve

        def swap(key, target, *, prepare=False):
            if prepare:
                self.login("switched-B")
            return resolve(key, target, prepare=prepare)

        def refresh():
            return coordinator.local(self.project, "quota-refresh", {"integration": "one"})

        with self.fake(f"""
for line in sys.stdin:
    msg=json.loads(line)
    if 'id' not in msg: continue
    data={{}}
    if msg['method']=='account/rateLimits/read':
        with open(os.path.join(os.environ['CODEX_HOME'],'auth.json')) as stream:
            account=json.load(stream)['tokens']['account_id']
        with open({str(log)!r},'a') as stream:
            print({{'fake-account':'A','switched-B':'B'}}[account],file=stream)
        data={self.result!r}
        data['accountId']=account
    print(json.dumps({{'id':msg['id'],'result':data}}),flush=True)
"""):
            self.assertTrue(refresh()["accounts"])
            with patch.object(permissions, "resolve", side_effect=swap), self.assertRaises(ValueError):
                refresh()
            self.assertEqual(log.read_text().splitlines(), ["A"])
            other = resolve("one", self.settings.targets["one"])
            self.assertFalse(quota._path(other.quota_scope).exists())
            with self.assertRaises(ValueError):
                refresh()
            co.approve(self.project, self.policy)
            self.assertEqual(server.routes_preview(**self.args)["quota"]["accounts"], [])
            self.assertTrue(refresh()["accounts"])
            self.assertEqual(log.read_text().splitlines(), ["A", "B"])

    def test_login_switch_in_flight(self):
        sent, release = threading.Event(), threading.Event()

        class Late:
            def read(inner, login):
                sent.set()
                if not release.wait(10):
                    raise AssertionError("Response barrier timed out")
                return quota.parse(self.result)

        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(quota.refresh, self.project, "one", Late())
            try:
                self.assertTrue(sent.wait(10))
                self.login("other")
                co.approve(self.project, self.policy)
            finally:
                release.set()
            with self.assertRaises(ValueError):
                result.result()
        for name in ("other", "fake-account"):
            self.login(name)
            co.approve(self.project, self.policy)
            self.assertEqual(server.routes_preview(**self.args)["quota"]["accounts"], [])

    def test_host_change_waiting_for_quota_lock_prevents_provider_call(self):
        self.settings.access[self.project].append("host-opencode")
        config.save(self.settings)
        co.approve(self.project, self.policy)
        next_policy = self.policy.model_copy(update={"host": "opencode", "native": "managed"})
        real_lock = quota._locked

        def switch_before_lock(path):
            co.approve(self.project, next_policy)
            return real_lock(path)

        with (
            patch.object(quota, "_locked", side_effect=switch_before_lock),
            patch.object(quota.Codex, "read") as read,
            self.assertRaisesRegex(ValueError, "off for this host"),
        ):
            coordinator.local(self.project, "quota-refresh", {"integration": "one"}, expected_host="codex")
        read.assert_not_called()
        scope = permissions.resolve("one", self.settings.targets["one"]).quota_scope
        self.assertFalse(quota._path(scope).exists())

    def test_prepared_fingerprint_must_match(self):
        resolve = permissions.resolve

        def swap(key, target, *, prepare=False):
            item = resolve(key, target, prepare=prepare)
            if prepare:
                item.fingerprint = "different"
            return item

        with (
            patch.object(permissions, "resolve", side_effect=swap),
            patch.object(models, "_codex", return_value=self.result) as client,
        ):
            with self.assertRaises(ValueError):
                quota.refresh(self.project, "one")
            client.assert_not_called()

    def test_isolated_refresh_and_offline_preview(self):
        before = self.preview()
        with self.fake(f"""
# macOS can expose the same temporary directory under /var and /private/var.
assert os.path.isabs(os.environ['HOME']) and os.path.samefile('.', os.environ['HOME'])
assert os.path.exists(os.path.join(os.environ['CODEX_HOME'],'auth.json'))
assert not os.path.exists('config.json')
for i, line in enumerate(sys.stdin):
    message=json.loads(line)
    assert message['method']==['initialize','initialized','account/rateLimits/read'][i]
    if i==1: continue
    if i==2: assert message['params']=={{'excludeResetCreditDetails':True}}
    print(json.dumps({{'id':message['id'],'result':{self.result!r} if i==2 else {{}}}}),flush=True)
"""):
            result = coordinator.local(
                self.project, "quota-refresh", {"integration": "one"}
            )
        self.assertNotIn("fake-account", str(result))
        self.assertEqual(len(result["accounts"]), 1)
        self.assertEqual(len(result["accounts"][0]["windows"]), 2)
        self.assertIn("EXHAUSTED", result["label"])
        with patch.object(models, "_codex", side_effect=AssertionError("online")):
            after = server.routes_preview(**self.args)
            self.assertEqual(before, after["preview_id"])
            self.assertTrue(
                server.routes_capabilities(self.project, "review")["quota"]["accounts"]
            )
            self.assertTrue(
                coordinator.local(self.project, "catalog", {})["integrations"][0][
                    "quota"
                ]["accounts"]
            )
            self.assertEqual(ownership.load(self.project)["attempts"], [])
        with patch.object(sys, "platform", "darwin"):
            hermes = config.Target(
                kind="hermes", codex_login=True, name="Mac", model="fake"
            )
            shared = quota.summary(
                {
                    "codex": permissions.resolve("one", self.settings.targets["one"]),
                    "hermes": permissions.resolve("two", hermes),
                }
            )
            self.assertEqual(shared["accounts"][0]["integrations"], ["codex", "hermes"])
        ordinary = {k: v for k, v in self.args.items() if k != "node"}
        self.assertIn("EXHAUSTED", server.routes_preview(**ordinary)["quota"])
        coordinator.local(self.project, "pause", {})
        self.assertNotIn("quota_observations", server.routes_preview(**ordinary))
        self.assertFalse(
            coordinator.local(self.project, "catalog", {})["integrations"][0][
                "canRefreshQuota"
            ]
        )
        coordinator.local(self.project, "resume", {})
        self.login("different")
        self.assertNotIn("EXHAUSTED", str(server.routes_preview(**ordinary)))
        with self.assertRaises(ValueError):
            self.preview()

    def test_stale_timeout_failure_and_supersession(self):
        with patch.object(models, "_codex", return_value=self.result):
            account = quota.refresh(self.project, "one")["accounts"][0]
        with patch.object(time, "time", return_value=account["observed"] + 120):
            self.assertEqual(
                [
                    w["freshness"]
                    for w in server.routes_preview(**self.args)["quota"]["accounts"][0][
                        "windows"
                    ]
                ],
                ["stale", "fresh"],
            )
        with patch.object(
            time, "time", return_value=account["observed"] + quota.TTL + 1
        ):
            self.assertNotIn(
                "fresh", server.routes_preview(**self.args)["quota"]["label"]
            )
        for code in ("time.sleep(2)", "print('bad response')"):
            with self.fake(code), patch.object(models, "DEADLINE", 0.15):
                result = quota.refresh(self.project, "one")["accounts"][0]
                self.assertEqual(result["observed"], account["observed"])
                self.assertTrue(result["refresh_failed"])
                self.assertFalse(result["windows"][0]["exhausted"])

        class Late:
            def read(inner, login):
                with patch.object(models, "_codex", return_value=self.result):
                    quota.refresh(self.project, "two")
                return quota.parse(self.result)

        with self.assertRaisesRegex(ValueError, "superseded"):
            quota.refresh(self.project, "one", Late())
        self.login("other")
        co.approve(self.project, self.policy)
        with patch.object(models, "_codex", return_value=self.result):
            self.assertFalse(quota.refresh(self.project, "one")["accounts"])

    def test_hermes_quota_uses_the_prepared_snapshot(self):
        self.settings.targets["two"] = config.Target(
            kind="hermes", name="Mac", model="fixture-two", codex_login=True
        )
        config.save(self.settings)
        resolve = permissions.resolve
        calls = []

        def capture(key, target, *, prepare=False):
            recipient = resolve(key, target, prepare=prepare)
            if prepare:
                calls.append(target.kind)
            return recipient

        with patch.object(sys, "platform", "darwin"):
            co.approve(self.project, self.policy)
            with (
                patch.object(permissions, "resolve", side_effect=capture),
                patch.object(models, "_codex", return_value=self.result) as client,
            ):
                self.assertTrue(quota.refresh(self.project, "two")["accounts"])
                client.assert_awaited_once()
                self.assertEqual(calls, ["hermes", "hermes"])

    def test_legacy_and_buckets(self):
        a, b = windows(100), windows(200)
        b["limitId"] = "other"
        self.assertEqual(len(quota.parse({"rateLimits": a})), 2)
        self.assertEqual(
            len(quota.parse({"rateLimitsByLimitId": {"codex": a, "other": b}})), 4
        )
        for invalid in (-1, True, 101, "10"):
            a["primary"]["usedPercent"] = invalid
            with self.assertRaises(ValueError):
                quota.parse({"rateLimits": a})

    def test_mandatory_review_shares_quota(self):
        self.args.update(
            node=self.node.model_copy(update={"writes": ["permissions.py"]}),
            tasks=[jobs.Task(goal="private task", paths=["permissions.py"])],
            phase="implement",
        )
        self.settings.routes["team"].review_policy = "always"
        config.save(self.settings)
        co.approve(self.project, self.policy)
        before = server.routes_preview(**self.args)
        with patch.object(models, "_codex", return_value=self.result):
            quota.refresh(self.project, "one")
        with patch.object(models, "_codex", side_effect=AssertionError("online")):
            plan = server.routes_preview(**self.args)
        for key in ("preview_id", "workers", "follow_up"):
            self.assertEqual(before[key], plan[key])
        self.assertEqual(ownership.load(self.project)["attempts"], [])
        self.assertEqual(len(plan["follow_up"]), 2)
        self.assertEqual(plan["quota"]["accounts"][0]["integrations"], ["one", "two"])
