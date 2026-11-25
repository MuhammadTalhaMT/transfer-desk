"""`tda backtest` runs the fee-paid sign_one set as a second backtest unless given --skip-fee-paid."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from backend import cli
from backend.backtest import report as report_mod
from backend.backtest import run as run_mod
from backend.backtest.run import BacktestReport
from backend.config import settings


@pytest.mark.parametrize("args, sources", [([], ["movers", "fee_paid"]), (["--skip-fee-paid"], ["movers"])])
def test_backtest_runs_fee_paid_unless_skipped(monkeypatch, args, sources):
    seen = []

    def fake_run(years, *, resume=True, log=print, source="movers", con=None):
        seen.append(source)
        return BacktestReport(windows=[], data_version="x", seconds=0.0)

    monkeypatch.setattr(run_mod, "run_backtest", fake_run)
    monkeypatch.setattr(report_mod, "write_report", lambda rep, path: (settings.root / "reports" / "backtest.md",))
    res = CliRunner().invoke(cli.app, ["backtest", "--start", "2021", "--end", "2021", *args])
    assert res.exit_code == 0, res.output
    assert seen == sources
