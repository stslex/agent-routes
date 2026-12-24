"""One private cache per verified subscription. Only refresh() may contact the provider."""

import asyncio
import fcntl
import json
import re
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Protocol

from . import config, history, models, ownership, permissions, relay

TTL = 300


@dataclass(frozen=True)
class QuotaSnapshot:
    bucket: str
    window: str
    used_percent: float
    minutes: int | None
    resets_at: int | None


class QuotaProvider(Protocol):
    def read(self, login: bytes) -> list[QuotaSnapshot]: ...


class Codex:
    def read(self, login):
        expected = relay.chatgpt_login(json.loads(login)).account
        result = asyncio.run(models._codex(limits=True, login=login))
        if result.get("accountId") != expected:
            raise ValueError("Unverified quota account.")
        return parse(result)


def parse(result):
    buckets = result.get("rateLimitsByLimitId")
    if buckets is None or buckets == {}:
        legacy = result["rateLimits"]
        buckets = {legacy.get("limitId") or "codex": legacy}
    if not isinstance(buckets, dict) or not 1 <= len(buckets) <= 50:
        raise ValueError("Invalid quota buckets.")
    rows = []
    for bucket, entry in buckets.items():
        if (
            not re.fullmatch(r"[a-zA-Z0-9._:-]{1,100}", bucket)
            or not isinstance(entry, dict)
            or entry.get("limitId") not in (None, bucket)
        ):
            raise ValueError("Unexpected bucket.")
        for window in ("primary", "secondary"):
            value = entry.get(window)
            if value is None:
                continue
            used, minutes, reset = (
                value["usedPercent"],
                value.get("windowDurationMins"),
                value.get("resetsAt"),
            )
            if (
                type(used) not in (int, float)
                or not 0 <= used <= 100
                or minutes is not None
                and (type(minutes) is not int or minutes <= 0)
                or reset is not None
                and (type(reset) is not int or not 0 < reset < 253402300800)
            ):
                raise ValueError("Unexpected quota window.")
            rows.append(QuotaSnapshot(bucket, window, used, minutes, reset))
    if not rows:
        raise ValueError("No measured windows.")
    return rows


def _path(scope):
    return history.RUNS.parent / "quota-v1" / (scope + ".json")


