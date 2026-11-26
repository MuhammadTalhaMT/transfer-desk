"""Token usage and its estimated USD cost from the list-price table in `backend/config.py`."""

from __future__ import annotations

from dataclasses import dataclass

from backend.config import settings

# Readers that make no model call, priced at zero. Kept here, not in `settings.prices`: backend/config.py feeds
# the cohort and model cache keys, so a row there would invalidate every cached cohort and model.
NO_CALL_PRICES = {"offline-rules": {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0}}


@dataclass(frozen=True)
class Usage:
    """Token counts for one or more calls to a single model.

    `input_tokens` excludes cached tokens, as the API reports it; cache reads and writes are billed separately.
    """

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        if other.model != self.model:
            raise ValueError(f"cannot add usage across models: {self.model} + {other.model}")
        return Usage(
            self.model,
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )

    @classmethod
    def from_response(cls, model: str, usage) -> Usage:
        """Build from an SDK `usage` object (cache fields can be None)."""
        return cls(
            model=model,
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", None) or 0,
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", None) or 0,
        )


def cost_usd(u: Usage) -> float:
    """Estimated cost at list prices (USD per million tokens). Raises KeyError for a model with no price row."""
    p = settings.prices.get(u.model) or NO_CALL_PRICES.get(u.model)
    if p is None:
        raise KeyError(f"no price for model {u.model!r}; add it to settings.prices")
    return (
        u.input_tokens * p["input"]
        + u.output_tokens * p["output"]
        + u.cache_read_tokens * p["cache_read"]
        + u.cache_write_tokens * p["cache_write"]
    ) / 1_000_000
