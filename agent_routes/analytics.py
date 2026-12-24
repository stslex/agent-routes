"""On-demand local analytics. Never expose report text, task goals or project paths in totals."""

import fcntl
import hashlib
import os
from collections import Counter, defaultdict
from contextlib import contextmanager
from decimal import Decimal

from . import accounting, activity, config, history, ownership, reports, request_costs
from .cli_events import TOKEN_SUBSETS

DECISIONS = ("unchecked", "confirmed", "duplicate", "false_positive")
GROUPS = ("routes", "integrations", "models", "budgets")
COUNTERS = (*TOKEN_SUBSETS, *TOKEN_SUBSETS.values())
MAX_TIMESTAMP = 253402300800  # Exclusive upper bound for UTC calendar dates.


def _ids(report, items):
    digest = hashlib.sha256(report.encode()).hexdigest()
    return [f"{digest}-{i}" for i in range(len(items))]


def _decisions(folder):
    try:
        values = history.read_json(folder / "decisions.json")
    except FileNotFoundError:
        return {}
    if not isinstance(values, dict) or any(v not in DECISIONS for v in values.values()):
        raise ValueError("Invalid review decisions")
    return values


def findings(folder, report, items):
    """Call only after the history group lock has opened."""
    values = _decisions(folder)
    return [
        {
            "id": key,
            "decision": values.get(key, "unchecked"),
            "label": f"{item['severity'].upper()} · {item['path']}:{item['line']} · {item['risk']}",
        }
        for key, item in zip(_ids(report, items), items, strict=True)
    ]


def _report(folder):
    report = history.read_json(folder / "result.json")["report"]
    status, items = reports.parse(report)
    if status != "valid":
        raise ValueError("No structured findings")
    return report, items


@contextmanager
def _decision_lock(mode):
    # One stable inode across workers and atomic replacements of decisions.json.
    # The supervisor uses a separate lock and never waits on analytics.
    fd = os.open(history.RUNS, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, mode)
        yield
    finally:
        os.close(fd)


def set_finding(run_id, number, key, decision):
    if decision not in DECISIONS or not isinstance(key, str):
        raise ValueError("Invalid finding decision")
    folder = history.directory(run_id, number)
    if number is None or number < 1:
        raise ValueError("Unknown worker")
    with _decision_lock(fcntl.LOCK_EX):
        run = history.status(run_id)
        if (
            run["phase"] != "review"
            or not run["finished"]
            or number > len(run["workers"])
            or run["workers"][number - 1]["state"] != "done"
        ):
            raise ValueError("Wait for a completed review")
        if key not in _ids(*_report(folder)):
            raise ValueError("The report changed. Reload the selected review.")
        decisions = _decisions(folder)
        if decision == "unchecked":
            decisions.pop(key, None)
        else:
            decisions[key] = decision
        config.write_json(folder / "decisions.json", decisions)
    return True


def _seconds(run):
    ends = [w.get("finished_at") for w in run["workers"]]
    if not ends or any(
        type(t) not in (int, float) or not run["created"] <= t < MAX_TIMESTAMP
        for t in ends
    ):
        return None
    return max(ends) - run["created"]


def _quality(run, worker):
    if run["phase"] != "review" or worker["state"] != "done":
        return Counter()
    try:
        folder = history.directory(run["id"], worker["worker"])
        ids = _ids(*_report(folder))
        choices = _decisions(folder)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return Counter(unscored_reports=1)
    return Counter(choices.get(key, "unchecked") for key in ids)


