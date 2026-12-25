"""Mac boundary tests use local probes and never consume a real provider login."""

import asyncio
import fcntl
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

import yaml

from agent_routes import (
    __main__,
    config,
    history,
    jobs,
    mac_sandbox,
    panel,
    relay,
    workspace,
)


class PanelLaunchTest(unittest.TestCase):
    def setUp(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(history, "STATE", state))
        self.app = state / "Agent Routes.app"
        cli = self.app / "Contents/Resources/engine/agent-routes"
        self.enterContext(patch.object(sys, "executable", str(cli)))
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.enterContext(patch.dict(os.environ, {"HOME": str(state)}, clear=True))
        self.enterContext(patch.object(os, "umask"))
        self.launch = self.enterContext(patch.object(subprocess, "run"))

    def invoke(self, *args):
        with patch.object(sys, "argv", ["agent-routes", *args]):
            __main__.main()

    def test_tray_launch_keeps_focus_without_hiding_app(self):
        self.invoke("tray")
        self.launch.assert_called_once_with(
            ["/usr/bin/open", "--env", f"HOME={history.STATE}", "-g", str(self.app), "--args", "--tray"],
            check=True,
        )
        self.assertFalse((history.STATE / "show").exists())

    def test_running_panel_ignores_tray_but_accepts_explicit_reopen(self):
        with (history.STATE / "panel.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.invoke("tray")
            self.launch.assert_not_called()
            self.invoke("panel", "--routes")
            self.assertEqual((history.STATE / "show").read_text(), "routes")
            self.assertEqual(self.launch.call_args.args[0][-1], str(self.app))


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.multiple(config, HOME=self.home, CONFIG=self.home / "config.json")
        )
        self.enterContext(patch.object(history, "RUNS", self.home / "runs"))
        self.session = panel.Session()
        self.catalog = self.session.handle({"action": "load"})

    def test_activity_pins_selected_run_across_recent_cutoff(self):
        settings = config.defaults()
        settings.projects[str(self.home)] = True
        config.save(settings)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            runs = [jobs.start("work-glm", self.home, "review", [jobs.Task(goal="check")])
                    for _ in range(27)]
        for i, run in enumerate(runs):
            state = "working" if i == 0 else "queued" if i == 26 else "done"
            jobs.event(jobs.directory(run["id"], 1), "state", state=state)
            os.utime(jobs.directory(run["id"]) / "run.json", (1000 + i, 1000 + i))
        key = runs[0]["id"]
        rows = self.session.snapshot()["workers"]
        self.assertEqual([w["state"] for w in rows[:2]], ["working", "queued"])
        jobs.event(jobs.directory(key, 1), "state", state="done")
        self.session.refresh = 0
        rows = self.session.handle({"action": "activity", "selected_run": key})["workers"]
        self.assertEqual((rows[-1]["run"], rows[-1]["state"]), (key, "done"))
        self.assertNotIn(key, [w["run"] for w in self.session.snapshot()["workers"]])

    def test_stale_catalog_and_rename(self):
        previous = panel.Session()
        previous.handle({"action": "load"})
        edit = {
            "group": "targets",
            "operation": "edit",
            "key": "other",
            "original": "glm",
            "data": self.catalog["targets"]["glm"],
        }
        result = self.session.handle({"action": "save", "edit": edit})
        self.assertEqual(result["routes"]["work-mixed"]["members"], ["other", "neon"])
        with self.assertRaisesRegex(ValueError, "changed"):
            previous.handle({"action": "save", "edit": edit})

    def test_inspection_is_locked_and_cancellation_does_not_read_goals(self):
        settings = config.defaults()
        settings.projects[str(self.home)] = True
        config.save(settings)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start(
                "work-mixed",
                self.home,
                "review",
                [jobs.Task(goal="private")],
                host="agy",
            )
        key = run["id"]
        worker = jobs.directory(key, 1)
        for turn in (1, 2):
            jobs.event(worker, "tokens", turn=turn, input_tokens=2**63 - 1, output_tokens=0)
        jobs.event(worker, "state", state="done")
        config.write_json(worker / "result.json", {"report": "Private findings"})
        rows = self.session.handle({"action": "activity"})["workers"]
        self.assertEqual(rows[0]["worker"], 2)
        self.assertEqual(rows[0]["host"], "Antigravity")
        self.assertEqual(rows[0]["tokenSummary"], "—")
        self.assertEqual(rows[1]["tokenSummary"], "18,446,744,073,709,551,614 in  ·  0 out")
        self.assertNotIn("tokens", rows[1])
        self.assertNotIn("private", json.dumps(rows).lower())
        self.assertNotIn("report", panel.inspect(key, 1))
        # Inspect can receive a completion before the next activity refresh.
        jobs.event(jobs.directory(key, 2), "tokens", turn=1, input_tokens=0)
        details = self.session.handle({"action": "inspect", "run": key, "worker": 2})
        self.assertEqual(details["tokenSummary"], "Partial  ·  0 in  ·  — out")
        self.session.handle({"action": "stopRun", "run": key, "worker": 2})
        self.assertTrue((jobs.directory(key, 2) / "cancel").exists())
        jobs.event(jobs.directory(key, 2), "state", state="cancelled")
        self.assertEqual(panel.inspect(key, 1)["report"], "Private findings")

    def test_separate_relay_tokens_and_model(self):
        with (
            relay.local(None, "one", "default", "A") as a,
            relay.local(None, "two", "high", "B") as b,
        ):
            self.assertNotEqual(a, b)
            for port, token, model in (
                (a, "B", "one"),
                (b, "A", "two"),
                (a, "A", "two"),
            ):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                conn.request(
                    "POST",
                    "/v1/chat/completions",
                    json.dumps({"model": model}),
                    {"Authorization": f"Bearer {token}"},
                )
                self.assertEqual(conn.getresponse().status, 403)
                conn.close()

    def test_coordinate_session_opencode_save_and_reopen(self):
        project = self.home / "repo"
        project.mkdir()
        workspace.git(project, "init", "--template=")
        (project / "f.txt").write_text("a\n")
        workspace.git(project, "add", "f.txt")
        workspace.git(
            project,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "-m",
            "base",
        )
        root = str(project.resolve())
        settings = config.load()
        settings.projects[root] = False
        settings.policies[root] = config.ProjectPolicy(hosts=["opencode"])
        config.save(settings)

        ov = json.loads(
            self.session.handle(
                {"action": "coordinate", "project": root, "operation": "overview", "payload": "{}"}
            )
        )
        self.assertIsNone(ov["host"])
        self.assertEqual(ov["policy"]["host"], "opencode")

        draft = {**ov["policy"], "mode": "manual", "workflow": "small-fix"}
        inspected = json.loads(
            self.session.handle(
                {
                    "action": "coordinate",
                    "project": root,
                    "operation": "review-policy",
                    "payload": json.dumps({"policy": draft}),
                }
            )
        )
        self.assertEqual(inspected["proposed"]["host"], "opencode")
        self.session.handle(
            {
                "action": "coordinate",
                "project": root,
                "operation": "confirm-policy",
                "payload": json.dumps({"policy": draft, "stamp": inspected["stamp"]}),
            }
        )
        reopened = json.loads(
            panel.Session().handle(
                {"action": "coordinate", "project": root, "operation": "overview", "payload": "{}"}
            )
        )
        self.assertEqual(reopened["host"], "opencode")
        self.assertEqual(reopened["policy"]["host"], "opencode")


