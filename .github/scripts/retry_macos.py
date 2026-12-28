"""Retry only a macOS push that never acquired a GitHub-hosted runner."""

import argparse
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone

DELAYS_MINUTES = (15, 45, 120)
ALLOCATION_FAILURE = "The job was not acquired by Runner of type hosted even after multiple attempts"


def latest_push(get):
    runs = get("actions/workflows/macos.yml/runs?event=push&branch=main&per_page=1")
    return next(iter(runs["workflow_runs"]), None)


def allocation_failed(get, run_id, attempt, *, planning):
    result = get(f"actions/runs/{run_id}/attempts/{attempt}/jobs")
    jobs = {job["name"]: job for job in result["jobs"]}
    if result["total_count"] != 2 or jobs.keys() != {"build", "release"}:
        return False
    if any(job["run_attempt"] != attempt or job["status"] != "completed" for job in jobs.values()):
        return False
    build = jobs["build"]
    if not (
        jobs["release"]["conclusion"] == "skipped"
        and build["labels"] == ["macos-26"]
        and build["conclusion"] == "cancelled"
        and build["runner_id"] == 0
        and build["steps"] == []
    ):
        return False

    check_id = int(build["check_run_url"].rsplit("/", 1)[-1])
    # A completion event may arrive before the annotation is visible.
    # Only the read-only planning job waits for missing failure details.
    path = f"check-runs/{check_id}/annotations?per_page=100"
    notes = get(path)
    if planning and len(notes) < 100 and not any(n["annotation_level"] == "failure" for n in notes):
        time.sleep(15)
        notes = get(path)
    # Fail closed on ambiguous or potentially paginated results.
    failures = [n["message"] for n in notes if n["annotation_level"] == "failure"]
    return len(notes) < 100 and failures == [ALLOCATION_FAILURE]


def same_failed_attempt(run, original):
    return (
        run and run["id"] == original["id"] and run["run_attempt"] == original["run_attempt"]
        and run["status"] == "completed" and run["conclusion"] == "failure"
    )


def retry_candidate(get, repo, sha, now, *, source=None, planning=False):
    run = latest_push(get)
    if not run or not (
        run["event"] == "push" and run["head_branch"] == "main"
        and run["head_repository"]["full_name"] == repo
        and run["head_sha"] == sha
        and run["path"] == ".github/workflows/macos.yml"
        and run["status"] == "completed" and run["conclusion"] == "failure"
    ):
        return None

    attempt = run["run_attempt"]
    # A delayed completion event must never authorize a different attempt,
    # even if a manual rerun reused the same commit and workflow run ID.
    if planning and not source:
        return None
    if source is not None and not (
        same_failed_attempt(source, run) and source["event"] == "push"
        and source["head_repository"]["full_name"] == repo
        and source["head_branch"] == "main" and source["head_sha"] == sha
    ):
        return None
    if not 1 <= attempt <= len(DELAYS_MINUTES):
        return None
    expires = datetime.fromisoformat(run["created_at"]) + timedelta(hours=12)
    due = datetime.fromisoformat(run["updated_at"]) + timedelta(minutes=DELAYS_MINUTES[attempt - 1])
    if now > expires or due > expires:
        return None
    if not planning and now < due:
        return None

    run_id = int(run["id"])
    if not allocation_failed(get, run_id, attempt, planning=planning):
        return None
    tag = f"macos-v1.0.{int(run['run_number'])}"
    if any(ref["ref"] == f"refs/tags/{tag}" for ref in get(f"git/matching-refs/tags/{tag}")):
        return None

    # Recheck after the API calls in case of a new push or manual retry.
    if same_failed_attempt(latest_push(get), run) and get("git/ref/heads/main")["object"]["sha"] == sha:
        return run_id, due
    return None


def wait_until_due(get, source, due):
    # Only the read-only workflow_run job waits. Stop early if a push or
    # another retry superseded this attempt during a long backoff.
    while True:
        remaining = (due - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            return True
        time.sleep(min(remaining, 300))
        if not same_failed_attempt(latest_push(get), source):
            return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait", action="store_true", help="Only wait for the originating failure to become due")
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    prefix = f"repos/{repo}/"
    event = os.environ["GITHUB_EVENT_NAME"]
    if event == "workflow_run":
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as payload:
            data = json.load(payload)
        if data.get("action") != "completed" or not data.get("workflow_run"):
            raise SystemExit("Expected a completed workflow run")
        source = data["workflow_run"]
    elif event == "schedule" and not args.wait:
        source = None
    else:
        raise SystemExit("Expected a macOS completion or a scheduled check")

    def get(path):
        return json.loads(subprocess.check_output(["gh", "api", "--method", "GET", prefix + path]))

    candidate = retry_candidate(
        get, repo, os.environ["GITHUB_SHA"], datetime.now(timezone.utc), source=source, planning=args.wait,
    )
    if candidate is None:
        print("No macOS allocation failure eligible for retry.")
        return
    run_id, due = candidate
    if args.wait:
        print(f"Waiting for macOS run {run_id} until {due.isoformat()}", flush=True)
        if wait_until_due(get, source, due):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                print("ready=true", file=output)
        return
    print(f"Retrying macOS run {run_id} after runner allocation failed.")
    # Neither job ran. GitHub marks build as cancelled, not as a failed job.
    subprocess.run(
        ["gh", "api", "--method", "POST", "--silent", prefix + f"actions/runs/{run_id}/rerun"],
        check=True,
    )


if __name__ == "__main__":
    main()
