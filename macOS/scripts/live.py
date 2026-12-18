"""Opt-in smoke with actual model calls on a disposable dirty Git tree."""

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import tempfile
from pathlib import Path

import mcp


async def check(root, app, model, phase, agy):
    project = root / "Sample code"
    project.mkdir()
    cli = Path(app).resolve() / "Contents/Resources/engine/agent-routes"
    env = {
        "HOME": str(Path.home()),
        "PATH": os.environ["PATH"],
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_STATE_HOME": str(root / "state"),
    }
    if not agy and "CODEX_HOME" in os.environ:
        env["CODEX_HOME"] = os.environ["CODEX_HOME"]

    def run(*cmd):
        return subprocess.check_output(cmd, cwd=project, env=env, timeout=12, text=True)

    run("git", "init", "--template=", "-q")
    source = project / "marker.txt"
    source.write_text("before\n")
    (project / "AGENTS.md").write_text("Use local file tools only.\n")
    run("git", "add", "marker.txt", "AGENTS.md")
    run(
        "git",
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        "init",
    )
    marker = secrets.token_hex(12)
    source.write_text(marker + "\n")
    before = run("git", "status", "--porcelain")
    settings = root / "config/agent-routes/config.json"
    settings.parent.mkdir(parents=True)
    kinds = ["agy"] if agy else ["codex", "hermes"]
    route = "work-neon" if agy else "pair"
    config = {
        "projects": {str(project): agy},
        "access": {} if agy else {str(project): ["codex"]},
        "tray": False,
        "timeout_minutes": 3,
        "targets": {
            k: {
                "name": k,
                "kind": k,
                "model": model,
                "codex_login": k == "hermes",
                "google_login": agy,
                "effort": "xhigh" if agy else "low",
                "deep": "xhigh" if agy else "low",
            }
            for k in kinds
        },
        "routes": {route: {"name": route, "members": kinds}},
    }
    settings.write_text(json.dumps(config))
    server = mcp.StdioServerParameters(command=str(cli), args=["mcp"], env=env, cwd="/")
    async with (
        mcp.stdio_client(server) as streams,
        mcp.ClientSession(*streams) as session,
    ):
        await session.initialize()

        async def tool(name, **args):
            r = await session.call_tool("routes_" + name, args)
            if r.is_error:
                raise RuntimeError(r.content[0].text[:200])
            return r.structured_content or json.loads(r.content[0].text)

        assert str(project) in (await tool("list"))["projects"]
        tasks = [
            {
                "goal": f"Read marker.txt. Copy its contents as a single line into {k}.txt with the file tools. Include the marker in the report.",
                "paths": [k + ".txt"],
            }
            for k in kinds
        ]
        if phase == "review":
            tasks = [
                {
                    "goal": "Read marker.txt and the diff and include the exact current marker in the report."
                }
            ]
        batch = await tool(
            "start", project=str(project), route=route, tasks=tasks, phase=phase
        )
        key = batch["id"]
        previous = []
        try:
            async with asyncio.timeout(200):
                while not batch["finished"]:
                    states = [w["state"] for w in batch["workers"]]
                    if states != previous:
                        print(phase, states, flush=True)
                    previous = states
                    await asyncio.sleep(1)
                    batch = await tool("status", run_id=key)
        finally:
            if not batch["finished"]:
                await tool("cancel", run_id=key)
        events = (await tool("events", run_id=key, limit=100))["events"]
        for w in batch["workers"]:
            n = w["worker"]
            print(
                w["name"],
                w["state"],
                w.get("error", ""),
                [
                    (e["tool"], e["status"])
                    for e in events
                    if e["worker"] == n and e["event"] == "tool"
                ],
            )
        assert batch["completed"] == len(kinds)
        for n, k in enumerate(kinds, 1):
            result = await tool("result", run_id=key, worker=n)
            assert marker in result["report"], f"{k} returned no marker"
            if phase == "implement":
                patch = Path(result["patch"])
                assert patch.is_relative_to(root) and result["files"] == [k + ".txt"]
                assert "+" + marker in patch.read_text().splitlines()
                run("git", "apply", "--check", str(patch))
                print(k, "patch valid")
            else:
                print(k, "review confirmed")
        assert (
            source.read_text() == marker + "\n"
            and run("git", "status", "--porcelain") == before
        )
        print("Original tree unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Uses your Codex or Google login and real model quota."
    )
    parser.add_argument("app", type=Path)
    parser.add_argument("phase", choices=["implement", "review"])
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--agy", action="store_true", help="Run Antigravity with Google OAuth"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(
            check(Path(folder).resolve(), args.app, args.model, args.phase, args.agy)
        )