@unittest.skipUnless(sys.platform == "darwin", "Requires macOS Seatbelt")
class IsolationTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(dir="/private/tmp"))
        ).resolve()
        self.home = self.root / "isolated"
        self.tree = self.root / "проект with spaces"
        self.home.mkdir()
        self.tree.mkdir()
        (self.tree / "input").write_text("ok")
        (self.root / "login").write_text("deny")
        (self.tree / "link").symlink_to(self.root / "login")

    def test_seatbelt(self):
        good = self.enterContext(socket.socket())
        bad = self.enterContext(socket.socket())
        for s in (good, bad):
            s.bind(("127.0.0.1", 0))
            s.listen()
        probe = self.root / "probe"
        code = r"""
#include <fcntl.h>
#include <stdlib.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <stdio.h>
int connect_to(int port) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in addr = { .sin_family = AF_INET, .sin_port = htons(port),
                                .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
    return connect(fd, (struct sockaddr *)&addr, sizeof(addr));
}
int main(int argc, char **argv) {
    if (open("input", O_RDONLY) < 0) return 1;
    if (open("../login", O_RDONLY) >= 0 || open("link", O_RDONLY) >= 0) return 2;
    if (open("../login", O_WRONLY) >= 0) return 3;
    if ((open("input", O_WRONLY) >= 0) != atoi(argv[1])) return 4;
    if (getenv("PRIVATE_TEST_KEY")) return 5;
    if (connect_to(atoi(argv[2])) != 0) return 6;
    if (connect_to(atoi(argv[3])) == 0) return 7;
    if (execl("/bin/echo", "echo", "bad", NULL) == 0) return 8;
    puts("isolated");
    return 0;
}
"""
        subprocess.run(
            ["cc", "-x", "c", "-", "-o", str(probe)], input=code.encode(), check=True
        )

        async def run(editable):
            port = good.getsockname()[1]
            policy = mac_sandbox.profile(
                self.home, self.tree, probe, editable, port=port
            )
            args = [
                *policy,
                str(probe),
                str(int(editable)),
                str(port),
                str(bad.getsockname()[1]),
            ]
            async with mac_sandbox.guarded(
                args, {"HOME": str(self.home)}, self.tree
            ) as proc:
                output, _ = await asyncio.wait_for(proc.communicate(), timeout=6)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(output, b"isolated\n")

        with patch.dict(os.environ, {"PRIVATE_TEST_KEY": "hidden"}):
            asyncio.run(run(False))
            asyncio.run(run(True))

    def test_synthetic_hermes_review_excludes_personal_skills(self):
        skills = self.home / ".hermes/skills"
        skills.mkdir(parents=True)
        job = self.root / "job"
        (job / "workspace").mkdir(parents=True)
        target = config.Target(name="Hermes", kind="hermes", model="fixture", profile="default")

        @asynccontextmanager
        async def capture(args, env, cwd):
            profile = Path(env["HOME"]) / ".hermes/profiles/work"
            settings = yaml.safe_load((profile / "config.yaml").read_text())
            yield (
                "skills" in settings["platform_toolsets"]["acp"],
                (profile / "skills").is_symlink(),
                any(str(skills) in arg for arg in args),
            )

        async def check():
            async with mac_sandbox.launch(job, target, "xhigh", False, None) as flags:
                return flags

        with (
            patch.object(config, "HOME", self.home),
            patch.object(mac_sandbox.discovery, "binary", return_value="/example/hermes"),
            patch.object(mac_sandbox, "guarded", capture),
            patch.object(relay, "local", return_value=nullcontext(1234)),
            patch.dict(os.environ, {}, clear=True),
        ):
            self.assertEqual(asyncio.run(check()), (True, True, True))
            os.environ["AGENT_ROUTES_NO_PROFILE_SKILLS"] = "1"
            self.assertEqual(asyncio.run(check()), (False, False, False))
            # A console script in a venv rooted at the profile would put
            # personal files inside the sandbox's recursive runtime grant.
            runtime = skills.parent
            (runtime / "bin").mkdir()
            (runtime / "bin/python").touch()
            (runtime / "pyvenv.cfg").touch()
            with (
                patch.object(mac_sandbox.discovery, "binary", return_value=str(runtime / "bin/hermes")),
                self.assertRaisesRegex(ValueError, "separate from its profile"),
            ):
                asyncio.run(check())

    def test_google_and_api_modes_never_fall_back(self):
        user = self.root / "user"
        job = self.root / "job"
        (job / "workspace").mkdir(parents=True)
        target = config.defaults().targets["neon"]
        keys = {"GEMINI_API_KEY": "fixture", "GOOGLE_API_KEY": "unused"}

        @asynccontextmanager
        async def capture(args, env, cwd):
            self.assertNotIn("GOOGLE_API_KEY", env)
            if target.google_login:
                self.assertNotIn("GEMINI_API_KEY", env)
                self.assertEqual(env["HOME"], str(user))
                directory = Path(args[args.index("--gemini-dir") + 1])
                self.assertEqual(directory.parent.parent, cwd.parent)
                self.assertIn("com.apple.SecurityServer", args[args.index("-p") + 1])
            else:
                self.assertEqual(env["GEMINI_API_KEY"], "fixture")
                self.assertNotEqual(env["HOME"], str(user))
                self.assertNotIn("--gemini-dir", args)
                self.assertNotIn("com.apple.SecurityServer", args[args.index("-p") + 1])
            yield "mock"

        async def check():
            async with mac_sandbox.launch(job, target, "high", False, None) as proc:
                self.assertEqual(proc, "mock")

        with (
            patch.object(config, "HOME", user),
            patch.dict(os.environ, keys),
            patch.object(mac_sandbox.discovery, "binary", return_value="/example/agy"),
            patch.object(mac_sandbox, "guarded", capture),
            patch.object(mac_sandbox, "verify_antigravity") as verify,
        ):
            asyncio.run(check())
            verify.assert_not_called()
            target.google_login = True
            with self.assertRaisesRegex(ValueError, "agy login"):
                asyncio.run(check())
            with patch.object(
                mac_sandbox,
                "google_paths",
                return_value=(user / "scope", user / "login"),
            ):
                asyncio.run(check())
            verify.assert_called_with("/example/agy")

    def test_google_login_boundary_with_synthetic_files(self):
        user = self.root / "user"
        scope = user / "Library/Application Support/Antigravity/credential-user-scope"
        login = user / "Library/Keychains/login.keychain-db"
        other = login.with_name("other")
        for file in (scope, login, other):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("fixture\n")
        with patch.object(config, "HOME", user):
            for enabled in (False, True):
                # Substitute cat so we can exercise the process filter with
                # synthetic data without ever opening the system Keychain.
                with patch.object(mac_sandbox, "SECURITY", "/bin/cat"):
                    opts = mac_sandbox.profile(
                        self.home,
                        self.tree,
                        "/bin/bash",
                        False,
                        antigravity=True,
                        google_login=enabled,
                    )
                probe = """
                    if read item < "$1"; then exit 1; fi
                    if /bin/cat "$2"; then exit 2; fi
                    if read item < "$3"; then echo scope; fi
                    /bin/cat "$1"
                """
                result = subprocess.run(
                    [
                        mac_sandbox.SANDBOX,
                        *opts,
                        "/bin/bash",
                        "-c",
                        probe,
                        "test",
                        login,
                        other,
                        scope,
                    ],
                    cwd=self.tree,
                    check=False,
                    env={"HOME": str(user)},
                    timeout=5,
                    capture_output=True,
                )
                self.assertEqual(result.returncode == 0, enabled)
                self.assertEqual(result.stdout, b"scope\nfixture\n" if enabled else b"")
            login.unlink()
            login.symlink_to(other)
            with self.assertRaisesRegex(ValueError, "agy login"):
                mac_sandbox.google_paths()

    def test_preflight_happens_before_run_creation(self):
        settings = config.defaults()
        settings.projects[str(self.tree)] = True
        with (
            patch.object(config, "load", return_value=settings),
            patch.object(history, "RUNS", self.root / "runs"),
            patch.dict(os.environ, {"PATH": ""}, clear=True),
            self.assertRaisesRegex(ValueError, "agy not found"),
        ):
            jobs.start(
                "work-neon", str(self.tree), "investigate", [jobs.Task(goal="inspect")]
            )
        self.assertFalse((self.root / "runs").exists())

    def test_guard_dies_with_supervisor(self):
        script = """
import asyncio,sys
from agent_routes.mac_sandbox import guarded, profile
async def run():
    path=sys.argv[1]
    opts=profile(path,path,"/bin/sleep",False,port=12345)
    async with guarded([*opts,"/bin/sleep","30"],{"HOME":path},path) as p:
        print(p.pid,flush=True)
        await p.wait()
asyncio.run(run())
"""
        import signal
        import time

        with subprocess.Popen(
            [sys.executable, "-c", script, str(self.home)], stdout=subprocess.PIPE
        ) as parent:
            pid = int(parent.stdout.readline())
            try:
                time.sleep(0.5)
                os.killpg(pid, 0)
                parent.kill()
                parent.wait()
                for _ in range(50):
                    try:
                        os.killpg(pid, 0)
                    except ProcessLookupError:
                        return
                    except PermissionError:
                        # Darwin can report EPERM while the last member is exiting.
                        # Keep polling: only ESRCH proves the group is gone.
                        pass
                    time.sleep(0.05)
                self.fail("Orphan worker group")
            except BaseException:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                raise

    def test_task_local_root(self):
        async def check(path):
            token = workspace.worker_root.set(path)
            try:
                await asyncio.sleep(0)
                text = jobs.prompt(
                    {"phase": "review"},
                    {
                        "task": {"goal": "test", "paths": []},
                        "target": {"kind": "hermes"},
                    },
                )
                self.assertIn(path + "/.agent-routes.diff", text)
            finally:
                workspace.worker_root.reset(token)

        async def run():
            await asyncio.gather(check("/first"), check("/second"))

        asyncio.run(run())
        self.assertEqual(workspace.worker_root.get(), "/project")
