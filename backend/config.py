"""Paths, model ids and prices. Prices are list prices per million tokens and costs derived from them are estimates."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT
    data_dir: Path = ROOT / "data"
    raw_dir: Path = ROOT / "data" / "raw"
    state_dir: Path = ROOT / "state"
    state_db: Path = ROOT / "state" / "app.db"
    # TDA_OUTBOX_DIR points approvals at a scratch folder for browser tests; read once at import.
    outbox_dir: Path = Path(os.environ.get("TDA_OUTBOX_DIR") or ROOT / "outbox")
    reports_dir: Path = ROOT / "reports"
    upstream_base: str = "https://pub-e682421888d945d684bcae8890b0ec20.r2.dev/data/"
    parse_model: str = "claude-opus-5-5"
    explain_model: str = "claude-opus-5-5"
    # USD per million tokens: input, output, cache read, cache write (5 min). Source: Anthropic pricing, Nov 2026.
    prices: dict = field(
        default_factory=lambda: {
            "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.10, "cache_write": 2.50},
            "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125},
            "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00},
        }
    )
    data_start: str = "2013-07-01"


settings = Settings()
