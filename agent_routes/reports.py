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
    '"risk", "evidence", and "reproduction" (concise nonblank strings). '
    f"Character limits: risk {MAX_RISK}, evidence and reproduction {MAX_DETAIL} each, "
    f"path {MAX_PATH}, entire array {MAX_REPORT_CHARS}. Limit line to {MAX_LINE} and items to {MAX_ITEMS}."
)


def _object_hook(pairs):
    item = dict(pairs)
    if len(item) != len(pairs):
        raise ValueError("Duplicate keys")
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


def _item_error(item):
    if not isinstance(item, dict):
        return "Expected an object"
    if missing := REQUIRED_KEYS - item.keys():
        return "Missing fields · " + ", ".join(sorted(missing))
    if item.keys() != REQUIRED_KEYS:
        return "Unexpected fields"
    if not isinstance(item["severity"], str) or item["severity"] not in SEVERITIES:
        return "Invalid field · severity"
    if not _valid_path(item["path"]):
        return "Invalid field · path"
    if not _valid_line(item["line"]):
        return "Invalid field · line"
    for key, limit in (("risk", MAX_RISK), ("evidence", MAX_DETAIL), ("reproduction", MAX_DETAIL)):
        if not _valid_text(item[key], limit):
            if isinstance(item[key], str) and len(item[key]) > limit:
                return f"{key} · Character limit exceeded · {len(item[key])} / {limit}"
            return f"Invalid field · {key}"


def inspect(report):
    """Validate even off-page findings. Never include untrusted field values in errors."""
    if report is None:
        return "missing", [], None
    if not isinstance(report, str) or len(report) > MAX_REPORT_CHARS:
        return "invalid", [], f"Expected text within the character limit · {MAX_REPORT_CHARS}"
    if not report.strip():
        return "missing", [], None
    try:
        items = json.loads(report, object_pairs_hook=_object_hook)
    except (ValueError, RecursionError):
        return "invalid", [], "Expected valid JSON without duplicate keys"
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        return "invalid", [], f"Expected a JSON array with at most this many findings · {MAX_ITEMS}"
    for index, item in enumerate(items, start=1):
        if error := _item_error(item):
            return "invalid", [], f"Finding · {index} · {error}"
    # Escaped whitespace or Unicode can hide secrets from a scan of the serialized JSON.
    # Apply this on read too, since earlier versions stored plain-text reports.
    for item in items:
        for key in ("path", "risk", "evidence", "reproduction"):
            item[key] = activity.clean(item[key], MAX_DETAIL)
    return "valid", items, None


def parse(report):
    return inspect(report)[:2]


def clean_report(text, cap):
    """Redact values before serialization so the regex cannot swallow JSON delimiters."""
    if text.lstrip().startswith("["):
        status, items = parse(text)
        if status == "valid":
            return json.dumps(items, ensure_ascii=False, separators=(",", ":"))[:cap]
    return activity.clean(text, cap)


def summarize(report, *, explain=False):
    status, items, issue = inspect(report)
    return {
        **({"report_error": issue} if explain and issue else {}),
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
