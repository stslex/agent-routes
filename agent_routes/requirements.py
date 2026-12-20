"""Local criteria and read-only proposals from OpenSpec requirement and scenario blocks."""

import hashlib
import re
from typing import Literal

from pydantic import Field, model_validator

from . import config, test_reports
from .permissions import digest


class Check(config.Schema):
    name: config.Slug
    variant: config.Slug = "default"
    test: str | None = Field(default=None, min_length=1, max_length=400)
    environment: str | None = Field(default=None, min_length=1, max_length=100)


class Criterion(config.Schema):
    id: config.Slug
    text: str = Field(min_length=1, max_length=2000)
    source: str = Field(default="manual", min_length=1, max_length=300)
    required: bool = True
    tasks: list[config.Slug] = Field(default_factory=list, max_length=100)
    checks: list[Check] = Field(default_factory=list, max_length=100)
    reviews: list[config.Slug] = Field(default_factory=list, max_length=100)
    condition: Literal["all", "host"] = "all"
    spec_hash: str | None = None


class Requirements(config.Schema):
    intent: str = Field(min_length=1, max_length=1000)
    criteria: list[Criterion] = Field(max_length=200)

    @model_validator(mode="after")
    def unique(self):
        if len({c.id for c in self.criteria}) != len(self.criteria):
            raise ValueError("Use distinct criterion IDs.")
        return self


SPEC = re.compile(r"openspec/(?:changes/[\w.-]+/)?specs/[\w.-]+/spec\.md")


def source(root, path):
    if not SPEC.fullmatch(path):
        raise ValueError("Select an OpenSpec capability or change spec.")
    raw = test_reports.read(root, path, 512 * 1024)
    return raw.decode(), hashlib.sha256(raw).hexdigest()


def propose(root, path):
    text, sha = source(root, path)
    rows, issues = [], []
    op = "BASE"
    current = None
    rename = None
    seen = set()
    fenced = False
    for line in text.splitlines():
        if line.strip().startswith(("```", "~~~")):
            fenced = not fenced
        if fenced:
            continue
        if line.startswith("## "):
            current = None
            section = line[3:].strip()
            op = section.split()[0] if section.endswith(" Requirements") else "BASE"
            if op not in ("BASE", "ADDED", "MODIFIED", "REMOVED", "RENAMED"):
                issues.append(section)
            continue
        if op == "RENAMED":
            if not line.strip():
                continue
            match = re.fullmatch(r"\s*-\s*(FROM|TO):\s*`?(?:### Requirement:\s*)?([^`]+)`?\s*", line)
            if not match:
                issues.append("Unrecognized rename")
                continue
            direction, title = match.groups()
            if direction == "FROM":
                if rename:
                    issues.append("Missing rename destination")
                rename = title
            elif rename:
                rows.append(
                    {"operation": op, "title": title, "previous": rename, "scenarios": [], "body": []}
                )
                rename = None
            else:
                issues.append("Missing rename source")
        elif line.startswith("### Requirement:"):
            title = line.split(":", 1)[1].strip()
            if not title or title in seen:
                issues.append("Ambiguous requirement " + title)
            seen.add(title)
            current = {"operation": op, "title": title, "scenarios": [], "body": []}
            rows.append(current)
        elif line.startswith("#### Scenario:"):
            name = line.split(":", 1)[1].strip()
            if current is None or not name or name in current["scenarios"]:
                issues.append("Ambiguous scenario " + name)
            else:
                current["scenarios"].append(name)
                current["body"].append(line)
        elif line.startswith(("### ", "#### ")):
            issues.append("Unrecognized heading " + line[:80])
        elif current is not None and line.strip():
            current["body"].append(line)
    if rename or not rows or fenced:
        issues.append("Incomplete specification")
    for r in rows:
        r.update(
            id="spec-" + digest([path, r.get("previous", r["title"])])[:12], source=path, spec_hash=sha
        )
        r["text"] = "\n".join([r["title"], *r.pop("body")])
        if r["operation"] in ("RENAMED", "MODIFIED", "REMOVED"):
            issues.append("Resolve " + r["operation"] + " against the original ID for " + r["title"])
    return {"proposals": rows, "issues": issues, "confirmed": False}
