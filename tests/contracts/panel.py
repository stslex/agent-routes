"""Run the test build against disposable catalogs, including entry-scoped edits."""

import copy
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

engine = Path(os.environ.get("AR_BIN", "target/debug/agent-routes")).resolve()
panel = Path(os.environ.get("AR_PANEL", "build/ui-test/agent-routes-panel")).resolve()
with tempfile.TemporaryDirectory() as home:
    conf = Path(home) / ".config"
    env = dict(
        os.environ,
        HOME=home,
        CODEX_HOME=home + "/.codex",
        XDG_CONFIG_HOME=str(conf),
        XDG_STATE_HOME=home + "/.state",
        XDG_CACHE_HOME=home + "/.cache",
        QT_QPA_PLATFORM="offscreen",
        QT_QUICK_BACKEND="software",
        LANG="C",
        AGENT_ROUTES_BIN=str(engine),
    )
    path = conf / "agent-routes/config.json"
    path.parent.mkdir(parents=True)
    cache = Path(env["CODEX_HOME"]) / "models_cache.json"
    cache.parent.mkdir()
    cache.write_text(
        json.dumps(
            {"models": [
                {"slug": "fixture", "supported_reasoning_levels": ["low", {"effort": "high"}]},
                {"slug": "hidden", "hidden": True},
            ]}
        )
    )

    # A cached Antigravity catalog with a deliberately unavailable refresh.
    # Always shadow any real signed-in client when exercising this editor.
    fake = Path(home).resolve() / "agy"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o700)
    # Exercise account-bound project access without any live account or worker.
    (Path(home) / "code").mkdir()
    (fake.parent / "codex").symlink_to(fake)
    (fake.parent / "opencode").symlink_to(fake)
    (fake.parent / "socat").symlink_to(fake)
    env["ZAI_API_KEY"] = "synthetic"
    (cache.parent / "auth.json").write_text(json.dumps({
        "tokens": {"account_id": "synthetic", "access_token": "synthetic"}
    }))
    env["PATH"] = str(fake.parent) + os.pathsep + env["PATH"]
    scope = json.dumps([str(fake), "", False, None, None], separators=(",", ":"))
    key = hashlib.sha256(scope.encode()).hexdigest()
    model_cache = Path(env["XDG_STATE_HOME"]) / "agent-routes/agy-models-v1"
    model_cache.mkdir(parents=True)
    (model_cache / f"{key}.json").write_text(json.dumps({
        "models": ["gemini-4-neon", "gemini-4-carbon", "gemini-helium", "gemini-4-hydrogen",
                   "gemini-pro-orchestrator-neon", "gemini-pro-orchestrator", "claude-opus-5-5", "claude-sonnet-5-5"],
        "model_levels": {"gemini-4-neon": ["low", "medium", "high", "xhigh"]},
    }))

    (path.parent / "appearance.ini").write_text(
        "[General]\ntheme="
        + os.environ.get("AR_THEME", "light")
        + "\nlanguage="
        + os.environ.get("AR_LANGUAGE", "en")
        + "\n"
    )

    def people(offset):
        return [
            {
                "id": f"{i + offset:032x}",
                "integration": "test",
                "name": "Repeated",
                "model": "offline" if i % 2 else None,
                "effort": "high" if i % 3 else None,
            }
            for i in range(100)
        ]

    def members(doc):
        return doc["routes"]["team"]["participants"], doc["workflows"]["review"][
            "graph"
        ]["nodes"][0]["participants"]

    config = {
        "version": 2,
        "name": "Fixture",
        "timeout_minutes": 10,
        "tray": False,
        "targets": {
            "test": {"name": "Test", "kind": "codex"},
            "zz-agy": {"name": "Antigravity", "kind": "agy"},
            "zz-mac": {"name": "Imported", "kind": "hermes", "codex_login": True},
            "zz-zai": {"name": "Two accounts", "kind": "zai"},
        },
        "routes": {"team": {"name": "Team", "participants": people(1)}},
        "workflows": {
            "sibling": {
                "key": "f" * 32,
                "name": "Sibling",
                "graph": {"kind": "workflow", "nodes": []},
            },
            "review": {
                "name": "Review",
                "key": "e" * 32,
                "graph": {
                    "kind": "workflow",
                    "nodes": [
                        {
                            "id": "check",
                            "outcome": "Inspect",
                            "acceptance": "Report",
                            "phase": "implement",
                            "participants": people(101),
                            "writes": [" src/app "],
                        },
                        {
                            "id": "follow",
                            "phase": "review",
                            "reads": [" src/a", "   "],
                            "requires": ["check"],
                            "reviews": "check",
                            "lead": True,
                        },
                    ],
                },
            },
        },
    }
    review = config["workflows"]["review"]
    variant = copy.deepcopy(review["graph"])
    variant["groups"] = {" review ": 1}
    variant["nodes"][0]["participants"][0]["group"] = " review "
    review["variants"] = [review["graph"], variant]
    path.write_text(json.dumps(config))
    archive = path.parent / "archive-v2.json"
    archive.write_text(
        json.dumps(
            [
                {
                    "id": "a" * 32,
                    "group": "targets",
                    "key": "spare",
                    "deleted_at": 1700000000000,
                    "value": {"name": "Spare", "kind": "codex"},
                }
            ]
        )
    )
    subprocess.run([engine, "status"], env=env, check=True, stdout=subprocess.DEVNULL)
    with sqlite3.connect(Path(home) / ".state/agent-routes/v2/history.sqlite3") as db:
        for i, (command, lead, title, phase) in enumerate(
            [
                ("review", "Codex", "Check login flow", "review"),
                ("team", "Hermes", "Trace a flaky test", "investigate"),
                ("docs", "OpenCode", "Update setup guide", "implement"),
            ]
        ):
            run = f"{i + 1:032x}"
            info = {
                "invocation_id": run,
                "run_id": run,
                "command_id": command,
                "host": lead,
                "lead_model": "Example Pro",
                "title": title,
                "phase": phase,
                "attempt": 1,
                "workspace": "/work/example",
            }
            db.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                (
                    run,
                    "local",
                    run,
                    "test",
                    json.dumps(info),
                    1700000000000 - i * 3600000,
                    None,
                ),
            )
            for n, name in enumerate(["Research", "Verification"], 1):
                worker = {
                    "name": name,
                    "integration": "test",
                    "participant_id": f"{n:08x}" + "a" * 16 + f"{n:08x}",
                    "recipient": {
                        "model": "Model " + str(n),
                        "provider": "Example",
                        "effort": "high",
                        "profile": "work",
                        "funding": "API",
                    },
                }
                result = Path(home) / ".state/agent-routes/v2" / run / str(n)
                result.mkdir(parents=True)
                usage = {
                    "input_tokens" if n == 1 else "input": 1000 * (i + 1) * n,
                    "output": 200 * n,
                    "cache": {"read": 100, "write": 10},
                    "partial": i == 2,
                }
                (result / "result.json").write_text(json.dumps({"usage": usage}))
                db.execute(
                    "INSERT INTO jobs VALUES(?,?,?,?,?,?)",
                    (
                        run,
                        n,
                        run + str(n),
                        "completed",
                        json.dumps(worker),
                        1700000000000,
                    ),
                )
            if i == 1:
                # The final event must still be visible past the API's 200-row limit.
                db.executemany(
                    "INSERT INTO events(run,worker,at,body) VALUES(?,?,?,?)",
                    [(run, 1, 1699999999000, '{"state":"running"}')] * 200,
                )
            db.execute(
                "INSERT INTO events(run,worker,at,body) VALUES(?,?,?,?)",
                (
                    run,
                    1,
                    1700000000000,
                    json.dumps({"state": "completed", "message": "Result ready"}),
                ),
            )
    # The offscreen binary allows the tray startup path even without a shell.
    # An unreachable panel must release its lock on disabled tray or load error.
    for contents in ("{", json.dumps(config)):
        path.write_text(contents)
        hidden = subprocess.run(
            [panel, "--tray"],
            cwd=home,
            env=env,
            capture_output=True,
            text=True,
            timeout=8,
        )
        assert not hidden.returncode and "qrc:/" not in hidden.stderr, hidden.stderr
        assert path.read_text() == contents
        assert not (path.parent / "ui.lock").exists()
    if os.environ.get("AR_WAYLAND") == "1":
        env["QT_QPA_PLATFORM"] = "wayland"
        del env["QT_QUICK_BACKEND"]
    # Simulate another process registering and completing a job while the
    # panel is open. Each commit waits for the UI to observe the last one.
    def publish(state):
        run = f"{4:032x}"
        now = time.time_ns() // 1_000_000
        with sqlite3.connect(Path(home) / ".state/agent-routes/v2/history.sqlite3") as db:
            if state == "remove":
                db.execute("DELETE FROM events WHERE run=?", (run,))
                db.execute("DELETE FROM jobs WHERE run=?", (run,))
                db.execute("DELETE FROM runs WHERE id=? OR owner='archive-fixture'", (run,))
                return
            if state == "queued":
                # Exercise a full history window, including insertion and removal.
                for i in range(5, 201):
                    older = f"{i:032x}"
                    db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                               (older, "archive-fixture", older, "test",
                                json.dumps({"run_id": older, "title": f"Older {i}"}), i, None))
                info = {"run_id": run, "invocation_id": run, "host": "Test",
                        "title": "New assignment", "phase": "implement"}
                db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?)",
                           (run, "local", run, "test", json.dumps(info), now, None))
                db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?)",
                           (run, 1, run, state, '{"name":"Live worker"}', now))
            else:
                assert state in ("running", "failed")
                db.execute("UPDATE jobs SET state=?, updated=? WHERE run=?", (state, now, run))
            db.execute("INSERT INTO events(run,worker,at,body) VALUES(?,1,?,?)",
                       (run, now, json.dumps({"state": state})))

    with subprocess.Popen(
        [panel],
        cwd=os.environ.get("AR_SHOTS", home),
        env=env,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
        deadline = time.monotonic() + 25
        marker = Path(home) / "publish-state"
        while True:
            try:
                _, log = proc.communicate(timeout=0.01)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() > deadline:
                    proc.kill()
                    raise
                if marker.is_file() and (state := marker.read_text()):
                    marker.unlink()
                    publish(state)
        assert not proc.returncode and "qrc:/" not in log, (proc.returncode, log)
        print(" · ".join(line for line in log.splitlines() if line.startswith("Activity ")))
    saved = json.loads(path.read_text())
    assert saved["timeout_minutes"] == 17
    assert "team" not in saved["routes"] and "test" not in saved["targets"]
    team = saved["routes"]["other-team"]
    assert team["calls"] == 4294967295 and team["name"] == "test"
    assert team["groups"] == {"review": 2}
    assert team["participants"][-1]["group"] == "review"
    assert saved["targets"]["spare"]["name"] == "Spare"
    assert "lab" not in saved["targets"]
    assert saved["targets"]["renamed-lab"]["name"] == "local lab"
    assert saved["targets"]["renamed-lab"]["profile"] == "science"
    assert json.loads(archive.read_text()) == []
    assert saved["targets"]["zz-mac"]["codex_login"]
    workflow_set = saved["workflows"]["demo"]
    assert workflow_set["name"] == "Demo" and workflow_set["graph"]["kind"] == "multi"
    assert workflow_set["graph"]["workflows"] == ["review"]
    chosen = saved["workflows"]["review"]
    assert not chosen["variants"] and chosen["graph"]["groups"] == {" review ": 1}
    first, second = chosen["graph"]["nodes"]
    assert first["participants"][-1]["group"] == " review "
    assert first["id"] == "renamed" and second["requires"] == ["renamed"]
    assert second["reviews"] == "renamed"
    assert first["reads"] == ["src/file,name.swift", "src/file name.swift", "src/a"]
    assert first["writes"] == [" src/app ", "c,d"]
    assert second["reads"] == [" src/a", "   "]
    assert chosen["name"] == "test" and first["routes"] == ["other-team"]
    for before, after in zip(members(config), (team["participants"], first["participants"])):
        for person in before:
            person["integration"] = "new-test"
        before[0]["model"] = "typed"
        before[50]["name"] = "Changed"
        assert len(after) == 100
        assert all(
            all(b[k] == v for k, v in a.items())
            for a, b in zip(reversed(before), after)
        ), after[49]
    print(
        "Qt panel · six sections, 100 participants, graph edits, usage, archive and preferences passed"
    )
