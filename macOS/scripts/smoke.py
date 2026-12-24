"""Run the shipped MCP server, supervisor and Seatbelt worker on a disposable dirty tree."""

import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CLI = Path(sys.argv[1]).resolve() / "Contents/Resources/engine/agent-routes"
CLIENT = r"""
#include <stdio.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>
int main(int argc, char **argv) {
    char input[8192] = {0};
    if (!fread(input, 1, sizeof(input)-1, stdin)) return 1;
    if (!strstr(input, "snapshot MCP") || getenv("DO_NOT_PASS") || getenv("GEMINI_API_KEY")) return 2;
    if (access(".env", F_OK) == 0 || access(".git", F_OK) == 0) return 3;
    for (int i = 1; i < argc; i++)
        if (strcmp(argv[i], "fixture-fail") == 0) return 6;
    if (strstr(input, "please wait")) sleep(60);
    if (strstr(input, "snippet fixture")) {
        if (access(".agent-routes.diff", F_OK) == 0 || access("file.txt", F_OK) == 0 ||
            !strstr(input, "No local files")) return 7;
    } else if (strstr(input, "review fixture")) {
        if (access(".agent-routes.diff", R_OK) || fopen("file.txt", "a")) return 4;
    } else {
        FILE *out = fopen("file.txt", "w");
        if (!out) return 5;
        fputs("changed\n", out);
        fclose(out);
    }
    puts("{\"type\":\"item.completed\",\"item\":{\"type\":\"agent_message\",\"text\":\"fixture finished\"}}");
    return 0;
}
"""


def check_presets(env):
    fixtures = Path(__file__).resolve().parents[2] / "tests/fixtures"
    text = (fixtures / "portable-route.json").read_text()
    expected = json.loads((fixtures / "portable-preview.json").read_text())
    key = json.loads(text)["id"]
    requests = [
        {"action": "load"},
        {"action": "previewPreset", "text": text, "bindings": []},
        {"action": "importPreset", "text": text, "bindings": ["neon", "glm"]},
        {"action": "exportPreset", "key": key},
    ]
    output = subprocess.check_output(
        [CLI, "_panel"], env=env, cwd="/", text=True, timeout=20,
        input="".join(json.dumps(request) + "\n" for request in requests),
    )
    before, preview, after, exported = [json.loads(line)["value"] for line in output.splitlines()]
    assert preview == expected
    route = after["routes"].pop(key)
    assert not route["enabled"] and route["members"] == ["neon", "glm"]
    assert after == before and json.loads(exported) == json.loads(text)


def interrupt_panel(env, home):
    """Opt-in test of a disposable UI process while a supervised client is active."""
    app = CLI.parents[2] / "MacOS/AgentRoutes"
    lock = home / ".local/state/agent-routes/panel.lock"
    panel = subprocess.Popen([app, "-automatic", "NO", "-setupAssistantSeen", "YES"], env=env, cwd="/")
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            assert panel.poll() is None
            if lock.is_file():
                with lock.open("rb") as stream:
                    try:
                        fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    except BlockingIOError:
                        return
            time.sleep(0.1)
        raise AssertionError("The test panel never acquired its own lock")
    finally:
        if panel.poll() is None:
            panel.terminate()
        try:
            panel.wait(timeout=5)
        except subprocess.TimeoutExpired:
            panel.kill()
            panel.wait()


def finish(tool, run):
    deadline = time.monotonic() + 25
    while not run["finished"] and time.monotonic() < deadline:
        time.sleep(0.2)
        run = tool("status", run_id=run["id"])
    assert run["finished"], run
    return run


def selected_members(tool, project):
    for phase, members in (("review", ["test"]), ("implement", ["other", "test"])):
        task = {"goal": phase + " fixture"}
        args = {"route": "team", "project": str(project), "phase": phase,
                "tasks": [task], "members": members}
        if phase == "implement":
            task["paths"] = ["file.txt"]
            args["competing"] = True
        preview = tool("preview", **args)
        assert preview["allowed"] and preview["members"] == members, preview
        assert [w["integration"] for w in preview["workers"]] == members
        batch = finish(tool, tool("start", **args, preview_id=preview["preview_id"]))
        assert batch["members"] == members and batch["count"] == batch["completed"] == len(members), batch
        assert [w["integration"] for w in batch["workers"]] == members
        if phase == "implement":
            assert [w["integration"] for w in batch["reviewers"]] == ["fail", "test", "other"]
            patches = [tool("result", run_id=batch["id"], worker=i)["patch"] for i in (1, 2)]
            assert patches[0] != patches[1] and Path(patches[0]).read_bytes() == Path(patches[1]).read_bytes()


