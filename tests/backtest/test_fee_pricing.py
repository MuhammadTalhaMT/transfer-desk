"""Per-question pricing under the fee model: every strategy in a question is priced for its buying club.

One 2021 window on the first LIMIT questions and SQUAD_LIMIT club-windows, as test_backtest.py does.
With the flat ratio the helpers are the identity, so the backtest is unchanged (pinned exactly by
test_backtest.test_flat_window_matches_golden); the fee-model window itself is pinned by its own golden
(`test_fee_model_window_matches_golden`).
"""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

import backend.data.price as price
from backend.backtest import run as bt_run
from backend.backtest.windows import real_signings
from backend.data.asof import candidate_pool
from backend.data.duck import open_duck
from backend.data.price import proxy_price

AS_OF = date(2021, 7, 1)
LIMIT = 8
SQUAD_LIMIT = 1


@pytest.fixture(scope="module")
def con():
    c = open_duck()
    yield c
    c.close()


@pytest.fixture(scope="module")
def fee_window(con):
    """(Decisions, WindowResult) of the window under the fee model (`golden.fee_model_window`). The patch covers
    only the run; a test that prices anything itself sets PRICE_MODEL itself."""
    from tests.backtest import golden

    default = price.PRICE_MODEL
    dec, res = golden.fee_model_window(con)
    assert price.PRICE_MODEL == default
    return dec, res


