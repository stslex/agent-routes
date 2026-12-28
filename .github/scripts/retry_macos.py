"""Retry only a macOS push that never acquired a GitHub-hosted runner."""

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

DELAYS_MINUTES = (15, 45, 120)
ALLOCATION_FAILURE = "The job was not acquired by Runner of type hosted even after multiple attempts"


def latest_push(get):
    runs = get("actions/workflows/macos.yml/runs?event=push&branch=main&per_page=1")
    return next(iter(runs["workflow_runs"]), None)


def allocation_failed(get, run_id, attempt):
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
    notes = get(f"check-runs/{check_id}/annotations?per_page=100")
    # Fail closed on ambiguous or potentially paginated results.
    failures = [n["message"] for n in notes if n["annotation_level"] == "failure"]
    return len(notes) < 100 and failures == [ALLOCATION_FAILURE]


def retry_candidate(get, repo, sha, now):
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
    if not 1 <= attempt <= len(DELAYS_MINUTES):
        return None
    if now - datetime.fromisoformat(run["created_at"]) > timedelta(hours=12):
        return None
    if now - datetime.fromisoformat(run["updated_at"]) < timedelta(minutes=DELAYS_MINUTES[attempt - 1]):
        return None

    run_id = int(run["id"])
    if not allocation_failed(get, run_id, attempt):
        return None
    tag = f"macos-v1.0.{int(run['run_number'])}"
    if any(ref["ref"] == f"refs/tags/{tag}" for ref in get(f"git/matching-refs/tags/{tag}")):
        return None

    # Recheck after the API calls in case of a new push or manual retry.
    current = latest_push(get)
    if (
        current and current["id"] == run_id and current["run_attempt"] == attempt
        and current["status"] == "completed" and current["conclusion"] == "failure"
        and get("git/ref/heads/main")["object"]["sha"] == sha
    ):
        return run_id
    return None


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    prefix = f"repos/{repo}/"

    def get(path):
        return json.loads(subprocess.check_output(["gh", "api", "--method", "GET", prefix + path]))

    run_id = retry_candidate(get, repo, os.environ["GITHUB_SHA"], datetime.now(timezone.utc))
    if run_id is None:
        print("No macOS allocation failure eligible for retry.")
        return
    print(f"Retrying macOS run {run_id} after runner allocation failed.")
    # Neither job ran. GitHub marks build as cancelled, not as a failed job.
    subprocess.run(
        ["gh", "api", "--method", "POST", "--silent", prefix + f"actions/runs/{run_id}/rerun"],
        check=True,
    )


if __name__ == "__main__":
    main()