class Summary:
    def __init__(self):
        self.count = Counter()
        self.seconds = 0.0
        self.cost = Decimal(0)
        self.review_cost = Decimal(0)
        self.dates = set()
        self.requests = request_costs.Subtotal()

    def add_run(self, run, duration):
        self.count["runs"] += 1
        if duration is not None:
            self.seconds += duration
            self.count["timed_runs"] += 1
        if run["phase"] == "review":
            self.count["reviews"] += 1
            self.count["incomplete_reviews"] += int(run["review_incomplete"])

    def add_worker(self, worker, quality, readings, cost, rate, requests, *, review):
        self.requests.add(requests)
        self.count["workers"] += 1
        self.count["successful"] += int(worker["state"] == "done")
        self.count.update(quality)
        self.count.update(readings)
        if review:
            if cost is None:
                self.count["unpriced_reviewers"] += 1
            else:
                self.review_cost += cost
        if cost is not None:
            self.count["priced"] += 1
            self.cost += cost
            self.dates.add(rate.since.isoformat())

    def result(self):
        c = self.count
        per_finding = None
        if c["confirmed"] and not any(
            c[key]
            for key in (
                "unchecked",
                "unscored_reports",
                "incomplete_reviews",
                "unpriced_reviewers",
            )
        ):
            per_finding = format((self.review_cost / c["confirmed"]).normalize(), ".8g")
        values = {
            k: c[k]
            for k in (
                "runs",
                "timed_runs",
                "workers",
                "successful",
                "reviews",
                "incomplete_reviews",
                "unscored_reports",
                *DECISIONS,
                "measured",
                "partial",
                "unknown",
                "priced",
            )
        }
        return {
            **values,
            **{key: c.get(key) for key in COUNTERS},
            "coverage": {key: c["with_" + key] for key in COUNTERS},
            "mean_seconds": round(self.seconds / c["timed_runs"], 3)
            if c["timed_runs"]
            else None,
            "estimated_api_usd": format(self.cost, "f") if c["priced"] else None,
            "requests": self.requests.result(),
            "review_api_usd_per_confirmed": per_finding,
            "rate_dates": sorted(self.dates),
        }


def _usage(worker):
    tokens = worker.get("tokens")
    if not isinstance(tokens, dict):
        return {"unknown": 1}
    values = {
        k: tokens[k] for k in COUNTERS if type(tokens.get(k)) is int and tokens[k] >= 0
    }
    for total, subset in TOKEN_SUBSETS.items():
        if total not in values or values.get(subset, 0) > values[total]:
            values.pop(subset, None)
    if not values:
        return {"unknown": 1}
    complete = (
        worker["state"] == "done"
        and tokens.get("partial") is False
        and TOKEN_SUBSETS.keys() <= values.keys()
    )
    return {
        **values,
        **{"with_" + k: 1 for k in values},
        "measured" if complete else "partial": 1,
    }


def attempt_summary(run, worker, tokens):
    attempt = run.get("attempt", 1)
    if attempt == 1 and worker["state"] != "failed":
        return None
    rate = accounting.load()[0].rate_for(worker, run["created"])
    readings = _usage(worker)
    cost = rate.estimate(readings) if rate and "measured" in readings else None
    label = f"Estimated API cost · ${cost}" if cost is not None else "API cost unavailable"
    duration = activity.elapsed(run, worker, worker.get("finished_at") or worker["updated"])
    parent = f" · Previous run · {run['parent_run']} #{run['parent_worker']}" if attempt > 1 else ""
    return f"Attempt · {attempt}{parent} · {duration}s · {tokens} · {label}"


def _group_label(label):
    if not isinstance(label, str) or not label:
        return "Unknown"
    clean = activity.clean(label, 100)
    if clean == label:
        return clean
    # Keep redacted model IDs distinct without publishing their raw values.
    return (
        "[redacted] " + hashlib.sha256(label.encode(errors="replace")).hexdigest()[:12]
    )


def snapshot():
    """Count each finished run once per represented group, including parallel workers."""
    if not history.RUNS.exists():
        return {**_snapshot(()), "accepted_results": list(coordinated_results())}
    with _decision_lock(fcntl.LOCK_SH):
        return {**_snapshot(history.scan()), "accepted_results": list(coordinated_results())}


