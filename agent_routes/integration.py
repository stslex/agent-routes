"""Private, bounded preimages and postimages of managed changes."""

import base64
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

from . import config, history, ownership, test_reports, workspace
from .permissions import PlanError, digest

ERROR = (
    "integration_required. Inspect and reintegrate the accepted patch or use "
    "coordinate preview-replacement for a manual edit."
)
LIMIT = 32 * 1024**2
ENCODED_LIMIT = 48 * 1024**2
RETENTION = 30 * 86400
FILE_LIMIT = 128


class MissingEvidence(PlanError):
    """The original result cannot be reconstructed from authenticated inputs."""


def image(root, name):
    """Only absence or a single regular file with a Git mode is admissible."""
    if not workspace.safe(name):
        raise ValueError("Unsafe change path.")
    try:
        raw, mode = test_reports.read_regular(root, name, workspace.MAX_FILE)
    except FileNotFoundError:
        return None
    return {
        "mode": "100755" if mode & 0o111 else "100644",
        "data": base64.b64encode(raw).decode(),
    }


def content(item):
    return base64.b64decode(item["data"], validate=True)


def _identity(row):
    return digest(
        [
            row.get(k)
            for k in (
                "origin",
                "previous",
                "workflow",
                "task",
                "handle",
                "generation",
                "consent",
                "inputs",
                "writes",
                "patch_sha256",
            )
        ]
    )


def _directory(project):
    return ownership.folder(project) / "images"


def _prune(directory):
    total = 0
    for path in directory.glob("*.json"):
        stat = path.lstat()
        if stat.st_mtime < time.time() - RETENTION:
            path.unlink(missing_ok=True)
        else:
            total += stat.st_size
    return total


def publish(project, journal, row, pairs):
    """Under the publication lock. The atomic journal write makes the images visible."""
    payload = json.dumps({"binding": _identity(row), "files": pairs}).encode()
    directory = _directory(project)
    if len(payload) > ENCODED_LIMIT or _prune(directory) + len(payload) > 256 * 1024**2:
        raise PlanError("Private integration evidence limit reached.")
    path = directory / (_identity(row) + ".json")
    row["image_sha256"] = hashlib.sha256(payload).hexdigest()
    row["image_time"] = time.time()
    config.atomic(path, payload)
    try:
        ownership.save(project, journal)
    except Exception:
        path.unlink(missing_ok=True)
        raise


def capture(info, job, result):
    """Seal both worker views before the workspace and the private index disappear."""
    project = info["project"]
    names = result["files"]
    if not names or len(names) > FILE_LIMIT:
        raise PlanError("A managed patch must change between 1 and 128 files.")
    pairs = {}
    total = 0
    for name in names:
        pair = [image(job.parent / "source", name), image(job / "workspace", name)]
        total += sum(len(v["data"]) for v in pair if v)
        if pair[0] == pair[1] or total > 4 * ((LIMIT + 2) // 3):
            raise PlanError("Invalid or oversized integration evidence.")
        pairs[name] = pair
    with ownership.locked(project):
        journal = ownership.load(project)
        row = ownership.lookup(journal, info["id"], info["managed"]["generation"])
        if row.get("image_sha256") or row["state"] not in ("queued", "running"):
            raise PlanError("Closed implementation generation.")
        row["patch_sha256"] = result["sha256"]
        publish(project, journal, row, pairs)


def load(project, row):
    """Authenticate the artifact and its assignment before inspecting the live paths."""
    try:
        sha = row["patch_sha256"]
        if row.get("origin") != "manual":
            folder = history.directory(row["handle"], 1).relative_to(history.RUNS)
            patch = test_reports.read(
                history.RUNS, str(folder / "changes.patch"), ENCODED_LIMIT
            )
            result = json.loads(
                test_reports.read(
                    history.RUNS, str(folder / "result.json"), ENCODED_LIMIT
                )
            )
            if hashlib.sha256(patch).hexdigest() != sha or result["sha256"] != sha:
                raise ValueError
        directory = _directory(project)
        name = _identity(row) + ".json"
        if row["image_time"] < time.time() - RETENTION:
            (directory / name).unlink(missing_ok=True)
            raise ValueError
        raw = test_reports.read(directory, name, ENCODED_LIMIT)
        if hashlib.sha256(raw).hexdigest() != row["image_sha256"]:
            raise ValueError
        saved = json.loads(raw)
        pairs = saved["files"]
        if saved["binding"] != _identity(row) or not pairs:
            raise ValueError
        if row.get("origin") == "manual":
            if digest(pairs) != sha:
                raise ValueError
        elif list(pairs) != result["files"]:
            raise ValueError
        for path in pairs:
            if not workspace.safe(path) or not any(
                Path(path).is_relative_to(p) for p in row["writes"]
            ):
                raise ValueError
        return pairs
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise MissingEvidence(
            "integration_required. Cannot verify the saved patch and images. Restore intact "
            "evidence or use a fresh authorized workflow for legacy or expired results."
        ) from exc


def _preserved(before, after, live):
    if live == after:
        return True
    if not before or not after or not live or live["mode"] != after["mode"]:
        return False
    # Compare the gaps between consecutive, unique, unchanged lines. A gap
    # containing any part of the delta must survive *between the same anchors*.
    # Sentinels keep unanchored prefixes and suffixes tied to their file edge.
    lines = []
    for item in (before, after, live):
        raw = content(item)
        if b"\0" in raw or raw.count(b"\n") + raw.count(b"\r") > 100_000:
            return False
        lines.append(raw.splitlines(keepends=True))
    original, delivered, current = lines
    if original == delivered:
        return False
    old, new, now = map(Counter, lines)
    anchors = {s for s in old if s.strip() and old[s] == new[s] == 1}
    if not anchors:
        return False
    positions = [{s: i for i, s in enumerate(seq) if s in anchors} for seq in lines]
    left, right, found = positions
    if list(left) != list(right):
        return False
    # Moving an entire anchored block past another surviving landmark is
    # not a line offset. Keep the relative order of every surviving anchor.
    if [k for k in left if k in found] != list(found):
        return False
    a = b = -1
    previous = None
    end = -1
    for anchor in [*left, None]:
        x = left.get(anchor, len(original))
        y = right.get(anchor, len(delivered))
        if original[a + 1 : x] != delivered[b + 1 : y]:
            if any(k is not None and now[k] != 1 for k in (previous, anchor)):
                return False
            start = found.get(previous, -1)
            finish = found.get(anchor, len(current))
            if (
                start < end
                or finish <= start
                or current[start + 1 : finish] != delivered[b + 1 : y]
            ):
                return False
            end = finish
        a, b, previous = x, y, anchor
    return True


def current(project, pairs):
    """Only credit live files that can still enter the filtered worker tree."""
    try:
        names = workspace.split(
            workspace.git(
                project,
                "ls-files",
                "--cached",
                "--others",
                "--exclude-standard",
                "-z",
                "--",
                *(":(literal)" + path for path in pairs),
            )
        )
        files = {}
        size = 0
        for path in pairs:
            live = image(project, path)
            if live:
                size += len(live["data"])
            if size > ENCODED_LIMIT or (live and path not in names):
                raise PlanError(ERROR)
            files[path] = live
        return files
    except (OSError, ValueError) as exc:
        raise PlanError(ERROR) from exc


def preserved(pairs, files):
    return all(
        _preserved(before, after, files[path])
        for path, (before, after) in pairs.items()
    )


def integrated(project, row):
    pairs = load(project, row)
    if not preserved(pairs, current(project, pairs)):
        raise PlanError(ERROR)
    return row["patch_sha256"]