def queued_review(tool, project, members):
    def launch(goal, selected):
        args = {"route": "queue", "project": str(project), "phase": "review",
                "tasks": [{"goal": goal}], "members": selected}
        preview = tool("preview", **args)
        assert preview["allowed"] and preview["parallelism"] == 1, preview
        return tool("start", **args, preview_id=preview["preview_id"])

    def wait_for(batch, index, state):
        deadline = time.monotonic() + 25
        while batch["workers"][index]["state"] != state:
            assert not batch["finished"] and time.monotonic() < deadline, batch
            time.sleep(0.2)
            batch = tool("status", run_id=batch["id"])
        return batch

    # Two independent supervisor processes must share the same single slot.
    first = launch("please wait review fixture", members[:1])
    try:
        wait_for(first, 0, "working")
        second = launch("review fixture", members)
        tool("cancel", run_id=second["id"], worker=8)
        waiting = wait_for(second, 7, "cancelled")
        assert waiting["queued"] == 7 and waiting["completed"] == 0, waiting
    finally:
        tool("cancel", run_id=first["id"])
    assert finish(tool, first)["workers"][0]["state"] == "cancelled"
    result = finish(tool, second)
    assert result["completed"] == 7 and result["review_incomplete"], result
    assert "fixture finished" in tool("result", run_id=second["id"], worker=7)["report"]
    print("Bundled MCP shared one slot across two runs and cancelled a queued eighth worker.")


def retry_failed_reviewer(tool, project):
    task = {"goal": "review fixture", "title": "Fixture review"}
    args = {"route": "pair", "project": str(project), "phase": "review", "tasks": [task]}
    preview = tool("preview", **args)
    parent = tool("start", **args, preview_id=preview["preview_id"])

    original = finish(tool, parent)
    assert [worker["state"] for worker in original["workers"]] == ["done", "failed"]
    assert original["review_incomplete"]
    request = {"run_id": parent["id"], "worker": 2, "task": task}
    ticket = tool("retry_preview", **request)
    assert ticket["allowed"], ticket
    request.update(preview_id=ticket["preview_id"], confirmed=True)
    child = tool("retry", **request)
    assert tool("retry", **request)["id"] == child["id"]
    assert child["parent_run"] == parent["id"] and child["parent_worker"] == 2
    assert child["count"] == 1 and child["workers"][0]["integration"] == "fail"
    assert finish(tool, child)["workers"][0]["state"] == "failed"
    assert tool("status", run_id=parent["id"]) == original


def allow_all(tool, env, home):
    """Toggle the packaged panel setting in a disposable home with a running MCP host."""
    def save(enabled):
        requests = [{"action": "load"}, {"action": "save", "edit": {
            "group": "preferences", "key": "", "operation": "edit",
            "data": {"name": "Agent Routes", "timeout_minutes": 30, "tray": False, "allow_all": enabled},
        }}]
        result = subprocess.check_output(
            [CLI, "_panel"], env=env, cwd="/", text=True, timeout=20,
            input="".join(json.dumps(request) + "\n" for request in requests),
        )
        before, after = [json.loads(row)["value"] for row in result.splitlines()]
        assert after == {**before, "allow_all": enabled}
        assert tool("list")["allow_all"] is enabled

    folder = home / "External"
    folder.mkdir()
    (folder / "file.txt").write_text("outside Git\n")
    (folder / ".env").write_text("private")
    args = {"route": "team", "phase": "review", "members": ["other"]}
    save(True)
    for path, goal in (("", "snippet fixture"), (str(folder), "review fixture")):
        request = dict(args, project=path, tasks=[{"goal": goal}])
        preview = tool("preview", **request)
        assert preview["allowed"] and preview["allow_all"], preview
        batch = finish(tool, tool("start", **request, preview_id=preview["preview_id"]))
        assert batch["completed"] == 1 and batch["project"] == path, batch
        assert bool(batch.get("diff_bytes")) == bool(path)
    assert not (folder / ".git").exists()
    save(False)
    assert not tool("preview", **request)["allowed"]