def _snapshot(runs):
    book, warning = accounting.load()
    warnings = [warning] if warning else []
    groups = {name: defaultdict(Summary) for name in GROUPS}
    totals = Summary()
    hosts = {}
    active = 0
    skipped = 0
    incomplete_journals = 0
    for run in runs:
        if run is None:
            skipped += 1
            continue
        created = run.get("created")
        if (
            type(created) not in (float, int)
            or not 0 <= created < MAX_TIMESTAMP
            or not all(
                isinstance(run.get(key), str) for key in ("id", "route", "phase")
            )
            or not isinstance(run.get("host", "codex"), str)
            or not run["workers"]
        ):
            skipped += 1
            continue
        if not run["finished"]:
            active += 1
            continue
        hosts[run["id"]] = run.get("host", "codex")
        duration = _seconds(run)
        represented = {totals}
        attempts, incomplete = request_costs.for_run(run, book)
        incomplete_journals += int(incomplete)
        for worker, requests in zip(run["workers"], attempts, strict=True):
            quality = _quality(run, worker)
            readings = _usage(worker)
            rate = (
                book.rate_for(worker, run["created"])
                if book.rates and "measured" in readings
                else None
            )
            cost = rate.estimate(readings) if rate else None
            labels = (
                run["route"],
                worker.get("integration"),
                worker.get("model"),
                worker.get("budget"),
            )
            buckets = [
                groups[name][_group_label(label)]
                for name, label in zip(GROUPS, labels, strict=True)
            ]
            represented.update(buckets)
            for summary in [totals, *buckets]:
                summary.add_worker(
                    worker,
                    quality,
                    readings,
                    cost,
                    rate,
                    requests,
                    review=run["phase"] == "review",
                )
        for summary in represented:
            summary.add_run(run, duration)

    if skipped:
        warnings.append(
            f"History incomplete. Unreadable or invalid runs skipped · {skipped}."
        )
    if incomplete_journals:
        warnings.append(f"Unreadable request data skipped in {incomplete_journals} journals.")
    measurements = []
    for item in book.measurements:
        scope = {hosts.get(key) for key in item.runs}
        if len(scope) != 1 or None in scope:
            warnings.append(
                "Skipped a measurement with missing, active or mixed-host runs."
            )
            continue
        measurements.append({"host": scope.pop(), **item.model_dump(mode="json")})
    return {
        "totals": totals.result(),
        "active": active,
        "measurements": measurements,
        "warnings": warnings,
        **{
            group: {label: row.result() for label, row in sorted(rows.items())}
            for group, rows in groups.items()
        },
    }


def _number(value):
    return "—" if value is None else f"{value:,}"


def _detail(row):
    seconds = row["mean_seconds"]
    duration = f"{seconds:,.1f}s" if seconds is not None else "—"
    price = row["estimated_api_usd"]
    cost = (
        "Unavailable · no applicable rate or complete usage"
        if price is None
        else f"${price} ({row['priced']} priced, rates {', '.join(row['rate_dates'])})"
    )

    def reading(key, label):
        covered = row["coverage"][key]
        scope = f" ({covered}/{row['workers']})" if 0 < covered < row["workers"] else ""
        return f"{_number(row[key])} {label}{scope}"

    lines = [
        (
            f"Runs {row['runs']} · mean {duration} ({row['timed_runs']} timed) · "
            f"workers done {row['successful']}/{row['workers']}"
        ),
        f"Tokens · {row['measured']} measured · {row['partial']} partial · {row['unknown']} unreported",
        (
            f"{reading('input_tokens', 'in')} · {reading('output_tokens', 'out')} · "
            f"{reading('cached_input_tokens', 'cached')} · {reading('reasoning_output_tokens', 'reasoning')}"
        ),
        f"Estimated API subtotal · complete workers · {cost}",
    ]
    requests = row["requests"]
    subtotal = requests["estimated_api_usd"]
    lines.append(
        "Observed requests · " + (f"${subtotal}" if subtotal is not None else "Unavailable")
        + f" · {requests['priced']}/{requests['observed']} priced"
        + f" · {requests['unpriced']} unpriced · {requests['missing_ordinals']} gaps"
        + f" · {requests['workers_without_events']} workers without readings"
    )
    if reasons := requests["unpriced_reasons"]:
        lines.append("Unpriced · " + " · ".join(f"{n} {reason}" for reason, n in sorted(reasons.items())))
    if row["reviews"]:
        unit = row["review_api_usd_per_confirmed"]
        lines += [
            (
                f"Reviews {row['reviews']} · incomplete {row['incomplete_reviews']} · "
                f"unscored reports {row['unscored_reports']}"
            ),
            (
                f"Confirmed {row['confirmed']} · duplicates {row['duplicate']} · "
                f"false positives {row['false_positive']} · unchecked {row['unchecked']}"
            ),
            "Estimated review API per confirmed finding · "
            + (f"${unit}" if unit else "—"),
        ]
    return "\n".join(lines)


