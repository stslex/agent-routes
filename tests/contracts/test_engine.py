"""Black-box v2 contracts. No imports from the Python implementation."""

import fcntl
import json
import os
import select
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path

BIN = Path(os.environ.get("AR_BIN", "target/debug/agent-routes")).resolve()


class Peer:
    def __init__(self, case, allow=None, roots=None, folder=None):
        self.p = subprocess.Popen(
            [case.bin, "mcp"],
            env=case.env,
            cwd=case.root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.allow = allow
        self.roots = roots
        self.folder = folder
        self.prompts = []
        self.seq = 0
        case.addCleanup(self.close)
        capabilities = {"elicitation": {"form": {}}} if allow is not None else {}
        if roots is not None:
            capabilities["roots"] = {}
        self.request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": capabilities,
                "clientInfo": {"name": "Lab", "version": "1"},
            },
        )
        self.send({"method": "notifications/initialized"})

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=3)
        self.p.stdout.close()

    def send(self, body):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", **body}) + "\n")
        self.p.stdin.flush()

    def request(self, method, params):
        self.seq += 1
        self.send({"method": method, "params": params, "id": self.seq})
        while True:
            msg = json.loads(self.p.stdout.readline())
            if msg.get("method") == "roots/list":
                self.send(
                    {
                        "id": msg["id"],
                        "result": {"roots": [{"uri": p.as_uri()} for p in self.roots]},
                    }
                )
                continue
            if msg.get("method") == "elicitation/create":
                self.prompts.append(msg["params"]["message"])
                self.send(
                    {
                        "id": msg["id"],
                        "result": {
                            "action": "accept",
                            "content": {"folder": str(self.folder)}
                            if self.folder
                            else {"allow": self.allow},
                        },
                    }
                )
                continue
            if "method" not in msg:
                assert "result" in msg, msg
                return msg["result"]

    def call(self, tool, error=False, **args):
        r = self.request("tools/call", {"name": "routes_" + tool, "arguments": args})
        assert bool(r.get("isError")) == error, r
        return r["structuredContent"]