def main(home):
    paths = home / "bin"
    paths.mkdir()
    client = paths / "codex"
    subprocess.run(
        ["cc", "-x", "c", "-", "-o", str(client)], input=CLIENT.encode(), check=True
    )
    env = {
        "HOME": str(home),
        "PATH": f"{paths}:/usr/bin:/bin",
        "DO_NOT_PASS": "sensitive",
    }
    project = home / "Git sample ü"
    project.mkdir()

    def run(*cmd):
        return subprocess.check_output(cmd, env=env, cwd=project, text=True, timeout=20)

    run("git", "init", "-q")
    source = project / "file.txt"
    source.write_text("before\n")
    run("git", "add", "file.txt")
    run(
        "git",
        "-c",
        "user.name=Test",
        "-c",
        "user.email=t@example.org",
        "commit",
        "-qm",
        "base",
    )
    source.write_text("dirty\n")
    (project / ".env").write_text("private")
    (home / ".codex").mkdir()
    (home / ".codex/auth.json").write_text('{"OPENAI_API_KEY":"fixture-only"}')
    path = Path(run(CLI, "init").strip())
    data = json.loads(path.read_text())
    data.update(
        projects={str(project): False}, access={str(project): ["codex"]}, tray=False
    )
    data["targets"]["test"] = {"name": "Fixture", "kind": "codex", "model": "fixture"}
    data["routes"]["test"] = {"name": "Test", "members": ["test"]}
    data["targets"]["later"] = {"name": "Later", "kind": "codex"}
    data["routes"]["delegate"] = {"name": "Delegate", "members": ["later"], "host_choice": True}
    data["targets"]["fail"] = {"name": "Failure", "kind": "codex", "model": "fixture-fail"}
    data["routes"]["pair"] = {"name": "Pair", "members": ["test", "fail"]}
    data["targets"]["other"] = {"name": "Other", "kind": "codex", "model": "fixture"}
    data["routes"]["team"] = {"name": "Team", "members": ["fail", "test", "other"], "limit": 3}
    members = [f"fixture-{i}" for i in range(8)]
    data["targets"].update(dict.fromkeys(members, data["targets"]["test"]))
    data["routes"]["queue"] = {"name": "Queue", "members": members, "limit": 1}
    path.write_text(json.dumps(data))
    check_presets(env)
    run(CLI, "register")
    run(CLI, "register")
    assert json.loads(run(CLI, "hosts"))[0]["state"] == "installed"
    assert "sandbox-exec found" in run(CLI, "doctor")

    def call(method, params):
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
        result = json.loads(proc.stdout.readline())["result"]
        if result.get("isError"):
            raise RuntimeError(result["content"])
        return result

    def tool(name, **args):
        result = call("tools/call", {"name": "routes_" + name, "arguments": args})
        return result.get("structuredContent") or json.loads(
            result["content"][0]["text"]
        )

    with subprocess.Popen(
        [CLI, "mcp"],
        env=env,
        cwd="/",
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        call(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "smoke", "version": "1"},
            },
        )
        proc.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        assert str(project) in tool("list")["projects"]
        test_panel = os.getenv("TEST_PANEL_UI") == "1"
        for phase in ("implement", "review", "investigate"):
            task = {
                "goal": "please wait" if phase == "investigate" else phase + " fixture"
            }
            if phase == "implement":
                task["paths"] = ["file.txt"]
            args = {"route": "test", "project": str(project), "phase": phase, "tasks": [task]}
            preview = tool("preview", **args)
            assert preview["allowed"], preview
            batch = tool("start", **args, preview_id=preview["preview_id"])
            key = batch["id"]
            deadline = time.monotonic() + 25
            while not batch["finished"] and time.monotonic() < deadline:
                if phase == "investigate" and batch["workers"][0]["state"] == "working":
                    if test_panel:
                        interrupt_panel(env, home)
                        assert tool("status", run_id=key)["workers"][0]["state"] == "working"
                        print("The fixture worker survived panel termination.")
                        test_panel = False
                    tool("cancel", run_id=key, worker=1)
                time.sleep(0.25)
                batch = tool("status", run_id=key)
            assert batch["finished"], batch
            status = batch["workers"][0]["state"]
            assert status == ("cancelled" if phase == "investigate" else "done"), batch
            assert tool("events", run_id=key)["events"]
            if phase != "investigate":
                result = tool("result", run_id=key, worker=1)
                assert result["report"] == "fixture finished"
                if phase == "implement":
                    patch = Path(result["patch"])
                    assert (
                        hashlib.sha256(patch.read_bytes()).hexdigest()
                        == result["sha256"]
                    )
                    run("git", "apply", "--check", str(patch))
            assert source.read_text() == "dirty\n"
        options = tool("list", project=str(project))["host_options"]["later"]
        assert "medium" in options["fixture"]
        args = {"route": "delegate", "project": str(project), "phase": "review",
                "tasks": [{"goal": "review fixture"}], "members": ["later"]}
        assert not tool("preview", **args)["allowed"]
        args["choices"] = {"later": {"model": "fixture", "effort": "medium"}}
        preview = tool("preview", **args)
        assert preview["allowed"], preview
        batch = finish(tool, tool("start", **args, preview_id=preview["preview_id"]))
        worker = batch["workers"][0]
        assert (worker["state"], worker["model"], worker["effort"]) == ("done", "fixture", "medium"), batch
        assert tool("list")["targets"]["later"]["model"] == ""
        selected_members(tool, project)
        queued_review(tool, project, members)
        assert source.read_text() == "dirty\n"
        retry_failed_reviewer(tool, project)
        allow_all(tool, env, home)
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
    assert json.loads(run(CLI, "bar", "--details"))["active"] == 0
    usage = json.loads(run(CLI, "analytics", "--json"))
    assert usage["routes"]["test"]["runs"] == 3
    assert usage["routes"]["pair"]["runs"] == 2
    assert usage["routes"]["team"]["workers"] == 5
    assert usage["integrations"]["test"]["unscored_reports"] == 3
    print("Bundled MCP passed registration, implementation, review, member selection, cancellation, retry and Allow all.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        main(Path(folder).resolve())
