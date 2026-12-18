"""Structured review report instructions and strict bounded summaries."""

import json

from . import activity, workspace

SEVERITIES = frozenset({"critical", "high", "medium", "low"})
REQUIRED_KEYS = frozenset({"severity", "path", "line", "risk", "evidence", "reproduction"})

MAX_FINDINGS = 20
MAX_ITEMS = 1000
MAX_REPORT_CHARS = 256_000
MAX_PATH = 512
MAX_LINE = 10_000_000
MAX_RISK = 500
MAX_DETAIL = 2000

INSTRUCTIONS = (
    "Return a JSON array only (no prose or markdown fences), or [] if there are no findings. "
    "Each item must be a JSON object with only these required keys: "
    '"severity" ("critical", "high", "medium", or "low"), '
    '"path" (relative safe repository file path), '
    '"line" (positive integer), '
    '"risk", "evidence", and "reproduction" (concise nonblank strings).'
)


def _object_hook(pairs):
    item = dict(pairs)
    if len(item) != len(pairs) or item.keys() != REQUIRED_KEYS:
        raise ValueError("Unexpected or duplicate keys")
    return item


def _valid_path(value: object) -> bool:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_PATH
        or value != value.strip()
        or not value.isprintable()
        or "\\" in value
        or value.startswith(("/", "~/"))
        or value.endswith("/")
        or value == "~"
        or "://" in value
        or (len(value) >= 2 and value[1] == ":")
    ):
        return False
    if any(part in ("", ".", "..") for part in value.split("/")):
        return False
    return workspace.safe(value)


def _valid_line(value: object) -> bool:
    return type(value) is int and 1 <= value <= MAX_LINE


def _valid_text(value: object, limit: int) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and bool(value.strip())
        and all(ch in "\n\r\t" or ch.isprintable() for ch in value)
    )


def _valid_item(item):
    return (
        isinstance(item, dict)
        and isinstance(item["severity"], str)
        and item["severity"] in SEVERITIES
        and _valid_path(item["path"])
        and _valid_line(item["line"])
        and _valid_text(item["risk"], MAX_RISK)
        and _valid_text(item["evidence"], MAX_DETAIL)
        and _valid_text(item["reproduction"], MAX_DETAIL)
    )


def parse(report):
    """Validate the entire list, including any items beyond the compact page."""
    if report is None:
        return "missing", []
    if not isinstance(report, str) or len(report) > MAX_REPORT_CHARS:
        return "invalid", []
    if not report.strip():
        return "missing", []
    try:
        items = json.loads(report, object_pairs_hook=_object_hook)
    except (ValueError, RecursionError):
        return "invalid", []
    if not isinstance(items, list) or len(items) > MAX_ITEMS or not all(map(_valid_item, items)):
        return "invalid", []
    # Escaped whitespace or Unicode can hide secrets from a scan of the serialized JSON.
    # Apply this on read too, since earlier versions stored plain-text reports.
    for item in items:
        for key in ("path", "risk", "evidence", "reproduction"):
            item[key] = activity.clean(item[key], MAX_DETAIL)
    return "valid", items


def clean_report(text, cap):
    """Redact values before serialization so the regex cannot swallow JSON delimiters."""
    if text.lstrip().startswith("["):
        status, items = parse(text)
        if status == "valid":
            return json.dumps(items, ensure_ascii=False, separators=(",", ":"))[:cap]
    return activity.clean(text, cap)


def summarize(report):
    status, items = parse(report)
    return {
        "report_status": status,
        "finding_count": len(items) if status == "valid" else None,
        "findings": [
            {
                "severity": item["severity"],
                "path": item["path"],
                "line": item["line"],
                "risk": " ".join(item["risk"].split()),
            }
            for item in items[:MAX_FINDINGS]
        ],
        "truncated": len(items) > MAX_FINDINGS,
    }
