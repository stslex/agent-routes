"""Bounded local Gradle JUnit and CTRF readers. Retain names and outcomes only."""

import hashlib
import json
import os
import stat
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from xml.parsers import expat

from . import activity

LIMIT = 4 * 1024**2
CASES = 20000


@contextmanager
def opened(root, name, directory=False):
    """Walk relative paths through open directories, including excluded build/ inputs."""
    if (
        not name
        or name.startswith("/")
        or "\\" in name
        or "\0" in name
        or any(p in ("", ".", "..", ".git") for p in name.split("/"))
    ):
        raise ValueError("Use a repository-relative path without links.")
    with ExitStack() as stack:
        parent = None
        for part in [root, *Path(name).parts]:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(part, flags, dir_fd=parent)
            stack.callback(os.close, fd)
            parent = fd
        mode = os.fstat(fd).st_mode
        if not (stat.S_ISREG(mode) or directory and stat.S_ISDIR(mode)):
            raise ValueError("Expected a regular file.")
        yield fd


def read(root, name, limit=LIMIT):
    return read_regular(root, name, limit)[0]


def read_regular(root, name, limit):
    """Return bytes and mode from the same descriptor, without following links."""
    with opened(root, name) as fd:
        before = os.fstat(fd)
        if before.st_nlink != 1 or before.st_size > limit:
            raise ValueError("Linked or oversized input.")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(limit + 1)
        if len(raw) != before.st_size or before.st_ctime_ns != os.fstat(fd).st_ctime_ns:
            raise ValueError("Input changed while reading.")
        return raw, before.st_mode


def _unique(items):
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("Duplicate key.")
    return values


def _case(cases, name, status):
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name) > 400
        or not name.isprintable()
        or activity.clean(name, 400) != name
        or name in cases
        or len(cases) >= CASES
    ):
        raise ValueError("Missing or ambiguous test ID.")
    cases[name] = status


def _ctrf(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_reject)
    pending = [(obj, 1)]
    while pending:
        val, depth = pending.pop()
        if depth > 32:
            raise ValueError("Report nesting limit.")
        if isinstance(val, (dict, list)):
            pending.extend((v, depth + 1) for v in (val.values() if isinstance(val, dict) else val))
    results = obj["results"]
    tests, summary = results["tests"], results["summary"]
    if not isinstance(tests, list) or not isinstance(summary, dict):
        raise TypeError("Missing CTRF tests or summary.")
    counts = Counter()
    cases = {}
    for test in tests:
        state = test["status"]
        if state not in ("passed", "failed", "pending", "skipped", "other"):
            raise ValueError("Unknown CTRF status.")
        retries = test.get("retries", 0)
        attempts = test.get("retryAttempts", [])
        if (
            type(retries) is not int
            or not isinstance(attempts, list)
            or retries != len(attempts)
            or ("retryAttempts" in test and not retries)
        ):
            _reject()
        for i, attempt in enumerate(attempts, 1):
            if attempt.get("attempt") != i or attempt["status"] not in (
                "passed",
                "failed",
                "pending",
                "skipped",
                "other",
            ):
                _reject()
        recovered = state == "passed" and any(a["status"] == "failed" for a in attempts)
        flaky = test.get("flaky", recovered)
        if recovered and not flaky:
            _reject()
        if type(flaky) is not bool or flaky and state != "passed":
            raise ValueError("Contradictory flaky result.")
        counts[state] += 1
        counts["flaky"] += int(flaky)
        suite = test.get("suite", [])
        if isinstance(suite, str):
            suite = [suite]
        if not isinstance(suite, list) or not test["name"].strip():
            raise ValueError("Missing test name.")
        _case(cases, ".".join([*suite, test["name"]]), "flaky" if flaky else state)
    counts["tests"] = len(tests)
    for k in ("tests", "passed", "failed", "pending", "skipped", "other", "flaky"):
        if k == "flaky" and k not in summary:
            continue
        if type(summary[k]) is not int or summary[k] != counts[k]:
            raise ValueError("Inconsistent CTRF totals.")
    return cases


