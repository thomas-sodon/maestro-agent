"""A spend-summing cost backend over a tmp store (proposal 160)."""

from __future__ import annotations

from datetime import datetime

from maestro.cost_tracking import CostSample, CostSampleBackend


class BudgetedCostSampleStore:
    """:class:`CostSampleBackend` that delegates and sums spend and tokens."""

    def __init__(self, inner: CostSampleBackend) -> None:
        self._inner = inner
        self.samples: list[CostSample] = []
        self.spent_usd = 0.0
        self.tokens: dict[str, int] = {
            "input": 0, "output": 0, "cache_read": 0, "cache_creation": 0,
        }

    def append(self, sample: CostSample) -> None:
        self._inner.append(sample)
        self.samples.append(sample)
        self.spent_usd += sample.cost_usd
        self.tokens["input"] += sample.input_tokens
        self.tokens["output"] += sample.output_tokens
        self.tokens["cache_read"] += sample.cache_read_tokens
        self.tokens["cache_creation"] += sample.cache_creation_tokens

    def samples_in_window(
        self, window_hours: float, *, now: datetime | None = None,
    ) -> list[CostSample]:
        return self._inner.samples_in_window(window_hours, now=now)

    def recent_samples(self, limit: int) -> list[CostSample]:
        return self._inner.recent_samples(limit)

    def cache_key(self) -> tuple[str, int | None]:
        return self._inner.cache_key()

    def exhausted(self, limit_usd: float) -> bool:
        return self.spent_usd >= limit_usd