def display():
    data = snapshot()
    if not data.get("accepted_results") and not data["totals"]["runs"] and not data["active"] and not data["warnings"]:
        return {"overview": "", "sections": []}
    sections = [
        {
            "title": group.capitalize(),
            "rows": [
                {"label": label, "detail": _detail(row)}
                for label, row in data[group].items()
            ],
        }
        for group in GROUPS
        if data[group]
    ]
    if data.get("accepted_results"):
        sections.append({"title": "Accepted results", "rows": [
            {"label": r["handle"] + " · " + r["owner"],
             "detail": f"Launches {r['launches_by_group']} · wait {_number(r['queue_seconds'])}s · elapsed {r['elapsed_seconds']}s"
                       f" · retries {r['retries']} · rework {r['rework']} · reviews {r['accepted_reviews']}"
                       f" · useful {_number(r['useful_reviews'])} · prevented duplicates {r['duplicates_prevented']}"
                       f" · client turns {_number(r['observed_client_turns'])} · telemetry {r['coverage']}"}
            for r in data["accepted_results"]]})
    external = []
    for row in data["measurements"]:
        detail = (
            f"Runs {len(row['runs'])} · host {_number(row['host_input_tokens'])} in · "
            f"{_number(row['host_output_tokens'])} out · host API USD {row['host_api_usd'] or '—'}\n"
            f"Quota used (percentage points) {row['quota_used_pp'] or '—'} · "
            f"corporate tokens {_number(row['corporate_tokens'])}"
        )
        external.append(
            {"label": f"{row['host']} · {row['session']}", "detail": detail}
        )
    sections.append(
        {
            "title": "Coordinator and external measurements",
            "rows": external
            or [
                {
                    "label": "Coordinator usage and quota unavailable",
                    "detail": "Worker counts do not measure host usage, account quotas or corporate spend.",
                }
            ],
        }
    )
    overview = "\n".join(
        [
            _detail(data["totals"]),
            ("Request estimates include partial attempts and overlap complete workers. "
             "Do not add them. Actual charges and credits are unknown."),
            f"Active runs excluded · {data['active']}. Fractions show worker coverage. Totals include partial readings.",
            *data["warnings"],
        ]
    )
    return {"overview": overview, "sections": sections}


def coordinated_results():
    """Aggregate only observed launches. Never equate a client turn with a task."""
    root = history.RUNS.parent / "coordination-v1"
    for path in sorted(root.glob("*/journal.json")):
        try:
            journal = history.read_json(path)
        except (OSError, ValueError):
            continue
        duplicates = Counter()
        for receipt in journal["receipts"].values():
            duplicates[receipt["response"]["id"]] += receipt["duplicates"]
        attempts = journal["attempts"]
        for row in attempts:
            if row["state"] != "accepted":
                continue
            row_host = row.get("host", "codex")
            row_consent = row.get("consent")
            related = [
                a
                for a in attempts
                if a["logical"] == row["logical"]
                and a["workflow"] == row["workflow"]
                and a["generation"] <= row["generation"]
                and ownership.matches_host(a, row_host)
                and (row_consent is None or a.get("consent") == row_consent)
            ]
            groups = Counter()
            waits, turns, missing = [], [], 0
            for attempt in related:
                if attempt["owner"] != "route":
                    continue
                try:
                    workers = history.status(attempt["handle"])["workers"]
                except (OSError, ValueError):
                    missing += 1
                    continue
                for worker in workers:
                    if not worker.get("launched_at"):
                        if worker.get("state") == "interrupted":
                            missing += 1
                        continue
                    groups[worker["decision"]["group"]] += 1
                    waits.append(max(0, worker["started_at"] - attempt["created"]))
                    tokens = worker.get("tokens", {})
                    if not tokens.get("turns") or tokens.get("partial"):
                        missing += 1
                    if tokens.get("turns"):
                        turns.append(tokens["turns"])
            checks = [
                a
                for a in attempts
                if a["workflow"] == row["workflow"]
                and a["reviews"] == row["task"]
                and a["state"] == "accepted"
                and ownership.matches_host(a, row_host)
                and (row_consent is None or a.get("consent") == row_consent)
            ]
            yield {
                "handle": row["handle"], "host": row_host, "owner": row["owner"], "launches_by_group": dict(groups),
                "accepted_reviews": len(checks),
                "useful_reviews": sum(a["useful"] for a in checks) if all("useful" in a for a in checks) else None,
                "retries": len(related) - 1,
                "rework": sum(a["state"] == "rejected" for a in related),
                "duplicates_prevented": sum(duplicates[a["handle"]] + a.get("conflicts", 0) for a in related),
                "elapsed_seconds": round(row["updated"] - related[0]["created"], 3),
                "queue_seconds": round(sum(waits), 3) if waits else None,
                "observed_client_turns": sum(turns) if turns else None,
                "coverage": "partial" if missing else "observed" if turns else "unknown",
            }
