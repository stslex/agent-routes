"""Reprice individual journal readings without reconstructing missing requests."""

import json
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from . import history
from .cli_events import MAX_TOKENS, TOKEN_SUBSETS, token_counts


@dataclass
class Subtotal:
    priced: int = 0
    cost: Decimal = Decimal(0)
    reasons: Counter = field(default_factory=Counter)
    gaps: int = 0
    unreported: int = 0
    dates: set = field(default_factory=set)

    def observe(self, book, worker, event):
        counts = token_counts(event)
        if not TOKEN_SUBSETS.keys() <= counts.keys():
            self.reasons["missing totals"] += 1
            return
        when = event.get("time")
        if type(when) not in (int, float) or not 0 <= when < 253402300800:
            self.reasons["missing date"] += 1
            return
        rate = book.rate_for(worker, when, request=event)
        if rate is None:
            self.reasons["no matching rate"] += 1
            return
        cost = rate.estimate(counts)
        if cost is None:
            self.reasons["missing cache count"] += 1
            return
        self.priced += 1
        self.cost += cost
        self.dates.add(rate.since.isoformat())

    def add(self, other):
        self.priced += other.priced
        self.cost += other.cost
        self.reasons.update(other.reasons)
        self.gaps += other.gaps
        self.unreported += other.unreported
        self.dates.update(other.dates)

    def result(self):
        unpriced = self.reasons.total()
        return {
            "observed": self.priced + unpriced,
            "priced": self.priced,
            "unpriced": unpriced,
            "unpriced_reasons": dict(self.reasons),
            "missing_ordinals": self.gaps,
            "workers_without_events": self.unreported,
            "estimated_api_usd": format(self.cost, "f") if self.priced else None,
            "rate_dates": sorted(self.dates),
        }


def for_run(run, book):
    """Scan a settled attempt once. A retry has a separate run and ordinal space."""
    workers = run["workers"]
    totals = [Subtotal() for _ in workers]
    seen = [set() for _ in workers]
    incomplete = False
    try:
        with (history.directory(run["id"]) / "events.jsonl").open("rb") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    incomplete = True
                    continue
                if not isinstance(event, dict) or event.get("event") != "tokens":
                    continue
                number, turn = event.get("worker"), event.get("turn")
                if (
                    type(number) is not int
                    or not 1 <= number <= len(workers)
                    or type(turn) is not int
                    or not 1 <= turn <= MAX_TOKENS
                ):
                    incomplete = True
                    continue
                i = number - 1
                if turn not in seen[i]:
                    seen[i].add(turn)
                    totals[i].observe(book, workers[i], event)
    except FileNotFoundError:
        pass  # Historical runs without a journal cannot be repriced.
    except (OSError, ValueError):
        incomplete = True
    for worker, turns, total in zip(workers, seen, totals, strict=True):
        summary = worker.get("tokens")
        last = summary.get("turns") if isinstance(summary, dict) else None
        if type(last) is not int or not 0 <= last <= MAX_TOKENS:
            last = 0
        total.gaps = max(last, max(turns, default=0)) - len(turns)
        total.unreported = int(not turns)
    return totals, incomplete
