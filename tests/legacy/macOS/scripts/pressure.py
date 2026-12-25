"""Measure supervisor preparation on macOS without client executables or account access."""

import asyncio
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def setup(base):
    from agent_routes import config, history

    config.HOME = history.STATE = base
    history.RUNS = base / "runs"
    config.CONFIG = base / "config.json"


def git(repo, *args):
    subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                    *args], cwd=repo, check=True, stdout=subprocess.DEVNULL,
                   env={"PATH": os.environ["PATH"], "HOME": str(repo.parent),
                        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})


def fixture(base):
    from agent_routes import config

    setup(base)
    repo = base / "project"
    repo.mkdir()
    git(repo, "init", "-q", "--template=")
    for i in range(1600):
        file = repo / f"module-{i // 40}/src/Example{i}.kt"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(f"// Example {i}\n".encode().ljust(16384, b" "))
    git(repo, "add", ".")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-qm", "Synthetic baseline")
    with (repo / "module-0/src/Example0.kt").open("ab") as file:
        file.write(b"// edit\n")
    settings = config.defaults()
    settings.tray = False
    settings.projects[str(repo)] = True
    config.save(settings)


def worker(base, phase, index):
    from agent_routes import jobs, permissions

    setup(base)
    started = time.monotonic()

    async def simulated(job, info):
        # Reproduce the Mac read-only copy or editable tree up to client startup.
        shutil.copytree(job.parent / "source", job / "workspace")
        if phase == "review":
            shutil.copyfile(job.parent / "changes.diff", job / "workspace/.agent-routes.diff")
        jobs.event(job, "state", state="working")
        (base / f"ready{index}").write_text(json.dumps([info["id"], time.monotonic() - started]))
        await asyncio.sleep(90)

    task = jobs.Task(goal="Synthetic case", paths=["module-0"] if phase == "implement" else [])
    with (patch.object(jobs, "execute", simulated), patch.object(jobs, "launch_cli"),
          patch.object(jobs.sandbox, "backend"),
          patch.object(permissions, "assess", return_value={
              "glm": permissions.Recipient("Fixture", "Fixture", fingerprint="a" * 64)
          })):
        run = jobs.start("work-glm", base / "project", phase, [task])
        asyncio.run(jobs.work(run["id"]))
        assert jobs.status(run["id"])["workers"][0]["state"] == "cancelled"


def measure(base, phase, count):
    from agent_routes import bar, config, history, jobs, panel

    setup(base)
    runs = history.RUNS
    runs.mkdir()
    children = []
    markers = [base / f"ready{i}" for i in range(count)]
    try:
        for i in range(count):
            children.append(subprocess.Popen(
                [sys.executable, __file__, str(base), phase, str(i)], cwd=ROOT,
            ))
        rss = 0
        cutoff = time.monotonic() + 90
        while True:
            if time.monotonic() > cutoff or any(c.poll() is not None for c in children):
                raise RuntimeError("Fixture supervisor stopped or timed out")
            sample = subprocess.check_output(
                ["ps", "-o", "rss=", "-p", ",".join(str(c.pid) for c in children)])
            rss = max(rss, sum(int(x) for x in sample.split()))
            if all(p.exists() and p.stat().st_size for p in markers):
                break
            time.sleep(0.05)
        ids, times = zip(*(json.loads(p.read_text()) for p in markers), strict=True)
        disk = int(subprocess.check_output(["du", "-sk", str(runs)]).split()[0])
        run = history.status(ids[0])
        for i in range(26):
            name = f"{i:016x}"
            folder = runs / name
            config.write_json(folder / "run.json", {**run, "id": name, "created": time.time()})
            config.write_json(folder / "1/status.json", {**run["workers"][0], "state": "done"})
        start = time.monotonic()
        menu = bar.summarize(history.ActivityRuns(limit=6).read(), time.time())
        activity = panel.Session().snapshot()
        delay = (time.monotonic() - start) * 1000
        assert set(ids) <= {w["run"] for w in menu["workers"]}
        assert set(ids) <= {w["run"] for w in activity["workers"] if w["live"]}
        start = time.monotonic()
        for rid in ids:
            jobs.cancel(rid, 1)
        for child in children:
            assert child.wait(timeout=20) == 0
        cleanup = time.monotonic() - start
        for rid in ids:
            assert not any((runs / rid / path).exists() for path in
                           ("source", "index.git", "changes.diff", "1/workspace", "1/spec.json"))
        return [max(times), rss / 1024, disk / 1024, delay, cleanup]
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait()
        for p in markers:
            p.unlink(missing_ok=True)
        shutil.rmtree(runs)


def main():
    if len(sys.argv) == 4:
        return worker(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
    print("phase,overlap,ready_s,peak_supervisor_MiB,ready_disk_MiB,history_ms,cancel_s")
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        fixture(base)
        for phase in ("investigate", "review", "implement"):
            for count in (1, 2):
                samples = [measure(base, phase, count) for _ in range(3)]
                stats = [f"{statistics.median(s):.2f} ({min(s):.2f}–{max(s):.2f})"
                         for s in zip(*samples, strict=True)]
                print(phase, count, *stats, sep=",", flush=True)


if __name__ == "__main__":
    main()
