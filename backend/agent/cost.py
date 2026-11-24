"""Token usage and its estimated USD cost from the list-price table in `backend/config.py`."""

from __future__ import annotations

from dataclasses import dataclass

from backend.config import settings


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
    if u.model not in settings.prices:
        raise KeyError(f"no price for model {u.model!r}; add it to settings.prices")
    p = settings.prices[u.model]
    return (
        u.input_tokens * p["input"]
        + u.output_tokens * p["output"]
        + u.cache_read_tokens * p["cache_read"]
        + u.cache_write_tokens * p["cache_write"]
    ) / 1_000_000
