"""Run the test build against disposable catalogs, including entry-scoped edits."""

import json
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path

engine = Path(os.environ.get("AR_BIN", "target/debug/agent-routes")).resolve()
panel = Path(os.environ.get("AR_PANEL", "build/ui-test/agent-routes-panel")).resolve()
with tempfile.TemporaryDirectory() as home:
    conf = Path(home) / ".config"
    env = dict(
        os.environ,
        HOME=home,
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
            "zz-mac": {"name": "Imported", "kind": "hermes", "codex_login": True},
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
                        },
                        {
                            "id": "follow",
                            "phase": "review",
                            "requires": ["check"],
                            "reviews": "check",
                            "lead": True,
                        },
                    ],
                },
            },
        },
    }
    path.write_text(json.dumps(config))
    subprocess.run([engine, "status"], env=env, check=True, stdout=subprocess.DEVNULL)
    with sqlite3.connect(Path(home) / ".state/agent-routes/v2/history.sqlite3") as db:
        for i, (command, lead, title, phase) in enumerate(
            [
                ("review", "Codex", "Check the login changes", "review"),
                ("team", "Hermes", "Investigate a flaky test", "investigate"),
                ("docs", "OpenCode", "Update the setup guide", "implement"),
            ]
        ):
            run = f"{i + 1:032x}"
            info = {
                "invocation_id": run,
                "run_id": run,
                "command_id": command,
                "host": lead,
                "lead_model": "Lead model",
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
                    "participant_id": f"{n:08x}" + "a" * 24,
                    "recipient": {
                        "model": "Model " + str(n),
                        "provider": "Example",
                        "effort": "high",
                        "profile": "work",
                        "funding": "API",
                    },
                }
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
            check=True,
        )
        assert "qrc:/" not in hidden.stderr, hidden.stderr
        assert path.read_text() == contents
        assert not (path.parent / "ui.lock").exists()
    with subprocess.Popen(
        [panel],
        cwd=os.environ.get("AR_SHOTS", home),
        env=env,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
        _, log = proc.communicate(timeout=14)
        assert not proc.returncode and "qrc:/" not in log, (proc.returncode, log)
    saved = json.loads(path.read_text())
    assert saved["timeout_minutes"] == 17
    assert saved["targets"]["zz-mac"]["codex_login"]
    first, second = saved["workflows"]["review"]["graph"]["nodes"]
    assert first["id"] == "renamed" and second["requires"] == ["renamed"]
    assert second["reviews"] == "renamed"
    assert first["reads"] == ["a", "b"] and first["writes"] == ["c"]
    for before, after in zip(members(config), members(saved)):
        before[0]["model"] = "typed"
        before[50]["name"] = "Changed"
        assert len(after) == 100
        assert all(
            all(b[k] == v for k, v in a.items())
            for a, b in zip(reversed(before), after)
        ), after[49]
    print(
        "Qt panel · 100 participants, edits, filters, recovery and preferences passed"
    )
