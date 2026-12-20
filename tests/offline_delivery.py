"""Run from the checkout with PYTHONPATH=$PWD python tests/offline_delivery.py."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def example():
    # Import after installing disposable state roots, before any client discovery.
    from test_delivery import DeliveryTest
    from test_quota import QuotaTest, windows

    from agent_routes import config, history, server

    quota = QuotaTest()
    try:
        quota.setUp()
        data = {"accountId": "fake-account", "rateLimits": windows(int(time.time()) + 600)}
        with quota.fake(f"""
for line in sys.stdin:
    frame = json.loads(line)
    if frame['method'] == 'initialized': continue
    assert frame['method'] in ('initialize', 'account/rateLimits/read')
    value = {{}} if frame['id'] == 1 else {data!r}
    print(json.dumps({{'id': frame['id'], 'result': value}}), flush=True)
"""):
            from agent_routes import coordinator

            coordinator.local(quota.project, "quota-refresh", {"integration": "one"})
        print("Simulated quota", server.routes_capabilities(quota.project, "review")["quota"]["label"])
    finally:
        quota.doCleanups()

    run = DeliveryTest()
    try:
        run.setUp()
        config.CONFIG = run.home / "agent-routes/config.json"
        history.RUNS = run.home / "agent-routes/runs"
        env = dict(
            os.environ, HOME=str(run.home), XDG_CONFIG_HOME=str(run.home), XDG_STATE_HOME=str(run.home)
        )
        criteria = [
            {
                "id": "api",
                "text": "API works",
                "tasks": ["research"],
                "checks": [{"name": "unit", "test": "API.setting"}],
                "reviews": ["check"],
            }
        ]
        run.implementation(criteria=criteria)

        def cli(operation, *args):
            cmd = [
                sys.executable,
                "-m",
                "agent_routes",
                "coordinate",
                operation,
                "--project",
                run.project,
                "--workflow",
                "first",
                *args,
            ]
            return json.loads(subprocess.check_output(cmd, env=env))

        def show(name):
            info = server.routes_delivery(run.project, "first", "api")
            group = info["groups"][0]
            print(
                name,
                info["tree"]["source_sha256"][:12],
                info["status"],
                info["criterion"]["reason"],
                f"review #{group['generation']}",
                group["current"],
                "passed",
                info["passed"],
            )

        def verify(key, generation):
            cli(
                "verify",
                "--check",
                "unit",
                "--environment",
                "fixture",
                "--junit",
                f"build/run-{generation}",
                "--",
                sys.executable,
                "-c",
                f"""from pathlib import Path
assert Path('tracked').read_text().startswith('after')
Path('build/run-{generation}').mkdir(parents=True)
Path('build/run-{generation}/TEST-api.xml').write_text('<testsuite time="{generation}"><testcase classname="API" name="setting"/></testsuite>')""",
            )
            handle = run.review_attempt(key)
            server.routes_decide(run.project, handle["id"], generation, "route", "accepted")
            current = cli("delivery")
            decision = cli(
                "decision", "--json", json.dumps({"proof": current["proof"], "action": "accept"})
            )
            assert decision["status"] == "confirmed"
            return handle["id"]

        first = verify("review", 1)
        show("A")
        (run.file.parent / "followup").write_text("after an edit\n")
        show("B")
        cli("renew-review", "--json", json.dumps({"handle": first, "generation": 1}))
        verify("second", 2)
        show("B")
        assert len(cli("history")["decisions"]) == 2
    finally:
        run.doCleanups()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        for key in ("HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "CODEX_HOME"):
            os.environ[key] = str(Path(root) / key)
        example()
