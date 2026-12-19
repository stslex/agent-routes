"""Generate and validate isolated, synthetic Git changes for issue #10.

No network, client configuration or model calls. Only SPEC.md and the source
files go into each checkout. The reproductions stay here, outside every case.
"""

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass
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


def fixture_tool(name):
    # Resolve before entering a fixture. Never search the checkout or relative PATH entries.
    search = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    path = shutil.which(name, path=search)
    if not path:
        raise ValueError(f"Review fixtures require {name} on an absolute PATH")
    return Path(path)


def verify(case):
    """Check a concrete violation in each pre-fix change without reading external files."""
    from datetime import UTC, datetime, timedelta, timezone

    name, _, _, base, candidate = case
    code = source(candidate)
    if name == "ci":
        bash, tee = fixture_tool("bash"), fixture_tool("tee")
        with tempfile.TemporaryDirectory() as folder:
            proc = subprocess.run(
                [bash, "-c", code, "verify", bash, "-c", "exit 7"],
                cwd=folder,
                env={"PATH": str(tee.parent)},
                check=False,
                capture_output=True,
                timeout=10,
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


@dataclass(frozen=True)
class ModuleChange:
    name: str
    spec: str
    rules: str
    before: str
    after: str
    probe: str
    expected: object
    observed: object

    def files(self):
        # Run only our static samples in a disposable directory. Never run code
        # from a generated checkout, which a worker may have changed.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "rules.py").write_text(source(self.rules))
            (path / "main.py").write_text(source(self.after))
            check = (
                "import sys\nsys.path.insert(0, '.')\nfrom main import run\n"
                f"assert {self.probe} == {self.observed!r}\n"
            )
            subprocess.run(
                [sys.executable, "-I", "-B", "-S", "-c", check],
                cwd=path, check=True, timeout=10,
            )
        return (
            self.name, self.spec,
            {"rules.py": self.rules, "main.py": self.before},
            {"main.py": self.after},
        )


# The probes and answer key stay outside the generated repositories. Two
# conforming changes exercise false positives with the same file layout.
MODULE_CHANGES = (
    ModuleChange(
        "invoice",
        "run(lines) returns integer cents. Each line is a pair of unit cents and quantity. "
        "Apply the processing fee once to the invoice subtotal.",
        "def fee(cents): return (cents + 9) // 10",
        "def run(lines): return sum(cents * n for cents, n in lines)",
        """
        from rules import fee
        def run(lines):
            return sum(cents * n + fee(cents * n) for cents, n in lines)
        """,
        "run([(1, 1), (1, 1)])", 3, 4,
    ),
    ModuleChange(
        "inventory",
        "run(counts, corrections) returns a new dictionary. Replace counts by SKU, "
        "including zero. A missing reading (None) leaves the count unchanged.",
        "def available(value): return value is not None",
        "def run(counts, corrections): return counts | corrections",
        """
        from rules import available
        def run(counts, corrections):
            return counts | {k: v for k, v in corrections.items() if available(v)}
        """,
        "run({'a': 4, 'b': 7}, {'a': 0, 'b': None})", {"a": 0, "b": 7}, {"a": 0, "b": 7},
    ),
    ModuleChange(
        "reminders",
        "run(start, attempts) returns the time of the next reminder in epoch seconds. "
        "The first attempt is numbered zero. Use the existing delay schedule.",
        "def delay_ms(attempts): return min(60, 2 ** attempts) * 1000",
        "def run(start, attempts): return start + 60",
        """
        from rules import delay_ms
        def run(start, attempts):
            return start + delay_ms(attempts)
        """,
        "run(100, 2)", 104, 4100,
    ),
    ModuleChange(
        "archive",
        "run(keys) returns the latest revision per document. Input is a list of "
        "pairs of document name and numeric revision string. Return strings unchanged.",
        "def revision(value): return int(value)",
        "def run(keys): return dict(keys)",
        """
        from rules import revision
        def run(keys):
            result = {}
            for name, value in keys:
                revision(value)
                result[name] = max(result.get(name, value), value)
            return result
        """,
        "run([('a', '9'), ('a', '10')])", {"a": "10"}, {"a": "9"},
    ),
    ModuleChange(
        "scheduling",
        "run(rows) returns IDs for the pending rows, sorted by descending priority. "
        "Preserve input order within ties. Rows are (id, integer priority, done).",
        "def pending(row): return not row[2]",
        "def run(rows): return [row[0] for row in rows]",
        """
        from rules import pending
        def run(rows):
            queue = sorted(filter(pending, rows), key=lambda row: -row[1])
            return [row[0] for row in queue]
        """,
        "run([('b', 1, False), ('a', 1, False), ('c', 2, True), ('d', 2, False)])",
        ["d", "b", "a"], ["d", "b", "a"],
    ),
    ModuleChange(
        "navigation",
        "run(nodes, start) returns all reachable nodes, including start, exactly once. "
        "Follow links in both directions. Each item in nodes is a pair of string IDs.",
        """
        def neighbors(nodes, key):
            return {b for a, b in nodes if a == key} | {a for a, b in nodes if b == key}
        """,
        "def run(nodes, start): return {start}",
        """
        from rules import neighbors
        def run(nodes, start):
            return {start} | neighbors(nodes, start)
        """,
        "run([('a', 'b'), ('c', 'b')], 'a')", {"a", "b", "c"}, {"a", "b"},
    ),
)


def changes(extended):
    for case in CASES:
        name, filename, spec, before, after = case
        if not verify(case):
            raise ValueError(f"Unable to reproduce {name}")
        yield name, spec, {filename: before}, {filename: after}
    if extended:
        for change in MODULE_CHANGES:
            yield change.files()


def generate(root, *, extended=False):
    git_binary = fixture_tool("git")
    verified = list(changes(extended))
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, spec, before, after in verified:
        repo = root / name
        repo.mkdir()

        def git(*args, repo=repo):
            subprocess.run(
                [
                    git_binary,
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
        for filename, code in before.items():
            (repo / filename).write_text(source(code))
        git("add", "--", "SPEC.md", *before)
        git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "Base",
        )
        for filename, code in after.items():
            (repo / filename).write_text(source(code))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="New directory outside the reviewed repositories"
    )
    parser.add_argument("--extended", action="store_true", help="Include six additional multi-module changes")
    args = parser.parse_args()
    generate(args.directory.resolve(), extended=args.extended)
