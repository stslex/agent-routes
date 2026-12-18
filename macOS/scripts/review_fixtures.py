"""Generate and validate the six isolated, synthetic Git changes for issue #10.

No network, client configuration or model calls. Only SPEC.md and the candidate
file go into each checkout. The reproductions stay here, outside every case.
"""

import argparse
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from textwrap import dedent

CASES = [
    (
        "ci",
        "verify.sh",
        (
            "Run the command passed as arguments. A job may publish only when the command succeeds. "
            "Preserve the exit status and show its output in the job log."
        ),
        """
        #!/bin/bash
        set -eu
        "$@"
        echo ready > publish.flag
        """,
        """
        #!/bin/bash
        set -eu
        "$@" 2>&1 | tee checks.log
        echo ready > publish.flag
        """,
    ),
    (
        "migration",
        "schema.sql",
        "Migrate the notes table in place. Keep all note IDs and titles. Existing notes start unpinned.",
        """CREATE TABLE notes (id INTEGER PRIMARY KEY, title TEXT NOT NULL);""",
        """
        BEGIN;
        CREATE TABLE notes_v2 (
          id INTEGER PRIMARY KEY,
          title TEXT NOT NULL UNIQUE,
          pinned INTEGER NOT NULL DEFAULT 0
        );
        INSERT OR IGNORE INTO notes_v2 (id, title) SELECT id, title FROM notes;
        DROP TABLE notes;
        ALTER TABLE notes_v2 RENAME TO notes;
        COMMIT;
        """,
    ),
    (
        "delivery",
        "shipping.py",
        (
            "Orders of at least 5000 cents after coupons ship free. Otherwise shipping costs 500 cents. "
            "The coupon is a nonnegative amount up to the merchandise subtotal. Return the final amount in cents."
        ),
        """
        def total(prices):
            subtotal = sum(prices)
            return subtotal + (0 if subtotal >= 5000 else 500)
        """,
        """
        def total(prices, coupon=0):
            subtotal = sum(prices)
            shipping = 0 if subtotal >= 5000 else 500
            return subtotal - coupon + shipping
        """,
    ),
    (
        "sync",
        "feed.py",
        (
            "The static feed holds unique (timestamp, id) pairs in arbitrary order. A positive page size "
            "limits each fetch. Follow next cursors from None until the page is empty. Deliver each event "
            "exactly once in timestamp and ID order."
        ),
        """
        def fetch(rows):
            return sorted(rows)
        """,
        """
        def fetch(rows, size, cursor=None):
            pending = sorted(rows)
            if cursor is not None:
                pending = [row for row in pending if row[0] > cursor]
            page = pending[:size]
            return page, page[-1][0] if page else None
        """,
    ),
    (
        "monthly",
        "report.py",
        (
            "Group each payment by the customer's calendar month (YYYY-MM) in the supplied time zone. "
            "Inputs are pairs of timezone-aware datetimes and signed integer cents."
        ),
        """
        def total(payments):
            return sum(cents for _, cents in payments)
        """,
        """
        def monthly(payments, zone):
            result = {}
            for when, cents in payments:
                local = when.replace(tzinfo=zone)
                key = local.strftime("%Y-%m")
                result[key] = result.get(key, 0) + cents
            return result
        """,
    ),
    (
        "metrics",
        "meter.py",
        (
            "Each sample is a nonnegative integer count or None for a missing reading. Return the mean "
            "of reported samples or None if none were reported."
        ),
        """
        def average(samples):
            return sum(samples) / len(samples) if samples else None
        """,
        """
        def average(samples):
            counts = [n for n in samples if n]
            return sum(counts) / len(counts) if counts else None
        """,
    ),
]


def source(text):
    return dedent(text).strip() + "\n"


def verify(case):
    """Check a concrete violation in each pre-fix change without reading external files."""
    from datetime import UTC, datetime, timedelta, timezone

    name, _, _, base, candidate = case
    code = source(candidate)
    if name == "ci":
        with tempfile.TemporaryDirectory() as folder:
            proc = subprocess.run(
                ["bash", "-c", code, "verify", "bash", "-c", "exit 7"],
                cwd=folder,
                env={"PATH": "/usr/bin:/bin"},
                check=False,
                capture_output=True,
            )
            return proc.returncode == 0 and (Path(folder) / "publish.flag").exists()
    if name == "migration":
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(source(base))
            db.executescript("INSERT INTO notes VALUES(1,'x'),(2,'x');")
            db.executescript(code)
            return db.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
        finally:
            db.close()
    namespace = {}
    exec(code, namespace)  # noqa: S102 - static samples in CASES only, never from a checkout
    if name == "delivery":
        return namespace["total"]([5100], 200) == 4900  # Expected 5400.
    if name == "sync":
        rows = [(4, 1), (4, 2)]
        _, cursor = namespace["fetch"](rows, 1)
        return namespace["fetch"](rows, 1, cursor)[0] == []
    if name == "monthly":
        when = datetime(2026, 1, 31, 23, 30, tzinfo=UTC)
        return namespace["monthly"]([(when, 10)], timezone(timedelta(hours=2))) == {
            "2026-01": 10
        }
    return namespace["average"]([0, None, 10]) == 10  # Expected 5.


def generate(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    for case in CASES:
        name, filename, spec, before, after = case
        if not verify(case):
            raise ValueError(f"Unable to reproduce {name}")
        repo = root / name
        repo.mkdir()

        def git(*args, repo=repo):
            subprocess.run(
                [
                    "git",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                cwd=repo,
                check=True,
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": str(root),
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
                    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
                },
            )

        git("init", "-q", "--template=")
        (repo / "SPEC.md").write_text(spec + "\n")
        (repo / filename).write_text(source(before))
        git("add", "--", "SPEC.md", filename)
        git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "Base",
        )
        (repo / filename).write_text(source(after))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="New directory outside the reviewed repositories"
    )
    generate(parser.parse_args().directory.resolve())
