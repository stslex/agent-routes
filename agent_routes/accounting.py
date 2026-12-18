"""Optional local rate cards and independent, run-linked measurements from the operator."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from . import config

Amount = Annotated[
    Decimal, Field(ge=0, max_digits=20, decimal_places=10, allow_inf_nan=False)
]
Count = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
RunID = Annotated[str, Field(pattern=r"^[a-f0-9]{16}$")]


class Rate(config.Schema):
    integration: config.Slug
    model: str = Field(min_length=1, max_length=100)
    budget: Literal["OpenAI API", "Gemini API", "Provider API"]
    since: date
    input: Amount
    output: Amount
    cached_input: Amount | None = None

    def estimate(self, counts):
        cached = counts.get("cached_input_tokens")
        if (
            self.cached_input is not None
            and self.cached_input != self.input
            and cached is None
        ):
            return None
        total = (
            counts["input_tokens"] * self.input + counts["output_tokens"] * self.output
        )
        if self.cached_input is not None and cached is not None:
            total += cached * (self.cached_input - self.input)
        return total / 1_000_000


class Measurement(config.Schema):
    # Local aliases, not provider session IDs. Only the operator can attest scope.
    session: config.Slug
    runs: list[RunID] = Field(min_length=1)
    host_input_tokens: Count | None = None
    host_output_tokens: Count | None = None
    host_api_usd: Amount | None = None
    quota_used_pp: Amount | None = Field(default=None, le=100)
    corporate_tokens: Count | None = None

    @model_validator(mode="after")
    def check_reading(self):
        if not any(
            v is not None for v in self.model_dump(exclude={"session", "runs"}).values()
        ):
            raise ValueError("Provide at least one observation")
        return self


class Accounting(config.Schema):
    rates: list[Rate] = Field(default_factory=list)
    measurements: list[Measurement] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_unique(self):
        keys = [(r.integration, r.model, r.budget, r.since) for r in self.rates]
        sessions = [m.session for m in self.measurements]
        runs = [key for m in self.measurements for key in m.runs]
        if any(len(values) != len(set(values)) for values in (keys, sessions, runs)):
            raise ValueError("Duplicate rate, session or run")
        return self

    def rate_for(self, worker, created):
        day = datetime.fromtimestamp(created, UTC).date()
        return max(
            (
                rate
                for rate in self.rates
                if rate.since <= day
                and rate.integration == worker.get("integration")
                and rate.model == worker.get("model")
                and rate.budget == worker.get("budget")
            ),
            key=lambda rate: rate.since,
            default=None,
        )


def load():
    path = config.CONFIG.with_name("accounting.json")
    try:
        return Accounting.model_validate_json(path.read_bytes(), strict=True), ""
    except FileNotFoundError:
        return Accounting(), ""
    except (OSError, ValueError):
        return (
            Accounting(),
            "Check accounting.json. Rates and external measurements were skipped.",
        )
