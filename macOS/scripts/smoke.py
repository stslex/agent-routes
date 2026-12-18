"""Run the shipped MCP server, supervisor and Seatbelt worker on a disposable dirty tree."""

import hashlib
import json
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
    if (strstr(input, "please wait")) sleep(60);
    if (strstr(input, "review fixture")) {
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
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
    assert json.loads(run(CLI, "bar", "--details"))["active"] == 0
    usage = json.loads(run(CLI, "analytics", "--json"))
    assert usage["routes"]["test"]["runs"] == 3
    assert usage["integrations"]["test"]["unscored_reports"] == 1
    print("Bundled MCP passed registration, implementation, review and cancellation.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        main(Path(folder).resolve())