def _reject(*args):
    raise ValueError("Unsupported report construct.")


def _junit(raw):
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = parser.EntityDeclHandler = parser.ExternalEntityRefHandler = _reject
    cases, stack = {}, []
    outcomes = {
        "failure": "failed",
        "error": "error",
        "skipped": "skipped",
        "flakyFailure": "flaky",
        "flakyError": "flaky",
        "rerunFailure": "flaky",
        "rerunError": "flaky",
    }

    def start(tag, attrs):
        parent = stack[-1][0] if stack else None
        if len(stack) >= 32:
            _reject()
        if tag in ("testsuites", "testsuite"):
            if parent not in (None, "testsuites", "testsuite"):
                _reject()
        elif tag == "testcase":
            if (
                parent != "testsuite"
                or not attrs.get("name", "").strip()
                or attrs.get("status", "passed") != "passed"
            ):
                _reject()
        elif tag in outcomes:
            if parent != "testcase":
                _reject()
            stack[-1][2][outcomes[tag]] += 1
        elif (
            tag in ("system-out", "system-err", "properties")
            and parent in ("testsuite", "testcase", "testsuites")
            or tag == "property"
            and parent == "properties"
            or tag == "stackTrace"
            and parent in outcomes
        ):
            pass
        else:
            _reject()
        stack.append((tag, attrs, Counter()))

    def end(tag):
        _, attrs, c = stack.pop()
        if tag == "testcase":
            if len(c) > 1:
                _reject()
            status = next(iter(c), "passed")
            _case(cases, (attrs.get("classname", "") + ".").lstrip(".") + attrs["name"], status)
            stack[-1][2][status] += 1
        elif tag in ("testsuite", "testsuites"):
            for k, n in {
                "tests": sum(c.values()),
                "failures": c["failed"],
                "errors": c["error"],
                "skipped": c["skipped"],
            }.items():
                if k in attrs and int(attrs[k]) != n:
                    raise ValueError("Inconsistent JUnit totals.")
            if stack:
                stack[-1][2].update(c)

    parser.StartElementHandler, parser.EndElementHandler = start, end
    parser.Parse(raw, True)
    return cases


def parse(kind, raw):
    try:
        if len(raw) > LIMIT or kind not in ("ctrf", "junit"):
            _reject()
        cases = (_ctrf if kind == "ctrf" else _junit)(raw)
        if not cases:
            raise ValueError("Empty report.")
        return cases
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
        expat.ExpatError,
        LookupError,
    ) as exc:
        raise ValueError("Invalid, empty or contradictory test report.") from exc


class AmbiguousReports(ValueError):
    """The runner may have produced identical output or left an old result behind."""


def collect(root, paths, before=None):
    """Require a complete, unambiguous set for every requested location."""
    files, cases, artifacts = {}, {}, []
    size = 0
    for kind, name in paths:
        try:
            with opened(root, name, directory=True) as fd:
                directory = stat.S_ISDIR(os.fstat(fd).st_mode)
                if directory:
                    if kind != "junit":
                        _reject()
                    names = []
                    with os.scandir(fd) as entries:
                        for item in entries:
                            if item.name.startswith("TEST-") and item.name.endswith(".xml"):
                                names.append(name + "/" + item.name)
                                if len(names) > 512:
                                    _reject()
                    names.sort()
                else:
                    names = [name]
        except FileNotFoundError:
            if before is None:
                continue
            raise
        start = len(artifacts)
        for path in names:
            if len(files) >= 512 or path in files:
                _reject()
            raw = read(root, path)
            size += len(raw)
            if size > 16 * 1024**2:
                _reject()
            sha = hashlib.sha256(raw).hexdigest()
            files[path] = sha
            if before is None:
                continue
            if sha == before.get(path):
                raise AmbiguousReports("Use an empty output directory for this check.")
            for key, status in parse(kind, raw).items():
                _case(cases, key, status)
            artifacts.append({"format": kind, "sha256": sha})
        if before is not None and len(artifacts) == start:
            raise ValueError("No fresh report.")
    return files, cases, artifacts