@contextmanager
def _locked(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield history.read_json(path) if path.exists() else {"version": 1}


def refresh(project, key, provider: QuotaProvider | None = None, *, host=None):
    """Compare account and consent again after I/O. Ignore superseded responses."""
    from . import coordination

    def approved(expected_host=None):
        verified, pins = {}, {}
        host = expected_host or coordination.local_host(project)
        settings, policy, consent, graph = coordination._access(
            project, host, approved=verified, resolved=pins
        )
        for _, k, scoped, _, _ in coordination.destinations(settings, policy, graph, project):
            if k != key:
                continue
            target = scoped.targets[key]
            if target.kind != "codex" and not target.codex_login:
                break
            dest = permissions.resolve(key, target, prepare=True)
            if (
                not dest.quota_scope
                or dest.quota_scope != verified[key].quota_scope
                or dest.fingerprint != pins[target.grant_id(key)]
                or dest.issue
                or permissions.denial(scoped, project, key, dest)
            ):
                break
            return dest, consent, host
        raise ValueError(
            "Choose an approved ChatGPT login. Other budgets have unknown quota."
        )

    dest, consent, host = approved(host)
    # Hermes normally receives a relay credential. Use the same verified file
    # snapshot for app-server, without reopening the active login.
    raw = dest.quota_login
    if (
        not isinstance(raw, bytes)
        or permissions.digest(
            ["openai", "chatgpt", relay.chatgpt_login(json.loads(raw)).account]
        )
        != dest.quota_scope
    ):
        raise ValueError("Login changed. Check the Codex account.")
    path = _path(dest.quota_scope)
    nonce = uuid.uuid4().hex
    # A refresh for another project may hold the shared account lock while
    # this project's approval changes. Recheck before publishing the nonce.
    with _locked(path) as cache, ownership.locked(project):
        if coordination.access(project, host)[2] != consent:
            raise ValueError("Account or access changed during refresh.")
        config.write_json(path, {**cache, "refresh": nonce})
    try:
        values = (provider or Codex()).read(raw)
        observed = time.time()
    except (*models.ERRORS, TimeoutError, BrokenPipeError):
        values = None
    with _locked(path) as cache, ownership.locked(project):
        if cache.get("refresh") != nonce:
            raise ValueError("A newer refresh superseded this response.")
        current, stamp, _ = approved(host)
        if current.quota_scope != dest.quota_scope or stamp != consent:
            raise ValueError("Account or access changed during refresh.")
        if values:
            cache.update(
                observed=observed, windows=[asdict(v) for v in values], failed=False
            )
        else:
            cache["failed"] = True
        config.write_json(path, cache)
    return summary({key: current})


def summary(recipients):
    groups = {}
    unknown = []
    for key, item in recipients.items():
        if item.quota_scope and not item.issue and not item.denied:
            groups.setdefault(item.quota_scope, []).append(key)
        else:
            unknown.append(key)
    accounts = []
    now = time.time()
    for scope, keys in groups.items():
        try:
            cache = history.read_json(_path(scope))
            if cache["version"] != 1:
                raise ValueError
            observed = cache["observed"]
            windows = []
            for row in cache["windows"]:
                w = QuotaSnapshot(**row)
                stale = (
                    cache["failed"]
                    or not 0 <= now - observed < TTL
                    or (w.resets_at is not None and now >= w.resets_at)
                )
                windows.append(
                    dict(
                        **row,
                        remaining_percent=100 - w.used_percent,
                        freshness="stale" if stale else "fresh",
                        exhausted=not stale and w.used_percent == 100,
                    )
                )
            reset = min(
                (
                    w["resets_at"]
                    for w in windows
                    if w["resets_at"] and w["resets_at"] > now
                ),
                default=None,
            )
            accounts.append(
                {
                    "integrations": keys,
                    "provider": "openai",
                    "source": "Codex account/rateLimits/read",
                    "observed": observed,
                    "refresh_failed": cache["failed"],
                    "windows": windows,
                    "next_reset": reset,
                }
            )
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            unknown.extend(keys)
    return {
        "accounts": accounts,
        "unknown": unknown,
        "label": describe(accounts, unknown),
    }


def describe(accounts, unknown):
    lines = []
    for a in accounts:
        when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(a["observed"]))
        lines.append(
            " + ".join(a["integrations"]) + " · ChatGPT · " + a["source"] + " · " + when
        )
        for w in a["windows"]:
            reset = (
                time.strftime("%b %d %H:%M UTC", time.gmtime(w["resets_at"]))
                if w["resets_at"]
                else "unknown"
            )
            size = f" · {w['minutes']} min" if w["minutes"] else ""
            lines.append(
                f"{w['bucket']} {w['window']}{size} · {w['freshness']} · {w['used_percent']}% used · "
                f"{w['remaining_percent']}% left · reset {reset}"
                + (" · EXHAUSTED" if w["exhausted"] else "")
            )
        if a["refresh_failed"]:
            lines.append("Refresh failed. Last observation only.")
    if unknown:
        lines.append("Remaining quota unknown · " + ", ".join(unknown))
    return "\n".join(lines) or "Remaining quota unknown"


def for_preview(project, host, observed):
    """Ordinary previews can display only observations covered by current consent."""
    from . import coordination

    approved = {}
    try:
        coordination._access(project, host, approved=approved)
    except (ValueError, KeyError, TypeError, OSError):
        return None
    return summary(
        {
            k: item
            for k, item in observed.items()
            if k in approved and item.quota_scope == approved[k].quota_scope
        }
    )