class Engine(unittest.TestCase):
    bin = BIN

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.root = home / "code/nested"
        self.root.mkdir(parents=True)
        self.env = {
            "HOME": str(home),
            "PATH": str(home) + ":" + os.environ["PATH"],
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_STATE_HOME": str(home / ".state"),
            "AGENT_ROUTES_PATH_ONLY": "1",
        }
        self.file = home / ".config/agent-routes/config.json"
        self.file.parent.mkdir(parents=True)
        self.file.write_text(
            json.dumps(
                {
                    "targets": {
                        "test": {
                            "name": "Test",
                            "kind": "codex",
                            "model": "offline-test",
                            "deep": "high",
                        }
                    },
                    "routes": {
                        "team": {"name": "Team", "members": ["test"], "limit": 1}
                    },
                    "allow_all": True,
                }
            )
        )
        (home / ".codex").mkdir()
        (home / ".codex/auth.json").write_text(
            '{"tokens":{"account_id":"synthetic","access_token":"synthetic"}}'
        )
        (self.root / "file").write_text("before\n")
        (self.root.parent / "private").write_text("PRIVATE")
        (self.root / ".env").write_text("SECRET")
        fake = home / "codex"
        fake.write_text(
            "#!"
            + (
                "/bin/bash"
                if os.uname().sysname == "Darwin"
                else str(Path(shutil.which("bash")).resolve())
            )
            + "\n"
            + """set -eu
read -r -d '' task || true
# macOS Bash 3.2 does not exit on a failed [[ ... ]] under set -e.
[[ "$task" == *"local test"* && ! -e .env && ! -e ../private ]] || exit 1
if [[ "$task" == *"local test wait"* ]]; then """
            + (
                "/bin/sleep"
                if os.uname().sysname == "Darwin"
                else str(Path(shutil.which("sleep")).resolve().with_name("sleep"))
            )
            + """ 1; fi
if [[ "$task" == *implement* ]]; then printf 'after\\n' >file; fi
echo '{"type":"item.completed","item":{"type":"agent_message","text":"okay"}}'
echo '{"type":"turn.completed","usage":{"input_tokens":10}}'
"""
        )
        fake.chmod(0o700)

    def cli(self, *args):
        return json.loads(
            subprocess.check_output([self.bin, *args], cwd=self.root, env=self.env)
        )

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_doctor_checks_worker_launch(self):
        before = self.file.read_bytes()
        status = self.cli("doctor")
        for field in ("sandbox_installed", "sandbox", "codex_sandbox"):
            self.assertTrue(status[field], status)
        if os.uname().sysname == "Linux":
            # The Nix wrapper prepends its own tools. Use the same binary with
            # a failing bwrap first in PATH to reproduce a denied launch.
            raw = BIN.with_name("agent-routes-engine")
            stub = Path(self.env["HOME"]) / "bwrap"
            # A zero exit without setting up the requested mounts must fail too.
            for code in (1, 0):
                stub.write_text(f"#!{shutil.which('bash')}\nexit {code}\n")
                stub.chmod(0o700)
                denied = json.loads(
                    subprocess.check_output(
                        [raw if raw.exists() else BIN, "doctor"],
                        cwd=self.root,
                        env=self.env,
                    )
                )
                self.assertTrue(denied["sandbox_installed"])
                self.assertFalse(denied["sandbox"])
                self.assertFalse(denied["codex_sandbox"])
        self.assertEqual(self.file.read_bytes(), before)

    def test_migration_preview_never_needs_or_creates_a_lock(self):
        folder = self.file.parent
        original = self.file.read_bytes()
        lock = folder / ".catalog.lock"
        self.addCleanup(folder.chmod, 0o700)
        for mode in (0o500, 0o700):
            folder.chmod(mode)
            self.assertEqual(self.cli("migrate", "--preview")["version"], 2)
            self.assertEqual(list(folder.iterdir()), [self.file])
            self.assertEqual(self.file.read_bytes(), original)
        lock.touch(mode=0o400)
        folder.chmod(0o500)
        self.assertIn("team", self.cli("migrate", "--preview")["routes"])
        folder.chmod(0o700)
        journal = folder / ".migration.json"
        journal.write_text("pending")
        for existing in (True, False):
            if not existing:
                lock.unlink()
            result = subprocess.run(
                [BIN, "migrate", "--preview"], env=self.env, cwd=self.root,
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("requires recovery", result.stderr)
            self.assertEqual(journal.read_text(), "pending")
            self.assertEqual(lock.exists(), existing)

    def test_read_only_catalog_queries_do_not_create_or_modify_locks(self):
        self.cli("init")
        folder = self.file.parent
        lock = folder / ".catalog.lock"
        lock.unlink()
        self.addCleanup(folder.chmod, 0o700)

        def metadata():
            return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in folder.iterdir()}

        for existing in (False, True):
            if existing:
                lock.touch(mode=0o400)
            before = metadata()
            folder.chmod(0o500)
            with self.subTest(existing=existing):
                self.cli("preview", "team")
                self.cli("models", "test")
                self.cli("quota", "test")
                self.assertTrue(self.cli("doctor")["config"])
                self.assertEqual(metadata(), before)
            folder.chmod(0o700)

    def test_read_only_project_access_preserves_model_restrictions(self):
        self.cli("init")
        self.grant(command_id="team", audience="team", models=[], key="", full_snapshot=True)
        self.grant(command_id="team")
        peer = Peer(self, False)
        folder = self.file.parent
        locks = [folder / name for name in (".catalog.lock", ".project-permissions.lock")]
        self.addCleanup(folder.chmod, 0o700)
        for modes in ((None, None), (0o400, 0o400), (0o600, 0o400), (0o400, 0o600)):
            for lock, mode in zip(locks, modes):
                lock.unlink(missing_ok=True)
                if mode:
                    lock.touch(mode)
            before = {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in folder.iterdir()}
            folder.chmod(0o500)
            with self.subTest(modes=modes):
                self.assertEqual(len(self.panel("project_access_list")["value"]), 2)
                inv = peer.call("open", command_id="team", goal="test", lead_model="other")
                request = dict(invocation_id=inv["invocation_id"], phase="investigate",
                               scope_id=inv["project_access"][0]["scope_id"],
                               assignments=[dict(participant_id=inv["participants"][0]["id"], goal="test")])
                (rule,) = peer.call("preview", **request, files=["private"])["project_access"]
                self.assertEqual(rule["audience"], "model")
                denied = peer.call("preview", **request, full_snapshot=True, error=True)
                self.assertIn("excludes full snapshot", denied["error"])
                self.assertEqual({p.name: (p.stat().st_ino, p.stat().st_mtime_ns)
                                  for p in folder.iterdir()}, before)
            folder.chmod(0o700)

    def test_migration(self):
        self.cli("init")
        first = self.file.read_bytes()
        self.cli("migrate")
        self.assertEqual(self.file.read_bytes(), first)
        self.assertNotIn(b"allow_all", first)
        self.cli("migrate", "--restore")
        self.assertTrue(json.loads(self.file.read_text())["allow_all"])

    def test_mcp_local_tools_and_dispatch_boundaries(self):
        doc, member = self.custom_access_catalog()
        peer = Peer(self, False)
        tools = {t["name"]: t for t in peer.request("tools/list", {})["tools"]}
        launches = {"routes_start", "routes_retry"}
        account_checks = {"routes_preview", "routes_retry_preview", "routes_authorize"}
        external = launches | account_checks
        self.assertEqual(
            {name for name, tool in tools.items() if tool["annotations"]["openWorldHint"]}, external
        )
        for name in ("routes_list", "routes_capabilities", "routes_check_plan", "routes_diagnose"):
            self.assertTrue(tools[name]["annotations"]["readOnlyHint"])
        history_tools = {"routes_status", "routes_events", "routes_result", "routes_delivery"}
        for name in (
            history_tools | external | {"routes_cancel", "routes_decide", "routes_workflow", "routes_open"}
        ):
            self.assertFalse(tools[name]["annotations"]["readOnlyHint"])
        for name in account_checks:
            self.assertIn("network", tools[name]["description"])
        for name in account_checks | {"routes_open"}:
            self.assertFalse(tools[name]["annotations"]["destructiveHint"])
        for name in launches:
            self.assertIn("recipient_labels", tools[name]["inputSchema"]["properties"])
        self.assertIn("recipients", tools["routes_authorize"]["inputSchema"]["properties"])
        self.assertTrue(tools["routes_cancel"]["annotations"]["destructiveHint"])
        for name in ("routes_open", "routes_workflow", "routes_start_lead"):
            self.assertIn("local", tools[name]["description"])
            self.assertIn("No worker starts", tools[name]["description"])
        lead_tool = tools["routes_start_lead"]
        self.assertFalse(lead_tool["annotations"]["readOnlyHint"])
        self.assertEqual(set(lead_tool["inputSchema"]["properties"]),
                         {"invocation_id", "preview_id", "request_id"})

        # Discovery needs no job database or running provider. Keep a marker
        # outside the checkout to detect accidental client execution.
        history = Path(self.env["XDG_STATE_HOME"]) / "agent-routes/v2/history.sqlite3"
        marker = Path(self.env["HOME"]) / "client-started"
        fake = marker.with_name("codex")
        fake.write_text(fake.read_text().replace("set -eu", 'set -eu\n: >"$HOME/client-started"\nexit 1'))
        peer.call("list")
        peer.call("capabilities")
        peer.call("diagnose", integration="test")
        peer.call("check_plan", graph=doc["workflows"]["inspect"]["graph"])
        opened = peer.call("open", command_id="workflow-mobile", goal="test", lead_model="other")
        self.assertFalse(history.exists())
        call = self.workflow_call(peer, opened["invocation_id"], "inspect")
        preview = peer.call(
            "preview",
            **call,
            phase="investigate",
            step="read",
            files=["file"],
            assignments=[{"participant_id": member, "goal": "local test"}],
        )
        self.assertEqual(preview["snapshot"]["files"], 1)
        self.assertFalse(preview["lead"])
        self.assertTrue(preview["sends_to_provider"])
        self.assertEqual(preview["start_tool"], "routes_start")
        self.assertEqual(len(preview["workers"]), 1)
        peer.call("start_lead", invocation_id=opened["invocation_id"],
                  preview_id=preview["preview_id"], request_id="reject-delegate", error=True)
        self.assertNotIn("before\\n", json.dumps(preview))
        self.assertFalse(marker.exists())
        self.assertEqual(peer.call("status")["runs"], [])
        self.assertEqual(peer.prompts, [])

    @staticmethod
    def before_local_only(current):
        return (
            current[: current.index("When the task must stay local")]
            + current[current.index("Open routes_open with command_id=") :]
        ).replace("start approved workers promptly", "call routes_start promptly").replace(
            "review exactly.", "review exactly. Request required access immediately."
        ).replace(
            "Use the preview's start_tool with preview_id",
            "For normal steps use routes_start with preview_id",
        )

    def before_dispatch(self, current):
        current = self.before_local_only(current)
        return (
            current[: current.index("Keep the goal brief.")]
            + current[current.index("Use routes_preview for each step.") :]
        )

    def install_engine(self, *, profile=False):
        # Use a private installation. Never replace the binary under test.
        home = Path(self.env["HOME"])
        self.bin = home / "agent-routes"
        self.receipt = self.file.with_name(".synced-engine")
        self.skill = home / ".agents/skills/team/SKILL.md"
        source = BIN.with_name("agent-routes-engine")
        if not source.is_file():
            source = BIN

        def update():
            staged = home / "incoming"
            if profile:
                image = home / uuid.uuid4().hex
                shutil.copy2(source, image)
                staged.symlink_to(image)
            else:
                shutil.copy2(source, staged)
            staged.replace(self.bin)

        update()
        return update

    def wait_updated(self, peer, before):
        end = time.monotonic() + 12
        while time.monotonic() < end:
            self.assertIsNone(peer.p.poll())
            generation = peer.call("capabilities")["engine_generation"]
            if generation != before:
                self.assertEqual(self.receipt.read_text(), generation)
                return generation
            time.sleep(0.1)
        self.fail("MCP engine did not switch on the existing connection")

    def test_live_update_waits_for_lead_and_preserves_receipts(self):
        update = self.install_engine()
        peer, inv, _, _ = self.dynamic_catalog()
        other = Peer(self)
        before = self.receipt.read_text()
        call = self.workflow_call(peer, inv, "build", request_id="same-call")
        spec = dict(call, phase="investigate", step="spec", lead=True)
        preview = peer.call("preview", **spec)
        start = dict(invocation_id=inv, preview_id=preview["preview_id"], request_id="same-start")
        run = peer.call("start_lead", **start)["run_id"]
        self.skill.unlink()
        update()
        # A newly started panel and a second idle MCP must wait as well.
        self.assertIn("value", self.panel("load"))
        time.sleep(1.3)
        for connection in (peer, other):
            self.assertEqual(connection.call("capabilities")["engine_generation"], before)
        self.assertEqual(self.receipt.read_text(), before)
        self.assertFalse(self.skill.exists())
        self.assertEqual(peer.call("status", run_id=run)["workers"][0]["state"], "running")
        peer.call("decide", run_id=run, action="accepted", report="kept")
        generation = self.wait_updated(peer, before)
        stamp = self.file.stat().st_mtime_ns
        self.assertEqual(self.wait_updated(other, before), generation)
        self.assertEqual(self.file.stat().st_mtime_ns, stamp)
        self.assertTrue(self.skill.is_file())
        other.call("status", run_id=run, error=True)
        self.assertEqual(peer.call("start_lead", **start)["run_id"], run)
        self.assertEqual(self.workflow_call(peer, inv, "build", request_id="same-call"), call)
        view = peer.call("workflow", invocation_id=inv)
        self.assertNotIn("request_id", view["workflow_calls"][0])
        self.assertEqual(view["workflow_calls"][0]["accepted"]["spec"], run)
        # Another update with a cached ticket must retain the invocation,
        # its dependencies and the receipt for the original request.
        code = peer.call("preview", **call, phase="implement", step="code", lead=True)
        update()
        self.wait_updated(peer, generation)
        follow = peer.call("start_lead", invocation_id=inv, preview_id=code["preview_id"], request_id="next")
        self.assertEqual(peer.call("status", run_id=run)["decision"], "accepted")
        peer.call("decide", run_id=follow["run_id"], action="accepted")

    def test_live_update_follows_profile_wrapper(self):
        # The Nix wrapper lives at a stable profile path, but its engine
        # and the wrapper itself both live under a version-specific prefix.
        home = Path(self.env["HOME"])
        self.bin = home / "profile" / "agent-routes"
        self.receipt = self.file.with_name(".synced-engine")

        def switch():
            release = home / uuid.uuid4().hex
            release.mkdir()
            image = release / "agent-routes-engine"
            source = BIN.with_name(image.name)
            shutil.copy2(source if source.is_file() else BIN, image)
            wrapper = release / "agent-routes"
            wrapper.write_text(f'#!{shutil.which("bash")}\nexport AGENT_ROUTES_BIN="$0"\nexec "{image}" "$@"\n')
            wrapper.chmod(0o700)
            tmp = home / "incoming"
            tmp.symlink_to(release)
            tmp.replace(self.bin.parent)

        switch()
        self.cli("init")
        peer = Peer(self)
        before = self.receipt.read_text()
        self.assertEqual(peer.call("capabilities")["engine_generation"], before)
        switch()
        self.wait_updated(peer, before)
        self.assertEqual(peer.request("ping", {}), {})

    def test_update_new_mcp_waits_for_existing_run_without_receipt(self):
        self.install_engine()
        old, inv, _, _ = self.dynamic_catalog()
        call = self.workflow_call(old, inv, "build")
        run = self.dispatch(old, dict(call, phase="investigate", step="spec", lead=True), "legacy")
        # A v2 profile upgraded from a pre-handoff release has no receipt.
        self.receipt.unlink()
        self.skill.unlink()
        fresh = Peer(self)
        current = fresh.call("capabilities")["engine_generation"]
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.skill.exists())
        self.assertFalse(old.call("status", run_id=run)["finished"])
        old.call("decide", run_id=run, action="accepted")
        # No client reconnect or additional MCP request triggers the retry.
        for _ in range(120):
            if self.receipt.exists():
                break
            time.sleep(0.1)
        self.assertEqual(self.receipt.read_text(), current)
        self.assertTrue(self.skill.is_file())
        self.assertEqual(old.call("status", run_id=run)["decision"], "accepted")
        fresh.call("status", run_id=run, error=True)

    def test_live_update_profile_switch_during_authorization(self):
        update = self.install_engine(profile=True)
        self.cli("init")
        peer = Peer(self, True)
        before = self.receipt.read_text()
        inv = peer.call("open", command_id="team", goal="test", lead_model="other")
        args = dict(invocation_id=inv["invocation_id"], folder=str(self.root.parent), purpose="local")
        peer.send(dict(id="approve", method="tools/call",
                       params=dict(name="routes_authorize", arguments=args)))
        prompt = json.loads(peer.p.stdout.readline())
        self.assertEqual(prompt["method"], "elicitation/create")
        update()
        time.sleep(1.3)
        self.assertEqual(self.receipt.read_text(), before)
        peer.send(dict(id=prompt["id"], result=dict(action="accept", content=dict(allow=True))))
        response = json.loads(peer.p.stdout.readline())
        self.assertEqual(response["id"], "approve")
        scope = response["result"]["structuredContent"]["scope_id"]
        self.wait_updated(peer, before)
        req = dict(invocation_id=inv["invocation_id"], phase="investigate", scope_id=scope,
                   assignments=[dict(participant_id=inv["participants"][0]["id"], goal="test")])
        self.assertEqual(peer.call("preview", **req, files=["private"])["workspace"], str(self.root.parent))
        self.assertFalse(peer.prompts)

    def test_live_update_retries_failed_image_and_failed_sync(self):
        update = self.install_engine()
        self.cli("init")
        peer = Peer(self, False)
        inv = peer.call("open", command_id="team", goal="test", lead_model="other", local_only=True)
        before = self.receipt.read_text()
        damaged = self.bin.with_name("damaged")
        damaged.write_text("#!/no/such/interpreter\n")
        damaged.chmod(0o700)
        damaged.replace(self.bin)
        time.sleep(1.3)
        self.assertEqual(peer.call("capabilities")["engine_generation"], before)
        journal = self.file.with_name(".migration.json")
        journal.write_text("pending")
        update()
        time.sleep(1.3)
        self.assertEqual(self.receipt.read_text(), before)
        self.assertEqual(journal.read_text(), "pending")
        journal.unlink()
        self.wait_updated(peer, before)
        self.assertTrue(peer.call("workflow", invocation_id=inv["invocation_id"])["local_only"])

    def test_update_sync_keeps_unchanged_catalog_bytes(self):
        update = self.install_engine()
        self.cli("init")
        # A compact v2 catalog with omitted defaults, as on first tray launch.
        doc = json.loads(self.file.read_bytes())
        doc["tray"] = False
        if not doc.get("notices"):
            doc.pop("notices", None)
        original = json.dumps(doc).encode()
        self.file.write_bytes(original)
        inode = self.file.stat().st_ino
        self.skill.unlink()
        before = self.receipt.read_text()
        update()
        self.assertIn("value", self.panel("load"))
        self.assertNotEqual(self.receipt.read_text(), before)
        self.assertTrue(self.skill.is_file())
        self.assertEqual(self.file.stat().st_ino, inode)
        self.assertEqual(self.file.read_bytes(), original)

    def test_update_panel_full_sync_once_preserves_edits_and_reconciles_grants(self):
        update = self.install_engine()
        self.cli("init")
        self.grant(command_id="team", audience="team", key="", models=[], full_snapshot=True)
        self.grant(command_id="team")
        # Simulate the missing integration left by 1.0.86.
        doc = json.loads(self.file.read_text())
        doc["targets"]["office"] = doc["targets"].pop("test")
        doc["routes"]["team"]["participants"][0]["integration"] = "office"
        doc["routes"]["second"] = dict(doc["routes"]["team"], participants=[
            dict(doc["routes"]["team"]["participants"][0], id="a" * 32)])
        self.file.write_text(json.dumps(doc))
        self.skill.write_text("local edits\n")
        db = self.file.with_name("project-permissions-v2.json")
        before = self.receipt.read_text()
        update()
        self.assertIn("value", self.panel("load"))
        self.assertNotEqual(self.receipt.read_text(), before)
        self.assertEqual(self.skill.read_text(), "local edits\n")
        self.assertTrue((self.skill.parents[1] / "second/SKILL.md").exists())
        self.assertEqual(json.loads(db.read_text())[-1]["suspended_target"], "unresolved")
        stamp = [p.stat().st_mtime_ns for p in (db, self.file, self.receipt)]
        peer = Peer(self)
        self.assertIn("project_access_warning", peer.call("open", command_id="team", goal="test", lead_model="other"))
        self.panel("load")
        self.assertEqual([p.stat().st_mtime_ns for p in (db, self.file, self.receipt)], stamp)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_live_update_can_dispatch_while_waiting_for_idle(self):
        update = self.install_engine()
        peer, inv, _, _ = self.dynamic_catalog()
        call = self.workflow_call(peer, inv, "build")
        lead = self.dispatch(peer, dict(call, phase="investigate", step="spec", lead=True), "original")
        team = peer.call("open", command_id="team", goal="test", lead_model="other")
        member = dict(participant_id=team["participants"][0]["id"], goal="local test")
        plan = peer.call("preview", invocation_id=team["invocation_id"], phase="investigate",
                         files=["file"], assignments=[member])
        before = self.receipt.read_text()
        update()
        run = peer.call("start", invocation_id=team["invocation_id"], preview_id=plan["preview_id"],
                        recipient_labels=plan["recipient_labels"], request_id="during")["run_id"]
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        self.assertEqual(peer.call("capabilities")["engine_generation"], before)
        peer.call("decide", run_id=lead, action="accepted")
        self.wait_updated(peer, before)
        peer.call("decide", run_id=run, action="accepted")
        self.assertEqual(peer.call("status", run_id=run)["decision"], "accepted")

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_live_update_waits_for_worker_queue(self):
        update = self.install_engine()
        self.cli("init")
        self.grant(command_id="team")
        doc = json.loads(self.file.read_text())
        team = doc["routes"]["team"]
        members = team["participants"]
        team.update(key=self.v1086_route_key(team), calls=2)
        members.append(dict(members[0], id="a" * 32))
        self.file.write_text(json.dumps(doc))
        db = self.file.with_name("project-permissions-v2.json")
        before = self.receipt.read_text()

        def during():
            update()
            time.sleep(1.3)
            self.assertEqual(self.receipt.read_text(), before)
            self.assertNotIn("protocol", json.loads(db.read_text())[0])

        peer, run = self.check_queued_route(members, during, workflow=False)
        self.wait_updated(peer, before)
        self.assertEqual(json.loads(db.read_text())[0]["protocol"], 3)
        self.assertEqual(peer.call("status", run_id=run)["decision"], "accepted")

    def test_auto_refresh_upgrades_only_intact_installed_commands(self):
        self.cli("init")
        folder = Path(self.env["HOME"]) / ".agents/skills/team"
        command = folder / "SKILL.md"
        policy = folder / "agents/openai.yaml"
        current = command.read_text()
        old = self.before_dispatch(current)
        self.assertIn("dispatch_first", current)
        manifest = self.file.parent / "backup-v1/manifest.json"
        record = json.loads(manifest.read_text())
        record[1]["team/SKILL.md"] = old
        manifest.write_text(json.dumps(record))

        def contents(*paths):
            return [(p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes()) for p in paths]

        original_policy = policy.read_bytes()
        for start in [lambda: Peer(self), lambda: self.panel("load")]:
            before = contents(self.file, manifest, policy)
            command.write_text(old)
            start()
            self.assertEqual(command.read_text(), current)
            upgraded = contents(command)
            start()
            self.assertEqual(contents(command), upgraded)
            self.assertEqual(contents(self.file, manifest, policy), before)

            custom = (
                current[: current.index("Use the returned node flags")]
                + current[current.index("For extra folders") :]
            )
            # Removing only the restriction block is an edit, not an earlier release.
            partial = self.before_local_only(current).replace(" Request required access immediately.", "")
            for text in [old + "My notes\n", custom, partial]:
                command.write_text(text)
                edited = contents(command)
                start()
                self.assertEqual(contents(command), edited)
            command.write_text(old)
            policy.write_text("custom policy")
            start()
            self.assertEqual(command.read_text(), old)
            self.assertEqual(policy.read_text(), "custom policy")
            policy.write_bytes(original_policy)
        Peer(self)
        self.cli("migrate", "--restore")
        self.assertFalse(command.exists())

    def test_work_project_guidance_upgrades_only_intact_work_command(self):
        self.review_workflows()
        doc = json.loads(self.file.read_text())
        for key in ("work", "personal", "work-review"):
            doc["workflows"][key]["installed"] = True
        self.file.write_text(json.dumps(doc))
        self.cli("sync")
        skills = Path(self.env["HOME"]) / ".agents/skills"
        work = skills / "work/SKILL.md"
        current = work.read_text()
        self.assertIn("project_path", current)
        self.assertIn("rev-parse --show-toplevel", current)
        for key in ("personal", "work-review"):
            self.assertNotIn("project_path", (skills / key / "SKILL.md").read_text())
        before_labels = (
            current[: current.index("Use the exact recipient_labels")]
            + current[current.index("Open routes_open with command_id=") :]
        )
        old = (
            before_labels[: before_labels.index("For development or investigation,")]
            + before_labels[before_labels.index("When the task must stay local") :]
        )
        for previous in (before_labels, old, self.before_local_only(old)):
            work.write_text(previous)
            Peer(self)
            self.assertEqual(work.read_text(), current)
        work.write_text(old + "My notes\n")
        Peer(self)
        self.assertEqual(work.read_text(), old + "My notes\n")

    def test_mcp_startup_does_not_install_migrate_or_recover_commands(self):
        before = self.file.read_bytes()
        skills = Path(self.env["HOME"]) / ".agents/skills"
        Peer(self)
        self.assertFalse(skills.exists())
        self.assertEqual(self.file.read_bytes(), before)
        self.file.unlink()
        Peer(self)
        self.assertFalse(self.file.exists())
        self.assertFalse(skills.exists())
        self.file.write_bytes(before)
        self.cli("init")
        journal = self.file.parent / ".migration.json"
        journal.write_bytes((self.file.parent / "backup-v1/manifest.json").read_bytes())
        command = skills / "team/SKILL.md"
        command.unlink()
        Peer(self)
        self.assertTrue(journal.exists())
        self.assertFalse(command.exists())
        journal.unlink()
        self.panel("load")
        self.assertFalse(command.exists())
        target = self.root / "file"
        command.symlink_to(target)
        Peer(self).call("list")
        self.assertTrue(command.is_symlink())
        self.assertEqual(target.read_text(), "before\n")

    def test_panel_refresh_can_start_before_history_is_available(self):
        self.cli("init")
        command = Path(self.env["HOME"]) / ".agents/skills/team/SKILL.md"
        current = command.read_text()
        command.write_text(self.before_dispatch(current))
        history = Path(self.env["XDG_STATE_HOME"]) / "agent-routes/v2/history.sqlite3"
        history.mkdir(parents=True)
        self.assertIn("value", self.panel("load"))
        self.assertEqual(command.read_text(), current)
        self.assertIn("error", self.panel("activity"))

    def test_panel_launch_preserves_legacy_files_until_explicit_save(self):
        before = self.file.read_bytes()
        manifest = self.file.parent / "backup-v1/manifest.json"
        skills = Path(self.env["HOME"]) / ".agents/skills"
        for _ in range(2):
            loaded = self.panel("load")["value"]
            self.panel("hosts")
            self.panel("activity")
            self.assertEqual(self.file.read_bytes(), before)
            self.assertFalse(manifest.exists())
            self.assertFalse(skills.exists())
            self.assertTrue(loaded["migration_pending"])
            self.assertEqual(loaded["catalog"]["version"], 2)

        saved = self.panel(
            "preferences", revision=loaded["revision"], timeout_minutes=20
        )["value"]
        self.assertEqual(saved["catalog"]["timeout_minutes"], 20)
        self.assertTrue(manifest.is_file())
        self.assertTrue((skills / "team/SKILL.md").is_file())
        self.assertEqual(self.panel("load")["value"], saved)
        self.cli("migrate", "--restore")
        self.assertTrue(self.panel("load")["value"]["migration_pending"])
        self.assertEqual(self.file.read_bytes(), before)
        self.assertFalse((skills / "team/SKILL.md").exists())

    def test_stale_panel_cannot_undo_rollback(self):
        before = self.file.read_bytes()
        self.cli("migrate")
        old = self.panel("load")["value"]
        self.cli("migrate", "--restore")
        stale = old["revision"]
        for action, args in [
            ("sync", {}),
            ("preferences", {"tray": False}),
            (
                "save",
                {
                    "group": "routes",
                    "key": "team",
                    "value": old["catalog"]["routes"]["team"],
                },
            ),
        ]:
            with self.subTest(action=action):
                self.assertIn("error", self.panel(action, revision=stale, **args))
                self.assertEqual(self.file.read_bytes(), before)
        fresh = self.panel("load")["value"]
        self.assertNotEqual(fresh["revision"], stale)
        synced = self.panel("sync", revision=fresh["revision"])["value"]
        self.assertEqual(synced, old)
        self.assertEqual(json.loads(self.file.read_bytes())["version"], 2)

    def test_optional_null_preserves_required_and_unknown_checks(self):
        self.cli("init")
        peer = Peer(self)
        peer.call("open", command_id="team", goal=None, error=True)
        peer.call("open", command_id="team", goal="test", extra=None, error=True)
        peer.call("status", limit=None, run_id=None)
        for limit in (0, -1, 2**63):
            peer.call("status", limit=limit, error=True)
        opened = peer.call(
            "open",
            command_id="team",
            goal="test",
            lead_model="other",
            preview_only=None,
        )
        peer.call(
            "preview",
            invocation_id=opened["invocation_id"],
            phase="investigate",
            parallelism=None,
            files=None,
            step=None,
            assignments=[
                {
                    "participant_id": opened["participants"][0]["id"],
                    "goal": "test",
                    "model": None,
                    "effort": None,
                    "paths": None,
                }
            ],
        )
        peer.call(
            "preview", invocation_id=opened["invocation_id"], phase=None, error=True
        )

    def test_aliased_open_spec_root_keeps_internal_links_blocked(self):
        alias = self.root.parent / "alias"
        alias.symlink_to(self.root)
        spec = alias / "openspec/specs/review/spec.md"
        spec.parent.mkdir(parents=True)
        spec.write_text("### Requirement: Review\n#### Scenario: Example\n")
        args = ["coordinate", "propose", "--input"]
        self.assertEqual(
            self.cli(*args, str(spec)), self.cli(*args, str(spec.relative_to(alias)))
        )
        spec.rename(spec.with_name("other"))
        spec.symlink_to(spec.with_name("other"))
        rejected = subprocess.run(
            [BIN, *args, str(spec)],
            env=self.env,
            cwd=alias,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(rejected.returncode, 0)

    def test_reassign_legacy_variant_and_reject_injected_native(self):
        self.cli("init")
        doc = json.loads(self.file.read_bytes())
        node = {
            "id": "before",
            "outcome": "Inspect",
            "acceptance": "Report",
            "phase": "review",
            "lead": True,
        }
        graph = {"kind": "workflow", "nodes": [node]}
        other = {
            "kind": "workflow",
            "nodes": [dict(node, id="old", lead=False, legacy_native=True)],
        }
        doc["workflows"] = {
            "inspect": {
                "name": "Inspect",
                "key": "a" * 32,
                "graph": graph,
                "variants": [graph, other],
            }
        }
        self.file.write_text(json.dumps(doc))

        def save(view, item):
            return self.panel(
                "save",
                group="workflows",
                key="inspect",
                revision=view["revision"],
                value=item,
            )

        view = self.panel("load")["value"]
        item = view["catalog"]["workflows"]["inspect"]
        item.update(graph=item["variants"][1], variants=[])
        view = save(view, item)["value"]
        self.assertIn("error", self.panel("check", graph=item["graph"]))
        item["graph"]["nodes"][0].update(id="ready", routes=["team"])
        view = save(view, item)["value"]
        current = view["catalog"]["workflows"]["inspect"]
        self.assertFalse(current["graph"]["nodes"][0]["legacy_native"])
        current["variants"] = [other]
        self.assertIn("error", save(view, current))
        current["variants"] = []
        current["graph"]["nodes"][0].update(id="old", routes=[], legacy_native=True)
        self.assertIn("error", save(view, current))

    def test_finding_rejects_reserved_marks_and_unknown_runs(self):
        for key in ["report", "criteria_version", "criteria/123", "1/no-finding"]:
            with self.subTest(key=key):
                reply = self.panel(
                    "finding", run_id="a" * 32, key=key, decision="confirmed"
                )
                self.assertIn("error", reply)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_decisions_are_bound_to_actual_findings(self):
        peer, req = self.replica()
        finding = {
            "path": "app/[id].ts",
            "line": 2,
            "severity": "medium",
            "risk": "risk",
            "evidence": "test",
            "reproduction": "steps",
        }
        fake = Path(self.env["HOME"]) / "codex"
        fake.write_text(
            fake.read_text().replace(
                '"okay"',
                json.dumps(json.dumps([finding, dict(finding, line=3, risk="second")])),
            )
        )
        req.update(phase="review", assignments=req["assignments"][:1])
        run = self.dispatch(peer, req, "findings")
        self.wait_done(peer, run)
        item, other = (
            f["id"] for f in peer.call("result", run_id=run, worker=1)["findings"]
        )
        peer.call("events", run_id=run, after=2**63 - 1)
        for bad in (-1, 2**63):
            peer.call("events", run_id=run, after=bad, error=True)
        for invalid in [
            {"tests": "suite.test"},
            {"source": "spec.md"},
            {"spec_hash": True},
            {"source": 23, "spec_hash": "abc"},
        ]:
            bad = subprocess.run(
                [
                    BIN,
                    "coordinate",
                    "define",
                    "--run",
                    run,
                    "--json",
                    json.dumps(
                        {"criteria": [{"id": "test", "text": "check", **invalid}]}
                    ),
                ],
                check=False,
                env=self.env,
                cwd=self.root,
                capture_output=True,
            )
            self.assertNotEqual(bad.returncode, 0, invalid)
        self.assertEqual(peer.call("cancel", run_id=run, worker=None)["cancelled"], 0)
        key = f"1/{item}"
        for invalid, decision in [
            ("report", "unchecked"),
            ("criteria_version", "confirmed"),
            ("criteria/x", "confirmed"),
            ("1/unknown", "duplicate"),
            (f"2/{item}", "unchecked"),
            (key, "accepted"),
            (key, {"confirmed": True}),
        ]:
            self.assertIn(
                "error",
                self.panel("finding", run_id=run, key=invalid, decision=decision),
            )
        self.assertTrue(
            self.panel("finding", run_id=run, key=key, decision="confirmed")["value"]
        )
        self.assertEqual(
            self.cli("findings", run, "1")["decisions"], {key: "confirmed"}
        )
        self.assertEqual(
            self.cli("findings", run, "1", "--set", item, "duplicate")["decisions"],
            {key: "duplicate"},
        )

        failed = subprocess.run(
            [
                BIN,
                "findings",
                run,
                "1",
                "--set",
                item,
                "confirmed",
                "--set",
                "unknown",
                "duplicate",
            ],
            check=False,
            env=self.env,
            cwd=self.root,
            capture_output=True,
        )
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(
            self.cli("findings", run, "1")["decisions"], {key: "duplicate"}
        )
        self.assertEqual(
            self.cli(
                "findings",
                run,
                "1",
                "--set",
                item,
                "confirmed",
                "--set",
                other,
                "duplicate",
            )["decisions"],
            {key: "confirmed", f"1/{other}": "duplicate"},
        )

    def test_graph(self):
        self.cli("init")
        cfg = json.loads(self.file.read_text())

        def entry(n):
            return {
                "name": str(n),
                "key": str(n) * 32,
                "graph": {
                    "kind": "workflow",
                    "nodes": [
                        {
                            "id": "check",
                            "phase": "review",
                            "lead": True,
                            "outcome": "Inspect",
                            "acceptance": "Report",
                        }
                    ],
                },
            }

        cfg["workflows"] = {
            "review": entry(1),
            "research": entry(2),
            "triage": {
                "name": "triage",
                "key": "3" * 32,
                "graph": {"kind": "multi", "workflows": ["review", "research"]},
            },
        }
        self.file.write_text(json.dumps(cfg))
        a, b = Peer(self), Peer(self)
        inv = a.call("open", command_id="triage", goal="test")["invocation_id"]
        a.call("workflow", invocation_id=inv, sequence=["other"], error=True)
        a.call("workflow", invocation_id=inv, sequence=["research", "review"])
        req = {"invocation_id": inv, "lead": True, "phase": "review", "step": "check"}
        a.call("preview", **req, workflow="review", error=True)
        plan = a.call("preview", **req, workflow="research")
        args = {
            "invocation_id": inv,
            "preview_id": plan["preview_id"],
            "request_id": "one",
        }
        run = a.call("start", **args)["run_id"]
        self.assertEqual(a.call("start", **args)["run_id"], run)
        for action in ["status", "cancel", "events", "delivery"]:
            b.call(action, run_id=run, error=True)
        b.call("decide", run_id=run, action="accepted", error=True)
        b.call("result", run_id=run, worker=1, error=True)
        self.assertEqual(b.call("status")["runs"], [])
        a.call("decide", run_id=run, action="accepted")
        a.call("preview", **req, workflow="review")

    def test_client_roots_and_ambiguous_folder(self):
        self.cli("init")
        child = self.root / "sub folder"
        child.mkdir()
        outer = self.root.parent
        sibling = outer / "sibling"
        sibling.mkdir()
        for root, expected in [(outer, self.root), (child, child)]:
            peer = Peer(self, roots=[root])
            self.assertEqual(
                peer.call("open", command_id="team", goal="test")["workspace"],
                str(expected),
            )
        for roots in [[sibling], [self.root, sibling]]:
            peer = Peer(self, roots=roots)
            peer.call("open", command_id="team", goal="test", error=True)
            trusted = Peer(self, True, roots=roots, folder=child)
            trusted.call(
                "open", command_id="team", goal="test", folder=str(outer), error=True
            )
            self.assertEqual(trusted.prompts, [])
            self.assertEqual(
                trusted.call("open", command_id="team", goal="test")["workspace"],
                str(child),
            )
            self.assertEqual(len(trusted.prompts), 1)

    def test_confirmation_does_not_block_status(self):
        self.cli("init")
        peer = Peer(self, True)
        inv = peer.call("open", command_id="team", goal="test")["invocation_id"]
        peer.send(
            {
                "id": 90,
                "method": "tools/call",
                "params": {
                    "name": "routes_authorize",
                    "arguments": {
                        "invocation_id": inv,
                        "purpose": "read sibling",
                        "folder": str(self.root.parent),
                    },
                },
            }
        )
        prompt = json.loads(peer.p.stdout.readline())
        self.assertEqual(prompt["method"], "elicitation/create")
        peer.send(
            {
                "id": 91,
                "method": "tools/call",
                "params": {"name": "routes_status", "arguments": {}},
            }
        )
        try:
            self.assertTrue(select.select([peer.p.stdout], [], [], 3)[0])
            status = json.loads(peer.p.stdout.readline())
            self.assertEqual(status["id"], 91)
            self.assertEqual(status["result"]["structuredContent"]["runs"], [])
        finally:
            peer.send({"id": prompt["id"], "result": {"action": "decline"}})
        refused = json.loads(peer.p.stdout.readline())
        self.assertEqual(refused["id"], 90)
        self.assertTrue(refused["result"]["isError"])

    def test_confirm(self):
        self.cli("init")
        for allow in (None, False, True):
            a = Peer(self, allow)
            inv = a.call("open", command_id="team", goal="test")["invocation_id"]
            req = {
                "invocation_id": inv,
                "folder": str(self.root.parent),
                "purpose": "additional repo",
                "patch": True,
            }
            a.call("authorize", **req, confirmed=True, error=True)
            self.assertEqual(a.prompts, [])
            a.call("authorize", **req, error=not allow)
            self.assertEqual(len(a.prompts), int(allow is not None))

    def test_private_roots_with_aliased_home(self):
        self.cli("init")
        home = Path(self.env["HOME"])
        alias = home / "alias"
        alias.symlink_to(home, target_is_directory=True)
        for key in ["HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"]:
            self.env[key] = str(alias / Path(self.env[key]).relative_to(home))
        peer = Peer(self, True)
        inv = peer.call("open", command_id="team", goal="test")["invocation_id"]
        history = home / ".state/agent-routes/v2"
        history.mkdir(parents=True, exist_ok=True)
        for folder in [
            home,
            self.file.parent,
            history,
            history.parents[1],
            self.file.parents[1],
        ]:
            with self.subTest(folder=folder):
                self.assertTrue(folder.is_dir())
                peer.call(
                    "authorize",
                    invocation_id=inv,
                    folder=str(folder),
                    purpose="private folder must stay excluded",
                    error=True,
                )

    def test_lead_aliases_and_independent_choices(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        rows = doc["routes"]["team"]["participants"]
        rows[0].update(phase_effort={}, effort=None)
        rows.append(dict(rows[0], id="a" * 32, model=None, effort="high"))
        self.file.write_text(json.dumps(doc))
        a = Peer(self, True)
        for alias in ("custom:route:", "custom:", "openai-codex:"):
            inv = a.call(
                "open",
                command_id="team",
                goal="test",
                lead_model=alias + "offline-test",
            )
            self.assertTrue(inv["participants"][0]["excluded"])
            args = {"invocation_id": inv["invocation_id"], "phase": "review"}
            fixed = {"participant_id": rows[0]["id"], "goal": "test", "effort": "high"}
            dynamic = {
                "participant_id": rows[1]["id"],
                "goal": "test",
                "model": "offline-test",
            }
            for assignment in [
                fixed,
                dynamic,
                dict(dynamic, model="other", effort="low"),
            ]:
                a.call("preview", **args, assignments=[assignment], error=True)
            a.call("authorize", **args, purpose="substitute", error=True)
            plan = a.call("preview", **args, assignments=[dict(dynamic, model="other")])
            self.assertEqual(plan["workers"][0]["recipient"]["effort"], "high")
            self.assertEqual(plan["workers"][0]["recipient"]["model"], "other")
        self.assertEqual(a.prompts, [])

    def test_lead_excluded(self):
        self.cli("init")
        a = Peer(self)
        inv = a.call(
            "open", command_id="team", goal="test", lead_model="other/offline-test"
        )
        self.assertTrue(inv["participants"][0]["excluded"])
        a.call(
            "preview",
            invocation_id=inv["invocation_id"],
            phase="review",
            assignments=[{"participant_id": inv["participants"][0]["id"], "goal": "x"}],
            error=True,
        )

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_isolated_worker(self):
        home = Path(self.env["HOME"])
        shadow = home / "shadow"
        shadow.mkdir()
        (shadow / "codex").write_text("non-executable")
        self.env["PATH"] = str(shadow) + ":" + self.env["PATH"]
        fake = home / "codex"
        # On NixOS the files in /etc/ssl/certs link through /etc/static.
        bundle = Path("/etc/ssl/certs/ca-certificates.crt")
        check_ca = f"[[ -r {bundle} && -s {bundle} ]]" if bundle.is_file() else ""
        fake.write_text(
            fake.read_text().replace(
                "set -eu",
                f"""set -eu
[[ -e .agent-routes.diff ]]
rm .agent-routes.diff
if [[ "$OSTYPE" == linux* ]]; then
    {check_ca}
    command -v mv >/dev/null
    if mv "$HOME/.codex" "$HOME/moved" 2>/dev/null; then exit 42; fi
    : > "$HOME/.codex/cache"
fi""",
            )
        )
        self.cli("init")
        a = Peer(self)
        for only in (True, False):
            inv = a.call(
                "open",
                command_id="team",
                goal="test",
                lead_model="other",
                preview_only=only,
            )
            req = {
                "invocation_id": inv["invocation_id"],
                "phase": "implement",
                "diff": True,
                "files": ["file"],
                "assignments": [
                    {
                        "participant_id": inv["participants"][0]["id"],
                        "goal": "local test",
                        "paths": ["file"],
                    }
                ],
            }
            plan = a.call("preview", **req)
            args = {
                "invocation_id": inv["invocation_id"],
                "preview_id": plan["preview_id"],
                "request_id": "one",
            }
            if only:
                a.call("start", **args, error=True)
                continue
            (self.root / "file").write_text("changed\n")
            a.call("start", **args, error=True)
            args["preview_id"] = a.call("preview", **req)["preview_id"]
            run = a.call("start", **args)["run_id"]
            for _ in range(100):
                status = a.call("status", run_id=run)
                if status["finished"]:
                    break
                time.sleep(0.1)
            self.assertEqual(
                status["workers"][0]["state"], "completed", a.call("events", run_id=run)
            )
            result = a.call("result", run_id=run, worker=1)
            self.assertIn("+after", result["patch"])
            self.assertEqual((self.root / "file").read_text(), "changed\n")
            a.call("decide", run_id=run, action="accepted", error=True)
            (self.root / "file").write_text("after\n")
            a.call("decide", run_id=run, action="accepted")

    def panel(self, action, **args):
        data = {"version": 2, "id": 1, "action": action, **args}
        return json.loads(
            subprocess.check_output(
                [self.bin, "_panel"],
                input=json.dumps(data) + "\n",
                text=True,
                env=self.env,
                cwd=self.root,
            )
        )

    def save_entry(self, group, key, **args):
        revision = self.panel("load")["value"]["revision"]
        return self.panel("save", group=group, key=key, revision=revision, **args)["value"]

    def test_panel_activity_watch_tracks_commits_and_only_sends_changed_rows(self):
        self.cli("status")
        path = Path(self.env["XDG_STATE_HOME"]) / "agent-routes/v2/history.sqlite3"
        with subprocess.Popen(
            [BIN, "_panel"], cwd=self.root, env=self.env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True,
        ) as process, sqlite3.connect(path) as db:
            def poll():
                request = {"version": 2, "id": 1, "action": "activity", "watch": True}
                process.stdin.write(json.dumps(request) + "\n")
                process.stdin.flush()
                return json.loads(process.stdout.readline())["value"]

            self.assertEqual(poll()["order"], [])
            self.assertIsNone(poll())
            now = time.time_ns() // 1_000_000
            for i in range(201):
                run = f"{i:032x}"
                info = json.dumps({"run_id": run, "title": f"Test {i}"})
                db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                           (run, "local", run, "test", info, now, None))
                db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?)",
                           (run, 1, run, "completed", "{}", now))
            self.assertIsNone(poll())  # Don't expose an uncommitted assignment.
            db.commit()
            initial = poll()
            self.assertEqual(len(initial["updates"]), 200)
            self.assertEqual(initial["order"][0], run)
            self.assertIsNone(poll())
            db.execute("INSERT INTO marks VALUES(?, 'unrelated', '1')", (run,))
            db.commit()
            self.assertIsNone(poll())
            db.execute("UPDATE jobs SET state='running' WHERE run=?", (run,))
            db.commit()
            update = poll()
            self.assertEqual(update["running"], 1)
            self.assertEqual([r["run_id"] for r in update["updates"]], [run])
            # A counter can change without a new event or updated timestamp.
            db.execute("UPDATE jobs SET meta=? WHERE run=?", ('{"progress":{"used":12}}', run))
            db.commit()
            row, = poll()["updates"]
            self.assertEqual(row["workers"][0]["progress"]["used"], 12)
            self.assertEqual(row["event_cursor"], 0)
            db.execute("INSERT INTO events(run,worker,at,body) VALUES(?,1,?,'{}')", (run, now))
            db.commit()
            self.assertGreater(poll()["updates"][0]["event_cursor"], 0)
            db.execute("UPDATE jobs SET state='failed' WHERE run=?", (run,))
            db.commit()
            self.assertEqual(poll()["updates"][0]["state"], "failed")
            self.assertIsNone(poll())
            # A supervisor can die without a final commit. Its lock release
            # must be observed even if the database version hasn't changed.
            folder = path.parent / run
            folder.mkdir()
            with (folder / "running").open("w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                db.execute("UPDATE jobs SET state='running',updated=0 WHERE run=?", (run,))
                db.commit()
                self.assertEqual(poll()["updates"][0]["state"], "running")
                self.assertIsNone(poll())
            self.assertEqual(poll()["updates"][0]["state"], "interrupted")
            self.assertIsNone(poll())
            # A new connection gets a complete baseline. Existing clients
            # keep receiving an array on every ordinary activity request.
            self.assertEqual(len(self.panel("activity", watch=True)["value"]["updates"]), 200)
            self.assertEqual(len(self.panel("activity")["value"]), 200)

    def test_archive_rejects_stale_conflicting_or_unresolved_restores(self):
        state = self.panel("load")["value"]

        def save(group, key, **args):
            return self.panel("save", group=group, key=key, revision=state["revision"], **args)

        def archive(group):
            return self.panel("archive", group=group)["value"]

        self.assertIn("entry in use", save("targets", "test", delete=True)["error"])
        self.assertFalse(archive("targets"))
        team = state["catalog"]["routes"]["team"]
        state = save("routes", "team", delete=True, value={"name": "Unsaved"})["value"]
        first = archive("routes")[0]
        self.assertEqual(first["name"], team["name"])
        self.assertNotIn("value", first)
        original_revision = state["revision"]
        state = save("targets", "test", delete=True)["value"]
        target = archive("targets")[0]
        stale = self.panel(
            "save", group="targets", key="test", revision=original_revision,
            restore=target["id"],
        )
        self.assertIn("catalog changed", stale["error"])
        self.assertIn("restore linked", save("routes", "team", restore=first["id"])["error"])
        self.assertIn("missing", save("targets", "test", restore=first["id"])["error"])
        self.assertEqual(archive("targets"), [target])
        self.assertEqual(archive("routes"), [first])
        # Reusing a slug must not rebind the archived team's integration.
        other = {"kind": "codex", "name": "Replacement"}
        state = save("targets", "test", value=other, new=True)["value"]
        self.assertIn("restore linked", save("routes", "team", restore=first["id"])["error"])
        state = save("targets", "office", original="test", value=other)["value"]
        state = save("targets", "test", restore=target["id"])["value"]
        replacement = {**team, "name": "Replacement"}
        state = save("routes", "team", value=replacement, new=True)["value"]
        self.assertIn("ID already exists", save("routes", "team", restore=first["id"])["error"])
        new_route = self.panel("load")["value"]["catalog"]["routes"]["team"]
        self.assertNotEqual(new_route.pop("key"), team.get("key"))
        self.assertEqual(new_route, replacement)
        state = save("routes", "team", delete=True)["value"]
        second, previous = archive("routes")
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(previous, first)
        state = save("routes", "team", restore=first["id"])["value"]
        self.assertEqual(state["catalog"]["routes"]["team"], team)
        self.assertEqual(archive("routes"), [second])
        self.assertEqual(self.file.with_name("archive-v2.json").stat().st_mode & 0o777, 0o600)

    def test_archive_and_catalog_recover_as_one_edit(self):
        self.cli("init")
        state = self.panel("load")["value"]
        route = state["catalog"]["routes"]["team"]
        state = self.panel("save", group="routes", key="team", revision=state["revision"],
                           value=dict(route, name="Edited"))["value"]
        before = self.file.read_text()
        keys = self.file.with_name("route-keys-v2.json")
        before_keys = keys.read_text()
        archive = self.file.with_name("archive-v2.json")
        archive.write_text("invalid")
        deletion = dict(group="routes", key="team", revision=state["revision"], delete=True)
        self.assertIn("error", self.panel("save", **deletion))
        self.assertEqual(self.file.read_text(), before)
        self.assertEqual(keys.read_text(), before_keys)
        self.assertEqual(archive.read_text(), "invalid")
        archive.unlink()
        self.assertIn("value", self.panel("save", **deletion))
        self.assertFalse(keys.exists())
        # Simulate interruption after writing both sidecars but not the catalog.
        journal = self.file.with_name(".migration.json")
        journal.write_text(json.dumps([
            {archive.name: None, keys.name: before_keys, self.file.name: before},
            {archive.name: archive.read_text(), keys.name: None, self.file.name: self.file.read_text()},
        ]))
        self.file.write_text(before)
        self.assertEqual(self.panel("archive", group="routes")["value"], [])
        self.assertFalse(journal.exists())
        self.assertFalse(archive.exists())
        self.assertEqual(keys.read_text(), before_keys)
        self.assertEqual(self.panel("load")["value"], state)

    def test_panel_hermes_login_portability(self):
        state = self.panel("load")["value"]
        connection = {"name": "Shared", "kind": "hermes", "codex_login": True}

        def save(value, revision):
            return self.panel(
                "save",
                group="targets",
                key="test",
                original="test",
                value=value,
                revision=revision,
            )

        result = save(connection, state["revision"])
        if os.uname().sysname == "Linux":
            self.assertIn("requires macOS", result["error"])
            doc = state["catalog"]
            doc["targets"]["test"] = connection
            self.file.write_text(json.dumps(doc))
            imported = self.panel("load")["value"]
            result = save({**connection, "name": "Edited"}, imported["revision"])
        saved = result["value"]
        self.assertTrue(saved["catalog"]["targets"]["test"]["codex_login"])
        profile = save({**connection, "codex_login": False}, saved["revision"])["value"]
        self.assertFalse(profile["catalog"]["targets"]["test"]["codex_login"])

    def test_multi_rename_checks_final_references_before_commit(self):
        self.cli("init")
        doc = json.loads(self.file.read_bytes())
        leaf = {
            "key": "a" * 32,
            "name": "Leaf",
            "graph": {
                "kind": "workflow",
                "nodes": [
                    {
                        "id": "inspect",
                        "phase": "investigate",
                        "lead": True,
                        "outcome": "Inspect",
                        "acceptance": "Report",
                    }
                ],
            },
        }
        bundle = {
            "key": "b" * 32,
            "name": "Bundle",
            "graph": {"kind": "multi", "workflows": ["leaf"]},
        }
        doc["workflows"] = {"leaf": leaf, "bundle": bundle}
        self.file.write_text(json.dumps(doc))
        before = self.file.read_bytes()
        state = self.panel("load")["value"]

        def save(original, key, value):
            return self.panel(
                "save",
                group="workflows",
                original=original,
                key=key,
                revision=state["revision"],
                value=value,
            )

        for installed in (True, False):
            for original, key, reference in [
                ("bundle", "renamed", "bundle"),
                ("bundle", "renamed", "renamed"),
                ("bundle", "bundle", "bundle"),
                ("leaf", "converted", "leaf"),
            ]:
                with self.subTest(installed=installed, key=key, reference=reference):
                    value = {
                        **doc["workflows"][original],
                        "installed": installed,
                        "graph": {"kind": "multi", "workflows": [reference]},
                    }
                    reply = save(original, key, value)
                    self.assertIn("itself", reply.get("error", ""))
                    self.assertEqual(self.file.read_bytes(), before)
        state = save("leaf", "source", leaf)["value"]
        updated = state["catalog"]["workflows"]["bundle"]
        self.assertEqual(updated["graph"]["workflows"], ["source"])
        state = save("bundle", "renamed", {**updated, "installed": True})["value"]
        self.assertTrue(state["catalog"]["workflows"]["renamed"]["installed"])
        self.assertEqual(self.panel("load")["value"], state)

    def test_rename_keeps_pending_migration_variants_editable(self):
        node = {
            "id": "ask",
            "phase": "review",
            "outcome": "Inspect",
            "acceptance": "Report",
            "owners": ["route"],
            "alternatives": ["test"],
        }
        entry = {
            "name": "Inspect",
            "key": "a" * 32,
            "graph": {"id": "inspect", "nodes": [node]},
        }
        (self.file.parent / "workflows-v1.json").write_text(
            json.dumps({"items": {"inspect": entry}})
        )
        policies = self.file.parent / "coordination-v1"
        policies.mkdir()
        for model in ["model-a", "model-b"]:
            policy = {"library": entry["key"], "targets": {"test": {"model": model}}}
            (policies / (model + ".json")).write_text(json.dumps({"policy": policy}))
        initial = self.panel("load")["value"]
        updated = self.panel(
            "save",
            group="targets",
            original="test",
            key="renamed",
            value=initial["catalog"]["targets"]["test"],
            revision=initial["revision"],
        )["value"]
        workflow = updated["catalog"]["workflows"]["inspect"]
        variants = workflow["variants"]
        self.assertEqual(len(variants), 2)
        for graph in variants:
            self.assertEqual(
                graph["nodes"][0]["participants"][0]["integration"], "renamed"
            )
        workflow.update(graph=variants[1], variants=[], installed=True)
        self.assertIn(
            "value",
            self.panel(
                "save",
                group="workflows",
                key="inspect",
                value=workflow,
                revision=updated["revision"],
            ),
        )

    def test_host_preflight(self):
        before = self.file.read_bytes()
        home = Path(self.env["HOME"])
        shared = home / ".agents/mcp.json"
        shared.parent.mkdir(exist_ok=True)
        shared.write_text('{"mcpServers":{"other":{}}}')
        native = home / ".zcode/cli/config.json"
        native.parent.mkdir(parents=True)
        native.write_text('{"hooks":{}}')
        self.assertEqual(self.cli("hosts")[3]["state"], "conflict")
        self.assertEqual(self.cli("register", "--host", "zcode")["state"], "conflict")
        self.assertEqual(native.read_text(), '{"hooks":{}}')
        native.write_text('{"mcp":{"servers":{"other":{}}}}')
        self.assertEqual(self.cli("register", "--host", "zcode")["state"], "installed")
        self.assertEqual(self.file.read_bytes(), before)
        self.assertFalse((self.file.parent / "backup-v1").exists())
        self.assertIn("other", json.loads(native.read_bytes())["mcp"]["servers"])
        os.mkfifo(home / ".codex/config.toml")
        rows = subprocess.check_output(
            [BIN, "hosts"], cwd=self.root, env=self.env, timeout=5
        )
        self.assertEqual(json.loads(rows)[0]["state"], "conflict")

    def test_connections(self):
        self.cli("init")
        host = Path(self.env["HOME"]) / ".codex/config.toml"
        host.write_text(
            '[mcp_servers.agent-routes]\ncommand = "/nix/store/old/bin/agent-routes"\nargs = ["mcp"]\n'
        )
        self.assertEqual(self.cli("hosts")[0]["state"], "outdated")
        self.cli("register", "--host", "codex")
        self.assertNotIn("/old/", host.read_text())
        self.assertEqual(self.cli("hosts")[0]["state"], "existing")
        stable = host.parent / "agent-routes"
        stable.symlink_to(BIN)
        host.write_text(
            f'[mcp_servers.agent-routes]\ncommand = "{stable}"\nargs = ["mcp"]\n'
        )
        self.assertEqual(self.cli("register", "--host", "codex")["state"], "existing")
        self.assertIn(str(stable), host.read_text())
        host.write_text(host.read_text() + 'env = {custom = "preserve"}\n')
        before = host.read_bytes()
        self.assertEqual(self.cli("register", "--host", "codex")["state"], "conflict")
        self.assertEqual(host.read_bytes(), before)
        self.assertIn("error", self.panel("start"))

    def legacy_commands(self, *names, integration="test"):
        import hashlib

        skills = Path(self.env["HOME"]) / ".agents/skills"
        items = {}
        for i, name in enumerate(names):
            node = {
                "id": "inspect",
                "phase": "investigate",
                "outcome": "Inspect",
                "acceptance": "Report",
                "owners": ["route"],
                "alternatives": [integration],
            }
            text = f"old {name}".encode()
            items[name] = {
                "name": name,
                "key": str(i) * 32,
                "graph": {"id": name, "nodes": [node]},
                "skill": hashlib.sha256(text).hexdigest(),
            }
            file = skills / ("workflow-" + name) / "SKILL.md"
            file.parent.mkdir(parents=True)
            file.write_bytes(text)
        (self.file.parent / "workflows-v1.json").write_text(
            json.dumps({"items": items})
        )
        return skills

    def assert_restore_refused(self, message):
        refused = subprocess.run(
            [BIN, "migrate", "--restore"],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            check=False,
            timeout=5,
        )
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(message, refused.stderr)

    def test_panel_previews_workflow_library_without_config(self):
        skills = self.legacy_commands("lint", "personal", integration="glm")
        self.file.unlink()
        (skills / "workflow-personal/SKILL.md").write_text("edited")
        expected = self.cli("migrate", "--preview")
        result = self.panel("load")["value"]
        self.assertFalse(self.file.exists())
        self.assertTrue(result["migration_pending"])
        self.assertEqual(result["catalog"], expected)
        self.assertIn(
            "Edited command preserved: workflow-personal/SKILL.md", expected["notices"]
        )
        self.assertEqual((skills / "workflow-lint/SKILL.md").read_text(), "old lint")
        self.assertFalse((skills / "lint").exists())
        self.assertEqual(
            self.panel("sync", revision=result["revision"])["value"]["catalog"],
            expected,
        )
        self.cli("migrate", "--restore")
        self.assertTrue(self.panel("load")["value"]["migration_pending"])
        self.assertFalse(self.file.exists())

    def test_rollback_preserves_recreated_command(self):
        skills = self.legacy_commands("lint")
        self.cli("migrate")
        migrated = self.file.read_bytes()
        old = skills / "workflow-lint/SKILL.md"
        self.assertFalse(old.exists())
        old.write_bytes(b"\xffmanual")
        self.assert_restore_refused(b"edited file")
        self.assertEqual(old.read_bytes(), b"\xffmanual")
        self.assertEqual(self.file.read_bytes(), migrated)

    def test_rollback_refuses_fifo(self):
        skills = self.legacy_commands("lint")
        self.cli("migrate")
        command = skills / "lint/SKILL.md"
        command.unlink()
        os.mkfifo(command)
        self.assert_restore_refused(b"edited file")
        self.assertTrue(command.is_fifo())

    def test_rollback_reimport(self):
        skills = self.legacy_commands("lint", "personal")
        edited = skills / "workflow-personal/SKILL.md"
        edited.write_text("custom")
        initial = self.file.read_bytes()
        preview = self.cli("migrate", "--preview")
        self.assertEqual(self.file.read_bytes(), initial)
        self.assertFalse((skills / "lint").exists())
        first = self.cli("migrate")
        self.assertEqual(preview, first)
        self.assertEqual(first, self.cli("migrate"))
        self.cli("migrate", "--restore")
        self.assertEqual(self.file.read_bytes(), initial)
        self.assertEqual(edited.read_text(), "custom")
        self.assertEqual(self.cli("migrate", "--preview"), preview)
        self.assertEqual(self.cli("migrate"), first)
        command = skills / "lint/SKILL.md"
        self.assertTrue(command.is_file())
        command.write_text("manual edit")
        self.assert_restore_refused(b"edited file")
        self.assertEqual(command.read_text(), "manual edit")
        self.assertEqual(self.cli("migrate"), first)

    def test_rollback_keeps_latest_v1_edits(self):
        self.file.write_text('{"targets":{},"routes":{}}')
        catalog = self.cli("migrate")
        self.cli("migrate", "--restore")
        modified = dict(json.loads(self.file.read_text()), name="Edited in v1")
        self.file.write_text(json.dumps(modified))
        self.assert_restore_refused(b"expected a v2 catalog")
        self.assertEqual(json.loads(self.file.read_text()), modified)
        backup = self.file.parent / "backup-v2.json"
        self.assertEqual(json.loads(backup.read_text()), catalog)
        self.cli("migrate")
        self.cli("migrate", "--restore")
        self.assertEqual(json.loads(self.file.read_text()), modified)

    def test_interrupted_migration_preserves_manual_edits(self):
        before = self.file.read_bytes()
        self.cli("migrate")
        base = self.file.parent
        journal = base / ".migration.json"
        manifest = (base / "backup-v1/manifest.json").read_bytes()
        journal.write_bytes(manifest)
        migrated = self.file.read_bytes()
        cmd = Path(self.env["HOME"]) / ".agents/skills/team/SKILL.md"
        generated = cmd.read_bytes()
        cmd.write_text("manual edit")
        self.assertIn("edited file", self.panel("load")["error"])
        self.assertEqual(self.file.read_bytes(), migrated)
        self.assertEqual(cmd.read_text(), "manual edit")
        self.assertEqual(journal.read_bytes(), manifest)
        cmd.write_bytes(generated)
        self.assertTrue(self.panel("load")["value"]["migration_pending"])
        self.assertEqual(self.file.read_bytes(), before)
        self.assertFalse(cmd.exists())
        self.assertFalse(journal.exists())

    def test_missing_legacy_integration_is_editable_but_not_runnable(self):
        self.legacy_commands("audit", integration="old-slot")
        loaded = self.panel("load")["value"]
        wf = loaded["catalog"]["workflows"]["audit"]
        self.assertTrue(any("old-slot" in s for s in loaded["catalog"]["notices"]))
        client = Peer(self)
        client.call("open", command_id="audit", goal="test", error=True)
        old = wf["graph"]["nodes"][0]["participants"][0]
        self.assertEqual(old["integration"], "old-slot")
        old["integration"] = "test"
        current = self.panel(
            "save",
            group="workflows",
            key="audit",
            value=wf,
            revision=loaded["revision"],
        )["value"]
        self.assertEqual(current["catalog"], self.cli("migrate"))
        member = client.call("open", command_id="audit", goal="test")["graphs"][
            "audit"
        ]["nodes"][0]["available"][0]
        self.assertEqual(member["id"], old["id"])

    def test_project_templates_and_pinned_effort(self):
        import hashlib

        base = self.file.parent
        config = json.loads(self.file.read_text())
        config["routes"]["team"].update(
            host_choice=True, member_effort={"test": {"investigate": "low"}}
        )
        self.file.write_text(json.dumps(config))
        policies = base / "coordination-v1"
        policies.mkdir()
        imported = {}
        for i in range(4):
            project = str(i) * 64
            folder = base / "templates-v1" / project
            folder.mkdir(parents=True)
            node = {
                "id": "a",
                "phase": "investigate",
                "owners": ["route"],
                "alternatives": ["test"],
                "outcome": f"Шаг {i}",
                "acceptance": "Report",
            }
            graph = {"id": "audit", "nodes": [node]}
            (folder / "graph.json").write_text(json.dumps(graph) if i < 3 else "{")
            if i == 2:
                imported[project] = hashlib.sha256(
                    json.dumps([graph, {}], sort_keys=True).encode()
                ).hexdigest()
            policy = {
                "graph": "audit",
                "calls": i + 1,
                "targets": {"test": {"model": f"fixed-{i}", "mode": "inherit"}},
            }
            (policies / (project + ".json")).write_text(json.dumps({"policy": policy}))
        (base / "workflows-v1.json").write_text(
            json.dumps({"items": {}, "imported": imported})
        )
        preview = self.cli("migrate", "--preview")
        self.assertEqual(self.cli("migrate"), preview)
        self.assertEqual(set(preview["workflows"]), {"audit", "audit-2"})
        self.assertIsNone(preview["routes"]["team"]["participants"][0]["effort"])
        for i, name in enumerate(["audit", "audit-2"]):
            entry = preview["workflows"][name]
            self.assertEqual(entry["variants"], [])
            self.assertEqual(entry["graph"]["calls"], i + 1)
            person = entry["graph"]["nodes"][0]["participants"][0]
            self.assertEqual(person["model"], f"fixed-{i}")
            self.assertEqual(person["effort"], "low")
        self.cli("migrate", "--restore")
        self.assertEqual(self.cli("migrate"), preview)

    def test_legacy_effort_and_partial_policy_migration(self):
        names = ["inherit", "fixed", "narrow", "broken", "plain"]
        self.legacy_commands(*names)
        source = self.file.parent / "workflows-v1.json"
        library = json.loads(source.read_text())
        policies = self.file.parent / "command-access-v1"
        policies.mkdir()
        for name in names:
            entry = library["items"][name]
            entry["layout"] = "bad" if name == "plain" else None
            node = entry["graph"]["nodes"][0]
            node.update(effort="fixed", levels=["low"])
            if name in ("fixed", "narrow"):
                node.update(effort="choose", levels=["medium", "high"])
            binding = {"mode": "inherit", "levels": []}
            if name == "fixed":
                binding.update(mode="fixed", levels=["low"])
            if name == "narrow":
                binding.update(mode="choose", levels=["low", "medium", "high"])
            if name != "plain":
                policy = {
                    "mode": "commands",
                    "targets": {"test": binding},
                    "groups": [] if name == "broken" else None,
                }
                (policies / f"{name}.json").write_text(json.dumps({"policy": policy}))
        source.write_text(json.dumps(library))
        migrated = self.cli("migrate", "--preview")
        entries = migrated["workflows"]
        for name, effort, levels in [
            ("inherit", "high", []),
            ("fixed", "low", ["low"]),
            ("narrow", None, ["medium", "high"]),
            ("plain", "low", ["low"]),
        ]:
            part = entries[name]["graph"]["nodes"][0]["participants"][0]
            self.assertEqual((part["effort"], part["levels"]), (effort, levels), name)
            self.assertEqual(entries[name]["layout"], {})
        self.assertTrue(entries["broken"]["variants"])
        self.assertIn("invalid legacy policy broken", str(migrated["notices"]))
        self.assertIn("Invalid legacy layout plain", str(migrated["notices"]))
        self.assertEqual(self.panel("load")["value"]["catalog"]["workflows"], entries)

    def test_per_command_policy_migration(self):
        self.legacy_commands("lint", "audit")
        policies = self.file.parent / "command-access-v1"
        policies.mkdir()
        policy = {"mode": "commands", "targets": {"test": {"model": "only-lint"}}}
        (policies / "lint.json").write_text(json.dumps({"policy": policy}))
        entries = self.cli("migrate", "--preview")["workflows"]
        for key, model in [("lint", "only-lint"), ("audit", "offline-test")]:
            node = entries[key]["graph"]["nodes"][0]
            self.assertEqual(node["participants"][0]["model"], model)

    def test_commands_and_history(self):
        import hashlib

        home = Path(self.env["HOME"])
        items = {}
        for i, k in enumerate(["team", "lint", "personal"]):
            before = b"v1 command"
            node = {
                "id": "ask",
                "phase": "review",
                "outcome": "Inspect",
                "acceptance": "Report",
                "owners": ["native"],
                "alternatives": [],
            }
            items[k] = {
                "name": k,
                "key": str(i) * 32,
                "graph": {"id": k, "nodes": [node]},
                "skill": hashlib.sha256(before).hexdigest(),
            }
            f = home / ".agents/skills" / ("workflow-" + k) / "SKILL.md"
            f.parent.mkdir(parents=True)
            f.write_bytes(b"edited" if k == "personal" else before)
        (self.file.parent / "workflows-v1.json").write_text(
            json.dumps({"items": items})
        )
        history = Path(self.env["XDG_STATE_HOME"]) / "agent-routes/runs" / ("a" * 16)
        history.mkdir(parents=True)
        (history / "run.json").write_text(
            '{"route":"original","count":2,"project":"/code","created":125.5,'
            '"managed":{"host":"Lab","workflow":"audit","task":"check","generation":2}}'
        )
        # A missing earlier status must not shift the remaining worker numbers.
        (history / "2").mkdir()
        (history / "2/status.json").write_text(
            '{"state":"done","model":"offline-test","kind":"codex","effort":"high",'
            '"updated":126.75,"tokens":{"input":4,"output":2,"turns":1}}'
        )
        (history / "2/result.json").write_text(
            '{"text":"old result","report":"legacy report"}'
        )
        migrated = self.cli("migrate")
        self.assertEqual(migrated, self.cli("migrate"))
        skills = home / ".agents/skills"
        self.assertTrue((skills / "workflow-team/SKILL.md").exists())
        self.assertTrue((skills / "lint/SKILL.md").exists())
        self.assertFalse((skills / "workflow-lint/SKILL.md").exists())
        self.assertEqual(
            (skills / "workflow-personal/SKILL.md").read_bytes(), b"edited"
        )
        self.assertTrue(
            migrated["workflows"]["team"]["graph"]["nodes"][0]["legacy_native"]
        )
        row = self.cli("status")[0]
        self.assertEqual(row["command_id"], "original")
        self.assertEqual(row["workspace"], "/code")
        self.assertEqual(
            [row[k] for k in ["host", "workflow", "step", "attempt"]],
            ["Lab", "audit", "check", 2],
        )
        self.assertEqual(self.cli("analytics")["usage"], {"input": 4, "output": 2})
        self.assertEqual(row["created"], 125500)
        self.assertEqual(row["workers"][0]["state"], "interrupted")
        self.assertEqual(row["workers"][1]["state"], "completed")
        self.assertEqual(row["workers"][1]["updated"], 126750)
        self.assertEqual(row["workers"][1]["recipient"]["model"], "offline-test")
        self.assertEqual(self.cli("status", history.name)["workers"], row["workers"])
        result = self.panel("inspect", run_id=history.name, worker=2)["value"]
        self.assertEqual(result["text"], "old result")
        self.assertEqual(result["report"], "legacy report")
        peer = Peer(self)
        peer.call("open", command_id="workflow-team", goal="Inspect", error=True)
        self.cli("migrate", "--restore")
        self.assertEqual(
            (skills / "workflow-lint/SKILL.md").read_bytes(), b"v1 command"
        )

    def test_many(self):
        catalog = self.panel("load")["value"]
        route = catalog["catalog"]["routes"]["team"]
        members = [
            dict(
                route["participants"][0],
                id=f"{i:032x}",
                model=None if i % 2 else "offline-test",
                effort="low" if i % 3 else None,
            )
            for i in range(100)
        ]
        route["participants"] = members
        req = {
            "group": "routes",
            "key": "team",
            "value": route,
            "revision": catalog["revision"],
        }
        result = self.panel("save", **req)["value"]
        self.assertIn("error", self.panel("save", **req))
        self.assertEqual(result["catalog"]["routes"]["team"]["participants"], members)
        peer = Peer(self)
        session = peer.call("open", command_id="team", goal="test", lead_model="other")
        rows = session["participants"]
        self.assertEqual([r["id"] for r in rows], [r["id"] for r in members])
        self.assertIsNone(rows[3]["model"])
        self.assertIsNone(rows[3]["effort"])
        # Two identical assignments from opposite ends of the same large route.
        ids = [rows[i]["id"] for i in [2, 98]]
        args = {
            "invocation_id": session["invocation_id"],
            "phase": "investigate",
            "assignments": [
                {"participant_id": pid, "goal": "local test"} for pid in ids
            ],
        }
        plan = peer.call("preview", **args)
        self.assertEqual([w["participant_id"] for w in plan["workers"]], ids)
        self.assertEqual(
            plan["workers"][0]["recipient"], plan["workers"][1]["recipient"]
        )
        (Path(self.env["HOME"]) / ".codex/auth.json").write_text(
            '{"tokens":{"account_id":"synthetic-changed","access_token":"synthetic2"}}'
        )
        peer.call(
            "start",
            invocation_id=args["invocation_id"],
            preview_id=plan["preview_id"],
            request_id="stale-account",
            error=True,
        )
        self.assertEqual(peer.call("status")["runs"], [])
        if os.getenv("AR_ISOLATION_TEST"):
            run = self.dispatch(peer, args, "two")
            other = Peer(self)
            other.call("cancel", run_id=run, worker=1, error=True)
            self.wait_done(peer, run)
            for n, pid in enumerate(ids, 1):
                self.assertEqual(
                    peer.call("result", run_id=run, worker=n)["participant_id"], pid
                )
                other.call("result", run_id=run, worker=n, error=True)
        members[3]["id"] = members[2]["id"]
        req["revision"] = result["revision"]
        self.assertIn("error", self.panel("save", **req))

    def test_many_workflow_participants_and_review(self):
        state = self.panel("load")["value"]
        template = state["catalog"]["routes"]["team"]["participants"][0]
        members = [
            dict(
                template,
                id=f"{i:032x}",
                model=None if i % 2 else "offline-test",
                effort="high" if i % 3 else None,
                specialization=["Review", "Research", ""][i % 3],
            )
            for i in reversed(range(100))
        ]
        step = {
            "id": "scan",
            "phase": "investigate",
            "outcome": "Scan",
            "acceptance": "Report",
        }
        review = dict(
            step,
            id="review",
            phase="review",
            lead=True,
            requires=["scan"],
            reviews="scan",
        )
        graph = {
            "kind": "workflow",
            "nodes": [dict(step, participants=members), review],
        }
        entry = {
            "name": "Audit",
            "graph": graph,
            "layout": {"scan": [10, 30]},
            "installed": True,
        }
        req = {
            "group": "workflows",
            "key": "audit",
            "value": entry,
            "revision": state["revision"],
        }
        self.assertTrue(self.panel("check", graph=graph)["value"]["valid"])
        review["legacy_native"] = True
        self.assertIn("native is legacy-only", self.panel("save", **req)["error"])
        self.assertEqual(self.panel("load")["value"], state)
        del review["legacy_native"]
        self.assertIn("value", self.panel("save", **req))
        current = self.panel("load")["value"]
        saved = current["catalog"]["workflows"]["audit"]
        self.assertEqual(saved["graph"]["nodes"][0]["participants"], members)
        self.assertEqual(saved["graph"]["nodes"][1]["reviews"], "scan")
        self.assertEqual(saved["layout"], entry["layout"])
        review["requires"] = []
        self.assertIn("error", self.panel("check", graph=graph))
        req["revision"] = current["revision"]
        self.assertIn("error", self.panel("save", **req))
        self.assertEqual(self.panel("load")["value"], current)

    def replica(self, limit=1):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        team = doc["routes"]["team"]
        team["limit"] = limit
        team["participants"] = [
            dict(team["participants"][0], id=f"{i:032x}") for i in range(3)
        ]
        self.file.write_text(json.dumps(doc))
        a = Peer(self)
        inv = a.call("open", command_id="team", goal="test", lead_model="other")
        return a, {
            "invocation_id": inv["invocation_id"],
            "phase": "investigate",
            "files": ["file"],
            "assignments": [
                {"participant_id": p["id"], "goal": "local test"}
                for p in inv["participants"]
            ],
        }

    def wait_done(self, peer, run):
        for _ in range(180):
            doc = peer.call("status", run_id=run)
            if doc["finished"]:
                return doc
            time.sleep(0.05)
        self.fail(doc)

    def dispatch(self, peer, request, key):
        plan = peer.call("preview", **request)
        return peer.call(
            plan["start_tool"].removeprefix("routes_"),
            invocation_id=request["invocation_id"],
            preview_id=plan["preview_id"],
            request_id=key,
        )["run_id"]

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_workflow_decision_tracks_effective_route_and_executor(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        route = doc["routes"]["team"]
        self.assertNotIn("key", route)
        member = route["participants"][0]
        doc["targets"]["other"] = dict(doc["targets"]["test"])
        step = {"id": "inspect", "phase": "investigate", "outcome": "Inspect", "acceptance": "Report"}
        nodes = [
            dict(step, routes=["team"]),
            dict(step, id="verify", lead=True, requires=["inspect"]),
        ]
        doc["workflows"]["flow"] = {"key": "a" * 32, "graph": {"kind": "workflow", "calls": 1, "nodes": nodes}}
        self.file.write_text(json.dumps(doc))
        peer = Peer(self, False)

        def completed():
            inv = peer.call("open", command_id="flow", goal="test", lead_model="other")["invocation_id"]
            req = {"invocation_id": inv, "workflow": "flow", "phase": "investigate"}
            worker = {"participant_id": member["id"], "goal": "local test"}
            inspect = dict(req, step="inspect", files=["file"], assignments=[worker])
            run = self.dispatch(peer, inspect, "inspect-" + inv)
            self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
            return run, dict(req, step="verify", lead=True)

        def edit(group, key, **changes):
            state = self.panel("load")["value"]
            value = dict(state["catalog"][group][key], **changes)
            return self.panel("save", group=group, key=key, revision=state["revision"], value=value)["value"]

        first, followup = completed()
        second, verify = completed()
        pending, _ = completed()
        edit("routes", "team")
        peer.call("decide", run_id=first, action="accepted")
        peer.call("preview", **followup)
        edit("routes", "team", name="New display name")
        edit("targets", "other", kind="hermes")
        edit("targets", "test", name="Cosmetic")
        peer.call("decide", run_id=second, action="accepted")
        peer.call("preview", **verify)

        def stale():
            reply = peer.call("decide", run_id=pending, action="accepted", error=True)
            self.assertIn("workflow step changed", reply["error"])
            self.assertIn("workflow step changed", peer.call("preview", **followup, error=True)["error"])

        edit("targets", "test", kind="hermes")
        stale()
        edit("targets", "test", kind="codex", profile="office")
        stale()
        edit("targets", "test", profile=doc["targets"]["test"]["profile"])
        peer.call("preview", **followup)
        # A new command with the same people still invalidates the decision.
        doc = json.loads(self.file.read_text())
        doc["routes"]["team"]["key"] = "b" * 32
        self.file.write_text(json.dumps(doc))
        stale()
        self.assertEqual(peer.prompts, [])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_workflow_ignores_ineligible_reviewers_when_accepting_investigation(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        doc["targets"]["reviewer"] = doc["targets"]["test"].copy()
        members = doc["routes"]["team"]["participants"]
        reviewer = dict(members[0], id="b" * 32, integration="reviewer", phases=["review"])
        members.append(reviewer)
        node = dict(id="inspect", phase="investigate", outcome="Inspect", acceptance="Report")
        nodes = [
            dict(node, routes=["team"], participants=[dict(reviewer, id="c" * 32)]),
            dict(node, id="verify", lead=True, requires=["inspect"]),
        ]
        doc["workflows"]["flow"] = dict(key="a" * 32, graph=dict(kind="workflow", calls=1, nodes=nodes))
        self.file.write_text(json.dumps(doc))
        peer = Peer(self, False)
        inv = peer.call("open", command_id="flow", goal="test", lead_model="other")
        req = dict(invocation_id=inv["invocation_id"], workflow="flow", phase="investigate")
        worker = dict(participant_id=members[0]["id"], goal="local test")
        run = self.dispatch(peer, dict(req, step="inspect", files=["file"], assignments=[worker]), "run")
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        self.save_entry("targets", "reviewer", value=dict(doc["targets"]["reviewer"], profile="office"))
        peer.call("decide", run_id=run, action="accepted")
        peer.call("preview", **req, step="verify", lead=True)
        # Making the routed reviewer eligible is a real change to the step.
        reviewer["phases"].append("investigate")
        self.save_entry("routes", "team", value=doc["routes"]["team"])
        stale = peer.call("preview", **req, step="verify", lead=True, error=True)
        self.assertIn("workflow step changed", stale["error"])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_workflow_stamp_uses_effective_effort_and_excludes_lead_alias(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        doc["targets"]["excluded"] = dict(doc["targets"]["test"])
        team = doc["routes"]["team"]
        (member,) = team["participants"]
        member["phase_effort"] = {"investigate": "high", "review": "high"}
        alias = dict(member, id="c" * 32, model="openai:other-latest", integration="excluded")
        node = dict(phase="investigate", outcome="Inspect", acceptance="Report")
        nodes = [dict(node, id="inspect", routes=["team"], participants=[alias]),
                 dict(node, id="verify", lead=True, requires=["inspect"])]
        doc["workflows"]["flow"] = dict(key="b" * 32, graph=dict(kind="workflow", calls=1, nodes=nodes))
        self.file.write_text(json.dumps(doc))
        peer = Peer(self, False)
        inv = peer.call("open", command_id="flow", goal="test", lead_model="other")
        req = dict(invocation_id=inv["invocation_id"], workflow="flow", phase="investigate")
        run = self.dispatch(peer, dict(req, step="inspect", files=["file"],
                                      assignments=[dict(participant_id=member["id"], goal="local test")]), "inspect")
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        member["phase_effort"]["review"] = "low"
        self.save_entry("routes", "team", value=team)
        self.save_entry("targets", "excluded", value=dict(doc["targets"]["excluded"], profile="office"))
        peer.call("decide", run_id=run, action="accepted")
        followup = dict(req, step="verify", lead=True)
        peer.call("preview", **followup)
        member["phase_effort"]["investigate"] = "low"
        self.save_entry("routes", "team", value=team)
        self.assertIn("workflow step changed", peer.call("preview", **followup, error=True)["error"])
        member["phase_effort"]["investigate"] = "high"
        self.save_entry("routes", "team", value=team)
        peer.call("preview", **followup)
        alias["model"] = "available"
        self.save_entry("workflows", "flow", value=doc["workflows"]["flow"])
        self.assertIn("workflow step changed", peer.call("preview", **followup, error=True)["error"])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_first_route_save_keeps_queued_work_and_call_budget(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        team = doc["routes"]["team"]
        members = team["participants"]
        members.append(dict(members[0], id="a" * 32))
        step = dict(id="inspect", phase="investigate", outcome="Inspect", acceptance="Report", routes=["team"])
        doc["workflows"]["flow"] = dict(key="b" * 32, graph=dict(kind="workflow", calls=2, nodes=[step]))
        self.file.write_text(json.dumps(doc))
        state = self.panel("load")["value"]
        self.assertNotIn("key", state["catalog"]["routes"]["team"])

        def persist_key():
            saved = self.panel("save", group="routes", key="team", revision=state["revision"], value=team)
            self.assertEqual(saved["value"]["catalog"]["routes"]["team"]["key"], self.v1086_route_key(team))

        self.check_queued_route(members, persist_key, workflow=True)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_imported_grant_protocol_upgrade_keeps_queued_work(self):
        self.check_imported_grant_upgrade(sync=True)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_imported_grant_first_save_keeps_queued_work(self):
        self.check_imported_grant_upgrade(sync=False)

    def check_imported_grant_upgrade(self, *, sync):
        self.cli("init")
        self.grant(command_id="team")
        db = self.file.with_name("project-permissions-v2.json")
        (original,) = json.loads(db.read_text())
        self.assertNotIn("protocol", original)
        # 1.0.86 persists the previous roster key inline when adding a member.
        doc = json.loads(self.file.read_text())
        route = doc["routes"]["team"]
        route.update(key=self.v1086_route_key(route), calls=2)
        members = route["participants"]
        members.append(dict(members[0], id="a" * 32))
        self.file.write_text(json.dumps(doc))

        def upgrade():
            if sync:
                self.cli("sync")
            else:
                self.save_entry("routes", "team", value=route)
            self.assertEqual(json.loads(db.read_text()), [dict(original, protocol=3)])
            self.assertEqual(self.panel("load")["value"]["catalog"]["routes"]["team"], route)

        self.check_queued_route(members, upgrade, workflow=False)

    def check_queued_route(self, members, while_queued, *, workflow):
        # A claimed slot may still be checking the catalog. Have the first mock
        # signal actual startup, then hold the slot until the save has committed.
        fake = Path(self.env["HOME"]) / "codex"
        sleep = "/bin/sleep" if os.uname().sysname == "Darwin" else Path(shutil.which("sleep")).resolve()
        hook = "read -r -d '' task || true"
        fake.write_text(fake.read_text().replace(hook, hook + f"""
if [[ "$task" == *"local test hold"* ]]; then
echo '{{"type":"item.started","item":{{"type":"reasoning"}}}}'
while [[ ! -e resume ]]; do {sleep} 0.05; done
fi"""))
        peer = Peer(self, False)
        inv = peer.call("open", command_id="flow" if workflow else "team", goal="test", lead_model="other")
        workers = [dict(participant_id=p["id"], goal="local test") for p in members]
        workers[0]["goal"] = "local test hold"
        request = dict(invocation_id=inv["invocation_id"], phase="investigate", parallelism=1, assignments=workers)
        if workflow:
            request.update(workflow="flow", step="inspect", files=["file"])
        else:
            request.update(scope_id=inv["project_access"][0]["scope_id"], files=["private"])
        run = self.dispatch(peer, request, "queue")
        try:
            for _ in range(200):
                first, second = peer.call("status", run_id=run)["workers"]
                if first.get("progress", {}).get("stage") == "thinking":
                    break
                time.sleep(0.025)
            else:
                self.fail(first)
            self.assertEqual(second["state"], "queued")
            while_queued()
            job = Path(self.env["XDG_STATE_HOME"]) / "agent-routes/v2" / run / "1"
            (next(job.glob("stage-*/workspace")) / "resume").touch()
            done = self.wait_done(peer, run)
        finally:
            if not peer.call("status", run_id=run)["finished"]:
                peer.call("cancel", run_id=run)
                self.wait_done(peer, run)
        self.assertEqual([w["state"] for w in done["workers"]], ["completed", "completed"])
        peer.call("decide", run_id=run, action="accepted")
        return peer, run

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_standalone_preview_distinguishes_derived_key_from_route_edit(self):
        self.cli("init")
        peer = Peer(self, False)
        inv = peer.call("open", command_id="team", goal="test", lead_model="other")
        team = self.panel("load")["value"]["catalog"]["routes"]["team"]
        worker = dict(participant_id=team["participants"][0]["id"], goal="local test")
        req = dict(invocation_id=inv["invocation_id"], phase="investigate", files=["file"], assignments=[worker])
        plan = peer.call("preview", **req)
        self.save_entry("routes", "team", value=team)
        run = peer.call("start", invocation_id=inv["invocation_id"], preview_id=plan["preview_id"],
                        request_id="saved")["run_id"]
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        plan = peer.call("preview", **req)
        self.save_entry("routes", "team", value=dict(team, public_instructions="Changed"))
        stale = peer.call("start", invocation_id=inv["invocation_id"], preview_id=plan["preview_id"],
                          request_id="changed", error=True)
        self.assertIn("stale preview", stale["error"])

    def test_decisions_follow_current_dependencies(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        node = {
            "phase": "investigate",
            "lead": True,
            "outcome": "inspect",
            "acceptance": "report",
        }
        steps = [
            dict(node, id="a"),
            dict(node, id="b", requires=["a"]),
            dict(node, id="c", requires=["b"]),
        ]
        doc["workflows"]["flow"] = {
            "key": "a" * 32,
            "graph": {"kind": "workflow", "nodes": steps},
        }
        self.file.write_text(json.dumps(doc))
        a = Peer(self)
        inv = a.call("open", command_id="flow", goal="test")["invocation_id"]
        req = {
            "invocation_id": inv,
            "workflow": "flow",
            "phase": "investigate",
            "lead": True,
        }
        for step in "ab":
            run = self.dispatch(a, dict(req, step=step), step)
            a.call("decide", run_id=run, action="accepted")
        old = a.call("preview", step="c", **req)
        repeat = self.dispatch(a, dict(req, step="a"), "repeat")
        a.call("preview", step="b", **req, error=True)
        a.call("preview", step="c", **req, error=True)
        a.call("decide", run_id=repeat, action="accepted")
        again = self.dispatch(a, dict(req, step="b"), "again")
        a.call("decide", run_id=again, action="accepted")
        a.call(
            "start",
            invocation_id=inv,
            preview_id=old["preview_id"],
            request_id="c",
            error=True,
        )
        self.dispatch(a, dict(req, step="c"), "c")

    def test_mcp_catalog_queries_leave_job_history_to_workflow(self):
        peer, inv, _, _ = self.dynamic_catalog()
        call = self.workflow_call(peer, inv, "build")
        spec = dict(call, phase="investigate", step="spec", lead=True)
        run = self.dispatch(peer, spec, "abandoned")
        peer.close()
        db = Path(self.env["XDG_STATE_HOME"]) / "agent-routes/v2/history.sqlite3"

        def state():
            connection = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
            try:
                return connection.execute("SELECT state FROM jobs WHERE run=?", (run,)).fetchone()[0]
            finally:
                connection.close()

        observer = Peer(self)
        observer.call("list")
        observer.call("capabilities")
        observer.call("diagnose", integration="test")
        other = observer.call("open", command_id="release", goal="test", lead_model="other")
        self.assertEqual(state(), "running")
        observer.call("workflow", invocation_id=other["invocation_id"])
        self.assertEqual(state(), "interrupted")

    def test_lead_lifetime_follows_decision_and_connection(self):
        peer, inv, _, _ = self.dynamic_catalog()
        call = self.workflow_call(peer, inv, "build")
        spec = dict(call, phase="investigate", step="spec", lead=True)

        def age(run):
            db = Path(self.env["XDG_STATE_HOME"]) / "agent-routes/v2/history.sqlite3"
            with sqlite3.connect(db) as connection:
                connection.execute("UPDATE jobs SET updated=0 WHERE run=?", (run,))
            connection.close()

        for action in ["accepted", "failed", "rejected", "cancelled"]:
            run = self.dispatch(peer, spec, action)
            age(run)
            status = peer.call("status", run_id=run)
            self.assertFalse(status["finished"])
            self.assertEqual(status["workers"][0]["state"], "running")
            self.assertEqual(self.panel("activity")["value"][0]["state"], "running")
            self.assertEqual(self.cli("bar")["running"], 1)
            peer.call("preview", **spec, error=True)
            peer.call("result", run_id=run, worker=1, error=True)
            peer.call("decide", run_id=run, action="accepted", report=" ", error=True)
            self.assertFalse(peer.call("status", run_id=run)["finished"])
            peer.call("decide", run_id=run, action=action)
            status = peer.call("status", run_id=run)
            self.assertTrue(status["finished"])
            self.assertEqual(status["decision"], action)
            terminal = "completed" if action == "accepted" else action
            self.assertEqual(status["workers"][0]["state"], terminal)
            events = peer.call("events", run_id=run)["events"]
            self.assertEqual([e["data"]["state"] for e in events], ["running", terminal])
            self.assertEqual(self.cli("bar")["running"], 0)
            peer.call("decide", run_id=run, action="accepted", error=True)

        for external in [False, True]:
            run = self.dispatch(peer, spec, f"stop-{external}")
            if external:
                self.cli("cancel", run)
            else:
                peer.call("cancel", run_id=run, worker=1)
            self.assertEqual(peer.call("status", run_id=run)["workers"][0]["state"], "cancelled")
            peer.call("decide", run_id=run, action="accepted", report="late", error=True)
        run = self.dispatch(peer, spec, "abandoned")
        peer.close()
        self.assertEqual(self.cli("status", run)["workers"][0]["state"], "interrupted")
        tail = self.panel("events", run_id=run)["value"]["events"][-1]
        self.assertEqual(tail["data"]["state"], "interrupted")

    def team_workflows(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        member = doc["routes"]["team"]["participants"][0]
        node = dict(phase="investigate", lead=True, outcome="Do", acceptance="Check")
        for i, name in enumerate(["work", "personal"]):
            flow = name + "-develop"
            graph = [
                dict(node, id="scope"),
                dict(
                    node,
                    id="code",
                    phase="implement",
                    requires=["scope"],
                    routes=["team"],
                    writes=["file"],
                ),
                dict(
                    node,
                    id="tests",
                    phase="implement",
                    requires=["scope"],
                    participants=[dict(member, id=str(i + 1) * 32)],
                    writes=["test"],
                ),
                dict(node, id="verify", requires=["code", "tests"]),
            ]
            doc["workflows"][flow] = dict(
                key=str(i + 3) * 32, graph=dict(kind="workflow", nodes=graph, calls=1)
            )
            doc["workflows"][name] = dict(
                key=str(i + 5) * 32, graph=dict(kind="multi", workflows=[flow])
            )
        self.file.write_text(json.dumps(doc))
        return member["id"]

    def review_workflows(self):
        member = self.team_workflows()
        doc = json.loads(self.file.read_text())
        node = dict(phase="review", lead=True, outcome="Inspect", acceptance="Report")
        for i, name in enumerate(["work", "personal"]):
            flow = name + "-review"
            nodes = [
                dict(node, id="lead"),
                dict(node, id="review", routes=["team"], project_with_diff=True),
                dict(node, id="verify", phase="investigate", requires=["lead", "review"]),
            ]
            doc["workflows"][flow] = dict(
                key=str(i + 7) * 32, graph=dict(kind="workflow", nodes=nodes)
            )
            doc["workflows"][name]["graph"]["workflows"].append(flow)
        self.file.write_text(json.dumps(doc))
        return member

    def access_request(self, **overrides):
        if "command_id" not in overrides:
            overrides.setdefault("team", "work")
        return {
            "path": str(self.root.parent),
            "key": "test",
            "models": ["offline-test"],
            "full_snapshot": False,
            "diff": False,
            "patch": False,
            **overrides,
        }

    def grant(self, **overrides):
        request = self.access_request(**overrides)
        preview = self.panel("project_access_preview", **request)["value"]
        return self.panel("project_access_grant", token=preview["token"], **request)["value"]

    def recipient_catalog(self):
        self.cli("init")
        home = Path(self.env["HOME"])
        shutil.copy(home / "codex", home / "hermes")
        profile = home / ".hermes/profiles/lab"
        profile.mkdir(parents=True)
        (profile / ".env").write_text("LAB_KEY=synthetic")
        gateway = {"base_url": "https://relay.example/v1", "key_env": "LAB_KEY", "models": {"Fast": {}}}
        (profile / "config.yaml").write_text(json.dumps({
            "model": {"provider": "custom:lab", "default": "Expert"},
            "providers": {"lab": gateway},
        }))
        doc = json.loads(self.file.read_text())
        doc["targets"]["relay-demo"] = {"kind": "hermes", "profile": "lab"}
        participants = doc["routes"]["team"]["participants"]
        participants[0].update(name="Planner · Expert", model="Expert", integration="relay-demo")
        participants.append(dict(participants[0], id="1" * 32, name="Analyst", model="Fast"))
        self.file.write_text(json.dumps(doc))
        return profile, participants

    def test_recipient_labels_match_model_permissions_and_dispatch(self):
        _, participants = self.recipient_catalog()
        labels = [
            "Planner · Expert → relay-demo / relay.example / Expert",
            "Analyst → relay-demo / relay.example / Fast",
        ]
        request = self.access_request(command_id="team", key="relay-demo", models=["Expert", "Fast"])
        preview = self.panel("project_access_preview", **request)["value"]
        rows = self.panel("project_access_grant", **request, token=preview["token"])["value"]
        peer = Peer(self, False)
        opened = peer.call("open", command_id="team", goal="test", lead_model="other")
        for entries in [preview["entries"], rows, opened["project_access"]]:
            self.assertCountEqual([row["recipient_label"] for row in entries], labels)
        inv = opened["invocation_id"]
        plan = peer.call(
            "preview", invocation_id=inv, phase="investigate", scope_id=opened["project_access"][0]["scope_id"],
            assignments=[{"participant_id": p["id"], "goal": "local test"} for p in participants],
        )
        self.assertEqual(plan["recipient_labels"], labels)
        for field in ("workers", "project_access"):
            self.assertEqual([w["recipient_label"] for w in plan[field]], labels)
            self.assertEqual(plan[field][0]["account"], rows[0]["account"])
        self.assertEqual(plan["workers"][0]["recipient"]["model"], "Expert")
        self.assertEqual(plan["workers"][0]["recipient"]["profile"], "lab")
        start = {"invocation_id": inv, "preview_id": plan["preview_id"], "request_id": "test"}
        for invalid in [[], ["Expert"], labels[:1], labels[::-1], [labels[0], labels[0]]]:
            result = peer.call("start", **start, recipient_labels=invalid, error=True)
            self.assertIn("recipient_labels", result["error"])
        self.assertEqual(peer.call("status")["runs"], [])
        self.assertEqual(peer.prompts, [])

    def test_recipient_labels_bind_folder_approval_to_selected_account(self):
        profile, participants = self.recipient_catalog()
        peer = Peer(self, True)
        opened = peer.call("open", command_id="team", goal="test", lead_model="other")
        base = {"invocation_id": opened["invocation_id"], "phase": "investigate"}
        request = {**base, "folder": str(self.root.parent), "purpose": "check module"}
        selected, other = [{"participant_id": p["id"]} for p in participants]
        for invalid in [[], [selected, selected], [{"participant_id": "unknown"}],
                        [dict(selected, model="Fast")], [dict(selected, recipient_label="fake")]]:
            peer.call("authorize", **request, recipients=invalid, error=True)
        self.assertEqual(peer.prompts, [])
        permit = peer.call("authorize", **request, recipients=[selected])
        label = "Planner · Expert → relay-demo / relay.example / Expert"
        self.assertEqual(permit["recipient_labels"], [label])
        self.assertIn(label, peer.prompts[-1])
        self.assertNotIn("Analyst", peer.prompts[-1])
        self.assertNotIn("synthetic", peer.prompts[-1])
        task = {**base, "scope_id": permit["scope_id"], "files": ["nested/file"]}
        worker = dict(selected, goal="local test")
        plan = peer.call("preview", **task, assignments=[worker])
        self.assertEqual(plan["recipient_labels"], [label])
        self.assertIn(plan["workers"][0]["account"], peer.prompts[-1])
        self.assertIn("hermes · lab · API", peer.prompts[-1])
        peer.call("preview", **task, assignments=[dict(other, goal="local test")], error=True)
        (profile / ".env").write_text("LAB_KEY=rotated")
        peer.call("preview", **task, assignments=[worker], error=True)
        peer.call(
            "start", **{k: plan[k] for k in ("invocation_id", "preview_id", "recipient_labels")},
            request_id="stale", error=True,
        )
        self.assertEqual(peer.call("status")["runs"], [])
        self.assertEqual(len(peer.prompts), 1)
        peer.call("authorize", **request, recipients=[selected])
        self.assertIn(label, peer.prompts[-1])
        self.assertNotEqual(peer.prompts[0], peer.prompts[-1])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_recipient_labels_limit_forwarded_inputs_before_probing_other_accounts(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        first = doc["routes"]["team"]["participants"][0]
        doc["targets"]["alt"] = {"kind": "opencode"}
        second = dict(first, id="2" * 32, integration="alt", model="office/demo", effort="default")
        doc["routes"]["team"]["participants"].append(second)
        self.file.write_text(json.dumps(doc))
        fake = self.fake_opencode_profile()
        fake.chmod(0o700)
        marker = fake.with_name("account-checked")
        peer = Peer(self, True)
        opened = peer.call("open", command_id="team", goal="test", lead_model="other")
        base = {"invocation_id": opened["invocation_id"], "phase": "investigate"}
        request = {**base, "folder": str(self.root.parent), "purpose": "test"}
        first_id = {"participant_id": first["id"]}
        other_id = {"participant_id": second["id"]}
        peer.call("authorize", **request, recipients=[other_id, other_id], error=True)
        self.assertFalse(marker.exists())
        permit = peer.call("authorize", **request, recipients=[first_id])
        task = {**base, "scope_id": permit["scope_id"], "files": ["nested/file"]}
        worker = dict(first_id, goal="local test")
        other = dict(other_id, goal="local test")
        original = peer.call("preview", **task, assignments=[worker])
        auth = Path(self.env["HOME"]) / ".codex/auth.json"
        auth.write_text('{"tokens":{"account_id":"synthetic","access_token":"refreshed"}}')
        peer.call("start", invocation_id=base["invocation_id"], preview_id=original["preview_id"],
                  request_id="stale", error=True)
        peer.call("preview", **task, assignments=[other], error=True)
        run = self.dispatch(peer, dict(task, assignments=[worker]), "fresh")
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        peer.call("decide", run_id=run, action="accepted")
        inputs = [{"run_id": run, "worker": 1, "source": "report"}]
        peer.call("preview", **base, assignments=[worker], inputs=inputs)
        peer.call("preview", **base, assignments=[other], inputs=inputs, error=True)
        self.assertFalse(marker.exists())
        # A normal preview for this other account really does probe it.
        peer.call("preview", **base, assignments=[other])
        self.assertTrue(marker.exists())

    def test_recipient_labels_do_not_guess_ambiguous_names_or_model_behind_alias(self):
        _, participants = self.recipient_catalog()
        doc = json.loads(self.file.read_text())
        doc["routes"]["team"]["participants"][1]["model"] = "Expert"
        self.file.write_text(json.dumps(doc))
        (grant,) = self.grant(command_id="team", key="relay-demo", models=["Expert"])
        self.assertEqual(grant["recipient_label"], "relay-demo / relay.example / Expert")
        peer = Peer(self)
        opened = peer.call("open", command_id="team", goal="test", lead_model="other")
        plan = peer.call(
            "preview", invocation_id=opened["invocation_id"], phase="investigate",
            assignments=[{"participant_id": participants[1]["id"], "goal": "local test"}],
        )
        self.assertEqual(plan["recipient_labels"], ["Analyst → relay-demo / relay.example / Expert"])
        rows = self.grant(command_id="team", key="", models=[], audience="team")
        (team,) = [row for row in rows if row["audience"] == "team"]
        self.assertNotIn("recipient_label", team)

    def test_revoke_with_invalid_catalog_requires_no_repair(self):
        self.cli("init")
        (grant,) = self.grant(command_id="team")
        original = self.file.read_bytes()
        self.file.write_text('{"version":')
        (listed,) = self.panel("project_access_list")["value"]
        self.assertEqual(listed["id"], grant["id"])
        req = self.access_request(command_id="team")
        for action in ("project_access_preview", "project_access_grant"):
            self.assertIn("invalid document", self.panel(action, **req)["error"])
        journal = self.file.with_name(".migration.json")
        journal.write_text("pending")
        self.assertIn("requires recovery", self.panel("project_access_list")["error"])
        revoke = {"grant_id": grant["id"]}
        self.assertIn("requires recovery", self.panel("project_access_revoke", **revoke)["error"])
        journal.unlink()
        self.assertEqual(self.panel("project_access_revoke", **revoke)["value"], [])
        self.assertEqual(self.file.read_text(), '{"version":')
        self.file.write_bytes(original)
        self.assertNotIn("project_access", Peer(self).call("open", command_id="team", goal="test"))

    def test_target_rename_keeps_narrow_project_permissions(self):
        self.cli("init")
        subprocess.check_call(["git", "init", "--quiet", "--template="], cwd=self.root.parent, env=self.env)
        doc = json.loads(self.file.read_text())
        parts = doc["routes"]["team"]["participants"]
        parts.append(dict(parts[0], id="a" * 32, model="second"))
        self.file.write_text(json.dumps(doc))
        self.grant(command_id="team", audience="team", key="", models=[], full_snapshot=True,
                   all_projects=True, path="")
        self.grant(command_id="team", audience="integration", models=[])
        self.grant(command_id="team")
        db = self.file.with_name("project-permissions-v2.json")
        rows = json.loads(db.read_text())
        del rows[-1]["audience"]  # Original v2 rows default to model scope.
        peer = Peer(self, False)

        def check(target):
            opened = peer.call("open", command_id="team", goal="test", lead_model="other")
            scope = opened["project_access"][0]["scope_id"]
            for audience, part in zip(("model", "integration"), parts):
                req = dict(
                    invocation_id=opened["invocation_id"], scope_id=scope, phase="investigate",
                    assignments=[dict(participant_id=part["id"], goal="test")],
                )
                (rule,) = peer.call("preview", **req, files=["private"])["project_access"]
                self.assertEqual((rule["key"], rule["audience"]), (target, audience))
                denied = peer.call("preview", **req, full_snapshot=True, error=True)
                self.assertIn("excludes full snapshot", denied["error"])

        state = self.panel("load")["value"]
        request = dict(group="targets", original="test", key="office", revision=state["revision"],
                       value=state["catalog"]["targets"]["test"])
        before = self.file.read_text()
        collision = json.dumps(rows + [dict(rows[-1], key="office", full_snapshot=True)])
        db.write_text(collision)
        self.assertIn("conflicting project permission", self.panel("save", **request)["error"])
        self.assertEqual((self.file.read_text(), db.read_text()), (before, collision))
        grants = json.dumps(rows)
        db.write_text(grants)
        # A display edit does not touch the grant file, even with old rows.
        same_id = dict(request, key="test", value=dict(request["value"], name="Edited"))
        state = self.panel("save", **same_id)["value"]
        self.assertEqual(db.read_text(), grants)
        request.update(revision=state["revision"], value=state["catalog"]["targets"]["test"])
        before = self.file.read_text()
        check("test")
        self.assertIn("value", self.panel("save", **request))
        # 1.0.86 must reject the renamed grant file even if it reads the old
        # catalog between the two writes. Its Grant parser rejects new fields.
        self.assertEqual(json.loads(db.read_text()), [
            dict(row, key="office", protocol=3) if row["key"] == "test" else row for row in rows
        ])
        check("office")
        # An account mismatch must not fall through to the wider team rule.
        auth = Path(self.env["HOME"]) / ".codex/auth.json"
        original_auth = auth.read_bytes()
        changed_auth = json.loads(original_auth)
        changed_auth["tokens"]["account_id"] = "other"
        try:
            auth.write_text(json.dumps(changed_auth))
            opened = peer.call("open", command_id="team", goal="test", lead_model="other")
            denied = peer.call(
                "preview", invocation_id=opened["invocation_id"],
                scope_id=opened["project_access"][0]["scope_id"], phase="investigate",
                files=["private"], assignments=[dict(participant_id=parts[0]["id"], goal="test")],
                error=True,
            )
            self.assertIn("missing for this account", denied["error"])
        finally:
            auth.write_bytes(original_auth)
        # Crash with renamed grants in place but the old catalog still on disk.
        journal = self.file.with_name(".migration.json")
        journal.write_text(json.dumps([
            {db.name: grants, self.file.name: before},
            {db.name: db.read_text(), self.file.name: self.file.read_text()},
        ]))
        self.file.write_text(before)
        pending_grants = db.read_bytes()
        pending_journal = journal.read_bytes()
        for action, args in (
            ("project_access_list", {}),
            ("project_access_revoke", {"grant_id": rows[-1]["id"]}),
        ):
            with self.subTest(action=action):
                self.assertIn("requires recovery", self.panel(action, **args)["error"])
                self.assertEqual(db.read_bytes(), pending_grants)
                self.assertEqual(journal.read_bytes(), pending_journal)
        self.assertEqual(self.panel("load")["value"], state)
        self.assertEqual(db.read_text(), grants)
        self.assertFalse(journal.exists())
        check("test")
        self.assertEqual(peer.prompts, [])

    def test_archived_permissions_follow_the_original_target(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        people = doc["routes"]["team"]["participants"]
        people.append(dict(people[0], id="a" * 32, model="second"))
        direct = [dict(p, id=k * 32) for p, k in zip(people, "bc")]
        step = dict(id="inspect", phase="investigate", outcome="Inspect", acceptance="Report")
        doc["workflows"] = {
            "direct": dict(key="d" * 32, graph=dict(kind="workflow", nodes=[dict(step, participants=direct)])),
            "linked": dict(key="e" * 32, graph=dict(kind="workflow", nodes=[dict(step, routes=["team"])])),
        }
        self.file.write_text(json.dumps(doc))
        commands = {"direct": direct, "linked": people, "team": people}
        for command in commands:
            self.grant(command_id=command, audience="team", key="", models=[], full_snapshot=True)
            self.grant(command_id=command, audience="integration", models=[])
            self.grant(command_id=command)
        deleted = []
        for group, key in (("workflows", "direct"), ("workflows", "linked"),
                           ("routes", "team"), ("targets", "test")):
            self.save_entry(group, key, delete=True)
            deleted.append((group, key, self.panel("archive", group=group)["value"][0]["id"]))

        replacement = dict(kind="codex", name="Replacement")
        self.save_entry("targets", "test", new=True, value=replacement)
        self.save_entry("targets", "office", original="test", value=replacement)
        for group, key, item in reversed(deleted):
            self.save_entry(group, key, restore=item)

        self.assert_narrow_target_access(commands)

    def assert_narrow_target_access(self, commands):
        peer = Peer(self, False)
        for command, members in commands.items():
            opened = peer.call("open", command_id=command, goal="test", lead_model="other")
            for audience, person in zip(("model", "integration"), members):
                with self.subTest(command=command, audience=audience):
                    req = dict(invocation_id=opened["invocation_id"], phase="investigate",
                               scope_id=opened["project_access"][0]["scope_id"],
                               assignments=[dict(participant_id=person["id"], goal="test")])
                    if command != "team":
                        req.update(workflow=command, step="inspect")
                    (rule,) = peer.call("preview", **req, files=["private"])["project_access"]
                    self.assertEqual((rule["key"], rule["audience"]), ("test", audience))
                    denied = peer.call("preview", **req, full_snapshot=True, error=True)
                    self.assertIn("excludes full snapshot", denied["error"])
        self.assertFalse(peer.prompts)

    def test_live_commands_keep_detached_target_grants_through_slug_reuse(self):
        self.cli("init")
        catalog = self.panel("load")["value"]["catalog"]
        target = catalog["targets"]["test"]
        team = catalog["routes"]["team"]
        people = team["participants"]
        people.append(dict(people[0], id="a" * 32, model="second"))
        self.save_entry("routes", "team", value=team)
        node = dict(id="inspect", phase="investigate", routes=["team"], outcome="Inspect", acceptance="Report")
        flow = dict(name="Flow", key="c" * 32, graph=dict(kind="workflow", nodes=[node]))
        self.save_entry("workflows", "flow", value=flow, new=True)
        for cmd in ("team", "flow"):
            self.grant(command_id=cmd, audience="team", models=[], key="", full_snapshot=True)
            self.grant(command_id=cmd, audience="integration", models=[])
            self.grant(command_id=cmd)
        db = self.file.with_name("project-permissions-v2.json")
        original = json.loads(db.read_text())
        self.save_entry("targets", "other", new=True, value=target)
        self.save_entry("routes", "team", value=dict(team, participants=[dict(p, integration="other") for p in people]))
        self.save_entry("targets", "test", delete=True)
        (deleted,) = self.panel("archive", group="targets")["value"]
        replacement = dict(kind="codex", name="Replacement")
        self.save_entry("targets", "test", new=True, value=replacement)
        self.save_entry("targets", "office", original="test", value=replacement)
        self.save_entry("targets", "test", restore=deleted["id"])
        self.save_entry("routes", "team", value=team)

        self.assert_narrow_target_access({"team": people, "flow": people})
        self.assertEqual([(r["id"], r["key"]) for r in json.loads(db.read_text())],
                         [(r["id"], r["key"]) for r in original])

    def test_archived_target_rules_are_isolated_by_deletion_id(self):
        self.cli("init")
        catalog = self.panel("load")["value"]["catalog"]
        team = catalog["routes"]["team"]
        (member,) = team["participants"]
        target = catalog["targets"]["test"]
        self.save_entry("targets", "other", new=True, value=target)
        detached = dict(team, participants=[dict(member, integration="other")])

        def detach_and_delete():
            self.save_entry("routes", "team", value=detached)
            self.save_entry("targets", "test", delete=True)
            return self.panel("archive", group="targets")["value"][0]["id"]

        (original,) = self.grant(command_id="team")
        first = detach_and_delete()
        self.save_entry("targets", "test", new=True, value=target)
        self.save_entry("routes", "team", value=team)
        archived, replacement = self.grant(command_id="team", full_snapshot=True)
        self.assertTrue(archived["unavailable"])
        second = detach_and_delete()
        peer = Peer(self, False)
        for item, active, inactive in ((second, replacement, original), (first, original, replacement)):
            self.save_entry("targets", "test", restore=item)
            self.save_entry("routes", "team", value=team)
            rows = self.panel("project_access_list")["value"]
            self.assertEqual({r["id"]: r.get("unavailable", False) for r in rows},
                             {active["id"]: False, inactive["id"]: True})
            inv = peer.call("open", command_id="team", goal="test", lead_model="other")
            (rule,) = inv["project_access"]
            self.assertEqual(rule["full_snapshot"], active["full_snapshot"])
            if item == second:
                detach_and_delete()

    def test_old_target_rename_never_falls_through_to_team(self):
        self.cli("init")
        node = dict(id="inspect", phase="investigate", routes=["team"], outcome="Inspect", acceptance="Report")
        flow = dict(name="Flow", key="c" * 32, graph=dict(kind="workflow", nodes=[node]))
        self.save_entry("workflows", "flow", value=flow, new=True)
        peer = Peer(self, False)
        commands = ("team", "flow")
        grants = {}
        for cmd in commands:
            self.grant(command_id=cmd, audience="team", models=[], key="", full_snapshot=True)
            grants[cmd] = self.grant(command_id=cmd)[-1]["id"]

        def opened(client, cmd):
            return client.call("open", command_id=cmd, goal="test", lead_model="other")

        previous = {cmd: opened(peer, cmd) for cmd in commands}
        # 1.0.86 changes the references, leaving permissions on the old slug.
        doc = json.loads(self.file.read_text())
        doc["targets"]["office"] = doc["targets"].pop("test")
        (member,) = doc["routes"]["team"]["participants"]
        member["integration"] = "office"
        self.file.write_text(json.dumps(doc))
        for cmd in commands:
            req = dict(invocation_id=previous[cmd]["invocation_id"], phase="investigate",
                       scope_id=previous[cmd]["project_access"][0]["scope_id"],
                       assignments=[dict(participant_id=member["id"], goal="test")])
            if cmd == "flow":
                req.update(workflow=cmd, step="inspect")
            for client in (peer, Peer(self, False)):
                self.assertIn("project_access_warning", opened(client, cmd))
            peer.call("preview", **req, full_snapshot=True, error=True)
            self.cli("sync")
            self.assertNotIn("project_access", opened(peer, cmd))
            db = self.file.with_name("project-permissions-v2.json")
            stale = next(g for g in json.loads(db.read_text()) if g["id"] == grants[cmd])
            self.assertEqual(stale.get("protocol"), 3)
            rows = self.panel("project_access_list")["value"]
            self.assertTrue(next(g for g in rows if g["id"] == grants[cmd])["unavailable"])
            self.grant(command_id=cmd, key="office", edit_id=grants[cmd])
            self.assertEqual(opened(peer, cmd)["project_access"][0]["audience"], "model")
            self.assertIn("excludes full snapshot", peer.call("preview", **req, full_snapshot=True, error=True)["error"])

    def test_old_target_rename_then_reuse_requires_explicit_rebind(self):
        self.cli("init")
        self.grant(command_id="team", audience="team", models=[], key="", full_snapshot=True)
        _, narrow = self.grant(command_id="team")
        doc = json.loads(self.file.read_text())
        target = doc["targets"]["office"] = doc["targets"].pop("test")
        doc["routes"]["team"]["participants"][0]["integration"] = "office"
        self.file.write_text(json.dumps(doc))
        # A new integration under the missing name cannot resolve the old rule,
        # even if no reader opened the catalog between the two edits.
        self.save_entry("targets", "test", new=True, value=target)
        self.cli("sync")
        peer = Peer(self, False)

        def opened():
            return peer.call("open", command_id="team", goal="test", lead_model="other")

        self.assertIn("project_access_warning", opened())
        self.save_entry("targets", "other", original="test", value=target)
        _, stale = self.panel("project_access_list")["value"]
        self.assertEqual(stale["key"], "test")
        self.assertTrue(stale["unavailable"])
        self.grant(command_id="team", key="office", edit_id=narrow["id"])
        self.assertEqual(opened()["project_access"][0]["audience"], "model")

    def test_archived_route_grants_follow_rename_of_live_target(self):
        self.cli("init")
        self.grant(command_id="team")
        self.save_entry("routes", "team", delete=True)
        (item,) = self.panel("archive", group="routes")["value"]
        original = self.panel("load")["value"]["catalog"]["targets"]["test"]
        self.save_entry("targets", "office", original="test", value=original)
        state = self.save_entry("routes", "team", restore=item["id"])
        (member,) = state["catalog"]["routes"]["team"]["participants"]
        self.assertEqual(member["integration"], "office")
        (rule,) = self.panel("project_access_list")["value"]
        self.assertEqual(rule["key"], "office")
        self.assertFalse(rule.get("unavailable"))

    def test_unrelated_unknown_protocol_stops_permission_rewrite(self):
        self.cli("init")
        target = dict(kind="codex", name="Other")
        self.save_entry("targets", "other", new=True, value=target)
        self.grant(command_id="team", key="other")
        self.grant(command_id="team")
        db = self.file.with_name("project-permissions-v2.json")
        rows = json.loads(db.read_text())
        rows[0]["protocol"] = 4
        db.write_text(json.dumps(rows))
        before = (self.file.read_bytes(), db.read_bytes())
        revision = self.panel("load")["value"]["revision"]
        saved = self.panel("save", group="targets", original="test", key="new", revision=revision,
                           value=target)
        self.assertIn("unsupported project permissions protocol", saved.get("error", ""))
        self.assertEqual((self.file.read_bytes(), db.read_bytes()), before)

    def test_restore_and_remigrate_quarantine_project_permissions(self):
        legacy = self.file.read_bytes()
        self.cli("migrate")
        db = self.file.with_name("project-permissions-v2.json")
        peer = Peer(self, False)
        backups = set()

        def opened():
            return peer.call("open", command_id="team", goal="test", lead_model="other")

        def permission_backups():
            return set(self.file.parent.glob("backup-v2-permissions-*.json"))

        for restore in ("current", "old", "old-edited"):
            with self.subTest(restore=restore):
                # A team rule would follow the roster even across provider changes.
                self.grant(command_id="team", audience="team", key="", models=[], full_snapshot=True)
                approved = opened()
                member = approved["participants"][0]["id"]
                scope = approved["project_access"][0]["scope_id"]
                grants = db.read_bytes()
                self.cli("sync")
                self.assertEqual(db.read_bytes(), grants)
                self.assertEqual(permission_backups(), backups)
                restored = legacy
                if restore == "old-edited":
                    self.fake_opencode_profile().chmod(0o700)
                    edited = json.loads(legacy)
                    edited["targets"]["test"].update(
                        kind="opencode", model="office/demo", effort="default", deep="default"
                    )
                    restored = json.dumps(edited).encode()
                if restore == "current":
                    self.cli("migrate", "--restore")
                else:
                    # A pre-fix restore left grants in place even if legacy
                    # configuration later changed at the same route slug.
                    self.file.write_bytes(restored)
                self.assertNotIn("project_access", opened())
                before_preview = permission_backups()
                preview = self.cli("migrate", "--preview")
                self.assertEqual(self.file.read_bytes(), restored)
                self.assertEqual(permission_backups(), before_preview)
                if restore == "current":
                    self.assertFalse(db.exists())
                else:
                    self.assertEqual(db.read_bytes(), grants)
                if restore == "old-edited":
                    self.assertEqual(preview["targets"]["test"]["kind"], "opencode")
                    self.assertEqual(preview["routes"]["team"]["participants"][0]["model"], "office/demo")
                self.assertEqual(self.cli("migrate"), preview)
                self.assertFalse(db.exists())
                self.assertEqual(self.panel("project_access_list")["value"], [])
                current = opened()
                self.assertEqual([p["id"] for p in current["participants"]], [member])
                self.assertNotIn("project_access", current)
                peer.call("preview", invocation_id=current["invocation_id"], phase="investigate",
                          scope_id=scope, assignments=[dict(participant_id=member, goal="test")], error=True)
                (backup,) = permission_backups() - backups
                self.assertEqual(backup.read_bytes(), grants)
                backups.add(backup)
                self.assertEqual(permission_backups(), backups)
                manifest = self.file.parent / "backup-v1/manifest.json"
                excluded = {db.name, *(p.name for p in backups)}
                self.assertTrue(all(excluded.isdisjoint(side) for side in json.loads(manifest.read_text())))

    def test_saved_scope_rejects_ungranted_model_before_account_probe(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        doc["targets"]["test"] = {"kind": "opencode"}
        people = doc["routes"]["team"]["participants"]
        people[0].update(model="office/demo", effort="default", phase_effort={})
        people.append(dict(people[0], id="a" * 32, model="office/ungranted"))
        self.file.write_text(json.dumps(doc))
        fake = self.fake_opencode_profile()
        fake.chmod(0o700)
        config = fake.parent / ".config/opencode/opencode.jsonc"
        config.write_text(config.read_text().replace('"demo":{}', '"demo":{},"ungranted":{}'))
        marker = fake.with_name("account-checked")
        self.grant(command_id="team", models=["office/demo"])
        self.assertTrue(marker.exists())
        marker.unlink()
        peer = Peer(self, False)
        opened = peer.call("open", command_id="team", goal="test", lead_model="other")
        base = dict(invocation_id=opened["invocation_id"], phase="investigate")
        scope = opened["project_access"][0]["scope_id"]
        assignments = [dict(participant_id=p["id"], goal="test") for p in people]
        self.assertFalse(marker.exists())
        scoped = dict(base, scope_id=scope, files=["nested/file"])
        denied = peer.call("preview", **scoped, assignments=assignments, error=True)
        self.assertIn("project permission missing", denied["error"])
        self.assertFalse(marker.exists())
        denied = peer.call("preview", **scoped, assignments=assignments[:1], diff=True, error=True)
        self.assertIn("excludes diff", denied["error"])
        self.assertFalse(marker.exists())
        # The ungranted model is otherwise eligible and really does probe.
        (worker,) = peer.call("preview", **base, assignments=assignments[1:])["workers"]
        self.assertEqual(worker["recipient"]["model"], "office/ungranted")
        self.assertTrue(marker.exists())
        self.assertEqual(peer.prompts, [])

    def test_saved_integration_rejects_client_switch_before_account_probe(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        target = doc["targets"]["test"]
        target["profile"] = ""
        self.file.write_text(json.dumps(doc))
        (saved,) = self.grant(command_id="team", audience="integration", models=[])
        self.assertEqual(saved["client"], "codex")

        fake = self.fake_opencode_profile()
        fake.chmod(0o700)
        marker = fake.with_name("account-checked")
        target["kind"] = "opencode"
        (member,) = doc["routes"]["team"]["participants"]
        member.update(model="office/demo", effort="default", phase_effort={})
        self.file.write_text(json.dumps(doc))

        peer = Peer(self, False)
        opened = peer.call("open", command_id="team", goal="test", lead_model="other")
        peer.call(
            "preview", invocation_id=opened["invocation_id"], phase="investigate",
            scope_id=opened["project_access"][0]["scope_id"], files=["nested/file"],
            assignments=[dict(participant_id=member["id"], goal="test")], error=True,
        )
        self.assertFalse(marker.exists())

    def test_saved_diff_without_baseline_rejects_entire_project_before_account_probe(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        doc["targets"]["test"] = {"kind": "opencode"}
        (member,) = doc["routes"]["team"]["participants"]
        member.update(model="office/demo", effort="default", phase_effort={})
        self.file.write_text(json.dumps(doc))

        fake = self.fake_opencode_profile()
        fake.chmod(0o700)
        marker = fake.with_name("account-checked")
        self.grant(command_id="team", models=["office/demo"], diff=True, full_snapshot=False)
        self.assertTrue(marker.exists())
        marker.unlink()

        peer = Peer(self, False)
        opened = peer.call("open", command_id="team", goal="test", lead_model="other")
        denied = peer.call(
            "preview", invocation_id=opened["invocation_id"], phase="investigate",
            scope_id=opened["project_access"][0]["scope_id"], diff=True,
            assignments=[dict(participant_id=member["id"], goal="test")], error=True,
        )
        self.assertIn("diff includes the entire project", denied["error"])
        self.assertFalse(marker.exists())

    def test_project_permission_confirmation_and_revoke(self):
        request = self.access_request(models=["offline-test", "another-model"])
        self.assertIn("error", self.panel("project_access_preview", **request))
        self.team_workflows()
        for change in (
            {"team": "*"},
            {"models": ["*"]},
            {"models": ["a", "a"]},
            {"models": []},
            {"path": self.env["HOME"]},
            {"path": "relative"},
            {"key": "unknown"},
        ):
            self.assertIn("error", self.panel("project_access_preview", **dict(request, **change)))
        preview = self.panel("project_access_preview", **request)["value"]
        self.assertEqual(self.panel("project_access_list")["value"], [])
        self.assertEqual(len(preview["entries"]), 2)
        self.assertNotIn("synthetic", json.dumps(preview))
        for change in (
            {"team": "personal"},
            {"diff": True},
            {"full_snapshot": True},
            {"patch": True},
            {"models": ["other"]},
            {"path": str(self.root)},
        ):
            self.assertIn(
                "error", self.panel("project_access_grant", token=preview["token"], **dict(request, **change))
            )
        rows = self.grant(**request)
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.panel("project_access_list")["value"], rows)
        self.assertIn("error", self.panel("project_access_grant", token=preview["token"], **request))
        db = self.file.parent / "project-permissions-v2.json"
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("synthetic", db.read_text())
        updated = self.grant(diff=True)
        self.assertEqual(len(updated), 2)
        self.assertTrue(updated[-1]["diff"])
        self.assertIn("error", self.panel("project_access_revoke", grant_id=rows[0]["id"]))
        self.assertEqual(self.panel("project_access_revoke", grant_id=updated[-1]["id"])["value"], rows[1:])

    def access_route(self):
        member = self.review_workflows()
        doc = json.loads(self.file.read_text())
        doc["targets"]["other"] = doc["targets"]["test"]
        route = doc["routes"]["team"]
        first = route["participants"][0]
        route["participants"] += [
            dict(first, id="a" * 32, integration="other"),
            dict(first, id="b" * 32, model="second"),
        ]
        doc["routes"]["work-test"] = doc["routes"].pop("team")
        # Workflows retain a separate route with distinct participant IDs.
        doc["routes"]["team"] = dict(route, participants=[dict(first, id="c" * 32)])
        self.file.write_text(json.dumps(doc))
        return member

    def access_team(self):
        member = self.access_route()
        doc = json.loads(self.file.read_text())
        doc["routes"]["work-team"] = doc["routes"].pop("work-test")
        self.file.write_text(json.dumps(doc))
        return member

    def work_checkout(self):
        member = self.review_workflows()
        target = self.root.parent / "task project"
        (target / "module").mkdir(parents=True)
        (target / "file").write_text("selected project\n")
        for folder in (self.root, target):
            subprocess.check_call(["git", "init", "--quiet", "--template="], cwd=folder, env=self.env)
        return target, member

    def test_work_project_path_selects_task_checkout_and_its_own_grant(self):
        target, member = self.work_checkout()
        self.grant(
            command_id="work", audience="team", key="", models=[], all_projects=True,
            path="", full_snapshot=True, diff=True,
        )
        peer = Peer(self, False, roots=[self.root])
        args = {"command_id": "work", "goal": "test", "lead_model": "other"}
        chat = peer.call("open", **args)
        self.assertEqual(chat["workspace"], str(self.root))
        old_scope = chat["project_access"][0]["scope_id"]
        opened = peer.call("open", **args, project_path=str(target / "module"))
        self.assertEqual(opened["invocation_folder"], str(self.root))
        self.assertTrue(opened["project_scope_required"])
        self.assertEqual(opened["workspace"], str(target))
        (grant,) = opened["project_access"]
        self.assertEqual(grant["path"], str(target))
        self.assertNotEqual(grant["scope_id"], old_scope)
        review = self.workflow_call(peer, opened["invocation_id"], "work-review")
        request = {
            **review, "step": "review", "phase": "review",
            "assignments": [{"participant_id": member, "goal": "local test"}],
        }
        # A project hint never relaxes this review's mandatory scope.
        peer.call("preview", **request, files=["file"], scope_id=grant["scope_id"], error=True)
        request.update(full_snapshot=True, diff=True)
        for scope in ("here", old_scope):
            peer.call("preview", **request, scope_id=scope, error=True)
        request["scope_id"] = grant["scope_id"]
        plan = peer.call("preview", **request)
        self.assertEqual(plan["workspace"], str(target))
        self.assertEqual(plan["snapshot"]["files"], 1)
        self.assertGreater(plan["snapshot"]["diff_bytes"], 0)
        (self.root / "file").write_text("changed chat\n")
        self.assertEqual(peer.call("preview", **request)["snapshot"], plan["snapshot"])
        (target / "file").write_text("changed task\n")
        changed = peer.call("preview", **request)["snapshot"]
        for key in ("digest", "diff"):
            self.assertNotEqual(changed[key], plan["snapshot"][key])
        self.assertEqual(peer.prompts, [])

    def test_work_project_path_preserves_narrower_folder_rule(self):
        target, member = self.work_checkout()
        module = target / "module"
        self.grant(
            command_id="work", audience="team", key="", models=[], all_projects=True,
            path="", patch=True, full_snapshot=True, diff=True,
        )
        self.grant(command_id="work", path=str(module))
        # Either the task directory or the client can identify the subfolder.
        for folder, project in ((self.root, module), (module, target)):
            self.root = folder
            peer = Peer(self, False)
            opened = peer.call(
                "open", command_id="work", goal="test", lead_model="other", project_path=str(project)
            )
            self.assertEqual(opened["workspace"], str(target))
            (grant,) = opened["project_access"]
            self.assertEqual(grant["path"], str(module))
            self.assertFalse(grant["patch"])
            review = self.workflow_call(peer, opened["invocation_id"], "work-review")
            error = peer.call(
                "preview", **review, phase="review", step="review", scope_id=grant["scope_id"],
                assignments=[{"participant_id": member, "goal": "local test"}],
                full_snapshot=True, diff=True, error=True,
            )
            self.assertIn("excludes full snapshot", error["error"])

    def test_work_project_path_validates_and_pins_local_target(self):
        target, _ = self.work_checkout()
        peer = Peer(self, False)
        args = {"command_id": "work", "goal": "test", "lead_model": "other", "local_only": True}
        for path in (True, "", "module", str(target.parent), str(target / ".."), self.env["HOME"]):
            peer.call("open", **args, project_path=path, error=True)
        for command in ("personal", "work-review", "team"):
            peer.call("open", **dict(args, command_id=command), project_path=str(target), error=True)
        opened = peer.call("open", **args, project_path=str(target))
        self.assertNotIn("project_access", opened)
        inv = opened["invocation_id"]
        call = self.workflow_call(peer, inv, "work-develop")
        plan = peer.call("preview", **call, phase="investigate", step="scope", lead=True)
        self.assertEqual(plan["workspace"], str(target))
        self.assertIsNone(plan["snapshot"])
        self.assertEqual(plan["workers"], [])
        target.rename(target.with_name("previous"))
        target.mkdir()
        subprocess.check_call(["git", "init", "--quiet", "--template="], cwd=target, env=self.env)
        peer.call("start_lead", invocation_id=inv, preview_id=plan["preview_id"], request_id="s", error=True)
        peer.call("workflow", invocation_id=inv, error=True)
        self.assertEqual(peer.call("status")["runs"], [])
        self.assertEqual(peer.prompts, [])

    def test_work_project_path_checks_effective_reads_and_ambiguous_roots(self):
        target, member = self.work_checkout()
        target = target.rename(self.root / "nested-task")
        doc = json.loads(self.file.read_text())
        graph = doc["workflows"]["work-develop"]["graph"]
        for key, reads in (("text", []), ("read", ["file"])):
            graph["nodes"].append({
                "id": key, "phase": "investigate", "routes": ["team"],
                "reads": reads, "outcome": "Inspect", "acceptance": "Check",
            })
        self.file.write_text(json.dumps(doc))
        args = {"command_id": "work", "goal": "test", "lead_model": "other"}
        # A child checkout can contain files excluded from its parent's snapshot.
        # Ambiguous roots cannot establish implicit file access either.
        for roots, origin in (([self.root], str(self.root)), ([self.root, target], None)):
            peer = Peer(self, roots=roots)
            opened = peer.call("open", **args, project_path=str(target))
            self.assertEqual(opened["workspace"], str(target))
            self.assertEqual(opened["invocation_folder"], origin)
            self.assertTrue(opened["project_scope_required"])
            call = self.workflow_call(peer, opened["invocation_id"], "work-develop")
            task = {
                **call, "phase": "investigate",
                "assignments": [{"participant_id": member, "goal": "local test"}],
            }
            text = peer.call("preview", **task, step="text")
            self.assertEqual(text["snapshot"]["files"], 0)
            self.assertEqual(text["workspace"], str(target))
            for selection in ({"files": ["file"]}, {"diff": True}, {"full_snapshot": True}):
                peer.call("preview", **task, step="text", **selection, error=True)
            peer.call("preview", **task, step="read", error=True)
            self.assertEqual(peer.prompts, [])
        self.grant(command_id="work", path=str(target))
        (grant,) = peer.call("workflow", invocation_id=opened["invocation_id"])["project_access"]
        plan = peer.call("preview", **task, step="read", scope_id=grant["scope_id"])
        self.assertEqual(plan["snapshot"]["files"], 1)
        # With an exact match the original folder still works as before.
        peer = Peer(self, roots=[target])
        opened = peer.call("open", **args, project_path=str(target / "module"))
        self.assertFalse(opened["project_scope_required"])
        call = self.workflow_call(peer, opened["invocation_id"], "work-develop")
        plan = peer.call("preview", **dict(task, **call), step="read")
        self.assertEqual(plan["snapshot"]["files"], 1)

    def test_work_project_path_does_not_transfer_chat_access(self):
        target, member = self.work_checkout()
        self.grant(command_id="work", path=str(self.root), patch=True)
        peer = Peer(self, False)
        args = {"command_id": "work", "goal": "test", "lead_model": "other"}
        chat = peer.call("open", **args)
        opened = peer.call("open", **args, project_path=str(target))
        self.assertNotIn("project_access", opened)
        call = self.workflow_call(peer, opened["invocation_id"], "work-develop")
        lead = self.dispatch(peer, dict(call, phase="investigate", step="scope", lead=True), "scope")
        peer.call("decide", run_id=lead, action="accepted")
        edit = {
            **call, "phase": "implement", "step": "code",
            "assignments": [{"participant_id": member, "goal": "local test", "paths": ["file"]}],
        }
        for scope in ("here", chat["project_access"][0]["scope_id"]):
            peer.call("preview", **edit, scope_id=scope, error=True)
        self.grant(command_id="work", path=str(target))
        (read_only,) = peer.call("workflow", invocation_id=opened["invocation_id"])["project_access"]
        error = peer.call("preview", **edit, scope_id=read_only["scope_id"], error=True)
        self.assertIn("excludes patches", error["error"])
        self.assertEqual(peer.prompts, [])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_work_project_path_narrows_parent_grant_through_worker_launch(self):
        target, member = self.work_checkout()
        self.grant(command_id="work", path=str(target.parent), patch=True)
        fake = Path(self.env["HOME"]) / "codex"
        fake.write_text(fake.read_text().replace(
            "set -eu", 'set -eu\n[[ "$(<file)" == "selected project" ]] || exit 1'
        ))
        peer = Peer(self, False)
        args = {"command_id": "work", "goal": "test", "lead_model": "other"}
        sibling = peer.call("open", **args, project_path=str(self.root))
        opened = peer.call("open", **args, project_path=str(target))
        (scope,) = opened["project_access"]
        self.assertEqual(scope["path"], str(target))
        self.assertNotEqual(scope["scope_id"], sibling["project_access"][0]["scope_id"])
        call = self.workflow_call(peer, opened["invocation_id"], "work-develop")
        lead = self.dispatch(peer, dict(call, phase="investigate", step="scope", lead=True), "scope")
        peer.call("decide", run_id=lead, action="accepted")
        edit = {
            **call, "phase": "implement", "step": "code", "files": ["file"],
            "scope_id": scope["scope_id"],
            "assignments": [{"participant_id": member, "goal": "local test", "paths": ["file"]}],
        }
        run = self.dispatch(peer, edit, "code")
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        self.assertEqual(peer.prompts, [])

    def test_project_permission_team_and_git_roots(self):
        self.access_team()
        rule = {
            "audience": "team",
            "team": "work",
            "key": "",
            "models": [],
            "all_projects": True,
            "path": "",
            "patch": True,
            "full_snapshot": True,
            "diff": True,
        }
        rows = self.grant(**rule)
        self.assertEqual(len(rows), 1)
        self.assertEqual({m["key"] for m in rows[0]["members"]}, {"test", "other"})
        peer = Peer(self, False)

        def opened(cmd):
            return peer.call("open", command_id=cmd, goal="test", lead_model="other")

        self.assertNotIn("project_access", opened("work"))
        subprocess.check_call(["git", "init", "--quiet", "--template="], cwd=self.root.parent, env=self.env)
        # A bare store under .git does not make the surrounding directory a checkout.
        git_config = self.root.parent / ".git/config"
        original = git_config.read_text()
        git_config.write_text(original + "\n[core]\n    bare = true\n")
        self.assertNotIn("project_access", opened("work"))
        git_config.write_text(original)
        for command in ["work", "work-team", "work-review"]:
            (access,) = opened(command)["project_access"]
            self.assertEqual(access["path"], str(self.root.parent))
            self.assertTrue(access["all_projects"])
        for command in ["team", "personal", "personal-review"]:
            self.assertNotIn("project_access", opened(command))
        self.grant(**dict(rule, team="personal"))
        self.assertNotEqual(opened("personal")["project_access"][0]["scope_id"], access["scope_id"])
        inv = opened("work-team")
        assignments = [{"participant_id": p["id"], "goal": "local test"} for p in inv["participants"]]
        req = {
            "invocation_id": inv["invocation_id"],
            "phase": "investigate",
            "scope_id": access["scope_id"],
            "files": ["private"],
            "assignments": assignments,
        }
        preview = peer.call("preview", **req)
        self.assertEqual(len(preview["project_access"]), 3)
        self.assertEqual(preview["project_access"][0]["model"], "offline-test")
        self.assertTrue(all(g["account"] and g["provider"] == "OpenAI" for g in preview["project_access"]))
        # An explicitly approved team follows its roster; a similarly named route is unrelated.
        doc = json.loads(self.file.read_text())
        doc["targets"]["new"] = doc["targets"]["test"]
        route = doc["routes"]["work-team"]
        route["participants"].append(
            dict(route["participants"][0], id="d" * 32, integration="new", model="new")
        )
        doc["routes"]["work-fake"] = dict(route, participants=[dict(route["participants"][0], id="9" * 32)])
        self.file.write_text(json.dumps(doc))
        self.assertNotIn("project_access", opened("work-fake"))
        new = opened("work-team")
        req.update(
            invocation_id=new["invocation_id"],
            assignments=[{"participant_id": "d" * 32, "goal": "local test"}],
        )
        self.assertEqual(peer.call("preview", **req)["project_access"][0]["key"], "new")
        # A local permission is more specific, and a narrower folder wins over the parent.
        self.grant(key="new", models=["new"])
        peer.call("preview", **dict(req, full_snapshot=True, files=[]), error=True)
        peer.call("preview", **req)
        self.grant(path=str(self.root))
        local = opened("work-team")["project_access"]
        self.assertEqual([g["path"] for g in local], [str(self.root)])
        peer.call("preview", **req, error=True)
        # Another checkout gets a different root. A project ID cannot be replayed across projects.
        other = self.root.parent.parent / "other-project"
        other.mkdir()
        subprocess.check_call(["git", "init", "--quiet", "--template="], cwd=other, env=self.env)
        self.root = other
        another = Peer(self, False)
        opened_other = another.call("open", command_id="work-team", goal="test", lead_model="other")
        (other_grant,) = opened_other["project_access"]
        self.assertEqual(other_grant["path"], str(other))
        self.assertNotEqual(other_grant["scope_id"], req["scope_id"])
        another.call(
            "preview", **dict(req, invocation_id=opened_other["invocation_id"], files=[]), error=True
        )
        self.assertEqual(peer.prompts + another.prompts, [])

    def test_project_permission_edit_and_integration_inheritance(self):
        member = self.access_team()
        peer = Peer(self, False)
        (old,) = self.grant()
        # Load the original model-specific on-disk format.
        db = self.file.parent / "project-permissions-v2.json"
        legacy = json.loads(db.read_text())
        for field in ("all_projects", "audience", "accounts"):
            legacy[0].pop(field, None)
        db.write_text(json.dumps(legacy))
        self.assertEqual(self.panel("project_access_list")["value"], [old])
        inv = peer.call("open", command_id="work-team", goal="test", lead_model="other")
        one = {"participant_id": member, "goal": "local test"}
        two = {"participant_id": "b" * 32, "goal": "local test"}
        req = {
            "invocation_id": inv["invocation_id"],
            "phase": "investigate",
            "scope_id": inv["project_access"][0]["scope_id"],
            "files": ["private"],
            "assignments": [one],
        }
        cached = peer.call("preview", **req)
        request = self.access_request(audience="integration", models=[], edit_id=old["id"])
        preview = self.panel("project_access_preview", **request)["value"]
        self.assertEqual(self.panel("project_access_list")["value"], [old])
        peer.call("preview", **dict(req, assignments=[one, two]), error=True)
        self.assertIn(
            "error", self.panel("project_access_grant", token=preview["token"], **dict(request, edit_id=""))
        )
        (edited,) = self.grant(**request)
        self.assertNotEqual(old["id"], edited["id"])
        self.assertEqual(edited["members"][0]["provider"], "OpenAI")
        self.assertIn("error", self.panel("project_access_preview", **request))
        peer.call(
            "start",
            invocation_id=inv["invocation_id"],
            preview_id=cached["preview_id"],
            request_id="edited",
            error=True,
        )
        peer.call("preview", **dict(req, assignments=[one, two]))
        peer.call("preview", **dict(req, assignments=[dict(one, participant_id="a" * 32)]), error=True)
        # A newly configured model inherits this account's integration grant.
        doc = json.loads(self.file.read_text())
        route = doc["routes"]["work-team"]
        route["participants"][0]["model"] = "new-model"
        doc["routes"]["work-fake"] = dict(route, participants=[dict(route["participants"][0], id="9" * 32)])
        self.file.write_text(json.dumps(doc))
        unrelated = peer.call("open", command_id="work-fake", goal="test", lead_model="other")
        self.assertNotIn("project_access", unrelated)
        self.assertEqual(peer.call("preview", **req)["project_access"][0]["model"], "new-model")
        auth = Path(self.env["HOME"]) / ".codex/auth.json"
        auth.write_text('{"tokens":{"account_id":"different","access_token":"synthetic"}}')
        peer.call("preview", **req, error=True)
        # Editing one rule cannot overwrite an unrelated existing rule.
        rows = self.grant(team="personal")
        collision = self.access_request(team="personal", edit_id=edited["id"])
        self.assertIn("error", self.panel("project_access_preview", **collision))
        self.assertEqual(self.panel("project_access_list")["value"], rows)
        moved = self.grant(edit_id=edited["id"], path=str(self.root), team="personal", patch=True)
        self.assertEqual(len(moved), 2)
        self.assertNotIn("project_access", peer.call("open", command_id="work", goal="test"))

    def test_project_permission_accounts_on_direct_team(self):
        member = self.access_route()
        doc = json.loads(self.file.read_text())
        del doc["workflows"]["work"]
        route = doc["routes"]["work"] = doc["routes"].pop("work-test")
        route["participants"][0].update(model="office/test", effort="high")
        route["participants"][2].update(model="personal/test", effort="high")
        doc["targets"]["test"] = {"kind": "opencode"}
        self.file.write_text(json.dumps(doc))
        home = Path(self.env["HOME"])
        (home / "opencode").symlink_to(home / "codex")
        path = home / "opencode.json"
        self.env["OPENCODE_CONFIG"] = str(path)

        # Accounts at the same host have different credentials and provider IDs.
        def provider(key):
            return {
                "package": "@opencode/ai/providers/openai-compatible",
                "models": {"test": {}},
                "settings": {"baseURL": "https://example.invalid/v1", "apiKey": key},
            }

        accounts = {"office": provider("synthetic")}
        path.write_text(json.dumps({"providers": accounts}))
        (old,) = self.grant(audience="integration", models=[])
        accounts["personal"] = provider("another")
        path.write_text(json.dumps({"providers": accounts}))
        edit = self.access_request(audience="integration", models=[], edit_id=old["id"], diff=True)
        preview = self.panel("project_access_preview", **edit)["value"]
        choices = [m["source"] == "office" for m in preview["entries"][0]["members"]]
        self.assertCountEqual(choices, [True, False])
        self.assertEqual(preview["account_selection"], choices)
        for mask in [[False, False], [True]]:
            self.assertIn(
                "error",
                self.panel("project_access_grant", token=preview["token"], account_selection=mask, **edit),
            )
        (saved,) = self.grant(**edit, account_selection=choices)
        self.assertEqual([m["source"] for m in saved["members"]], ["office"])
        peer = Peer(self, False)
        opened = peer.call("open", command_id="work", goal="test", lead_model="other")
        req = {
            "invocation_id": opened["invocation_id"],
            "phase": "investigate",
            "scope_id": opened["project_access"][0]["scope_id"],
            "files": ["private"],
        }

        def preview_for(who, denied=False):
            return peer.call(
                "preview", **req, assignments=[{"participant_id": who, "goal": "local test"}], error=denied
            )

        preview_for(member)
        preview_for("b" * 32, True)
        # The direct route by itself is a valid team, too.
        (team,) = self.grant(edit_id=saved["id"], audience="team", key="", models=[])
        self.assertEqual({m["key"] for m in team["members"]}, {"test", "other"})
        preview_for("b" * 32)
        self.assertEqual(peer.prompts, [])

    def custom_access_catalog(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        route = doc["routes"]["mobile"] = doc["routes"].pop("team")
        member = route["participants"][0]
        doc["targets"]["other"] = doc["targets"]["test"]
        doc["routes"]["mobile-team"] = dict(
            route, participants=[dict(member, integration="other", id="a" * 32)]
        )
        doc["routes"]["disabled"] = dict(route, enabled=False, participants=[dict(member, id="b" * 32)])
        step = dict(id="read", phase="investigate", outcome="Inspect", acceptance="Report", routes=["mobile"])
        doc["workflows"] = {
            "inspect": dict(name="Inspect", key="c" * 32, graph=dict(kind="workflow", nodes=[step])),
            "mobile": dict(
                name="Мобильная разработка",
                conflict_name="workflow-mobile",
                key="d" * 32,
                graph=dict(kind="multi", workflows=["inspect"]),
            ),
            "draft": dict(key="e" * 32, graph=dict(kind="workflow", nodes=[])),
        }
        self.file.write_text(json.dumps(doc))
        return doc, member["id"]

    def test_empty_git_directory_preserves_scope_and_diff(self):
        _, member = self.custom_access_catalog()
        parent = self.root.parent
        self.grant(
            command_id="mobile",
            audience="team",
            key="",
            models=[],
            path="",
            all_projects=True,
            diff=True,
            full_snapshot=True,
        )
        peer = Peer(self, False)

        def opened():
            return peer.call("open", command_id="mobile", goal="test", lead_model="other")

        def git(*args):
            subprocess.check_call(
                [
                    "git",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=t@example.test",
                    "-c",
                    "commit.gpgSign=false",
                    *args,
                ],
                env=self.env,
                cwd=parent,
            )

        def snapshots(inv, scope):
            result = []
            for key, folder in (("here", self.root), (scope, parent)):
                preview = peer.call(
                    "preview",
                    invocation_id=inv,
                    phase="investigate",
                    scope_id=key,
                    full_snapshot=True,
                    diff=True,
                    assignments=[{"participant_id": member, "goal": "local test"}],
                )
                self.assertEqual(preview["workspace"], str(folder))
                self.assertGreater(preview["snapshot"]["diff_bytes"], 0)
                self.assertFalse(preview["snapshot"].get("diff_includes_all_files"))
                result.append(preview["snapshot"])
            return result

        marker = self.root / ".git"
        marker.mkdir()
        self.assertNotIn("project_access", opened())
        marker.rmdir()
        git("init", "--quiet", "--template=")
        git("add", "private", "nested/file")
        git("commit", "--quiet", "-m", "baseline")
        (self.root / "file").write_text("edited\n")
        original = opened()
        scope = original["project_access"][0]["scope_id"]
        expected = snapshots(original["invocation_id"], scope)
        self.assertEqual([s["files"] for s in expected], [1, 2])

        marker.mkdir()
        nested = opened()
        self.assertEqual(nested["project_access"], original["project_access"])
        self.assertEqual(snapshots(nested["invocation_id"], scope), expected)
        self.assertEqual(list(marker.iterdir()), [])
        (marker / "HEAD").write_text("invalid")
        self.assertNotIn("project_access", opened())
        peer.call(
            "preview",
            invocation_id=nested["invocation_id"],
            phase="investigate",
            scope_id=scope,
            files=["private"],
            error=True,
            assignments=[{"participant_id": member, "goal": "local test"}],
        )
        self.assertEqual(peer.prompts, [])

    def test_project_permission_custom_catalog(self):
        doc, _ = self.custom_access_catalog()
        active = {cmd["id"] for cmd in self.panel("load")["value"]["commands"] if cmd.get("ready", True)}
        self.assertEqual(active, {"mobile", "mobile-team", "inspect", "workflow-mobile"})
        rule = dict(audience="team", models=[], key="")
        for missing in ("work", "personal", "disabled", "draft", "*"):
            invalid = self.access_request(**rule, command_id=missing)
            self.assertIn("error", self.panel("project_access_preview", **invalid))
        request = self.access_request(**rule, command_id="workflow-mobile")
        preview = self.panel("project_access_preview", **request)["value"]
        self.assertEqual([m["key"] for m in preview["entries"][0]["members"]], ["test"])
        (saved,) = self.panel("project_access_grant", token=preview["token"], **request)["value"]
        peer = Peer(self, False)

        def opened(cmd):
            return peer.call("open", command_id=cmd, goal="test", lead_model="other")

        for cmd in ("inspect", "mobile", "mobile-team"):
            self.assertNotIn("project_access", opened(cmd))
        scope = opened("workflow-mobile")["project_access"][0]["scope_id"]
        # The alias and its route must not be conflated. A rename follows the workflow entry.
        bundle = doc["workflows"]["studio"] = doc["workflows"].pop("mobile")
        del bundle["conflict_name"]
        self.file.write_text(json.dumps(doc))
        self.assertEqual(opened("studio")["project_access"][0]["scope_id"], scope)
        (renamed,) = self.panel("project_access_list")["value"]
        self.assertEqual(renamed["team"], "studio")
        self.assertEqual(renamed["members"], saved["members"])
        # A new workflow under the previous public ID does not inherit rights.
        bundle["key"] = "f" * 32
        self.file.write_text(json.dumps(doc))
        self.assertNotIn("project_access", opened("studio"))
        self.assertTrue(self.panel("project_access_list")["value"][0]["unavailable"])
        (moved,) = self.grant(command_id="mobile", edit_id=saved["id"], audience="integration", models=[])
        self.assertEqual(moved["team"], "mobile")
        self.assertNotIn("project_access", opened("mobile-team"))
        self.assertNotEqual(opened("mobile")["project_access"][0]["scope_id"], scope)
        self.assertEqual(peer.prompts, [])

    def assert_v1075_route_shape(self):
        # 1.0.75 rejects unknown Route fields rather than ignoring them.
        fields = {"name", "participants", "enabled", "public_instructions", "limit", "calls", "groups"}
        for route in json.loads(self.file.read_text())["routes"].values():
            self.assertEqual(set(route), fields)

    def test_project_permission_command_identity(self):
        self.custom_access_catalog()
        peer = Peer(self, False)

        def opened(cmd):
            return peer.call("open", command_id=cmd, goal="test", lead_model="other")

        def save(group, key, **args):
            return self.panel("save", group=group, key=key, revision=state["revision"], **args)["value"]

        for group, original, name in (("routes", "mobile-team", "crew"), ("workflows", "mobile", "studio")):
            cmd = original if group == "routes" else "workflow-mobile"
            self.grant(command_id=cmd, audience="team", models=[], key="")
            scope = opened(cmd)["project_access"][0]["scope_id"]
            state = self.panel("load")["value"]
            value = state["catalog"][group][original]
            if group == "routes":
                # Display-only first edit: retain the pre-edit grant identity,
                # without introducing a field the already-running reader rejects.
                db = self.file.with_name("project-permissions-v2.json")
                key = json.loads(db.read_text())[-1]["command"]["route"]
                state = save(group, original, value=dict(value, name="Edited"))
                self.assert_v1075_route_shape()
                self.assertEqual(opened(original)["project_access"][0]["scope_id"], scope)
                state = self.panel("load")["value"]
                value = state["catalog"][group][original]
                self.assertEqual(value["key"], key)
                member = value["participants"][0]
                value["participants"].append(dict(member, id="f" * 32, integration="test"))
            state = save(group, name, original=original, value=value)
            self.assert_v1075_route_shape()
            renamed = opened(name)["project_access"][0]
            self.assertEqual(renamed["scope_id"], scope)
            if group == "routes":
                self.assertEqual({m["key"] for m in renamed["members"]}, {"test", "other"})
                self.assertEqual(state["catalog"][group][name]["key"], key)
            value = state["catalog"][group][name]
            state = save(group, name, delete=True)
            archive = self.panel("archive", group=group)["value"][0]
            # Even copying the entire old editor draft cannot rebind the grant.
            state = save(group, name, new=True, value=value)
            self.assert_v1075_route_shape()
            self.assertNotEqual(state["catalog"][group][name]["key"], value["key"])
            self.assertNotIn("project_access", opened(name))
            self.assertTrue(self.panel("project_access_list")["value"][-1]["unavailable"])
            state = save(group, name, delete=True)
            state = save(group, name, restore=archive["id"])
            self.assert_v1075_route_shape()
            self.assertEqual(self.panel("load")["value"]["catalog"][group][name]["key"], value["key"])
            self.assertEqual(opened(name)["project_access"][0]["scope_id"], scope)

    @staticmethod
    def v1086_route_key(route):
        if "key" in route:
            return route["key"]
        roster = "/".join(sorted(p["id"] for p in route["participants"]))
        return uuid.uuid5(uuid.NAMESPACE_URL, "route/" + roster).hex

    def test_reusing_freed_roster_keeps_route_permissions_independent(self):
        self.cli("init")
        draft = self.panel("load")["value"]["catalog"]["routes"]["team"]
        person = draft["participants"][0]
        self.grant(command_id="team")
        self.save_entry("routes", "team", value=dict(draft, participants=[dict(person, id="c" * 32)]))
        self.save_entry("routes", "fresh", new=True, value=draft)
        peer = Peer(self, False)

        def opened(name):
            return peer.call("open", command_id=name, goal="test", lead_model="other")

        self.assertNotIn("project_access", opened("fresh"))
        rows = self.grant(command_id="fresh", audience="team", models=[], key="")
        self.assertFalse(any(row.get("unavailable") for row in rows))
        for command, audience in (("fresh", "team"), ("team", "model")):
            (rule,) = opened(command)["project_access"]
            self.assertEqual(rule["audience"], audience)
        # Without the current writer's marker the two possible owners cannot
        # be distinguished. A sync must never bless this legacy row implicitly.
        db = self.file.with_name("project-permissions-v2.json")
        original = db.read_bytes()
        grants = json.loads(original)
        self.assertEqual(grants[0].pop("protocol"), 3)
        db.write_text(json.dumps(grants))
        for command in ("team", "fresh"):
            self.assertNotIn("project_access", opened(command))
        revision = self.panel("load")["value"]["revision"]
        sync = self.panel("sync", revision=revision)
        self.assertIn("conflicting route project permissions", sync.get("error", ""))
        self.assertEqual(json.loads(db.read_text()), grants)
        db.write_bytes(original)
        self.save_entry("routes", "fresh", value=dict(draft, participants=[dict(person, id="d" * 32)]))
        self.save_entry("routes", "fresh", value=draft)
        self.save_entry("routes", "fresh", delete=True)
        self.assertEqual(opened("team")["project_access"][0]["audience"], "model")

    def test_old_rename_of_reused_roster_does_not_duplicate_route_keys(self):
        self.cli("init")
        draft = self.panel("load")["value"]["catalog"]["routes"]["team"]
        self.grant(command_id="team")
        changed = dict(draft, participants=[dict(draft["participants"][0], id="c" * 32)])
        self.save_entry("routes", "team", value=changed)
        self.save_entry("routes", "fresh", new=True, value=draft)
        rows = self.grant(command_id="fresh", audience="team", models=[], key="", full_snapshot=True)
        doc = json.loads(self.file.read_text())
        fresh = doc["routes"].pop("fresh")
        doc["routes"]["renamed"] = dict(fresh, key=self.v1086_route_key(fresh))
        self.file.write_text(json.dumps(doc))
        routes = self.panel("load")["value"]["catalog"]["routes"]
        self.assertTrue(self.cli("doctor")["config"])
        self.assertNotEqual(routes["team"]["key"], routes["renamed"]["key"])
        self.assertEqual(routes["team"]["key"], self.v1086_route_key(fresh))
        self.cli("sync")
        self.assertEqual(self.panel("load")["value"]["catalog"]["routes"], routes)
        peer = Peer(self, False)

        def opened(cmd):
            return peer.call("open", command_id=cmd, goal="test", lead_model="other")

        self.assertEqual(opened("team")["project_access"][0]["audience"], "model")
        self.assertNotIn("project_access", opened("renamed"))
        self.assertTrue(self.panel("project_access_list")["value"][-1]["unavailable"])
        self.grant(command_id="renamed", edit_id=rows[-1]["id"], audience="team", models=[], key="")
        self.assertEqual(opened("renamed")["project_access"][0]["audience"], "team")
        self.assertEqual(opened("team")["project_access"][0]["audience"], "model")

    def test_mixed_version_route_permissions_do_not_fall_back_to_team(self):
        self.cli("init")
        db = self.file.with_name("project-permissions-v2.json")
        self.grant(command_id="team", audience="team", key="", models=[], full_snapshot=True)
        self.grant(command_id="team")
        original = json.loads(db.read_text())
        # 1.0.86 accepts the original format and rejects any unknown grant field.
        self.assertFalse(any("protocol" in row for row in original))
        peer = Peer(self, False)

        def opened(client):
            return client.call("open", command_id="team", goal="test", lead_model="other")

        scope = opened(peer)["project_access"][0]["scope_id"]
        state = self.panel("load")["value"]
        team = state["catalog"]["routes"]["team"]
        member = team["participants"][0]
        team["participants"].append(dict(member, id="f" * 32))
        saved = self.panel("save", group="routes", key="team", value=team, revision=state["revision"])
        self.assertIn("value", saved)
        self.assert_v1075_route_shape()
        disk_route = json.loads(self.file.read_text())["routes"]["team"]
        derived = self.v1086_route_key(disk_route)
        self.assertNotEqual(derived, original[0]["command"]["route"])
        self.assertEqual([row.get("protocol") for row in json.loads(db.read_text())], [3, 3])
        request = {
            "phase": "investigate", "scope_id": scope, "full_snapshot": True,
            "assignments": [{"participant_id": member["id"], "goal": "test"}],
        }
        current = opened(peer)
        self.assertEqual(current["project_access"][0]["scope_id"], scope)
        denied = peer.call("preview", **request, invocation_id=current["invocation_id"], error=True)
        self.assertIn("excludes full snapshot", denied["error"])
        doc = json.loads(self.file.read_text())
        doc["routes"]["team"].update(name="Edited by 1.0.86", key=derived)
        self.file.write_text(json.dumps(doc))
        self.assertEqual(opened(peer)["project_access"][0]["scope_id"], scope)
        # Reconstruct a store already split by two older writers. A restart
        # or a cached scope must not make the broad grant usable.
        original[1]["command"]["route"] = derived
        db.write_text(json.dumps(original))
        for client in (peer, Peer(self, False)):
            blocked = opened(client)
            self.assertNotIn("project_access", blocked)
            self.assertIn("project_access_warning", blocked)
            client.call("preview", **request, invocation_id=blocked["invocation_id"], error=True)
        peer.call("preview", **request, invocation_id=current["invocation_id"], error=True)
        self.assertTrue(all(g["unavailable"] for g in self.panel("project_access_list")["value"]))
        state = self.panel("load")["value"]
        team["participants"].pop()
        edit = self.panel("save", group="routes", key="team", value=team, revision=state["revision"])
        self.assertIn("conflicting route project permissions", edit["error"])
        self.cli("sync")
        self.assertNotIn("project_access", opened(peer))
        # Rebind the narrower rule explicitly, retaining the original team permission.
        self.grant(command_id="team", edit_id=original[1]["id"])
        repaired = opened(peer)
        self.assertEqual([g["audience"] for g in repaired["project_access"]], ["model", "team"])
        denied = peer.call("preview", **request, invocation_id=repaired["invocation_id"], error=True)
        self.assertIn("excludes full snapshot", denied["error"])
        self.assertEqual(peer.prompts, [])

    def test_mixed_version_recreated_route_needs_explicit_restore(self):
        self.cli("init")
        self.grant(command_id="team", audience="team", key="", models=[], full_snapshot=True)
        db = self.file.with_name("project-permissions-v2.json")
        (row,) = json.loads(db.read_text())
        self.assertNotIn("protocol", row)
        peer = Peer(self, False)

        def opened():
            return peer.call("open", command_id="team", goal="test", lead_model="other")

        def save(**args):
            revision = self.panel("load")["value"]["revision"]
            return self.panel("save", group="routes", key="team", revision=revision, **args)["value"]

        scope = opened()["project_access"][0]["scope_id"]
        draft = self.panel("load")["value"]["catalog"]["routes"]["team"]
        save(delete=True)
        archived = self.panel("archive", group="routes")["value"][0]
        save(new=True, value=draft)
        self.assertNotIn("project_access", opened())
        (inactive,) = json.loads(db.read_text())
        self.assertTrue(inactive["route_archived"])
        # Old panel persists its own computed key on the next display edit.
        doc = json.loads(self.file.read_text())
        route = doc["routes"]["team"]
        route.update(key=self.v1086_route_key(route), name="Edited")
        self.assertEqual(route["key"], row["command"]["route"])
        self.file.write_text(json.dumps(doc))
        self.assertNotIn("project_access", opened())
        self.assertTrue(self.panel("project_access_list")["value"][0]["unavailable"])
        save(delete=True)
        save(restore=archived["id"])
        self.assertEqual(opened()["project_access"][0]["scope_id"], scope)

    def test_import_inline_route_key_and_ignore_stale_sidecar(self):
        self.cli("init")
        (derived,) = self.grant(command_id="team")
        db = self.file.with_name("project-permissions-v2.json")
        derived_key = json.loads(db.read_text())[0]["command"]["route"]
        key, other_key = "a" * 32, "b" * 32
        self.assertNotEqual(key, derived_key)
        doc = json.loads(self.file.read_text())
        original = doc["routes"]["team"]
        (member,) = original["participants"]
        doc["routes"].update(
            team=dict(original, key=key),
            other=dict(original, key=other_key, participants=[dict(member, id="c" * 32)]),
        )
        self.file.write_text(json.dumps(doc))
        peer = Peer(self, False)

        def opened(cmd):
            return peer.call("open", command_id=cmd, goal="test", lead_model="other")

        def scope(cmd):
            (access,) = opened(cmd)["project_access"]
            return access["scope_id"]

        self.grant(command_id="team")
        self.grant(command_id="other")
        team_scope, other_scope = scope("team"), scope("other")
        self.cli("sync")
        self.assertEqual((scope("team"), scope("other")), (team_scope, other_scope))
        state = self.panel("load")["value"]
        value = state["catalog"]["routes"]["team"]
        self.assertEqual(value["key"], key)
        value["participants"].append(dict(member, id="d" * 32))
        saved = self.panel("save", group="routes", key="crew", original="team",
                           revision=state["revision"], value=value)["value"]
        self.assert_v1075_route_shape()
        self.assertEqual(self.panel("load")["value"], saved)
        self.assertEqual((scope("crew"), scope("other")), (team_scope, other_scope))

        # Reproduce the 1.0.75 sync write: only notices change in config.json;
        # the old binary neither knows about nor rewrites the route sidecar.
        doc = json.loads(self.file.read_text())
        doc["notices"].append("Edited command preserved: other/SKILL.md")
        self.file.write_text(json.dumps(doc))
        self.assertEqual((scope("crew"), scope("other")), (team_scope, other_scope))

        crew = doc["routes"]["crew"]
        crew["name"] = "New label"
        crew["participants"][0]["name"] = "New participant label"
        crew["participants"].reverse()
        self.file.write_text(json.dumps(doc))
        self.assertEqual(scope("crew"), team_scope)

        doc["routes"]["other"]["participants"][0]["id"] = "e" * 32
        self.file.write_text(json.dumps(doc))
        self.assertEqual(scope("crew"), team_scope)
        self.assertNotIn("project_access", opened("other"))
        before_replacement = self.panel("load")["value"]
        self.assertEqual(before_replacement["catalog"]["routes"]["crew"]["key"], key)
        self.assertNotEqual(before_replacement["catalog"]["routes"]["other"]["key"], other_key)

        # Reusing the pre-edit roster must not resurrect its derived grant.
        doc["routes"]["crew"] = original
        self.file.write_text(json.dumps(doc))
        current = self.panel("load")["value"]
        self.assertNotIn(current["catalog"]["routes"]["crew"]["key"], {key, derived_key})
        stale = self.panel("preferences", revision=before_replacement["revision"], tray=False)
        self.assertIn("catalog changed", stale["error"])
        self.assertNotIn("project_access", opened("crew"))
        grants = self.panel("project_access_list")["value"]
        self.assertEqual(len(grants), 3)
        self.assertIn(derived["id"], {row["id"] for row in grants})
        self.assertTrue(all(row.get("unavailable") for row in grants))
        self.assertEqual(peer.prompts, [])

    def test_project_permission_legacy_and_exact(self):
        self.access_route()
        (legacy,) = self.grant()
        self.assertTrue(legacy["legacy_team"])
        peer = Peer(self, False)

        def opened(cmd):
            return peer.call("open", command_id=cmd, goal="test", lead_model="other")

        old_access = opened("work-review")["project_access"]
        saved, exact = self.grant(command_id="work", diff=True)
        self.assertEqual(saved, legacy)
        self.assertNotIn("legacy_team", exact)
        self.assertTrue(opened("work")["project_access"][0]["diff"])
        self.assertEqual(opened("work-review")["project_access"], old_access)
        # A legacy per-model grant can cover standalone work-* routes without a parent.
        doc = json.loads(self.file.read_text())
        doc["workflows"].clear()
        self.file.write_text(json.dumps(doc))
        self.assertEqual(opened("work-test")["project_access"], old_access)
        # Older panels may still edit the family grant without an exact command.
        _, legacy = self.grant(edit_id=legacy["id"], patch=True)
        self.assertTrue(opened("work-test")["project_access"][0]["patch"])
        updated = self.grant(command_id="team", edit_id=legacy["id"])
        self.assertEqual(len(updated), 2)
        self.assertNotIn("project_access", opened("work-test"))

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_project_permission_custom_dispatch(self):
        _, member = self.custom_access_catalog()
        self.grant(command_id="workflow-mobile", audience="team", models=[], key="")
        peer = Peer(self, False)
        opened = peer.call("open", command_id="workflow-mobile", goal="test", lead_model="other")
        call = self.workflow_call(peer, opened["invocation_id"], "inspect")
        req = dict(
            call,
            phase="investigate",
            step="read",
            files=["private"],
            scope_id=opened["project_access"][0]["scope_id"],
            assignments=[{"participant_id": member, "goal": "local test"}],
        )
        run = self.dispatch(peer, req, "custom-access")
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        self.assertEqual(peer.prompts, [])

    def test_saved_project_permissions_bind_recipient_material_and_directory(self):
        member = self.access_route()
        rows = self.grant()
        peer = Peer(self, False)

        def opened(cmd):
            return peer.call("open", command_id=cmd, goal="test", lead_model="other")

        access = opened("work")["project_access"]
        scope = access[0]["scope_id"]
        self.assertNotIn("id", access[0])
        self.assertEqual(access[0]["account"], rows[0]["account"])
        self.assertEqual(opened("work-review")["project_access"], access)
        for cmd in ["personal", "personal-review", "team"]:
            self.assertNotIn("project_access", opened(cmd))
        inv = opened("work-test")["invocation_id"]
        first = {"participant_id": member, "goal": "local test"}
        req = {
            "invocation_id": inv,
            "phase": "investigate",
            "scope_id": scope,
            "files": ["private"],
            "assignments": [first],
        }
        preview = peer.call("preview", **req)
        self.assertEqual(preview["snapshot"]["files"], 1)
        self.assertEqual(preview["workspace"], str(self.root.parent))
        self.assertNotIn("PRIVATE", json.dumps(preview))
        self.assertEqual(preview["project_access"][0]["account"], rows[0]["account"])
        for change in [
            {"full_snapshot": True, "files": []},
            {"diff": True},
            {"phase": "implement", "assignments": [dict(first, paths=["private"])]},
            {"assignments": [first, dict(first, participant_id="a" * 32)]},
            {"assignments": [dict(first, participant_id="b" * 32)]},
            {"files": ["nested/.env"]},
            {"scope_id": "here"},
        ]:
            peer.call("preview", error=True, **dict(req, **change))
        text = peer.call("preview", **dict(req, scope_id="here", files=[]))
        self.assertIn("material_notice", text)
        auth = Path(self.env["HOME"]) / ".codex/auth.json"
        auth.write_text('{"tokens":{"account_id":"synthetic","access_token":"refreshed"}}')
        peer.call("preview", **req)
        auth.write_text('{"tokens":{"account_id":"changed","access_token":"refreshed"}}')
        peer.call("preview", error=True, **req)
        auth.write_text('{"tokens":{"account_id":"synthetic","access_token":"synthetic"}}')
        self.grant(patch=True)
        peer.call("preview", **dict(req, phase="implement", assignments=[dict(first, paths=["private"])]))
        peer.call(
            "start", invocation_id=inv, preview_id=preview["preview_id"], request_id="stale", error=True
        )
        current = peer.call("preview", **req)
        grant_id = self.panel("project_access_list")["value"][0]["id"]
        self.panel("project_access_revoke", grant_id=grant_id)
        peer.call(
            "start", invocation_id=inv, preview_id=current["preview_id"], request_id="revoked", error=True
        )
        self.assertNotIn("project_access", opened("work"))
        self.grant()
        self.root.parent.rename(self.root.parent.with_name("old"))
        self.root.mkdir(parents=True)
        self.assertNotIn("project_access", Peer(self).call("open", command_id="work", goal="test"))
        self.assertEqual(peer.prompts, [])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_project_permission_reused_from_subfolder_for_both_teams(self):
        member = self.review_workflows()
        for args in [
            ("init", "--quiet", "--template="),
            ("add", "private", "nested/file"),
            ("commit", "--quiet", "-m", "baseline"),
        ]:
            subprocess.check_call(
                [
                    "git",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=t@example.test",
                    "-c",
                    "commit.gpgSign=false",
                    *args,
                ],
                env=self.env,
                cwd=self.root.parent,
            )
        (self.root.parent / "private").write_text("new content\n")
        fake = Path(self.env["HOME"]) / "codex"
        fake.write_text(
            fake.read_text().replace(
                "set -eu",
                r"""set -eu
[[ "$(<private)" == "new content" && -e nested/file && ! -e nested/.env && ! -e .git ]] || exit 2
[[ "$(<.agent-routes.diff)" == *"+new content"* ]] || exit 3""",
            )
        )
        for team in ("work", "personal"):
            self.grant(team=team, full_snapshot=True, diff=True)
            for _ in range(2):
                peer = Peer(self, False)
                opened = peer.call("open", command_id=team, goal="test", lead_model="other")
                (scope,) = opened["project_access"]
                self.assertEqual(scope["team"], team)
                call = self.workflow_call(peer, opened["invocation_id"], team + "-review")
                req = dict(
                    call,
                    phase="review",
                    step="review",
                    scope_id=scope["scope_id"],
                    full_snapshot=True,
                    diff=True,
                    assignments=[{"participant_id": member, "goal": "local test"}],
                )
                run = self.dispatch(peer, req, "approved")
                self.assertEqual(
                    self.wait_done(peer, run)["workers"][0]["state"],
                    "completed",
                    peer.call("events", run_id=run),
                )
                self.assertEqual(peer.prompts, [])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_project_permission_rechecked_in_queue_and_on_forwarding(self):
        member = self.access_route()
        rows = self.grant(models=["offline-test", "second"])
        peer = Peer(self, False)
        inv = peer.call("open", command_id="work-test", goal="test", lead_model="other")
        first = {"participant_id": member, "goal": "local test wait"}
        second = {"participant_id": "b" * 32, "goal": "local test"}
        req = {
            "invocation_id": inv["invocation_id"],
            "phase": "investigate",
            "scope_id": inv["project_access"][0]["scope_id"],
            "files": ["private"],
            "assignments": [first, second],
        }
        run = self.dispatch(peer, req, "queue")
        for _ in range(100):
            workers = peer.call("status", run_id=run)["workers"]
            if workers[0]["state"] == "running":
                break
            time.sleep(0.01)
        self.assertEqual(workers[1]["state"], "queued")
        self.assertEqual(len(self.panel("project_access_revoke", grant_id=rows[1]["id"])["value"]), 1)
        done = self.wait_done(peer, run)
        self.assertEqual([w["state"] for w in done["workers"]], ["completed", "failed"], done)
        forward = dict(
            req, files=[], assignments=[first], inputs=[{"run_id": run, "worker": 1, "source": "report"}]
        )
        peer.call("preview", **forward)
        peer.call("preview", **dict(forward, assignments=[second]), error=True)
        peer.call("preview", **dict(forward, scope_id="here"), error=True)
        peer.call("retry_preview", run_id=run, worker=2, error=True)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_project_permission_provider_bindings(self):
        member = self.access_route()
        home = Path(self.env["HOME"])
        shebang = (home / "codex").read_text().splitlines()[0]
        for kind in ("hermes", "opencode", "agy"):
            client = home / kind
            client.write_text(
                shebang
                + """
[[ "$*" == "login --status" ]] || exit 1
echo 'Signed in as test@example.test'
"""
            )
            client.chmod(0o700)
        self.env.update(GEMINI_API_KEY="synthetic", ZAI_API_KEY="synthetic")
        profile = home / ".hermes/profiles/lab"
        profile.mkdir(parents=True)
        (profile / ".env").write_text("LAB_KEY=synthetic")
        provider = {"base_url": "https://lab.invalid/v1", "key_env": "LAB_KEY", "models": {"second": {}}}
        config = profile / "config.yaml"
        config.write_text(
            json.dumps(
                {
                    "model": {"provider": "custom:lab", "default": "offline-test"},
                    "providers": {"lab": provider},
                }
            )
        )
        office = {
            "package": "@opencode/ai/providers/openai-compatible",
            "models": {"test": {}},
            "settings": {"baseURL": "https://office.invalid/v1", "apiKey": "synthetic"},
        }
        unsupported = dict(office, package="other")
        office["models"]["alias"] = {"modelID": "different"}
        providers = {"office": office, "other": unsupported}
        (home / "opencode.json").write_text(json.dumps({"providers": providers}))
        self.env["OPENCODE_CONFIG"] = str(home / "opencode.json")
        doc = json.loads(self.file.read_text())
        for kind, models, provider_name in [
            ("agy", ["neon", "second"], "Gemini" if os.uname().sysname == "Darwin" else "Google"),
            ("opencode", ["office/test"], "office.invalid"),
            ("zai", ["zai/test", "zai-coding-plan/test"], "api.z.ai"),
            ("hermes", ["offline-test", "second"], "lab.invalid"),
        ]:
            doc["targets"]["test"] = {"kind": kind, "profile": "lab" if kind == "hermes" else ""}
            # Discover accounts before any model from this provider is in the roster.
            self.file.write_text(json.dumps(doc))
            request = self.access_request(audience="integration", models=[])
            accounts = self.panel("project_access_preview", **request)["value"]["entries"][0]["members"]
            self.assertEqual([a["provider"] for a in accounts], [provider_name] * (2 if kind == "zai" else 1))
            self.assertNotIn("synthetic", json.dumps(accounts))
            first, _, second = doc["routes"]["work-test"]["participants"]
            first.update(model=models[0], effort="default" if kind == "zai" else "high")
            second.update(model=models[-1], effort=first["effort"])
            self.file.write_text(json.dumps(doc))
            rows = self.grant(models=models)
            self.assertEqual(rows[-1]["provider"], provider_name)
            self.assertEqual({a["account"] for a in accounts}, {r["account"] for r in rows[-len(models):]})
            self.assertNotIn("synthetic", json.dumps(rows))
            peer = Peer(self, False)
            opened = peer.call("open", command_id="work-test", goal="test", lead_model="other")
            assignments = [{"participant_id": member, "goal": "local test"}]
            if len(models) > 1:
                assignments.append({"participant_id": "b" * 32, "goal": "local test"})
            req = {
                "invocation_id": opened["invocation_id"],
                "phase": "investigate",
                "scope_id": opened["project_access"][0]["scope_id"],
                "files": ["private"],
                "assignments": assignments,
            }
            preview = peer.call("preview", **req)
            self.assertEqual([g["model"] for g in preview["project_access"]], models)
        original = config.read_text()
        config.write_text(original.replace("/v1", "/other"))
        peer.call("preview", **req, error=True)
        config.write_text(original)
        (profile / ".env").write_text("LAB_KEY=rotated")
        peer.call("preview", **req, error=True)

    def test_project_permission_empty_baseline_and_unreadable_store(self):
        member = self.access_route()
        self.grant(diff=True)
        peer = Peer(self, False)
        opened = peer.call("open", command_id="work-test", goal="test", lead_model="other")
        req = {
            "invocation_id": opened["invocation_id"],
            "phase": "investigate",
            "scope_id": opened["project_access"][0]["scope_id"],
            "diff": True,
            "assignments": [{"participant_id": member, "goal": "local test"}],
        }
        peer.call("preview", **req, error=True)
        subprocess.check_call(["git", "init", "--quiet", "--template="], cwd=self.root.parent, env=self.env)
        peer.call("preview", **req, error=True)
        peer.call("preview", **req, files=["private"])
        self.grant(diff=True, full_snapshot=True)
        self.assertTrue(peer.call("preview", **req)["snapshot"]["diff_includes_all_files"])
        # A real baseline still exists if every tracked file was renamed.
        self.grant(diff=True)
        for args in [
            ("add", "private", "nested/file"),
            ("commit", "--quiet", "-m", "baseline"),
            ("mv", "private", "renamed"),
            ("mv", "nested/file", "nested/renamed"),
        ]:
            subprocess.check_call(
                ["git", "-c", "user.name=Test", "-c", "user.email=t@example.test",
                 "-c", "commit.gpgSign=false", *args], env=self.env, cwd=self.root.parent
            )
        self.assertNotIn("diff_includes_all_files", peer.call("preview", **req)["snapshot"])
        db = self.file.parent / "project-permissions-v2.json"
        db.write_text("[")
        peer.call("preview", **req, error=True)
        fresh = peer.call("open", command_id="work-test", goal="test", lead_model="other")
        self.assertIn("project_access_warning", fresh)
        self.assertNotIn("project_access", fresh)
        peer.call(
            "preview",
            invocation_id=fresh["invocation_id"],
            phase="investigate",
            assignments=req["assignments"],
            files=["renamed"],
        )
        self.assertIn("error", self.panel("project_access_list"))
        self.assertEqual(db.read_text(), "[")

    def test_local_only_keeps_team_steps_blocked_without_account_or_folder_checks(self):
        member = self.review_workflows()
        doc = json.loads(self.file.read_text())
        doc["targets"]["test"] = {"kind": "opencode"}
        doc["routes"]["team"]["participants"][0].update(
            model="office/demo", effort="default", phase_effort={}
        )
        self.file.write_text(json.dumps(doc))
        fake = self.fake_opencode_profile()
        fake.chmod(0o700)
        marker = fake.with_name("account-checked")
        # The synthetic provider must run its local account helper for a grant.
        self.grant(models=["office/demo"])
        self.assertTrue(marker.exists())
        marker.unlink()
        peer = Peer(self, False)
        args = {"command_id": "work", "goal": "test", "lead_model": "other"}
        peer.call("open", **args, local_only="true", error=True)
        opened = peer.call("open", **args, local_only=True)
        inv = opened["invocation_id"]
        self.assertTrue(opened["local_only"])
        self.assertNotIn("project_access", opened)
        self.assertIn("Do not call routes_authorize", opened["execution_policy"])
        call = self.workflow_call(peer, inv, "work-develop")
        scope = dict(call, phase="investigate", step="scope", lead=True)
        plan = peer.call("preview", **scope, files=["file"])
        self.assertTrue(plan["local_lead"])
        self.assertTrue(plan["lead"])
        self.assertEqual(plan["workers"], [])
        self.assertEqual(plan["recipient_labels"], [])
        self.assertFalse(plan["sends_to_provider"])
        self.assertEqual(plan["start_tool"], "routes_start_lead")
        self.assertIsNone(plan["snapshot"])
        self.assertEqual(plan["read_scope"]["files"], ["file"])
        start = {"invocation_id": inv, "preview_id": plan["preview_id"], "request_id": "scope"}
        peer.call("start", **start, error=True)
        peer.call("start_lead", **start, assignments=[], error=True)
        self.assertEqual(peer.call("status")["runs"], [])
        record = peer.call("start_lead", **start)
        self.assertEqual(peer.call("start_lead", **start), record)
        peer.call("start_lead", **dict(start, request_id="again"), error=True)
        run = record["run_id"]
        self.assertTrue(record["local_only"])
        self.assertEqual(len(record["workers"]), 1)
        self.assertTrue(record["workers"][0]["lead"])
        self.assertFalse((Path(self.env["XDG_STATE_HOME"]) / "agent-routes/v2" / run / "plan.json").exists())
        self.assertEqual(peer.call("decide", run_id=run, action="accepted")["dispatch_first"], [])
        ready = peer.call("workflow", invocation_id=inv, workflow_call_id=call["workflow_call_id"])
        self.assertTrue(ready["local_only"])
        self.assertEqual(ready["dispatch_first"], [])
        nodes = ready["graphs"]["work-develop"]["nodes"]
        self.assertEqual([n["lead"] for n in nodes], [True, False, False, True])
        self.assertFalse(any(n["available"] or n["skippable"] for n in nodes))
        code = dict(call, phase="implement", step="code")
        worker = {"participant_id": member, "goal": "test", "paths": ["file"]}
        for request in (
            dict(code, assignments=[worker]),
            dict(code, lead=True),
            dict(code, step="tests", skip_reason="local only"),
            dict(scope, scope_id="project-other"),
            dict(scope, files=["../private"]),
            dict(scope, files=["src/../../private"]),
            dict(scope, files=[str(self.root.parent / "private")]),
        ):
            error = peer.call("preview", **request, error=True)["error"]
            self.assertIn("local_only", error)
        for request in (code, {"invocation_id": inv, "folder": str(self.root.parent)}):
            error = peer.call("authorize", **request, purpose="test", error=True)["error"]
            self.assertIn("local_only", error)
        peer.call("preview", **dict(scope, step="verify"), error=True)
        self.assertEqual(len(peer.call("status")["runs"]), 1)
        self.assertEqual(peer.prompts, [])
        self.assertFalse(marker.exists())
        # A preview-only session still sees the saved grant and checks the account.
        normal = peer.call("open", **args, preview_only=True)
        self.assertIn("project_access", normal)
        review = self.workflow_call(peer, normal["invocation_id"], "work-review")
        peer.call(
            "preview", **review, phase="review", step="review", full_snapshot=True, diff=True,
            assignments=[{"participant_id": member, "goal": "test"}],
        )
        self.assertTrue(marker.exists())

        # A local record operation must reject a delegated ticket before
        # even revalidating its account in a session that permits workers.
        mixed = peer.call("open", **args)
        review = self.workflow_call(peer, mixed["invocation_id"], "work-review")
        worker_plan = peer.call(
            "preview", **review, phase="review", step="review", full_snapshot=True, diff=True,
            assignments=[{"participant_id": member, "goal": "test"}],
        )
        marker.unlink()
        peer.call("start_lead", invocation_id=mixed["invocation_id"],
                  preview_id=worker_plan["preview_id"], request_id="reject-worker", error=True)
        self.assertFalse(marker.exists())
        self.assertEqual(len(peer.call("status")["runs"]), 1)

    def test_work_review_edit_invalidates_local_acceptance_and_dependencies(self):
        self.review_workflows()
        flow = "work-review"
        state = self.panel("load")["value"]
        value = state["catalog"]["workflows"][flow]
        lead, worker_review, verify = value["graph"]["nodes"]
        value["graph"]["nodes"] = [
            dict(lead, id="review"),
            dict(verify, id="summarize", requires=["review"]),
            dict(verify, requires=["summarize"]),
        ]

        def save():
            return self.panel("save", group="workflows", key=flow, revision=state["revision"], value=value)["value"]

        state = save()
        peer = Peer(self, False)

        def begin_review(request_id):
            opened = peer.call("open", command_id="work", goal="test", lead_model="other", local_only=True)
            call = self.workflow_call(peer, opened["invocation_id"], flow)
            run = self.dispatch(peer, dict(call, phase="review", step="review", lead=True), request_id)
            return call, run

        _, pending = begin_review("pending-review")
        call, approved = begin_review("accepted-review")
        peer.call("decide", run_id=approved, action="accepted")
        summary = self.dispatch(peer, dict(call, phase="investigate", step="summarize", lead=True), "summarize")
        followup = dict(call, phase="investigate", step="verify", lead=True)
        peer.call("preview", **followup, error=True)

        # Layout-only edits must not invalidate running work or its prerequisites.
        value["layout"] = {"review": [20, 40], "summarize": [40, 100], "verify": [20, 160]}
        state = save()
        peer.call("decide", run_id=summary, action="accepted")
        ticket = peer.call("preview", **followup)

        # The direct prerequisite is still accepted, but rests on a stale review.
        value["graph"]["nodes"][0] = worker_review
        save()
        peer.call("decide", run_id=pending, action="accepted", error=True)
        peer.call("preview", **followup, error=True)
        peer.call("start_lead", invocation_id=call["invocation_id"],
                  preview_id=ticket["preview_id"], request_id="stale-verify", error=True)
        peer.call("cancel", run_id=pending, worker=1)
        self.assertEqual(peer.call("status", run_id=pending)["workers"][0]["state"], "cancelled")
        self.assertEqual(peer.prompts, [])

    def test_local_only_does_not_pass_legacy_optional_team_work_in_a_sequence(self):
        self.review_workflows()
        doc = json.loads(self.file.read_text())
        first = doc["workflows"]["work-develop"]["graph"]
        first["nodes"] = [dict(first["nodes"][1], requires=[], legacy_optional=True)]
        self.file.write_text(json.dumps(doc))
        peer = Peer(self)
        for local in (True, False):
            inv = peer.call(
                "open", command_id="work", goal="test", lead_model="other", local_only=local
            )["invocation_id"]
            peer.call("workflow", invocation_id=inv, sequence=["work-develop", "work-review"])
            result = peer.call(
                "preview", invocation_id=inv, workflow="work-review", step="lead", phase="review",
                lead=True, error=local,
            )
            if local:
                self.assertIn("previous workflow incomplete", result["error"])
            else:
                self.assertIn("preview_id", result)

    def test_local_only_also_covers_direct_commands_and_preview_only(self):
        member = self.review_workflows()
        peer = Peer(self)
        args = {"goal": "test", "lead_model": "other", "local_only": True}
        route = peer.call("open", command_id="team", **args)
        self.assertEqual(route["participants"], [])
        delegate = {"participant_id": member, "goal": "test"}
        for choice in [{"lead": True}, {"assignments": [delegate]}]:
            error = peer.call(
                "preview", invocation_id=route["invocation_id"], phase="investigate", **choice, error=True
            )["error"]
            self.assertIn("local_only", error)
        flow = "personal-review"
        opened = peer.call("open", command_id=flow, preview_only=True, **args)
        self.assertEqual(opened["dispatch_first"], [])
        inv = opened["invocation_id"]
        review = {"invocation_id": inv, "workflow": flow, "phase": "review"}
        peer.call("preview", **review, step="review", assignments=[delegate], error=True)
        plan = peer.call("preview", **review, step="lead", lead=True)
        self.assertTrue(plan["local_only"])
        self.assertIsNone(plan["snapshot"])
        self.assertIsNone(plan["start_tool"])
        peer.call("start_lead", invocation_id=inv, preview_id=plan["preview_id"], request_id="no", error=True)
        peer.call("start", invocation_id=inv, preview_id=plan["preview_id"], request_id="no", error=True)
        self.assertEqual(peer.call("status")["runs"], [])

    def test_dispatch_first_follows_the_selected_pass_and_dependencies(self):
        self.review_workflows()
        doc = json.loads(self.file.read_text())
        for name in ["work", "personal"]:
            # Optional work is listed first in the editor. Required work gets priority.
            nodes = doc["workflows"][name + "-develop"]["graph"]["nodes"]
            nodes[1], nodes[2] = nodes[2], nodes[1]
            review = doc["workflows"][name + "-review"]["graph"]["nodes"]
            review.append(dict(review[1], id="follow-up", independent=False))
        self.file.write_text(json.dumps(doc))
        peer = Peer(self)
        for name in ["work", "personal"]:
            flow = name + "-review"
            build = name + "-develop"
            review = dict(workflow=flow, step="review", phase="review")
            direct = peer.call("open", command_id=flow, goal="test", lead_model="other")
            self.assertEqual(direct["dispatch_first"], [review])
            self.assertIn("before your own detailed analysis", direct["execution_policy"].lower())
            for args in [dict(lead_model="offline-test"), dict(lead_model="other", preview_only=True)]:
                opened = peer.call("open", command_id=flow, goal="test", **args)
                self.assertEqual(opened["dispatch_first"], [])

            opened = peer.call("open", command_id=name, goal="test", lead_model="other")
            self.assertEqual(opened["dispatch_first"], [])
            inv = opened["invocation_id"]
            fixed = peer.call("workflow", invocation_id=inv, sequence=[build, flow])
            self.assertEqual(fixed["dispatch_first"], [])
            dynamic = peer.call("workflow", invocation_id=inv, workflow=flow)
            pass_id = dynamic["workflow_call_id"]
            self.assertEqual(dynamic["dispatch_first"], [dict(review, workflow_call_id=pass_id)])
            self.assertEqual(dynamic["calls_used"], 0)
            self.assertEqual(dynamic["workflow_calls"][0]["runs"], [])
            scope = dict(invocation_id=inv, workflow=build, step="scope", phase="investigate", lead=True)
            run = self.dispatch(peer, scope, name)
            self.assertEqual(peer.call("workflow", invocation_id=inv)["dispatch_first"], [])
            decision = peer.call("decide", run_id=run, action="accepted")
            ready = peer.call("workflow", invocation_id=inv)["dispatch_first"]
            self.assertEqual(decision["dispatch_first"], ready)
            self.assertEqual(ready, [
                dict(workflow=build, step=step, phase="implement") for step in ["code", "tests"]
            ])
            resumed = peer.call("workflow", invocation_id=inv, workflow_call_id=pass_id)
            self.assertEqual(resumed["dispatch_first"], dynamic["dispatch_first"])

            # A local step in a mixed session must not suppress team work,
            # or mix ready tasks from the fixed sequence and other passes.
            call = self.workflow_call(peer, inv, build)
            run = self.dispatch(peer, dict(scope, **call), name + "-pass")
            decision = peer.call("decide", run_id=run, action="accepted")
            self.assertEqual(decision["dispatch_first"], [
                dict(step, workflow_call_id=call["workflow_call_id"]) for step in ready
            ])
            resumed = peer.call("workflow", invocation_id=inv, workflow_call_id=call["workflow_call_id"])
            self.assertEqual(resumed["calls_used"], 0)
            self.assertEqual(resumed["dispatch_first"], decision["dispatch_first"])

    def test_start_lead_rechecks_node_and_rejects_stale_preview(self):
        self.team_workflows()
        peer = Peer(self, False)
        inv = peer.call("open", command_id="work", goal="test", lead_model="other")["invocation_id"]
        call = self.workflow_call(peer, inv, "work-develop")
        plan = peer.call("preview", **call, phase="investigate", step="scope", lead=True)
        self.assertEqual(plan["start_tool"], "routes_start_lead")
        args = {"invocation_id": inv, "preview_id": plan["preview_id"], "request_id": "stale"}
        doc = json.loads(self.file.read_text())
        scope = doc["workflows"]["work-develop"]["graph"]["nodes"][0]
        scope["outcome"] = "New outcome"
        self.file.write_text(json.dumps(doc))
        self.assertIn("stale preview", peer.call("start_lead", **args, error=True)["error"])
        scope["routes"] = ["team"]
        self.file.write_text(json.dumps(doc))
        self.assertIn("explicit lead", peer.call("start_lead", **args, error=True)["error"])
        self.assertEqual(peer.call("status")["runs"], [])
        self.assertEqual(peer.prompts, [])

    def test_dispatch_first_requires_an_installed_client(self):
        self.review_workflows()
        self.env["PATH"] = self.env["HOME"]
        peer = Peer(self)
        args = dict(command_id="work-review", goal="test", lead_model="other")
        client = Path(self.env["HOME"]) / "codex"
        client.chmod(0o600)
        self.assertEqual(peer.call("open", **args)["dispatch_first"], [])
        client.chmod(0o700)
        self.assertEqual(peer.call("open", **args)["dispatch_first"][0]["step"], "review")

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_independent_reviewer_starts_before_and_runs_with_lead(self):
        member = self.review_workflows()
        for name in ["work", "personal"]:
            peer = Peer(self)
            inv = peer.call("open", command_id=name, goal="test", lead_model="other")["invocation_id"]
            view = peer.call("workflow", invocation_id=inv, workflow=name + "-review")
            call = dict(invocation_id=inv, workflow_call_id=view["workflow_call_id"])
            request = dict(
                view["dispatch_first"][0],
                invocation_id=inv,
                assignments=[dict(participant_id=member, goal="local test wait")],
            )
            peer.call("preview", **request, error=True)
            run = self.dispatch(peer, dict(request, full_snapshot=True, diff=True), "worker")
            self.assertEqual(peer.call("workflow", **call)["dispatch_first"], [])
            lead = dict(call, workflow=name + "-review", phase="review", step="lead", lead=True)
            local = self.dispatch(peer, lead, "lead")
            for _ in range(80):
                if peer.call("status", run_id=run)["workers"][0]["state"] == "running":
                    break
                time.sleep(0.02)
            self.assertEqual(self.cli("bar")["running"], 2)
            self.assertEqual(peer.call("status", run_id=local)["invocation_index"], 2)
            peer.call("decide", run_id=local, action="accepted")
            verify = dict(lead, phase="investigate", step="verify")
            peer.call("preview", **verify, error=True)
            self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
            peer.call("decide", run_id=run, action="accepted")
            self.assertEqual(peer.call("workflow", **call)["dispatch_first"], [])
            peer.call("preview", **verify)

    def test_managed_team_steps_require_delegation_or_approved_takeover(self):
        self.team_workflows()
        policies = self.panel("load")["value"]["team_policies"]
        self.assertIn("module", policies["work-develop"])
        self.assertEqual(policies["personal-develop"], ["tests"])
        for name in ["work", "personal"]:
            peer = Peer(self, False)
            flow = name + "-develop"
            inv = peer.call("open", command_id=name, goal="test", lead_model="offline-test")[
                "invocation_id"
            ]
            call = self.workflow_call(peer, inv, flow)
            graph = peer.call("workflow", invocation_id=inv)["graphs"][flow]
            self.assertEqual(
                [(n["lead"], n["skippable"]) for n in graph["nodes"]],
                [(True, False), (False, False), (False, True), (True, False)],
            )
            spec = dict(call, phase="investigate", step="scope", lead=True)
            code = dict(call, phase="implement", step="code")
            tests = dict(code, step="tests")
            verify = dict(spec, step="verify")
            peer.call("preview", **tests, skip_reason="not ready", error=True)
            scope = self.dispatch(peer, spec, "scope")
            peer.call("decide", run_id=scope, action="accepted")
            for step in [tests, code]:
                peer.call("preview", **step, lead=True, error=True)
            peer.call("preview", **code, skip_reason="no work", error=True)
            peer.call("authorize", **code, purpose="no replacement", error=True)
            peer.call("preview", **code, lead=True, error=True)
            peer.allow = True
            peer.call("authorize", **code, purpose="no replacement")
            peer.call("preview", **tests, lead=True, error=True)
            self.assertIn(flow, peer.prompts[-1])
            takeover = peer.call("preview", **code, lead=True)
            self.assertEqual(takeover["start_tool"], "routes_start")
            peer.call("start_lead", invocation_id=inv, preview_id=takeover["preview_id"],
                      request_id="reject-takeover", error=True)
            primary = self.dispatch(peer, dict(code, lead=True), "approved")
            peer.call("decide", run_id=primary, action="accepted")
            peer.call("preview", **code, lead=True, error=True)
            peer.call("preview", **verify, error=True)
            for extra in [
                dict(skip_reason=" "),
                dict(skip_reason="x" * 513),
                dict(lead=True),
                dict(diff=True),
                dict(files=["file"]),
                dict(assignments=[dict(participant_id="bad", goal="test")]),
            ]:
                peer.call("preview", **(dict(tests, skip_reason="no tests") | extra), error=True)
            reason = "The change only touches prose."
            plan = peer.call("preview", **tests, skip_reason=reason)
            self.assertEqual(plan["workers"], [])
            peer.call("start_lead", invocation_id=inv, preview_id=plan["preview_id"],
                      request_id="reject-skip", error=True)
            start = dict(invocation_id=inv, preview_id=plan["preview_id"], request_id="skip")
            row = peer.call("start", **start)
            self.assertEqual(peer.call("start", **start), row)
            self.assertEqual(row["decision"], "skipped")
            self.assertEqual(row["skip_reason"], reason)
            self.assertTrue(row["finished"])
            skipped = row["run_id"]
            peer.call("decide", run_id=skipped, action="accepted", error=True)
            peer.call("result", run_id=skipped, worker=1, error=True)
            peer.call(
                "preview",
                **verify,
                inputs=[dict(run_id=skipped, worker=1, source="report")],
                error=True,
            )
            history = peer.call("workflow", invocation_id=inv)
            self.assertEqual(history["calls_used"], 0)
            self.assertEqual(history["workflow_calls"][0]["skipped"], {"tests": skipped})
            self.assertNotIn("tests", history["workflow_calls"][0]["accepted"])
            activity = next(r for r in self.panel("activity")["value"] if r["run_id"] == skipped)
            self.assertEqual((activity["state"], activity["skip_reason"]), ("skipped", reason))
            # A skip cannot stand in for a team assignment once it becomes mandatory.
            catalog = self.file.read_text()
            changed = json.loads(catalog)
            changed["workflows"][flow]["graph"]["nodes"][2]["lead"] = False
            self.file.write_text(json.dumps(changed))
            peer.call("preview", **verify, error=True)
            self.file.write_text(catalog)
            join = self.dispatch(peer, verify, "verify")
            peer.call("decide", run_id=join, action="accepted")
            # Replacing a prerequisite also invalidates the skip and its consumers.
            revised = self.dispatch(peer, spec, "again")
            self.assertEqual(peer.call("workflow", invocation_id=inv)["skipped"], {})
            peer.call("preview", **verify, error=True)
            peer.call("decide", run_id=revised, action="accepted")
            peer.call("preview", **tests, skip_reason=reason)
            peer.call("authorize", **tests, purpose="no replacement")
            attempted = self.dispatch(peer, dict(tests, lead=True), "attempted")
            peer.call("decide", run_id=attempted, action="failed")
            revised = self.dispatch(peer, spec, "another-scope")
            peer.call("decide", run_id=revised, action="accepted")
            peer.call("preview", **tests, skip_reason=reason, error=True)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_managed_direct_and_fixed_pass_use_a_real_worker(self):
        member = self.team_workflows()
        for name in ["work", "personal"]:
            peer = Peer(self, True)
            flow = name + "-develop"
            command = flow if name == "work" else name
            inv = peer.call("open", command_id=command, goal="test", lead_model="other")[
                "invocation_id"
            ]
            if command != flow:
                peer.call("workflow", invocation_id=inv, sequence=[flow])
            call = dict(invocation_id=inv, workflow=flow)
            scope = self.dispatch(
                peer, dict(call, step="scope", phase="investigate", lead=True), "scope"
            )
            peer.call("decide", run_id=scope, action="accepted")
            code = dict(call, phase="implement", step="code")
            peer.call("preview", **code, lead=True, error=True)
            peer.call("authorize", **code, purpose="skip a working participant", error=True)
            self.assertEqual(peer.prompts, [])
            assignment = dict(participant_id=member, goal="local test implement", paths=["file"])
            run = self.dispatch(
                peer, dict(code, assignments=[assignment], files=["file"]), "worker"
            )
            worker = self.wait_done(peer, run)["workers"][0]
            self.assertEqual(worker["state"], "completed")
            self.assertEqual(worker["participant_id"], member)
            self.assertFalse(worker.get("lead"))
            peer.call("decide", run_id=run, action="rejected")
            peer.call("preview", **code, assignments=[assignment], files=["file"], error=True)
            peer.call("preview", **code, lead=True, error=True)
            peer.call("authorize", **code, purpose="no calls left")
            self.assertEqual(len(peer.prompts), 1)
            takeover = self.dispatch(peer, dict(code, lead=True), "approved")
            peer.call("decide", run_id=takeover, action="accepted")

    def test_conditional_investigation_is_optional_but_review_is_required(self):
        self.team_workflows()
        doc = json.loads(self.file.read_text())
        for i, (name, task, step) in enumerate(
            [
                ("personal", "research", "design"),
                ("work", "debug", "trace"),
            ]
        ):
            flow = f"{name}-{task}"
            node = dict(phase="investigate", outcome="Inspect", acceptance="Check", lead=True)
            graph = [
                dict(node, id=step, routes=["team"]),
                dict(node, id="synthesis", requires=[step]),
                dict(node, id="review", phase="review", routes=["team"]),
            ]
            doc["workflows"][flow] = dict(
                key=str(i + 7) * 32, graph=dict(kind="workflow", nodes=graph)
            )
            doc["workflows"][name]["graph"]["workflows"].append(flow)
            self.file.write_text(json.dumps(doc))
            peer = Peer(self)
            inv = peer.call("open", command_id=name, goal="test", lead_model="other")[
                "invocation_id"
            ]
            call = self.workflow_call(peer, inv, flow)
            review = dict(call, step="review", phase="review")
            peer.call("preview", **review, lead=True, error=True)
            peer.call("preview", **review, skip_reason="not applicable", error=True)
            self.dispatch(
                peer,
                dict(
                    call,
                    step=step,
                    phase="investigate",
                    skip_reason="No additional investigation needed",
                ),
                "skip",
            )
            peer.call("preview", **call, step="synthesis", phase="investigate", lead=True)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_failed_worker_is_not_its_own_replacement(self):
        first = self.team_workflows()
        doc = json.loads(self.file.read_text())
        doc["workflows"]["work-develop"]["graph"]["calls"] = 6
        members = doc["routes"]["team"]["participants"]
        second = "a" * 32
        members.append(dict(members[0], id=second, model="other-worker"))
        self.file.write_text(json.dumps(doc))
        peer = Peer(self, True)
        inv = peer.call("open", command_id="work", goal="test", lead_model="other")["invocation_id"]
        call = self.workflow_call(peer, inv, "work-develop")
        spec = dict(call, phase="investigate", step="scope", lead=True)
        scope = self.dispatch(peer, spec, "scope")
        peer.call("decide", run_id=scope, action="accepted")
        code = dict(call, phase="implement", step="code")
        for participant in (first, second):
            peer.call("authorize", **code, purpose="untried worker", error=True)
            self.assertEqual(peer.prompts, [])
            # The offline provider deliberately exits unless its goal contains "local test".
            assignment = dict(participant_id=participant, goal="fail", paths=["file"])
            run = self.dispatch(
                peer, dict(code, assignments=[assignment], files=["file"]), participant
            )
            self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "failed")
        peer.call("preview", **code, lead=True, error=True)
        peer.call("authorize", **code, purpose="all candidates failed")
        peer.call("preview", **code, lead=True)
        self.assertEqual(len(peer.prompts), 1)
        scope = self.dispatch(peer, spec, "replacement scope")
        peer.call("decide", run_id=scope, action="accepted")
        peer.call("preview", **code, lead=True, error=True)
        peer.call("authorize", **code, purpose="new inputs", error=True)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_comparison_takeover_precedes_winner_and_survives_retry_selection(self):
        _, base = self.replica(1)
        doc = json.loads(self.file.read_text())
        members = doc["routes"]["team"]["participants"]
        members[2]["model"] = "arbiter"
        members.append(dict(members[0], id="d" * 32))
        node = dict(routes=["team"], outcome="Review", acceptance="Check")
        nodes = [
            dict(node, id="variants", phase="implement", host_paths=True),
            dict(
                node,
                id="judge",
                phase="review",
                lead=True,
                requires=["variants"],
                reviews="variants",
            ),
            dict(node, id="implicit", phase="review", requires=["variants"]),
        ]
        flow = "work-variants"
        doc["workflows"][flow] = dict(key="a" * 32, graph=dict(kind="workflow", nodes=nodes))
        doc["workflows"]["work"] = dict(key="b" * 32, graph=dict(kind="multi", workflows=[flow]))
        self.file.write_text(json.dumps(doc))
        peer = Peer(self, True)
        inv = peer.call("open", command_id="work", goal="test", lead_model="other")["invocation_id"]
        call = self.workflow_call(peer, inv, flow)
        authors = [dict(x, goal="local test wait", paths=["file"]) for x in base["assignments"][:2]]
        authors.append(dict(participant_id=members[3]["id"], goal="local test wait", paths=["file"]))
        variants = dict(
            call,
            phase="implement",
            step="variants",
            competing=True,
            files=["file"],
            assignments=authors,
        )
        run = self.dispatch(peer, variants, "variants")

        def priorities():
            return peer.call(
                "workflow", invocation_id=inv, workflow_call_id=call["workflow_call_id"]
            )["dispatch_first"]

        self.assertEqual(priorities(), [])
        peer.call("cancel", run_id=run, worker=2)
        peer.call("cancel", run_id=run, worker=3)
        self.wait_done(peer, run)
        self.assertEqual(priorities(), [])
        retry = peer.call("retry_preview", run_id=run, worker=2)
        child = peer.call(
            "retry", invocation_id=inv, preview_id=retry["preview_id"], request_id="retry"
        )["run_id"]
        self.wait_done(peer, child)
        judge = dict(call, step="judge", phase="review")
        choices = [
            dict(workflow=flow, workflow_call_id=call["workflow_call_id"], step=step,
                 phase="review", compare=True)
            for step in ["judge", "implicit"]
        ]
        self.assertEqual(priorities(), choices)
        peer.call("authorize", **judge, purpose="untried reviewer", error=True)
        inputs = [dict(run_id=r, worker=1, source="patch") for r in [run, child]]
        reviewer = dict(base["assignments"][2], goal="fail")
        third = peer.call("retry_preview", run_id=run, worker=3)
        pending = peer.call(
            "retry", invocation_id=inv, preview_id=third["preview_id"], request_id="third"
        )["run_id"]
        self.assertEqual(priorities(), choices)
        peer.call("preview", invocation_id=inv, **choices[1], inputs=inputs, assignments=[reviewer])
        peer.call("cancel", run_id=pending)
        self.wait_done(peer, pending)
        compare = self.dispatch(
            peer, dict(judge, inputs=inputs, compare=True, assignments=[reviewer]), "judge"
        )
        self.assertEqual(self.wait_done(peer, compare)["workers"][0]["state"], "failed")
        peer.call("authorize", **judge, purpose="reviewer failed")
        self.assertEqual(len(peer.prompts), 1)
        peer.call("preview", **judge, lead=True, error=True)
        (self.root / "file").write_text("after\n")
        peer.call("decide", run_id=child, worker=1, action="accepted")
        fallback = self.dispatch(peer, dict(judge, lead=True), "approved")
        peer.call("decide", run_id=fallback, action="accepted")
        peer.call("preview", **judge, lead=True, error=True)

    def dynamic_catalog(self, **set_options):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        route = doc["routes"]["team"]
        route["limit"] = None
        member = route["participants"][0]
        member["group"] = "shared"
        direct = dict(member, id="f" * 32)
        node = {"phase": "investigate", "outcome": "Inspect", "acceptance": "Report"}
        lead = dict(node, lead=True)

        def graph(key, *steps):
            return {"key": key * 32, "graph": {"kind": "workflow", "nodes": steps}}

        doc["workflows"] = {
            "build": graph(
                "a",
                dict(lead, id="spec"),
                dict(lead, id="tests", routes=["team"]),
                dict(
                    lead,
                    id="code",
                    phase="implement",
                    requires=["spec"],
                    routes=["team"],
                    writes=["file"],
                ),
                dict(lead, id="verify", phase="review", requires=["code"]),
            ),
            "research": graph("b", dict(lead, id="facts", participants=[direct])),
            "review": graph("c", dict(lead, id="check", phase="review")),
            "other": graph("d", dict(lead, id="other")),
            "release": {
                "key": "e" * 32,
                "graph": dict(
                    kind="multi",
                    workflows=["build", "research", "review"],
                    **set_options,
                ),
            },
        }
        self.file.write_text(json.dumps(doc))
        peer = Peer(self)
        inv = peer.call("open", command_id="release", goal="test", lead_model="other")[
            "invocation_id"
        ]
        return peer, inv, member["id"], direct["id"]

    def workflow_call(self, peer, inv, workflow, **extra):
        data = peer.call("workflow", invocation_id=inv, workflow=workflow, **extra)
        return {
            "invocation_id": inv,
            "workflow": workflow,
            "workflow_call_id": data["workflow_call_id"],
        }

    def test_dynamic_calls_resume_and_invalidate_inputs(self):
        peer, inv, _, _ = self.dynamic_catalog()
        peer.call("workflow", invocation_id=inv, workflow="other", error=True)
        peer.call(
            "workflow",
            invocation_id=inv,
            workflow="build",
            sequence=["review"],
            error=True,
        )
        build = self.workflow_call(peer, inv, "build", request_id="first")
        self.assertEqual(
            self.workflow_call(peer, inv, "build", request_id="first"), build
        )
        peer.call(
            "workflow",
            invocation_id=inv,
            workflow="review",
            request_id="first",
            error=True,
        )
        peer.call("workflow", invocation_id=inv, workflow_call_id="missing", error=True)
        spec = dict(build, phase="investigate", step="spec", lead=True)
        foreign = peer.call("open", command_id="release", goal="separate")[
            "invocation_id"
        ]
        peer.call("preview", **dict(spec, invocation_id=foreign), error=True)
        peer.call(
            "preview", **dict(spec, workflow="research", step="facts"), error=True
        )
        peer.call("preview", **dict(spec, workflow_call_id=""), error=True)
        planned = self.dispatch(peer, spec, "plan")
        peer.call("decide", run_id=planned, action="accepted")
        sibling = peer.call("preview", **dict(spec, step="tests"))
        research = self.workflow_call(peer, inv, "research", reason="Need trace data")
        facts = dict(research, phase="investigate", step="facts", lead=True)
        report = self.dispatch(peer, facts, "research")
        inputs = [{"run_id": report, "worker": 1, "source": "report"}]
        code = dict(
            build,
            phase="implement",
            step="code",
            lead=True,
            inputs=inputs,
            workflow_reason="Resume with trace data",
        )
        peer.call("preview", **code, error=True)
        peer.call("decide", run_id=report, action="accepted", report="facts")
        review = self.workflow_call(peer, inv, "review")
        peer.call(
            "preview",
            **review,
            phase="review",
            step="check",
            lead=True,
            inputs=inputs,
            error=True,
        )
        returned = peer.call(
            "workflow", invocation_id=inv, workflow_call_id=build["workflow_call_id"]
        )
        self.assertEqual(returned["workflow_calls"][0]["accepted"], {"spec": planned})
        self.assertEqual(
            returned["workflow_calls"][1]["workflow_reason"], "Need trace data"
        )
        tests = peer.call(
            "start",
            invocation_id=inv,
            preview_id=sibling["preview_id"],
            request_id="parallel",
        )["run_id"]
        peer.call("decide", run_id=tests, action="accepted")
        first = self.dispatch(peer, code, "first-implementation")
        peer.call("decide", run_id=first, action="accepted", report="done")
        verify = self.dispatch(
            peer, dict(build, phase="review", step="verify", lead=True), "verify"
        )
        peer.call("decide", run_id=verify, action="accepted")
        peer.call(
            "preview",
            **facts,
            inputs=[{"run_id": first, "worker": 1, "source": "report"}],
            error=True,
        )
        fresh = self.workflow_call(
            peer, inv, "build", reason="Findings need a second pass"
        )
        self.assertNotEqual(fresh, build)
        peer.call("preview", **dict(code, **fresh), error=True)
        second = self.dispatch(peer, dict(spec, **fresh), "second-pass")
        peer.call("decide", run_id=second, action="accepted")
        history = self.panel("activity")["value"]
        rows = {r["run_id"]: r for r in history}
        self.assertEqual(rows[second]["workflow_pass"], 2)
        self.assertEqual(rows[second]["attempt"], 1)
        self.assertEqual(rows[report]["workflow_reason"], "Need trace data")
        self.assertEqual(rows[first]["workflow_call_id"], build["workflow_call_id"])
        self.assertEqual(rows[first]["workflow_reason"], "Resume with trace data")
        self.assertEqual(rows[first]["inputs"], inputs)
        self.assertTrue(all(r["invocation_id"] == inv for r in history))
        revised = self.dispatch(peer, facts, "update")
        peer.call("decide", run_id=revised, action="accepted", report="new facts")
        peer.call("preview", **code, error=True)
        calls = peer.call("workflow", invocation_id=inv)["workflow_calls"]
        self.assertEqual(calls[0]["accepted"], {"spec": planned, "tests": tests})
        self.assertEqual(
            [run["run_id"] for run in calls[0]["runs"]],
            [planned, tests, first, verify],
        )
        self.assertEqual(calls[-1]["accepted"], {"spec": second})
        self.assertEqual(
            peer.call("result", run_id=report, worker=1)["report"], "facts"
        )

    def test_dynamic_sequence_interop_and_live_allowlist(self):
        peer, inv, _, _ = self.dynamic_catalog()
        peer.call("workflow", invocation_id=inv, sequence=["build", "review"])
        req = {
            "invocation_id": inv,
            "workflow": "build",
            "phase": "investigate",
            "step": "spec",
            "lead": True,
        }
        plan = self.dispatch(peer, req, "plan")
        peer.call("decide", run_id=plan, action="accepted")
        research = self.workflow_call(peer, inv, "research")
        facts = self.dispatch(
            peer,
            dict(research, phase="investigate", step="facts", lead=True),
            "research",
        )
        peer.call("decide", run_id=facts, action="accepted", report="ok")
        peer.call("workflow", invocation_id=inv, sequence=["research"], error=True)
        peer.call(
            "preview",
            **dict(req, workflow="review", phase="review", step="check"),
            error=True,
        )
        peer.call(
            "preview",
            **dict(req, step="code", phase="implement"),
            inputs=[{"run_id": facts, "worker": 1, "source": "report"}],
        )
        doc = json.loads(self.file.read_text())
        doc["workflows"]["release"]["graph"]["workflows"] = ["build", "review", "other"]
        self.file.write_text(json.dumps(doc))
        peer.call("workflow", invocation_id=inv, workflow="other", error=True)
        peer.call(
            "preview",
            **research,
            phase="investigate",
            step="facts",
            lead=True,
            error=True,
        )
        peer.call("preview", **dict(req, step="tests"))
        peer.call(
            "workflow",
            invocation_id=inv,
            workflow_call_id=research["workflow_call_id"],
            error=True,
        )
        options = peer.call("workflow", invocation_id=inv)["workflows"]
        self.assertEqual([item["id"] for item in options], ["build", "review"])
        self.workflow_call(peer, inv, "review")

    def test_workflow_command_identity_is_bound_at_open(self):
        peer, inv, _, _ = self.dynamic_catalog()
        build = self.workflow_call(peer, inv, "build")
        spec = dict(build, phase="investigate", step="spec", lead=True)
        ticket = peer.call("preview", **spec)
        doc = json.loads(self.file.read_text())
        doc["workflows"]["release"]["key"] = "9" * 32
        self.file.write_text(json.dumps(doc))
        peer.call("workflow", invocation_id=inv, error=True)
        peer.call("workflow", invocation_id=inv, workflow="build", error=True)
        peer.call("preview", **spec, error=True)
        peer.call(
            "start",
            invocation_id=inv,
            preview_id=ticket["preview_id"],
            request_id="old-command",
            error=True,
        )
        fresh = peer.call("open", command_id="release", goal="test")["invocation_id"]
        self.workflow_call(peer, fresh, "build")
        # A route that takes the same public name must not supply a new team.
        del doc["workflows"]["release"]
        doc["routes"]["release"] = {
            "participants": [{"id": "8" * 32, "integration": "test"}]
        }
        self.file.write_text(json.dumps(doc))
        peer.call("workflow", invocation_id=fresh, error=True)
        current = peer.call("open", command_id="release", goal="test")
        self.assertEqual(current["kind"], "route")

    def test_mixed_workflows_track_fixed_sequence_inputs_transitively(self):
        peer, inv, _, _ = self.dynamic_catalog()
        peer.call("workflow", invocation_id=inv, sequence=["build"])
        spec = dict(
            invocation_id=inv, workflow="build", phase="investigate", step="spec", lead=True
        )
        plan = self.dispatch(peer, spec, "plan")
        peer.call("decide", run_id=plan, action="accepted", report="plan")

        def report(run):
            return [{"run_id": run, "worker": 1, "source": "report"}]

        tests = dict(spec, step="tests", inputs=report(plan))
        checked = self.dispatch(peer, tests, "tests")
        peer.call("decide", run_id=checked, action="accepted", report="tests")
        peer.call("preview", **spec, inputs=report(checked), error=True)
        research = self.workflow_call(peer, inv, "research")
        facts = dict(
            research, phase="investigate", step="facts", lead=True, inputs=report(checked)
        )
        trace = self.dispatch(peer, facts, "trace")
        peer.call("decide", run_id=trace, action="accepted")
        updated = self.dispatch(peer, spec, "revised-plan")
        peer.call("decide", run_id=updated, action="accepted", report="new plan")
        history = peer.call("workflow", invocation_id=inv)
        self.assertEqual(history["accepted"], {"build/spec": updated})
        self.assertFalse(history["workflow_calls"][0]["runs"][0]["current_batch"])
        peer.call("preview", **tests, error=True)
        peer.call("preview", **facts, error=True)
        peer.call("preview", **dict(tests, inputs=report(updated)))

    def test_dynamic_command_upgrade_preserves_edits(self):
        self.cli("init")
        command = Path(self.env["HOME"]) / ".agents/skills/team/SKILL.md"
        current = command.read_text()
        self.assertIn("workflow_call_id", current)
        self.assertIn("full_snapshot=true with diff=true", current)
        self.assertIn("skip_reason", current)
        self.assertIn("Only routes_start and routes_retry", " ".join(current.split()))
        self.assertIn("local_only=true", current)
        self.assertIn("routes_start_lead", current)
        self.assertIn("workers=[]", current)
        self.assertIn("Use the preview's start_tool", current)
        self.assertNotIn("For normal steps use routes_start", current)
        self.assertNotIn("call routes_start promptly", current)
        self.assertNotIn("Request required access immediately.", current)
        previous_local = self.before_local_only(current)
        command.write_text(previous_local)
        Peer(self)
        self.assertEqual(command.read_text(), current)
        previous_access = (
            previous_local[: previous_local.index("Keep the goal brief.")]
            + previous_local[previous_local.index("Check project_access first.") :]
        )
        command.write_text(previous_access)
        Peer(self)
        self.assertEqual(command.read_text(), current)
        previous_dispatch = (
            previous_local[: previous_local.index("Keep the goal brief.")]
            + previous_local[previous_local.index("Before your own detailed analysis") :]
        )
        command.write_text(previous_dispatch)
        Peer(self)
        self.assertEqual(command.read_text(), current)
        before_dispatch = self.before_dispatch(current)
        before_delegation = (
            before_dispatch[: before_dispatch.index("Use the returned node flags")]
            + before_dispatch[before_dispatch.index("For extra folders") :]
        )
        command.write_text(before_delegation)
        self.cli("sync")
        self.assertEqual(command.read_text(), current)
        previous = (
            before_delegation[: before_delegation.index("For an authorized project-wide")]
            + before_delegation[before_delegation.index("Inspect recipients, accounts and scope.") :]
        )
        command.write_text(previous)
        self.cli("sync")
        self.assertEqual(command.read_text(), current)
        old = (
            previous[: previous.index("For multi-workflows")]
            + "For multi-workflows choose a\nsequence from the listed workflows with routes_workflow. Follow dependencies.\n"
            + previous[previous.index("Use routes_preview for each step.") :]
        )
        manifest = self.file.parent / "backup-v1/manifest.json"
        recorded = json.loads(manifest.read_text())
        recorded[1]["team/SKILL.md"] = old
        manifest.write_text(json.dumps(recorded))
        command.write_text(old)
        self.cli("sync")
        self.assertEqual(command.read_text(), current)
        command.write_text(old + "My notes\n")
        self.cli("sync")
        self.assertEqual(command.read_text(), old + "My notes\n")
        self.assert_restore_refused(b"edited file")
        command.write_text(current)
        self.cli("migrate", "--restore")
        self.assertFalse(command.exists())

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_dynamic_parallel_branches_and_budget(self):
        peer, inv, member, direct = self.dynamic_catalog(calls=2, groups={"shared": 2})
        build = self.workflow_call(peer, inv, "build")
        test_req = dict(
            build,
            step="tests",
            phase="investigate",
            assignments=[{"participant_id": member, "goal": "local test wait"}],
        )
        research = self.workflow_call(peer, inv, "research")
        facts = dict(
            research,
            step="facts",
            phase="investigate",
            assignments=[{"participant_id": direct, "goal": "local test wait"}],
        )
        more = self.workflow_call(peer, inv, "research")
        cached = peer.call("preview", **dict(facts, **more))
        test_run = self.dispatch(peer, test_req, "tests")
        research_run = self.dispatch(peer, facts, "trace")
        for _ in range(60):
            states = [
                peer.call("status", run_id=r)["workers"][0]["state"]
                for r in (test_run, research_run)
            ]
            if states == ["running", "running"]:
                break
            time.sleep(0.02)
        self.assertEqual(states, ["running", "running"])
        for run in (test_run, research_run):
            status = self.wait_done(peer, run)
            self.assertEqual(
                status["workers"][0]["limits"]["workflow/release/group/shared"], 2
            )
            peer.call("decide", run_id=run, action="accepted")
        refused = peer.call(
            "start",
            invocation_id=inv,
            preview_id=cached["preview_id"],
            request_id="over-budget",
            error=True,
        )
        self.assertIn("command call limit", refused["error"])
        limited = peer.call("preview", **dict(facts, **more), error=True)
        self.assertIn("command call limit", limited["error"])
        progress = peer.call("workflow", invocation_id=inv)
        self.assertEqual(progress["calls_used"], 2)
        self.assertEqual(progress["workflow_calls"][0]["accepted"]["tests"], test_run)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_dynamic_retry_keeps_pass_and_shared_group_limit(self):
        peer, inv, member, direct = self.dynamic_catalog(calls=3, groups={"shared": 1})
        build = self.workflow_call(peer, inv, "build")
        req = dict(
            build,
            phase="investigate",
            step="tests",
            assignments=[{"participant_id": member, "goal": "local test wait"}],
        )
        first = self.dispatch(peer, req, "first")
        other = self.workflow_call(peer, inv, "research")
        facts = dict(
            other,
            phase="investigate",
            step="facts",
            assignments=[{"participant_id": direct, "goal": "local test"}],
        )
        queued = self.dispatch(peer, facts, "queued")
        self.assertEqual(
            peer.call("status", run_id=queued)["workers"][0]["state"], "queued"
        )
        peer.call("cancel", run_id=queued)
        self.assertEqual(
            self.wait_done(peer, queued)["workers"][0]["state"], "cancelled"
        )
        retry = peer.call("retry_preview", run_id=queued, worker=1)
        again = self.workflow_call(peer, inv, "research")
        current = peer.call(
            "retry",
            invocation_id=inv,
            preview_id=retry["preview_id"],
            request_id="replacement",
        )
        self.assertEqual(current["workflow_call_id"], other["workflow_call_id"])
        self.assertEqual((current["workflow_pass"], current["attempt"]), (1, 2))
        for run in (first, current["run_id"]):
            self.assertEqual(
                self.wait_done(peer, run)["workers"][0]["state"], "completed"
            )
            peer.call("decide", run_id=run, action="accepted")
        calls = peer.call("workflow", invocation_id=inv)["workflow_calls"]
        self.assertEqual(calls[1]["accepted"]["facts"], current["run_id"])
        self.assertEqual(calls[2]["accepted"], {})
        self.assertIn(
            "command call limit",
            peer.call("preview", **dict(facts, **again), error=True)["error"],
        )

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_dynamic_overlapping_edits_require_decision_and_repreview(self):
        peer, inv, member, _ = self.dynamic_catalog()
        requests = []
        for i in range(2):
            call = self.workflow_call(peer, inv, "build")
            plan = self.dispatch(
                peer,
                dict(call, phase="investigate", step="spec", lead=True),
                f"plan-{i}",
            )
            peer.call("decide", run_id=plan, action="accepted")
            requests.append(
                dict(
                    call,
                    phase="implement",
                    step="code",
                    files=["file"],
                    assignments=[
                        {
                            "participant_id": member,
                            "goal": "local test",
                            "paths": ["file"],
                        }
                    ],
                )
            )
        first, second = requests
        stale = peer.call("preview", **second)
        run = self.dispatch(peer, first, "first")
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        self.assertIn(run, peer.call("preview", **second, error=True)["error"])
        peer.call("decide", run_id=run, action="rejected")
        peer.call(
            "start",
            invocation_id=inv,
            preview_id=stale["preview_id"],
            request_id="obsolete",
            error=True,
        )
        next_run = self.dispatch(peer, second, "second")
        self.assertEqual(
            self.wait_done(peer, next_run)["workers"][0]["state"], "completed"
        )
        (self.root / "file").write_text("after\n")
        peer.call("decide", run_id=next_run, action="accepted")
        self.assertNotEqual(
            peer.call("preview", **first)["snapshot"], stale["snapshot"]
        )

    def test_write_keys_follow_checkout_case_sensitivity(self):
        peer, args = self.replica(None)
        first, second = args["assignments"][:2]
        insensitive = (self.root / "FILE").exists()
        args["phase"] = "implement"
        for folder in ("docs", "Docs"):
            with self.subTest(folder=folder):
                args["assignments"] = [
                    dict(first, paths=["docs"]),
                    dict(second, paths=[folder + "/Note.md"]),
                ]
                conflict = insensitive or folder == "docs"
                result = peer.call("preview", **args, error=conflict)
                if conflict:
                    self.assertIn("overlapping patches", result["error"])
        args["assignments"] = [
            dict(first, paths=["Docs"]),
            dict(second, paths=["docs-extra/Note.md"]),
        ]
        preview = peer.call("preview", **args)
        self.assertEqual(preview["workers"][0]["paths"], ["Docs"])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_write_keys_preserve_pending_patch_decisions_across_case_aliases(self):
        peer, args = self.replica(None)
        first, second = args["assignments"][:2]
        args.update(phase="implement", assignments=[dict(first, paths=["file"])])
        run = self.dispatch(peer, args, "first")
        status = self.wait_done(peer, run)
        self.assertEqual(status["workers"][0]["state"], "completed")
        args["assignments"] = [dict(second, paths=["FILE"])]
        insensitive = (self.root / "FILE").exists()
        result = peer.call("preview", **args, error=insensitive)
        if insensitive:
            self.assertIn(run, result["error"])
        peer.call("decide", run_id=run, action="rejected")
        preview = peer.call("preview", **args)
        self.assertEqual(preview["write_predecessors"], [run] if insensitive else [])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_multi_budgets_and_selected_material(self):
        self.cli("init")
        doc = json.loads(self.file.read_text())
        route = doc["routes"]["team"]
        route["calls"] = 1
        member = route["participants"][0]
        direct = dict(member, id="f" * 32)
        node = {"id": "do", "outcome": "inspect", "acceptance": "report"}
        research = dict(node, phase="investigate", routes=["team"])
        review = dict(node, phase="review", participants=[direct], independent=False)
        doc["workflows"] = {
            "research": {
                "key": "a" * 32,
                "graph": {"kind": "workflow", "calls": 1, "nodes": [research]},
            },
            "review": {
                "key": "b" * 32,
                "graph": {"kind": "workflow", "calls": 1, "nodes": [review]},
            },
            "triage": {
                "key": "c" * 32,
                "graph": {
                    "kind": "multi",
                    "calls": 2,
                    "workflows": ["research", "review"],
                },
            },
        }
        self.file.write_text(json.dumps(doc))
        peer = Peer(self)
        for sequence in [["review"], ["research", "review"]]:
            inv = peer.call(
                "open", command_id="triage", goal="test", lead_model="other"
            )["invocation_id"]
            peer.call("workflow", invocation_id=inv, sequence=sequence)
            inputs = []
            for step in sequence:
                assigned = member if step == "research" else direct
                req = {
                    "invocation_id": inv,
                    "workflow": step,
                    "step": "do",
                    "inputs": inputs,
                    "phase": "investigate" if step == "research" else "review",
                    "assignments": [
                        {"participant_id": assigned["id"], "goal": "local test"}
                    ],
                }
                run = self.dispatch(peer, req, inv + step)
                self.assertEqual(self.wait_done(peer, run)["sequence"], sequence)
                self.assertEqual(
                    peer.call("result", run_id=run, worker=1)["report"], "okay"
                )
                peer.call("decide", run_id=run, action="accepted")
                peer.call("preview", **req, error=True)
                inputs = [{"run_id": run, "worker": 1, "source": "report"}]

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_dynamic_stale_comparison_before_a_winner(self):
        peer, base = self.replica(None)
        doc = json.loads(self.file.read_text())
        doc["routes"]["team"]["participants"][2]["model"] = "arbiter"
        node = {"routes": ["team"], "outcome": "code", "acceptance": "tests"}
        steps = [
            dict(node, id="spec", phase="investigate", lead=True),
            dict(
                node, id="write", phase="implement", host_paths=True, requires=["spec"]
            ),
        ]
        doc["workflows"] = {
            "build": {"key": "a" * 32, "graph": {"kind": "workflow", "nodes": steps}},
            "review": {
                "key": "b" * 32,
                "graph": {
                    "kind": "workflow",
                    "nodes": [dict(node, id="compare", phase="review")],
                },
            },
            "release": {
                "key": "c" * 32,
                "graph": {"kind": "multi", "workflows": ["build", "review"]},
            },
        }
        self.file.write_text(json.dumps(doc))
        inv = peer.call("open", command_id="release", goal="test", lead_model="other")[
            "invocation_id"
        ]
        build = self.workflow_call(peer, inv, "build")
        spec = dict(build, phase="investigate", step="spec", lead=True)
        plan = self.dispatch(peer, spec, "spec")
        peer.call("decide", run_id=plan, action="accepted")
        implement = dict(
            build,
            phase="implement",
            step="write",
            files=["file"],
            competing=True,
            assignments=[dict(x, paths=["file"]) for x in base["assignments"][:2]],
        )
        patches = self.dispatch(peer, implement, "variants")
        self.wait_done(peer, patches)
        call = self.workflow_call(peer, inv, "review")
        review = dict(
            call,
            phase="review",
            step="compare",
            compare=True,
            inputs=[
                {"run_id": patches, "worker": i, "source": "patch"} for i in [1, 2]
            ],
            assignments=base["assignments"][2:],
        )
        comparison = self.dispatch(peer, review, "compare")
        self.wait_done(peer, comparison)
        peer.call("decide", run_id=comparison, action="accepted")
        cached = peer.call("preview", **review)
        replacement = self.dispatch(peer, spec, "new-spec")
        peer.call("decide", run_id=replacement, action="accepted")
        calls = peer.call("workflow", invocation_id=inv)["workflow_calls"]
        self.assertEqual(calls[1]["accepted"], {})
        self.assertEqual(calls[1]["runs"][0]["run_id"], comparison)
        self.assertFalse(calls[1]["runs"][0]["current_batch"])
        peer.call(
            "start",
            invocation_id=inv,
            preview_id=cached["preview_id"],
            request_id="stale-comparison",
            error=True,
        )
        peer.call("preview", **review, error=True)
        peer.call("decide", run_id=patches, action="rejected")

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_compare_before_integration_and_persist_winner(self):
        peer, base = self.replica(None)
        doc = json.loads(self.file.read_text())
        rows = doc["routes"]["team"]["participants"]
        rows[2]["model"] = "arbiter"
        node = {"routes": ["team"], "outcome": "code", "acceptance": "tests"}
        steps = [
            dict(node, id="write", phase="implement", host_paths=True),
            dict(
                node, id="compare", phase="review", requires=["write"], reviews="write"
            ),
        ]
        doc["workflows"]["flow"] = {
            "key": "a" * 32,
            "graph": {"kind": "workflow", "nodes": steps},
        }
        self.file.write_text(json.dumps(doc))
        inv = peer.call("open", command_id="flow", goal="test", lead_model="other")[
            "invocation_id"
        ]
        req = dict(
            base,
            invocation_id=inv,
            workflow="flow",
            phase="implement",
            step="write",
            competing=True,
            assignments=[dict(x, paths=["file"]) for x in base["assignments"][:2]],
        )
        run = self.dispatch(peer, req, "variants")
        variants = self.wait_done(peer, run)
        material = [{"run_id": run, "worker": i, "source": "patch"} for i in [1, 2]]
        review = {
            "invocation_id": inv,
            "workflow": "flow",
            "step": "compare",
            "phase": "review",
            "compare": True,
            "inputs": material,
            "assignments": base["assignments"][2:],
        }
        peer.call("preview", **dict(review, inputs=material[:1] * 2), error=True)
        peer.call(
            "preview", **dict(review, assignments=base["assignments"][:1]), error=True
        )
        peer.call("preview", **dict(review, compare=False), error=True)
        compare = self.dispatch(peer, review, "compare")
        self.wait_done(peer, compare)
        peer.call("decide", run_id=compare, action="accepted")
        peer.call("decide", run_id=run, action="accepted", worker=2, error=True)
        (self.root / "file").write_text("after\n")
        peer.call("decide", run_id=run, action="accepted", worker=2)
        winner = self.cli("status", run)["winner"]
        self.assertEqual(winner["attempt_id"], variants["workers"][1]["attempt_id"])
        self.assertEqual(winner["participant_id"], rows[1]["id"])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_result_write_failure_is_local(self):
        peer, req = self.replica(1)
        req["assignments"] = req["assignments"][:2]
        req["assignments"][0]["goal"] = "local test wait"
        run = self.dispatch(peer, req, "persist")
        first = Path(self.env["XDG_STATE_HOME"]) / "agent-routes/v2" / run / "1"
        (first / "result.json").mkdir(parents=True)
        done = self.wait_done(peer, run)
        self.assertEqual([w["state"] for w in done["workers"]], ["failed", "completed"])
        self.assertEqual(peer.call("result", run_id=run, worker=2)["report"], "okay")

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_project_review_and_historical_graph(self):
        self.cli("init")
        doc = json.loads(self.file.read_bytes())
        node = {"id": "check", "phase": "review", "routes": ["team"],
                "project_with_diff": True, "outcome": "Inspect", "acceptance": "Report"}
        graph = {"kind": "workflow", "nodes": [node, dict(node, id="finish", requires=["check"])]}
        self.assertIn("error", self.panel("check", graph=dict(graph, nodes=[dict(node, reads=["file"])])))
        doc["workflows"]["audit"] = {"name": "Audit", "key": "a" * 32, "graph": graph,
                                      "layout": {"check": [-50, 30], "finish": [-50, 150]}}
        self.file.write_text(json.dumps(doc))
        def git(*args):
            subprocess.check_call(["git", "-c", "user.name=Test", "-c", "user.email=t@example.test",
                                   "-c", "commit.gpgSign=false", *args], env=self.env, cwd=self.root)
        git("init", "--quiet", "--template=")
        (self.root / "unchanged").write_text("context\n")
        (self.root / "deleted").write_text("removed\n")
        git("add", "file", "unchanged", "deleted")
        git("commit", "--quiet", "-m", "baseline")
        (self.root / "file").write_text("modified\n")
        (self.root / "deleted").unlink()
        (self.root / "new").write_text("created\n")
        fake = Path(self.env["HOME"]) / "codex"
        fake.write_text(fake.read_text().replace("set -eu", r"""set -eu
[[ "$(<unchanged)" == context && "$(<file)" == modified && "$(<new)" == created ]]
[[ ! -e .git && ! -e .env && ! -e deleted && ! -e ../private ]]
delta=$(<.agent-routes.diff)
[[ "$delta" == *"+modified"* && "$delta" == *"-removed"* && "$delta" == *"+created"* ]]
[[ "$delta" != *"SECRET"* && "$delta" != *"unchanged"* ]]
if echo changed >file 2>/dev/null; then exit 7; fi"""))
        peer = Peer(self)
        inv = peer.call("open", command_id="audit", lead_model="other", goal="test")
        req = {"invocation_id": inv["invocation_id"], "phase": "review", "workflow": "audit", "step": "check",
               "assignments": [{"participant_id": doc["routes"]["team"]["participants"][0]["id"], "goal": "local test"}]}
        for partial in ({"diff": True}, {"full_snapshot": True}, {"files": ["file"]}):
            peer.call("preview", **req, **partial, error=True)
        req.update(full_snapshot=True, diff=True)
        preview = peer.call("preview", **req)
        self.assertEqual(preview["snapshot"]["files"], 3)
        self.assertGreater(preview["snapshot"]["diff_bytes"], 0)
        self.assertIs(preview["snapshot"]["filtered"], True)
        self.assertIn("filtered", preview["snapshot_notice"].lower())
        self.assertNotIn("+modified", json.dumps(preview))
        run = self.dispatch(peer, req, "all")
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed", peer.call("events", run_id=run))
        del doc["workflows"]["audit"]
        self.file.write_text(json.dumps(doc))
        saved = self.panel("activity")["value"][0]["workflow_graph"]
        self.assertEqual(saved["layout"]["check"], [-50, 30])
        self.assertEqual(saved["graph"]["nodes"][1]["requires"], ["check"])
        self.assertEqual(set(saved["graph"]["nodes"][0]), {"id", "phase", "requires"})

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_subtree_and_consent(self):
        a, req = self.replica()
        (self.root / "link").symlink_to(self.root.parent / "private")
        for bad in ["../private", "link", ".env"]:
            a.call("preview", **dict(req, files=[bad]), error=True)
        self.assertEqual(
            a.call("preview", **dict(req, files=[], full_snapshot=True))["snapshot"][
                "files"
            ],
            1,
        )
        client = Peer(self, True)
        inv = client.call("open", command_id="team", goal="test", lead_model="other")[
            "invocation_id"
        ]
        args = {
            "invocation_id": inv,
            "folder": str(self.root.parent),
            "purpose": "additional folder",
        }
        external = self.root.parent / "file"
        external.write_text("external\n")
        req.update(invocation_id=inv, phase="implement", files=["file"])
        req["assignments"] = [dict(req["assignments"][0], paths=["file"])]
        for patch in (False, True):
            scope = client.call("authorize", **args, patch=patch)["scope_id"]
            prompt = client.prompts[-1]
            for label in [
                args["folder"],
                args["purpose"],
                "separate patch" if patch else "read only",
            ]:
                self.assertIn(label, prompt)
            plan = client.call("preview", scope_id=scope, **req, error=not patch)
            if patch:
                run = client.call(
                    "start",
                    invocation_id=inv,
                    preview_id=plan["preview_id"],
                    request_id="external",
                )["run_id"]
                self.wait_done(client, run)
                result = client.call("result", run_id=run, worker=1)
                self.assertIn("-external", result["patch"])
                self.assertIn("+after", result["patch"])
                self.assertEqual(external.read_text(), "external\n")
                self.assertEqual((self.root / "file").read_text(), "before\n")
            a.call(
                "preview",
                **dict(
                    req,
                    invocation_id=a.call(
                        "open", command_id="team", goal="test", lead_model="other"
                    )["invocation_id"],
                ),
                scope_id=scope,
                error=True,
            )

    @unittest.skipUnless(
        os.uname().sysname == "Darwin" and os.getenv("AR_ISOLATION_TEST"),
        "requires Darwin sandbox-exec",
    )
    def test_darwin_snapshot_tools_inside_worker(self):
        import shlex

        fake = Path(self.env["HOME"]) / "codex"
        script = r"""#!/bin/bash
set -eu
read -r -d '' task || true
[[ "$*" == *"--disable shell_tool"* && "$*" == *"mcp_servers.snapshot="* ]]
paths='[]'
if [[ "$task" == *implement* ]]; then
    [[ "$*" == *"write_file"* ]]
    paths='["file"]'
else
    [[ "$*" != *"write_file"* ]]
fi
{
    echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"offline","version":"1"}}}'
    for i in {1..100}; do
        [[ -s "$HOME/replies" ]] && break
        /bin/sleep 0.05
    done
    echo '{"jsonrpc":"2.0","method":"notifications/initialized"}'
    echo '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"read_file","arguments":{"path":"file","offset":null}}}'
    echo '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"read_file","arguments":{"path":"../private"}}}'
    echo '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"write_file","arguments":{"path":"other","content":"bad"}}}'
    for i in {1..100}; do
        [[ $(/usr/bin/grep -c '"jsonrpc"' "$HOME/replies") == 4 ]] && break
        /bin/sleep 0.05
    done
    echo '{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"write_file","arguments":{"path":"file","content":"after"}}}'
    for i in {1..100}; do
        [[ $(/usr/bin/grep -c '"jsonrpc"' "$HOME/replies") == 5 ]] && break
        /bin/sleep 0.05
    done
} | SNAPSHOT_BIN _files "$paths" > "$HOME/replies"
[[ "$(<"$HOME/replies")" == *before* ]]
count=$(/usr/bin/grep -c '"isError":true' "$HOME/replies")
if [[ "$paths" == '[]' ]]; then
    [[ "$count" == 3 && "$(<file)" == before ]]
else
    [[ "$count" == 2 && "$(<file)" == after && ! -e other ]]
fi
echo '{"type":"item.completed","item":{"type":"agent_message","text":"snapshot checked"}}'
"""
        fake.write_text(script.replace("SNAPSHOT_BIN", shlex.quote(str(BIN))))
        peer, req = self.replica(None)
        req["assignments"] = req["assignments"][:1]
        for phase in ["investigate", "implement"]:
            req["phase"] = phase
            if phase == "implement":
                req["assignments"][0]["paths"] = ["file"]
            run = self.dispatch(peer, req, phase)
            self.assertEqual(
                self.wait_done(peer, run)["workers"][0]["state"], "completed"
            )
            self.assertEqual(
                peer.call("result", run_id=run, worker=1)["report"], "snapshot checked"
            )
        self.assertEqual((self.root / "file").read_text(), "before\n")

    @unittest.skipUnless(
        os.uname().sysname == "Darwin" and os.getenv("AR_ISOLATION_TEST"),
        "requires Darwin sandbox-exec",
    )
    def test_darwin_worker_boundary_and_descendants(self):
        home = Path(self.env["HOME"])
        binaries = home / "test clients"
        binaries.mkdir()
        self.env["PATH"] = str(binaries) + ":" + self.env["PATH"]
        state = home / "test state"
        self.env["XDG_STATE_HOME"] = str(state)
        fake = binaries / "codex"
        fake.write_text(
            r"""#!/bin/bash
set -eu
read -r -d '' task || true
if (: > "$HOME/.codex/auth.json") 2>/dev/null; then exit 43; fi
if (exec 3</dev/zero) 2>/dev/null; then exit 44; fi
if [[ -f /private/var/run/resolv.conf ]]; then /bin/cat /etc/resolv.conf >/dev/null; fi
outside="${0%/*}/../code/private"
for file in "$outside" "/System/Volumes/Data$outside"; do
    [[ ! -e "$file" ]]
    if /bin/cat "$file" >/dev/null; then exit 41; fi
    if echo unexpected >>"$file"; then exit 42; fi
done
[[ "$(<file)" == "before" ]]
/bin/sleep 20 &
printf '%s %s\n' "$PPID" "$!" > ready
while [[ -f ready ]]; do /bin/sleep 0.05; done
echo '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}'
"""
        )
        fake.chmod(0o700)
        for cancel in (True, False):
            a, req = self.replica()
            req.update(
                phase="implement",
                assignments=[dict(req["assignments"][0], paths=["file"])],
            )
            plan = a.call("preview", **req)
            run = a.call(
                "start",
                invocation_id=req["invocation_id"],
                preview_id=plan["preview_id"],
                request_id="darwin",
            )["run_id"]
            job = state / "agent-routes/v2" / run / "1"
            try:
                for _ in range(100):
                    ready = next(job.glob("stage-*/workspace/ready"), None)
                    if ready and ready.stat().st_size:
                        break
                    time.sleep(0.05)
                else:
                    self.fail(a.call("events", run_id=run))
                guard, child = map(int, ready.read_text().split())
                self.assertEqual(os.getpgid(child), guard)
                if cancel:
                    a.call("cancel", run_id=run, worker=1)
                else:
                    # The background child still owns a copy of the output pipe.
                    ready.unlink()
                doc = self.wait_done(a, run)
            finally:
                if not a.call("status", run_id=run)["finished"]:
                    a.call("cancel", run_id=run)
                    self.wait_done(a, run)
            self.assertEqual(
                doc["workers"][0]["state"], "cancelled" if cancel else "completed"
            )
            for _ in range(60):
                try:
                    os.killpg(guard, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)
            else:
                self.fail("worker process group still alive")
            self.assertEqual((self.root.parent / "private").read_text(), "PRIVATE")

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_codex_ignores_blank_messages_but_requires_a_report(self):
        peer, req = self.replica()
        req["assignments"] = req["assignments"][:1]
        fake = Path(self.env["HOME"]) / "codex"
        shell = fake.read_text().splitlines()[0] + "\nread -r -d '' task || true\n"
        for key, messages, expected in [
            ("empty", ["", "earlier", "final", ""], "final"),
            ("spaces", ["answer", " \n"], "answer"),
            ("missing", ["", "\t"], None),
        ]:
            with self.subTest(key=key):
                frames = [
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message", "text": s},
                    }
                    for s in messages
                ]
                fake.write_text(
                    shell
                    + "".join(
                        f"printf '%s\\n' '{json.dumps(frame)}'\n" for frame in frames
                    )
                )
                run = self.dispatch(peer, req, key)
                status = self.wait_done(peer, run)["workers"][0]["state"]
                if expected is None:
                    self.assertEqual(status, "failed")
                else:
                    self.assertEqual(status, "completed")
                    self.assertEqual(
                        peer.call("result", run_id=run, worker=1)["report"], expected
                    )

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_relay_model_ids(self):
        import socket

        self.cli("init")
        home = Path(self.env["HOME"])
        fake = home / "opencode"
        fake.write_text(
            "#!"
            + (
                "/bin/bash"
                if os.uname().sysname == "Darwin"
                else str(Path(shutil.which("bash")).resolve())
            )
            + r"""
set -eu
read -r -d '' task || true
[[ "$task" == *"relay stdin marker"* ]]
config="$HOME/.config/opencode/opencode.json"
if (: > "$config") 2>/dev/null; then exit 42; fi
if [[ "$OSTYPE" == linux* ]]; then
    [[ -S /model.sock && ! -e "$HOME/.codex/auth.json" ]]
    [[ ! -e /etc/ssl/certs && ! -e /etc/static/ssl/certs ]]
    command -v mv >/dev/null
    for parent in "$HOME/.config/opencode" "$HOME/.config"; do
        if mv "$parent" "$HOME/moved" 2>/dev/null; then exit 42; fi
        : > "$parent/cache"
    done
    # Only read the three unescaped string fields from the controlled fixture.
    get() { sed -nE 's/.*"'"${1##*.}"'"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/p' "$config"; }
else
    get() { /usr/bin/plutil -extract "$1" raw -o - "$config"; }
fi
[[ "$3" == "-m" && "$4" == "$(get model)" && "$4" == route/* ]]
base=$(get providers.route.settings.baseURL)
key=$(get providers.route.settings.apiKey)
[[ "$base" == http://127.0.0.1:*/v1 && -n "$key" && "$key" != synthetic ]]
for model in "wrong" "${4#route/}"; do
    body="{\"model\":\"$model\"}"
    if [[ "$OSTYPE" == linux* ]]; then
        [[ "$base" == http://127.0.0.1:5147/v1 ]]
        reply=$(printf 'POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer %s\r\nContent-Length: %d\r\n\r\n%s' \
            "$key" "${#body}" "$body" | socat -t 3 -T 3 - TCP4:127.0.0.1:5147)
    else
        reply=$(/usr/bin/curl -qs --max-time 3 --noproxy '*' -H "Authorization: Bearer $key" \
            -d "$body" "$base/chat/completions")
    fi
    if [[ "$model" == wrong ]]; then
        [[ "$reply" == *'"code":400'* ]]
    else
        [[ "$reply" == *'"code":502'* ]]
    fi
done
echo '{"type":"text","part":{"text":"Reading"}}'
echo '{"type":"step_finish","part":{"tokens":{"input":3,"output":2,"cache":{"read":1}}}}'
echo '{"type":"tool_use","part":{"tool":"read"}}'
echo '{"type":"text","part":{"text":""}}'
echo '{"type":"step_finish","part":{"tokens":{"input":4,"cache":{"read":2,"write":1}}}}'
echo '{"type":"step_finish","part":{}}'
printf '%s\n' '{"type":"text","part":{"text":"[{\"severity\":\"low\",\"path\":\"file\",\"line\":1,\"risk\":\"'"$model"'\",\"evidence\":\"test\",\"reproduction\":\"test\"}]"}}'
"""
        )
        fake.chmod(0o700)
        self.env["ZAI_API_KEY"] = "synthetic"
        config = home / "opencode.json"
        office = {
            "package": "@opencode/ai/providers/openai-compatible",
            "models": {"vendor/model": {}},
            "settings": {"baseURL": "https://office.invalid/v1", "apiKey": "synthetic"},
        }
        config.write_text(json.dumps({"providers": {"office": office}}))
        self.env["OPENCODE_CONFIG"] = str(config)
        peer = Peer(self)
        for kind, model, host in [
            ("opencode", "office/vendor/model", "office.invalid"),
            ("zai", "zai-coding-plan/glm-test", "api.z.ai"),
        ]:
            # Stop at the HTTPS CONNECT handshake. No connection leaves loopback.
            with self.subTest(kind=kind), socket.socket() as proxy:
                proxy.bind(("127.0.0.1", 0))
                proxy.listen()
                proxy.settimeout(5)
                doc = json.loads(self.file.read_text())
                doc["targets"]["test"].update(
                    kind=kind, proxy=f"http://127.0.0.1:{proxy.getsockname()[1]}"
                )
                doc["routes"]["team"]["participants"][0].update(
                    model=model, effort="default", phase_effort={}
                )
                self.file.write_text(json.dumps(doc))
                inv = peer.call(
                    "open", command_id="team", lead_model="other", goal="test"
                )
                plan = peer.call(
                    "preview",
                    invocation_id=inv["invocation_id"],
                    phase="review",
                    assignments=[
                        {
                            "participant_id": inv["participants"][0]["id"],
                            "goal": "relay stdin marker",
                        }
                    ],
                )
                self.assertEqual(plan["workers"][0]["recipient"]["model"], model)
                run = peer.call(
                    "start",
                    invocation_id=inv["invocation_id"],
                    preview_id=plan["preview_id"],
                    request_id=kind,
                )["run_id"]
                conn, _ = proxy.accept()
                with conn:
                    conn.settimeout(2)
                    with conn.makefile("rb") as stream:
                        self.assertEqual(
                            stream.readline(),
                            f"CONNECT {host}:443 HTTP/1.1\r\n".encode(),
                        )
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                self.assertEqual(
                    self.wait_done(peer, run)["workers"][0]["state"], "completed"
                )
                result = peer.call("result", run_id=run, worker=1)
                self.assertTrue(result["structured"])
                self.assertTrue(result["report"].startswith("["))
                self.assertEqual(
                    result["usage"],
                    {"input": 7, "output": 2, "cache": {"read": 3, "write": 1}},
                )
                self.assertEqual(result["findings"][0]["risk"], model.split("/", 1)[1])
                proxy.setblocking(False)
                with self.assertRaises(BlockingIOError):
                    proxy.accept()
        usage = self.cli("analytics")["usage"]
        self.assertEqual((usage["input"], usage["output"]), (14, 4))
        self.assertEqual(usage["cache"], {"read": 6, "write": 2})

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_review_inputs_and_delegated_fix(self):
        peer, req = self.replica(None)
        req.update(phase="review", assignments=req["assignments"][:2])
        run = self.dispatch(peer, req, "inspect")
        self.wait_done(peer, run)
        self.assertEqual(peer.call("result", run_id=run, worker=1)["report"], "okay")
        material = [{"run_id": run, "worker": 1, "source": "report"}]
        peer.call("preview", **req, inputs=material, error=True)
        fake = Path(self.env["HOME"]) / "codex"
        fake.write_text(
            fake.read_text().replace(
                'if [[ "$task" == *implement*',
                '[[ "$task" == *\'"content":"okay"\'* ]] || exit 3\nif [[ "$task" == *implement*',
            )
        )
        req.update(
            phase="implement",
            inputs=material,
            assignments=[dict(req["assignments"][0], paths=["file"])],
        )
        fix = self.dispatch(peer, req, "fix")
        self.assertEqual(self.wait_done(peer, fix)["workers"][0]["state"], "completed")
        self.assertIn("+after", peer.call("result", run_id=fix, worker=1)["patch"])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_disjoint_edits_and_changing_limit(self):
        peer, req = self.replica(None)
        (self.root / "second").write_text("before\n")
        fake = Path(self.env["HOME"]) / "codex"
        fake.write_text(
            fake.read_text()
            .replace(">file;", '>"$destination";')
            .replace(
                'if [[ "$task" == *"local test wait"* ]]; then',
                'destination=file\nif [[ "$task" == *second* ]]; then destination=second; fi\n'
                'if [[ "$task" == *"local test wait"* ]]; then echo started >"$destination";',
            )
        )
        req.update(
            phase="implement",
            files=["file", "second"],
            assignments=[
                dict(a, goal="local test wait", paths=[path])
                for a, path in zip(req["assignments"][:2], ["file", "second"])
            ],
        )
        plan = peer.call("preview", **req)
        self.assertEqual(plan["workers"][0]["limits"], {})
        run = self.dispatch(peer, req, "both")
        # A claimed slot may still be revalidating its recipient. Wait until both
        # isolated clients have actually started before changing the catalog.
        storage = Path(self.env["XDG_STATE_HOME"]) / "agent-routes/v2" / run
        for _ in range(200):
            started = [
                p
                for p in storage.glob("*/stage-*/workspace/*")
                if p.read_bytes() == b"started\n"
            ]
            if len(started) == 2:
                break
            time.sleep(0.02)
        self.assertEqual(sorted(p.name for p in started), ["file", "second"])
        doc = json.loads(self.file.read_text())
        doc["routes"]["team"]["limit"] = 1
        self.file.write_text(json.dumps(doc))
        req.update(
            phase="investigate",
            assignments=[
                {
                    "participant_id": req["assignments"][0]["participant_id"],
                    "goal": "local test",
                }
            ],
        )
        later = self.dispatch(peer, req, "later")
        self.assertEqual(
            peer.call("status", run_id=later)["workers"][0]["state"], "queued"
        )
        self.assertEqual(
            [w["state"] for w in self.wait_done(peer, run)["workers"]],
            ["completed", "completed"],
        )
        self.assertEqual(
            self.wait_done(peer, later)["workers"][0]["state"], "completed"
        )

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_retry_slots(self):
        a, req = self.replica()
        req["assignments"][0]["goal"] = "local test wait"
        inv = req["invocation_id"]
        plan = a.call("preview", **req)
        run = a.call(
            "start",
            invocation_id=inv,
            preview_id=plan["preview_id"],
            recipient_labels=plan["recipient_labels"],
            request_id="start",
        )["run_id"]
        for n in [2, 3]:
            a.call("cancel", run_id=run, worker=n)
        first = self.wait_done(a, run)
        self.assertEqual(
            [r["state"] for r in first["workers"]],
            ["completed", "cancelled", "cancelled"],
        )
        for n in [2, 3]:
            ticket = a.call("retry_preview", run_id=run, worker=n)
            self.assertEqual(ticket["recipient_labels"], [plan["recipient_labels"][n - 1]])
            a.call(
                "retry", invocation_id=inv, preview_id=ticket["preview_id"], request_id=f"retry-{n}",
                recipient_labels=plan["recipient_labels"], error=True,
            )
            retry = a.call(
                "retry",
                invocation_id=inv,
                preview_id=ticket["preview_id"],
                recipient_labels=ticket["recipient_labels"],
                request_id=f"retry-{n}",
            )["run_id"]
            worker = self.wait_done(a, retry)["workers"][0]
            self.assertEqual(
                worker["participant_id"], first["workers"][n - 1]["participant_id"]
            )
            self.assertNotEqual(
                worker["attempt_id"], first["workers"][n - 1]["attempt_id"]
            )
            a.call("decide", run_id=retry, action="accepted", error=n == 2)
        self.assertEqual(a.call("status", run_id=run)["workers"], first["workers"])
        # A retry is a new attempt of the same original selection. Accepting
        # the completed set once must close all its sibling decision handles.
        a.call("decide", run_id=run, action="accepted", error=True)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_competing_retry_has_one_winner(self):
        peer, req = self.replica(1)
        req.update(
            phase="implement",
            competing=True,
            assignments=[
                dict(x, goal="local test wait", paths=["file"])
                for x in req["assignments"][:2]
            ],
        )
        run = self.dispatch(peer, req, "alternatives")
        peer.call("cancel", run_id=run, worker=2)
        self.assertEqual(self.wait_done(peer, run)["workers"][1]["state"], "cancelled")
        retry = peer.call("retry_preview", run_id=run, worker=2)
        child = peer.call(
            "retry",
            invocation_id=req["invocation_id"],
            preview_id=retry["preview_id"],
            request_id="retry",
        )["run_id"]
        row = self.wait_done(peer, child)["workers"][0]
        self.assertEqual(row["state"], "completed")
        (self.root / "file").write_text("after\n")
        peer.call("decide", run_id=child, action="accepted", worker=1)
        peer.call("decide", run_id=run, action="accepted", worker=1, error=True)
        self.assertEqual(
            self.cli("status", run)["winner"]["attempt_id"], row["attempt_id"]
        )

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_stale_and_competing(self):
        a, req = self.replica(None)
        inv = req["invocation_id"]
        req.update(
            phase="implement",
            assignments=[dict(x, paths=["file"]) for x in req["assignments"][:2]],
        )
        a.call("preview", **req, error=True)
        req["competing"] = True
        ticket = a.call("preview", **req)
        doc = json.loads(self.file.read_text())
        doc["routes"]["team"]["participants"][0]["model"] = "other-choice"
        self.file.write_text(json.dumps(doc))
        a.call(
            "start",
            invocation_id=inv,
            preview_id=ticket["preview_id"],
            request_id="test",
            error=True,
        )
        ticket = a.call("preview", **req)
        run = a.call(
            "start",
            invocation_id=inv,
            preview_id=ticket["preview_id"],
            request_id="test",
        )["run_id"]
        self.wait_done(a, run)
        for n in (1, 2):
            self.assertIn("+after", a.call("result", run_id=run, worker=n)["patch"])
        self.assertEqual((self.root / "file").read_text(), "before\n")
        a.call("decide", run_id=run, action="accepted", error=True)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_live_route_and_joint_steps(self):
        self.cli("init")
        data = json.loads(self.file.read_text())
        route = data["routes"]["team"]
        direct = dict(
            route["participants"][0],
            id="b" * 32,
            model=None,
            effort=None,
            phase_effort={},
        )
        node = {"phase": "investigate", "outcome": "Inspect", "acceptance": "Report"}
        steps = [
            dict(node, id="plan", lead=True),
            dict(node, id="left", routes=["team"], requires=["plan"]),
            dict(node, id="right", participants=[direct], requires=["plan"]),
            dict(node, id="join", lead=True, requires=["left", "right"]),
        ]
        data["workflows"] = {
            "flow": {
                "name": "Flow",
                "key": "e" * 32,
                "graph": {"kind": "workflow", "nodes": steps},
            }
        }
        self.file.write_text(json.dumps(data))
        a = Peer(self)
        session = a.call("open", command_id="flow", goal="Inspect", lead_model="other")
        inv = session["invocation_id"]
        args = {"invocation_id": inv, "workflow": "flow", "phase": "investigate"}

        def start(plan, key):
            return a.call(
                "start",
                invocation_id=inv,
                preview_id=plan["preview_id"],
                request_id=key,
            )["run_id"]

        first = start(a.call("preview", step="plan", lead=True, **args), "plan")
        a.call("decide", run_id=first, action="accepted", report="neutral material")
        self.assertEqual(
            a.call("result", run_id=first, worker=1)["report"], "neutral material"
        )
        left = dict(
            args,
            step="left",
            files=["file"],
            assignments=[
                {
                    "participant_id": route["participants"][0]["id"],
                    "goal": "local test wait",
                }
            ],
        )
        old = a.call("preview", **left)
        route["participants"][0]["model"] = "new-worker"
        self.file.write_text(json.dumps(data))
        a.call(
            "start",
            invocation_id=inv,
            preview_id=old["preview_id"],
            request_id="left",
            error=True,
        )
        left_plan = a.call("preview", **left)
        self.assertEqual(left_plan["workers"][0]["recipient"]["model"], "new-worker")
        right = dict(
            args,
            step="right",
            files=["file"],
            inputs=[{"run_id": first, "worker": 1, "source": "report"}],
            assignments=[
                {
                    "participant_id": direct["id"],
                    "goal": "local test wait",
                    "model": "new-worker",
                    "effort": "high",
                }
            ],
        )
        right_plan = a.call("preview", **right)
        jobs = [start(left_plan, "left"), start(right_plan, "right")]
        for _ in range(60):
            states = [a.call("status", run_id=k)["workers"][0]["state"] for k in jobs]
            if states == ["running", "running"]:
                break
            time.sleep(0.02)
        self.assertEqual(states, ["running", "running"])
        a.call("preview", step="join", lead=True, error=True, **args)
        for k in jobs:
            self.wait_done(a, k)
            a.call("decide", run_id=k, action="accepted")
        a.call("preview", step="join", lead=True, **args)

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_review_visibility_and_disconnect(self):
        a, req = self.replica(1)
        req.update(phase="review", assignments=req["assignments"][:2])
        req["assignments"][1]["goal"] = "local test wait"
        ticket = a.call("preview", **req)
        run = a.call(
            "start",
            invocation_id=req["invocation_id"],
            preview_id=ticket["preview_id"],
            request_id="review",
        )["run_id"]
        for _ in range(100):
            doc = a.call("status", run_id=run)
            states = [w["state"] for w in doc["workers"]]
            self.assertLessEqual(states.count("running"), 1)
            if states[0] == "completed":
                break
            time.sleep(0.02)
        self.assertFalse(doc["finished"])
        a.call("result", run_id=run, worker=1, error=True)
        a.p.stdin.close()
        a.p.wait(timeout=3)
        b = Peer(self)
        b.call("status", run_id=run, error=True)
        for _ in range(100):
            doc = self.cli("status", run)
            if doc["finished"]:
                break
            time.sleep(0.04)
        self.assertEqual(
            [w["state"] for w in doc["workers"]], ["completed", "completed"]
        )
        self.assertFalse(
            self.panel("inspect", run_id=run, worker=1)["value"]["structured"]
        )

    def test_lead_takeover_declined(self):
        self.cli("init")
        for allow in (False, True):
            a = Peer(self, allow)
            inv = a.call(
                "open", command_id="team", goal="test", lead_model="offline-test"
            )["invocation_id"]
            args = {"invocation_id": inv, "phase": "investigate"}
            a.call(
                "authorize", **args, purpose="no eligible replacement", error=not allow
            )
            a.call("preview", **args, lead=True, error=not allow)
            self.assertIn("$team", a.prompts[0])
            self.assertIn("investigate", a.prompts[0])
            self.assertEqual(a.call("status")["runs"], [])
            if allow:
                self.dispatch(a, dict(args, lead=True), "approved")
                a.call("preview", **args, lead=True, error=True)
                self.assertEqual(len(a.prompts), 1)

    def fake_opencode_profile(self):
        home = Path(self.env["HOME"])
        config = home / ".config/opencode/opencode.jsonc"
        config.parent.mkdir()
        config.write_text("""{
          // Synthetic local integration
          "providers":{"office":{"package":"@opencode/ai/providers/openai-compatible",
            "models":{"demo":{}}, "settings":{"baseURL":"https://office.invalid/v1"},}},
        }""")
        store = home / ".local/share/opencode"
        store.mkdir(parents=True, exist_ok=True)
        (store / "auth.json").write_text(
            '{"office":{"type":"api","key":"synthetic-old"}}'
        )
        (store / "opencode.db").touch()
        fake = home / "opencode"
        shebang = (home / "codex").read_text().splitlines()[0]
        script = (
            shebang
            + """\n[[ "$*" == "auth export office --standalone" ]] || exit 1
: >"$HOME/account-checked"
echo '[{"integrationID":"office","active":true,"value":{"type":"key","key":"synthetic-active"}}]'
"""
        )
        fake.write_text(script)
        return fake

    def test_active_opencode_profile(self):
        self.cli("init")
        fake = self.fake_opencode_profile()
        args = {
            "connection": {"kind": "opencode"},
            "model": "office/demo",
            "effort": "default",
        }
        self.assertIn("error", self.panel("test_connection", **args))
        fake.chmod(0o700)
        good = self.panel("test_connection", **args)
        self.assertNotIn("synthetic", json.dumps(good))
        self.assertEqual(good["value"]["provider"], "office.invalid")
        fake.write_text(fake.read_text().replace("true", "false"))
        self.assertIn("error", self.panel("test_connection", **args))

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_antigravity_live_progress_and_textless_edits(self):
        self.cli("init")
        doc = json.loads(self.file.read_bytes())
        doc["targets"]["test"] = {"kind": "agy", "name": "Antigravity"}
        self.file.write_text(json.dumps(doc))
        self.env["GEMINI_API_KEY"] = "synthetic"
        home = Path(self.env["HOME"])
        fake = home / "agy"
        sleep = "/bin/sleep" if os.uname().sysname == "Darwin" else str(
            Path(shutil.which("sleep")).resolve().with_name("sleep")
        )
        script = (home / "codex").read_text().splitlines()[0] + r"""
set -eu
if [[ "$1" == login ]]; then echo 'Signed in as test@example.test'; exit 0; fi
read -r request
[[ "$request" == *initialize* ]]
echo '{"id":1,"result":{}}'
read -r request
[[ "$request" == *session/new* ]]
echo '{"id":2,"result":{"sessionId":"live","configOptions":[{"id":"model","category":"model","currentValue":"offline-test"},{"id":"effort","category":"thought_level","currentValue":"high"},{"id":"mode","category":"mode","currentValue":"accept-edits"}]}}'
read -r request
[[ "$request" == *session/prompt* && "$request" == *"local test"* ]]
[[ "$request" == *"Use only built-in file tools"* ]] || exit 11
echo '{"method":"session/update","params":{"sessionId":"live","update":{"sessionUpdate":"agent_thought_chunk","content":{"text":"PRIVATE"}}}}'
echo '{"method":"session/update","params":{"sessionId":"live","update":{"sessionUpdate":"tool_call","kind":"edit","toolCallId":"PRIVATE","title":"PRIVATE"}}}'
echo '{"method":"session/update","params":{"sessionId":"live","update":{"sessionUpdate":"usage_update","used":13,"size":128}}}'
echo '{"method":"session/update","params":{"sessionId":"unrelated","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"PRIVATE"}}}}'
if [[ "$request" == *"make patch"* ]]; then
    SLEEP 1.5
    echo after >file
elif [[ "$request" == *"out of scope"* ]]; then
    echo after >other
fi
echo '{"method":"session/update","params":{"sessionId":"live","update":{"sessionUpdate":"tool_call_update","toolCallId":"PRIVATE","status":"completed"}}}'
echo '{"id":3,"result":{"stopReason":"end_turn"}}'
""".replace("SLEEP", sleep)
        fake.write_text(script)
        fake.chmod(0o700)
        peer = Peer(self)

        def start(goal):
            inv = peer.call("open", command_id="team", goal="test", lead_model="other")
            return self.dispatch(peer, {
                "invocation_id": inv["invocation_id"], "phase": "implement", "files": ["file"],
                "assignments": [{"participant_id": inv["participants"][0]["id"],
                                 "goal": "local test " + goal, "paths": ["file"]}],
            }, "test" + goal.replace(" ", ""))

        run = start("make patch")
        for _ in range(80):
            row = self.panel("activity")["value"][0]
            worker = row["workers"][0]
            if worker.get("progress", {}).get("steps") or row["finished"]:
                break
            time.sleep(0.05)
        self.assertFalse(row["finished"], peer.call("events", run_id=run))
        self.assertEqual(worker["progress"]["steps"][0]["state"], "in_progress")
        bar = self.cli("bar", "--details")["workers"][0]
        self.assertEqual((bar["tool"], bar["used"]), ("edit", 13))
        events = peer.call("events", run_id=run)
        self.assertEqual(events["events"][-1]["data"]["progress"]["stage"], "tool")
        self.assertNotIn("PRIVATE", json.dumps([events, row, bar]))
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        result = peer.call("result", run_id=run, worker=1)
        self.assertTrue(result["report_missing"])
        self.assertIn("+after", result["patch"])
        self.assertEqual((self.root / "file").read_text(), "before\n")
        for goal in ("no edits", "out of scope"):
            run = start(goal)
            self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "failed")
            peer.call("result", run_id=run, worker=1, error=True)
            if goal == "no edits":
                events = peer.call("events", run_id=run)["events"]
                self.assertIn("neither a report nor file changes", events[-1]["data"]["message"])

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_antigravity_discovery_cache_and_explicit_refresh(self):
        self.cli("init")
        doc = json.loads(self.file.read_bytes())
        target = {"kind": "agy", "name": "Antigravity"}
        doc["targets"]["test"] = target
        self.file.write_text(json.dumps(doc))
        self.env["GEMINI_API_KEY"] = "synthetic"
        home = Path(self.env["HOME"])
        fake = home / "agy"
        script = (home / "codex").read_text().splitlines()[0] + r"""
set -eu
[[ "$1" == acp && "$AGY_CLI_DISABLE_AUTO_UPDATE" == true ]]
[[ ! -e file && ! -e .env && ! -e "$HOME/.codex/auth.json" ]]
read -r request
[[ "$request" == *initialize* ]]
echo '{"id":1,"result":{}}'
read -r request
[[ "$request" == *session/new* && "$request" == *'"mcpServers":[]'* ]]
echo '{"id":2,"result":{"sessionId":"cold","configOptions":[]}}'
read -r request
[[ "$request" == *session/new* ]]
echo '{"id":3,"result":{"sessionId":"ready","configOptions":[{"category":"model","options":[{"value":"first"}]}]}}'
"""
        fake.write_text(script)
        fake.chmod(0o700)
        self.assertEqual(self.panel("models", key="test")["value"]["models"], [])
        # A cold discovery must not hold up unrelated requests on the panel pipe.
        requests = [
            {"id": 1, "action": "models", "connection": target},
            *({"id": i, "action": "models", "key": "test"} for i in range(3, 15)),
            {"id": 2, "action": "load"},
        ]
        replies = subprocess.check_output(
            [BIN, "_panel"], cwd=self.root, env=self.env, text=True, timeout=16,
            input="".join(json.dumps({"version": 2, **r}) + "\n" for r in requests),
        ).splitlines()
        responses = {r["id"]: r for r in map(json.loads, replies)}
        self.assertEqual(len(replies), len(requests))
        self.assertEqual(set(responses), set(range(1, 15)))
        self.assertLess(list(responses).index(2), list(responses).index(1))
        self.assertIn("value", responses[2])
        self.assertEqual(responses[1]["value"]["models"], ["first"])
        fake.write_text(script.replace("first", "second"))
        self.assertEqual(self.panel("models", connection=target)["value"]["models"], ["first"])
        self.assertEqual(self.cli("models", "test")["models"], ["first"])
        fresh = self.panel("models", connection=target, refresh=True)["value"]
        self.assertEqual(fresh["models"], ["second"])
        fake.write_text(script.split("set -eu")[0] + "exit 1\n")
        offline = self.cli("models", "test", "--refresh")
        self.assertIn("warning", offline)
        self.assertEqual(offline["models"], ["second"])
        self.assertEqual(self.panel("models", key="test")["value"]["models"], ["second"])
        fake.unlink()
        # A system installation of agy must not stand in for the removed fixture.
        self.env["PATH"] = str(home)
        missing = self.panel("models", connection=target)["value"]
        self.assertFalse(missing["available"])
        self.assertEqual(missing["models"], ["second"])
        self.assertFalse(self.panel("models", connection=dict(target, profile="other"))["value"]["models"])
        self.assertEqual(self.cli("models", "test")["models"], ["second"])

    def test_codex_local_catalog_and_efforts(self):
        self.cli("init")
        local = Path(self.env["HOME"]) / "test-profile"
        local.mkdir()
        self.env["CODEX_HOME"] = str(local)
        (local / "models_cache.json").write_text(
            json.dumps(
                {
                    "models": [
                        {
                            "slug": "visible",
                            "supported_reasoning_levels": [{"effort": "low"}],
                        },
                        {
                            "slug": "secret",
                            "hidden": True,
                            "supported_reasoning_levels": [{"effort": "high"}],
                        },
                        {"slug": "old", "visibility": "hide"},
                    ]
                }
            )
        )
        (local / "auth.json").write_text('{"OPENAI_API_KEY":"synthetic"}')
        self.assertEqual(
            self.panel("models", key="test")["value"]["models"], ["visible"]
        )
        args = {"connection": {"kind": "codex"}, "model": "visible"}
        self.assertIn("error", self.panel("test_connection", effort="high", **args))
        good = self.panel("test_connection", effort="low", **args)
        self.assertEqual(good["value"]["funding"], "API")
        self.assertIn("error", self.panel("test_connection", **dict(args, model="secret"), effort="low"))
        request = self.access_request(command_id="team", models=["secret"])
        preview = self.panel("project_access_preview", **request)["value"]
        (entry,) = preview["entries"]
        self.assertEqual((entry["key"], entry["model"], entry["audience"]), ("test", "secret", "model"))
        (saved,) = self.panel("project_access_grant", token=preview["token"], **request)["value"]
        self.assertTrue(saved["id"])
        self.assertEqual(saved, dict(entry, id=saved["id"]))
        self.assertEqual(self.panel("project_access_list")["value"], [saved])

    def test_account_cache(self):
        self.cli("init")
        home = Path(self.env["HOME"])
        fake = home / "codex"
        fake.write_text(
            "#!"
            + (
                "/bin/bash"
                if os.uname().sysname == "Darwin"
                else str(Path(shutil.which("bash")).resolve())
            )
            + "\n"
            + """set -eu
[[ "$1" == app-server ]]
read -r request
echo '{"id":1,"result":{}}'
read -r notice
read -r request
[[ "$request" == *"account/rateLimits/read"* ]]
echo '{"id":2,"result":{"accountId":"synthetic","rateLimits":{"primary":{"usedPercent":35}}}}'
"""
        )
        self.assertEqual(self.cli("quota", "test")["state"], "unknown")
        info = self.cli("quota", "test", "--refresh")
        self.assertEqual(info["windows"][0]["remaining_percent"], 65)
        self.assertEqual(self.cli("quota", "test")["account_ref"], info["account_ref"])
        cache = next(
            (Path(self.env["XDG_STATE_HOME"]) / "agent-routes/quota-v2").glob("*.json")
        )
        for invalid in [[], "string", {"observed": -(2**63)}]:
            cache.write_text(json.dumps(invalid))
            self.assertEqual(self.cli("quota", "test")["state"], "unknown")
        (home / ".codex/auth.json").write_text(
            '{"tokens":{"account_id":"other","access_token":"synthetic"}}'
        )
        self.assertEqual(self.cli("quota", "test")["state"], "unknown")

    @unittest.skipUnless(os.getenv("AR_ISOLATION_TEST"), "requires usable OS sandbox")
    def test_hermes_profile(self):
        self.cli("init")
        home = Path(self.env["HOME"])
        fake = home / "hermes"
        fake.write_text(
            "#!"
            + (
                "/bin/bash"
                if os.uname().sysname == "Darwin"
                else str(Path(shutil.which("bash")).resolve())
            )
            + "\n"
            + r"""set -eu
dir="$HOME/.hermes/profiles/work"
[[ -f "$dir/skills/local.md" && ! -f "$dir/.env" && ! -f "$HOME/.codex/auth.json" ]]
[[ "$ROUTE_KEY" != "SYNTHETIC_SECRET" ]]
[[ -n "$ROUTE_KEY" && "$(<"$dir/config.yaml")" == *"\"api_key\": \"$ROUTE_KEY\""* ]]
if (: > "$dir/config.yaml") 2>/dev/null; then exit 42; fi
if [[ "$OSTYPE" == linux* ]]; then
    command -v mv >/dev/null
    for parent in "$dir" "$HOME/.hermes/profiles" "$HOME/.hermes"; do
        if mv "$parent" "$HOME/moved" 2>/dev/null; then exit 42; fi
        : > "$parent/cache"
    done
fi
read -r request
echo '{"id":1,"result":{"protocolVersion":1}}'
read -r request
echo '{"id":2,"result":{"sessionId":"demo","models":{"currentModelId":"custom:offline-test"}}}'
read -r request
[[ "$request" == *"session/prompt"* ]]
echo '{"method":"session/update","params":{"sessionId":"demo","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"local profile"}}}}'
echo '{"method":"session/update","params":{"sessionId":"demo","update":{"sessionUpdate":"usage_update","used":7,"size":128}}}'
echo '{"id":3,"result":{"stopReason":"end_turn"}}'
"""
        )
        fake.chmod(0o700)
        profile = home / ".hermes/profiles/lab"
        (profile / "skills").mkdir(parents=True)
        (profile / "skills/local.md").write_text("only for this worker")
        (profile / ".env").write_text("LAB_KEY=SYNTHETIC_SECRET")
        (profile / "config.yaml").write_text(
            json.dumps(
                {
                    "model": {"provider": "custom:lab", "default": "offline-test"},
                    "providers": {
                        "lab": {
                            "base_url": "https://example.invalid/v1",
                            "key_env": "LAB_KEY",
                            "model": "offline-test",
                        }
                    },
                }
            )
        )
        doc = json.loads(self.file.read_text())
        doc["targets"]["test"].update(kind="hermes", profile="lab")
        self.file.write_text(json.dumps(doc))
        a = Peer(self)
        session = a.call("open", command_id="team", lead_model="other", goal="test")
        inv = session["invocation_id"]
        args = {
            "invocation_id": inv,
            "phase": "investigate",
            "files": ["file"],
            "assignments": [
                {
                    "participant_id": session["participants"][0]["id"],
                    "goal": "local test",
                }
            ],
        }
        plan = a.call("preview", **args)
        self.assertNotIn("SYNTHETIC_SECRET", json.dumps(plan))
        self.assertEqual(plan["workers"][0]["recipient"]["profile"], "lab")
        run = a.call(
            "start",
            invocation_id=inv,
            preview_id=plan["preview_id"],
            request_id="profile",
        )["run_id"]
        self.assertEqual(self.wait_done(a, run)["workers"][0]["state"], "completed")
        self.assertEqual(
            a.call("result", run_id=run, worker=1)["report"], "local profile"
        )
        self.assertEqual(self.cli("analytics")["usage"], {"used": 7, "size": 128})

    @unittest.skipUnless(os.uname().sysname == "Darwin", "managed Hermes on macOS")
    def test_managed_hermes_turn(self):
        import sys

        script = Path(__file__).resolve().parents[2] / "crates/providers/src/hermes.py"
        src = Path(self.env["HOME"]) / "synthetic"
        src.mkdir()
        (src / "hermes_bootstrap.py").touch()
        (src / "run_agent.py").write_text("""
class AIAgent:
    session_input_tokens, session_output_tokens, session_cache_read_tokens = 20, 7, 4

    def __init__(self, **options):
        assert options["model"] == "offline-test"
        assert options["api_key"] == "disposable"
        assert options["api_mode"] == "codex_responses"
        assert options["reasoning_config"] == {"effort": "xhigh"}
        assert options["enabled_toolsets"] == ["file", "no_mcp"]
        assert options["skip_memory"] and options["skip_context_files"]
        print("diagnostics")
        options["tool_start_callback"]("one", "read_file", {"path": "hidden"})

    def run_conversation(self, prompt):
        return {"completed": True, "partial": prompt != "complete", "final_response": "answer"}
""")
        (src / "config.yaml").write_text(json.dumps({
            "model": {"provider": "openai-codex", "default": "offline-test",
                      "base_url": "http://127.0.0.1:1/v1"},
            "agent": {"reasoning_effort": "xhigh"},
            "platform_toolsets": {"acp": ["file", "no_mcp"]},
        }))
        (src / "auth.json").write_text(json.dumps({
            "providers": {"openai-codex": {"tokens": {"access_token": "disposable"}}}
        }))
        for prompt in ("complete", "partial"):
            result = subprocess.run(
                [sys.executable, "-IB", "-c", script.read_text(), str(src)],
                env=dict(self.env, HERMES_HOME=str(src)), cwd=self.root, input=prompt,
                text=True, capture_output=True, timeout=10,
            )
            frames = list(map(json.loads, result.stdout.splitlines()))
            self.assertEqual(frames[0]["part"], {"callID": "one", "tool": "read"})
            if prompt == "complete":
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(frames[1]["part"]["text"], "answer")
                self.assertEqual(frames[2]["usage"]["output_tokens"], 7)
            else:
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(frames), 1)

    @unittest.skipUnless(
        os.uname().sysname == "Darwin" and os.getenv("AR_ISOLATION_TEST"),
        "requires Darwin sandbox-exec",
    )
    def test_darwin_managed_hermes(self):
        import hashlib

        self.cli("init")
        home = Path(self.env["HOME"])
        root = home / ".hermes"
        src = root / "hermes-agent"
        entry = src / ".hermes/bin/hermes"
        entry.parent.mkdir(parents=True)
        entry.write_text("#!/bin/bash\nexit 99\n")
        entry.chmod(0o700)
        launcher = home / ".local/bin/hermes"
        launcher.parent.mkdir(parents=True)
        launcher.write_text(f'#!/bin/sh\nexec {entry} "$@"\n')
        launcher.chmod(0o700)
        self.env["PATH"] = str(launcher.parent) + ":" + self.env["PATH"]
        (src / "run_agent.py").write_text("module")
        (src / ".env").write_text("private")
        (root / "auth.json").write_text("private")
        key = hashlib.sha256(os.fsencode(src)).hexdigest()[:16]
        install = root / "installs" / key
        venv = install / "environments" / ("a" * 32) / "venv"
        (venv / "bin").mkdir(parents=True)
        python = root / "tools/python-test/bin/python3.14"
        python.parent.mkdir(parents=True)
        # A shell fixture stands in for managed Python. No host Python, gateway
        # or provider account is used inside the isolated worker.
        python.write_text(r"""#!/bin/bash
set -eu
[[ "$1" == -I && "$2" == -B && "$3" == -c && "$4" == *AIAgent* ]] || exit 1
[[ "$HERMES_HOME" == "$HOME/.hermes/profiles/work" ]] || exit 2
[[ "$HERMES_INSTALL_STATE_DIR" == "$HOME/install" ]] || exit 3
[[ "$HERMES_CODEX_BASE_URL" == http://127.0.0.1:*/v1 ]] || exit 4
[[ "$(<"$5/run_agent.py")" == module ]] || exit 5
for f in "$5/.env" "$5/../auth.json" "$5/../../.codex/auth.json"; do
    if /bin/cat "$f" >/dev/null 2>&1; then exit 6; fi
done
if (: > "$5/run_agent.py") 2>/dev/null; then exit 7; fi
if (: > "$HERMES_HOME/auth.json") 2>/dev/null; then exit 8; fi
[[ "$(<"$HERMES_HOME/auth.json")" != *synthetic* ]] || exit 9
read -r -d '' task || true
[[ "$task" == *"local test"* && "$task" == *"selected reasoning effort: high"* ]] || exit 10
echo '{"type":"text","part":{"text":"managed worker"}}'
echo '{"type":"turn.completed","usage":{"input_tokens":7,"output_tokens":2}}'
""")
        python.chmod(0o700)
        (venv / "bin/python").symlink_to(python)
        facts = install / "facts.json"

        def select(env):
            facts.write_text(json.dumps({"packages": {"venv": {"environment": str(env)}}}))

        select(venv)
        doc = json.loads(self.file.read_bytes())
        doc["targets"]["test"].update(kind="hermes", codex_login=True)
        self.file.write_text(json.dumps(doc))
        peer = Peer(self)
        inv = peer.call("open", command_id="team", lead_model="other", goal="test")
        req = dict(
            invocation_id=inv["invocation_id"],
            phase="investigate",
            assignments=[dict(participant_id=inv["participants"][0]["id"], goal="local test")],
        )
        run = self.dispatch(peer, req, "managed")
        self.assertEqual(self.wait_done(peer, run)["workers"][0]["state"], "completed")
        result = peer.call("result", run_id=run, worker=1)
        self.assertEqual(result["report"], "managed worker")
        self.assertEqual(result["usage"]["input_tokens"], 7)
        other = install / "environments" / ("b" * 32) / "venv"
        other.parent.mkdir()
        other.symlink_to(venv)
        select(other)
        peer.call("preview", **req, error=True)
        select(home)
        peer.call("preview", **req, error=True)

    @unittest.skipUnless(
        os.uname().sysname == "Darwin" and os.getenv("AR_ISOLATION_TEST"),
        "requires Darwin sandbox-exec",
    )
    def test_darwin_codex_relay_and_cold_acp_catalog(self):
        self.cli("init")
        for kind in ["hermes", "agy"]:
            self.env["GEMINI_API_KEY"] = "dummy"
            doc = json.loads(self.file.read_bytes())
            doc["targets"]["test"].update(
                kind=kind, codex_login=kind == "hermes", proxy="http://127.0.0.1:1"
            )
            self.file.write_text(json.dumps(doc))
            fake = Path(self.env["HOME"]) / kind
            setup = (
                r"""
dir="$HOME/.hermes/profiles/work"
[[ ! -e "$HOME/.codex/auth.json" && -z "${ROUTE_KEY-}" ]]
key=$(/usr/bin/plutil -extract providers.openai-codex.tokens.access_token raw -o - "$dir/auth.json")
[[ "$key" != synthetic && -n "$key" ]]
[[ "$(<"$dir/auth.json")" == *local-only* ]]
[[ "$(<"$dir/config.yaml")" != *'"providers"'* ]]
for path in "$dir/config.yaml" "$dir/auth.json"; do
    if (: > "$path") 2>/dev/null; then exit 1; fi
done
[[ "$HERMES_CODEX_BASE_URL" == http://127.0.0.1:*/v1 ]]
reply=$(/usr/bin/curl -qs --max-time 3 --noproxy '*' -H "Authorization: Bearer $key" \
    -d '{"model":"wrong"}' "$HERMES_CODEX_BASE_URL/responses")
[[ "$reply" == *'"code":400'* ]]
echo '{"id":2,"result":{"sessionId":"demo","models":{"currentModelId":"openai-codex:offline-test"}}}'
id=3
"""
                if kind == "hermes"
                else r"""
[[ "$AGY_CLI_DISABLE_AUTO_UPDATE" == true ]]
if (: > "$HOME/.gemini/antigravity-cli/settings.json") 2>/dev/null; then exit 1; fi
echo '{"id":2,"result":{"sessionId":"cold","configOptions":[]}}'
read -r request
[[ "$request" == *session/new* ]]
echo '{"id":3,"result":{"sessionId":"demo","configOptions":[{"id":"model","category":"model","currentValue":"offline-test"},{"id":"effort","category":"thought_level","currentValue":"high"}]}}'
id=4
"""
            )
            fake.write_text(
                r"""#!/bin/bash
set -eu
read -r request
echo '{"id":1,"result":{"protocolVersion":1}}'
read -r request
[[ "$request" == *session/new* ]]
"""
                + setup
                + r"""
read -r request
[[ "$request" == *session/prompt* && "$request" == *demo* ]]
if [[ "$id" == 4 ]]; then
    [[ "$request" == *"Use only built-in file tools"* ]] || exit 11
fi
echo '{"method":"session/update","params":{"sessionId":"cold","update":{"sessionUpdate":"config_option_update","configOptions":[]}}}'
echo '{"method":"session/update","params":{"sessionId":"cold","update":{"sessionUpdate":"usage_update","used":991}}}'
echo '{"method":"session/update","params":{"sessionId":"demo","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"Inspecting"}}}}'
echo '{"method":"session/update","params":{"sessionId":"demo","update":{"sessionUpdate":"tool_call"}}}'
echo '{"method":"session/update","params":{"sessionId":"demo","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"["}}}}'
echo '{"method":"session/update","params":{"sessionId":"cold","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"stale"}}}}'
echo '{"method":"session/update","params":{"sessionId":"demo","update":{"sessionUpdate":"agent_message_chunk","content":{"text":"]"}}}}'
printf '{"id":%d,"result":{"stopReason":"end_turn"}}\n' "$id"
"""
            )
            fake.chmod(0o700)
            peer = Peer(self)
            inv = peer.call("open", command_id="team", lead_model="other", goal="test")
            req = {
                "invocation_id": inv["invocation_id"],
                "phase": "review",
                "assignments": [
                    {"participant_id": inv["participants"][0]["id"], "goal": "test"}
                ],
            }
            run = self.dispatch(peer, req, kind)
            self.assertEqual(
                self.wait_done(peer, run)["workers"][0]["state"], "completed", kind
            )
            result = peer.call("result", run_id=run, worker=1)
            self.assertTrue(result["structured"])
            self.assertEqual(result["report"], "[]")
            self.assertNotIn("991", json.dumps(result.get("usage")))


if __name__ == "__main__":
    unittest.main()