def test_fee_model_window_matches_golden(fee_window):
    """The default per-buyer fee-model path (`_buyer_prices`, `_priced`, per-buyer columns) equals its saved golden
    fixture exactly (tests/backtest/golden.py, FEE_FIXTURE), as the flat window does its own."""
    import json

    from tests.backtest import golden

    _, res = fee_window
    assert res.price_model == "fee_model"
    assert (golden.AS_OF, golden.LIMIT, golden.SQUAD_LIMIT) == (AS_OF, LIMIT, SQUAD_LIMIT)
    assert golden.golden_payload(res) == json.loads(golden.FEE_FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def mv_24m(con, fee_window):
    """24-month value per pool player (NaN if he left), from the backtest's own outcome table."""
    dec, _ = fee_window
    extra = pd.DataFrame(columns=["player_id", "sub_position", "mv0", "price_eur"])
    out, _ = bt_run.outcome_table(con, AS_OF, dec.scored, extra)
    return out["mv_24m"].astype(float)


STRATEGIES = ("agent", "max_mv", "youngest", "most_minutes")
TOL = 1e-6  # regret is stored as float32 for random draws


def test_flat_helpers_are_identity(con, monkeypatch):
    monkeypatch.setattr(price, "PRICE_MODEL", "flat")
    sig = real_signings(con, AS_OF).head(5).assign(actual_mv_eur=1.0, actual_price_eur=1.0, fee_value_ratio=1.0)
    before = sig.copy()
    assert bt_run._buyer_prices(con, AS_OF, sig, []) is None
    pd.testing.assert_frame_equal(sig, before)
    frame = pd.DataFrame({"player_id": [1, 2], "sub_position": ["Goalkeeper", "Centre-Back"], "price_eur": [1.0, 2.0]})
    assert bt_run._priced(frame, None, 418, ["Goalkeeper"]) is frame
    assert bt_run._out_for(frame, None, 418) is frame


def test_each_question_priced_for_its_buyer(con, fee_window, mv_24m, monkeypatch):
    monkeypatch.setattr(price, "PRICE_MODEL", "fee_model")
    dec, res = fee_window
    assert dec.price_model == res.price_model == "fee_model"
    bp = dec.buyer_prices
    cases = res.cases[res.cases["status"] == "optimal"]
    assert len(cases) >= 3
    for r in cases.itertuples():
        own = proxy_price(con, [r.player_id], AS_OF, r.to_club_id).set_index("player_id")["price_eur"]
        assert r.actual_price_eur == pytest.approx(own.loc[r.player_id], rel=1e-9)
        assert r.budget_eur == math.ceil(r.actual_price_eur)
        assert r.actual_signing_price_eur == r.actual_price_eur  # budget and evaluation read one number
        assert bp.loc[(r.to_club_id, r.player_id)] == r.actual_price_eur
        pool = candidate_pool(con, AS_OF, [r.sub_position], None, 900, buyer_club_id=r.to_club_id)
        pool = pool.set_index("player_id")["price_eur"]
        assert r.agent_price_eur == pytest.approx(pool.loc[r.agent_id], rel=1e-9)
        for s in STRATEGIES:
            pid = getattr(r, f"{s}_id")
            if pd.isna(pid):
                continue
            p = getattr(r, f"{s}_price_eur")
            assert not np.isnan(p) and p <= r.budget_eur, s
            assert p == bp.loc[(r.to_club_id, int(pid))], s
            mv = mv_24m.loc[int(pid)]
            if not np.isnan(mv):
                assert getattr(r, f"{s}_value_created") == pytest.approx(mv - p, rel=1e-12), s
                assert getattr(r, f"{s}_regret") >= -TOL, s
    # the price differs from the no-buyer price, so the buyer is really used
    nob = proxy_price(con, cases["player_id"].astype(int).tolist(), AS_OF).set_index("player_id")["price_eur"]
    assert not np.allclose(nob.loc[cases["player_id"]].to_numpy(), cases["actual_price_eur"].to_numpy())


def test_random_draws_priced_for_the_buyer(fee_window, mv_24m):
    dec, res = fee_window
    ok = (res.cases["status"] == "optimal").to_numpy()
    checked = 0
    for i, r in enumerate(res.cases.itertuples()):
        if not ok[i]:
            continue
        ids = dec.random_ids[i]
        ids = ids[ids >= 0]
        p = bt_run._lookup(dec.buyer_prices, np.full(len(ids), r.to_club_id), ids)
        assert not np.isnan(p).any() and (p <= r.budget_eur).all()
        mv = mv_24m.reindex(ids).to_numpy()
        expected = (r.hindsight_value - (mv - p)) / r.budget_eur
        got = res.random["regret"][i][dec.random_ids[i] >= 0].astype(float)
        valued = ~np.isnan(mv)
        np.testing.assert_allclose(got[valued], expected[valued], rtol=1e-5, atol=TOL)
        assert np.isnan(got[~valued]).all()
        assert (got[valued] >= -TOL).all()
        checked += int(valued.sum())
    assert checked > 100


def test_squads_priced_for_the_buyer(fee_window, mv_24m):
    dec, res = fee_window
    bp = dec.buyer_prices
    sq = res.squads[res.squads["status"] == "optimal"]
    assert len(sq) >= 1
    for r in sq.itertuples():
        assert sum(r.actual_price_eur) <= r.budget_eur < sum(r.actual_price_eur) + 1
        assert np.isfinite(r.hindsight_value) and np.isfinite(r.actual_signing_value)
        for s in STRATEGIES:
            ids = [int(i) for i in getattr(r, f"{s}_ids") if not pd.isna(i)]
            p = bt_run._lookup(bp, np.full(len(ids), r.to_club_id), ids)
            assert not np.isnan(p).any() and p.sum() <= r.budget_eur, s
            mv = mv_24m.reindex(ids).to_numpy()
            if len(ids) and not np.isnan(mv).any():
                assert getattr(r, f"{s}_value") == pytest.approx((mv - p).sum(), rel=1e-12), s
                assert getattr(r, f"{s}_regret") >= -TOL, s
    # random portfolios: every complete draw fits the shared budget at the buyer's prices
    i = res.squads.index.get_loc(sq.index[0])
    r = sq.iloc[0]
    draws = dec.squad_random_ids[i]
    full = (draws >= 0).all(axis=0)
    assert full.sum() > 100
    for j in np.flatnonzero(full):
        p = bt_run._lookup(bp, np.full(draws.shape[0], r["to_club_id"]), draws[:, j])
        assert not np.isnan(p).any() and p.sum() <= r["budget_eur"]
    reg = res.squad_random["regret"][i].astype(float)
    assert np.isfinite(reg).any() and (reg[np.isfinite(reg)] >= -TOL).all()
