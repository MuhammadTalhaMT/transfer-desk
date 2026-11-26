"""Fee model: fee/value ratio per player, fitted on fee-paid transfers before as_of.

Walk-forward check against the pinned snapshot: for each summer t in 2020 to 2023 the model is
fitted at 1 July t and scored on the fees dated 1 July to 31 August t, against the flat median
ratio fitted on the same training fees. The research reference (the research harness's fee check) measured
14.5% lower mean absolute log error with buyer features; it also used value slope, tenure, minutes
and valuation age, which this model does not, so only "below flat" is asserted.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

import backend.data.price as price
from backend.data.asof import candidate_pool, club_strength_as_of, mv_as_of
from collections import OrderedDict

import backend.data.fee_model as fee_model
from backend.data.duck import data_version_of
from backend.data.fee_model import FEATURES, FeeModel, _fee_frame, fit_fee_model
from backend.data.price import fee_value_ratio, price_eur, proxy_price
from tests.data.test_asof import _poisoned

WALK_YEARS = [2020, 2021, 2022, 2023]
AS_OF = date(2021, 7, 1)
IDS = [50202, 69751, 81999, 342229, 418560, 8198, 28003]
REAL_MADRID, MAN_CITY, COPENHAGEN = 418, 281, 190


def walk_forward(con, years=WALK_YEARS) -> pd.DataFrame:
    """Per summer and test population: n, mean absolute log error of flat and of the model.

    Populations: "all" summer fees, and "covered" (buyer in a covered league, as every backtest
    question is). Model variants: with the buyer (league and strength, what
    `proxy_price(..., buyer_club_id)` gives; see test_buyer_features_match_training) and with
    no buyer (`buyer_club_id=None`).
    """
    rows = []
    for t in years:
        as_of = date(t, 7, 1)
        m = fit_fee_model(con, as_of)
        test = _fee_frame(con, date(t, 9, 1), since=as_of)
        for population, te in (("all", test), ("covered", test[test["buyer_league"].notna()])):
            lr = np.log(te["transfer_fee"] / te["mv_eur"]).to_numpy()
            preds = {
                "flat": np.full(len(te), np.log(m.flat_ratio)),
                "model": np.log(m.predict_ratio(te)),
                "no_buyer": np.log(m.predict_ratio(te.assign(buyer_league=None, buyer_strength=np.nan))),
            }
            row = {"year": t, "population": population, "n_train": m.n_train, "n_test": len(te)}
            for k, p in preds.items():
                row[f"mae_{k}"] = float(np.mean(np.abs(lr - p)))
                row[f"bias_{k}"] = float(np.median(lr - p))  # median of actual minus predicted log ratio
            rows.append(row)
    return pd.DataFrame(rows)


def _pooled(r: pd.DataFrame, col: str) -> float:
    return float((r[col] * r["n_test"]).sum() / r["n_test"].sum())


def test_walk_forward_beats_flat(con):
    r = walk_forward(con)
    with pd.option_context("display.width", 200):
        print("\n" + r.round(4).to_string(index=False))
    for population, rp in r.groupby("population"):
        flat = _pooled(rp, "mae_flat")
        for k in ("model", "no_buyer"):
            v = _pooled(rp, f"mae_{k}")
            print(f"{population}: pooled mae_{k} {v:.4f} vs flat {flat:.4f} ({100 * (1 - v / flat):.1f}% lower)")
        assert (rp["n_test"] >= 150).all()
        assert _pooled(rp, "mae_model") < flat, population
        # and in every summer on its own, not only pooled
        for y in rp.itertuples():
            assert y.mae_model < y.mae_flat, (population, y.year)
    # The no-buyer variant is reported, not asserted: on covered buyers it loses to flat in 2020
    # and 2021 (printed above when run with -s).


def _pair(model: FeeModel, **over) -> pd.DataFrame:
    base = {
        "mv_eur": 5_000_000.0,
        "sub_position": "Centre-Forward",
        "seller_league": "NL1",
        "buyer_league": "GB1",
        "seller_strength": 3_000_000.0,
        "buyer_strength": 15_000_000.0,
        "contract_years_left": np.nan,
    } | over
    return pd.DataFrame([base | {"age": 19.0}, base | {"age": 30.0}])


@pytest.mark.parametrize("as_of", [date(2020, 7, 1), date(2023, 7, 1)])
def test_young_player_costs_more_per_euro_of_value(con, as_of):
    m = fit_fee_model(con, as_of)
    for over in ({}, {"buyer_league": None, "buyer_strength": np.nan}, {"mv_eur": 20_000_000.0, "seller_league": "ES1"}):
        young, old = m.predict_ratio(_pair(m, **over))
        print(f"\n{as_of} {over}: ratio at 19 {young:.3f}, at 30 {old:.3f}")
        assert young > old


@pytest.mark.parametrize("as_of", [date(2019, 7, 1), date(2022, 7, 1)])
def test_no_fee_on_or_after_as_of(con, as_of):
    m = fit_fee_model(con, as_of, cache=False)
    assert m.train_max_date < pd.Timestamp(as_of)
    assert m.n_train > 1000
    frame = _fee_frame(con, as_of)
    assert frame["transfer_date"].max() < pd.Timestamp(as_of)
    # every strength snapshot read for a training fee is dated on or before that fee
    assert (frame["snapshot_date"] <= frame["transfer_date"]).all()

    poisoned = _poisoned(con, as_of)
    try:
        mp = fit_fee_model(poisoned, as_of, cache=False)
        assert mp.n_train == m.n_train and mp.train_max_date == m.train_max_date
        probe = frame.tail(200)
        np.testing.assert_array_equal(mp.predict_ratio(probe), m.predict_ratio(probe))
        a = price.model_ratio(poisoned, mv_as_of(poisoned, IDS, as_of), as_of, REAL_MADRID, cache=False)
        b = price.model_ratio(con, mv_as_of(con, IDS, as_of), as_of, REAL_MADRID, cache=False)
        np.testing.assert_array_equal(a, b)
    finally:
        poisoned.close()


def record_fits(monkeypatch) -> list:
    """Patch `fee_model._fit` to record the connection of every fit it runs; returns that list."""
    fits = []
    real = fee_model._fit

    def fit(con, as_of, cache):
        fits.append(con)
        return real(con, as_of, cache)

    monkeypatch.setattr(fee_model, "_fit", fit)
    return fits


def assert_fits_its_own(con, other, as_of, build, monkeypatch):
    """Under the fee model, `build(c)` on `other` (an in-memory connection over the snapshot) runs its
    own fit and leaves the caches as the clean `con` left them; returns (build(con), build(other))."""
    monkeypatch.setattr(price, "PRICE_MODEL", "fee_model")
    fits = record_fits(monkeypatch)
    clean = build(con)
    assert fee_model.cache_key(con, as_of)[0]  # the snapshot file
    assert fee_model.cache_key(other, as_of) is None
    before = (set(fee_model._model_cache), set(fee_model._strength_cache))
    n = len(fits)
    got = build(other)
    assert any(c is other for c in fits[n:])
    assert (set(fee_model._model_cache), set(fee_model._strength_cache)) == before
    n = len(fits)
    build(con)
    assert len(fits) == n  # the clean connection is served from the cache
    return clean, got


@pytest.mark.parametrize("as_of", [date(2019, 7, 1), date(2022, 7, 1)])
def test_poisoned_pool_under_fee_model(con, as_of, monkeypatch):
    """test_asof.test_transfers_filtered's poisoned pool, priced by the fee model.

    The clean pool is built first, so the caches hold the clean model when the poisoned pool asks.
    The poisoned connection fits its own model on the rewritten rows and must still price every
    player the same, with and without a buyer.
    """
    args = (as_of, ["Left-Back"], "ES1", 900)
    poisoned = _poisoned(con, as_of)
    try:
        assert data_version_of(poisoned) != data_version_of(con)
        b, a = assert_fits_its_own(con, poisoned, as_of, lambda c: candidate_pool(c, *args, buyer_club_id=REAL_MADRID),
                                   monkeypatch)
        b0, a0 = assert_fits_its_own(con, poisoned, as_of, lambda c: candidate_pool(c, *args), monkeypatch)
    finally:
        poisoned.close()
    pd.testing.assert_frame_equal(a, b)
    pd.testing.assert_frame_equal(a0, b0)
    # the fee model really priced it: not the flat ratio
    assert not np.allclose(b["price_eur"], price_eur(b["mv_eur"], fee_value_ratio(con, as_of)))


def test_caches_keep_the_most_recent_keys():
    cache = OrderedDict()
    size = 4
    for i in range(size):
        fee_model._cached(cache, size, i, lambda i=i: i)
    assert fee_model._cached(cache, size, 0, lambda: "remade") == 0  # a hit refreshes key 0
    fee_model._cached(cache, size, "new", lambda: "new")
    assert len(cache) == size
    assert 1 not in cache and 0 in cache  # the least recently used key went, not the oldest inserted
    calls = []
    assert fee_model._cached(cache, size, None, lambda: calls.append(1) or "x") == "x"
    assert fee_model._cached(cache, size, None, lambda: calls.append(1) or "x") == "x"
    assert len(calls) == 2 and None not in cache  # key None is never cached


def test_one_fit_fits_in_the_strength_cache(con, monkeypatch):
    """Pricing at the latest backtest date fits a model that reads one strength snapshot per training
    season; all of them and the pricing date's own entry stay cached together."""
    monkeypatch.setattr(fee_model, "_strength_cache", OrderedDict())
    monkeypatch.setattr(fee_model, "_model_cache", OrderedDict())
    d = date(2023, 7, 1)
    price.model_ratio(con, mv_as_of(con, IDS, d), d, REAL_MADRID)
    assert fee_model.cache_key(con, d) in fee_model._strength_cache
    assert fee_model.cache_key(con, d) in fee_model._model_cache
    assert 15 <= len(fee_model._strength_cache) < fee_model.STRENGTH_CACHE_SIZE


def test_predictions_are_clipped_to_training_ratios(con):
    m = fit_fee_model(con, AS_OF)
    assert 0 < m.clip_lo < m.flat_ratio < m.clip_hi
    wild = pd.DataFrame([{"age": a, "mv_eur": v, "sub_position": "Goalkeeper", "seller_league": None,
                          "buyer_league": None, "seller_strength": np.nan, "buyer_strength": np.nan,
                          "contract_years_left": np.nan} for a in (15.0, 45.0) for v in (1e3, 3e8)])
    r = m.predict_ratio(wild)
    assert ((r >= m.clip_lo) & (r <= m.clip_hi)).all()
    assert set(FEATURES) == {"age", "log_mv", "seller_league", "buyer_league", "seller_strength",
                             "buyer_strength", "sub_position", "contract_years_left"}


def test_club_strength_matches_pool(con):
    s = club_strength_as_of(con, AS_OF).set_index("club_id")
    pool = candidate_pool(con, AS_OF, [], None, 0)
    per_club = pool.dropna(subset=["club_id"]).groupby("club_id").agg(
        club_strength=("club_strength", "first"), league_id=("league_id", "first"))
    per_club.index = per_club.index.astype(int)
    s.index = s.index.astype(int)
    joined = per_club.join(s.add_suffix("_h"), how="left")
    assert len(joined) > 1000
    assert (joined["league_id"].fillna("-") == joined["league_id_h"].fillna("-")).all()
    np.testing.assert_allclose(joined["club_strength"], joined["club_strength_h"], rtol=1e-9)


def _proxy_price_before_task_4(con, player_ids, as_of):
    """Frozen copy of proxy_price as it was before the fee model."""
    mv = mv_as_of(con, player_ids, as_of)
    ratio = fee_value_ratio(con, as_of)
    mv["ratio"] = ratio
    mv["price_eur"] = mv["mv_eur"].astype(float) * ratio
    return mv


@pytest.mark.parametrize("buyer_club_id", [None, REAL_MADRID])
def test_flat_switch_is_todays_price(con, buyer_club_id, monkeypatch):
    monkeypatch.setattr(price, "PRICE_MODEL", "flat")
    got = proxy_price(con, IDS, AS_OF, buyer_club_id)
    pd.testing.assert_frame_equal(got, _proxy_price_before_task_4(con, IDS, AS_OF))


def test_fee_model_switch_prices_both_sides_alike(con, monkeypatch):
    monkeypatch.setattr(price, "PRICE_MODEL", "fee_model")
    flat_cols = list(_proxy_price_before_task_4(con, IDS, AS_OF).columns)
    got = proxy_price(con, IDS, AS_OF)
    assert list(got.columns) == flat_cols
    assert got["ratio"].nunique() > 1
    np.testing.assert_allclose(got["price_eur"], got["mv_eur"].astype(float) * got["ratio"])
    # the pool and the real-signing proxy give the same player the same price
    pool = candidate_pool(con, AS_OF, ["Centre-Forward"], None, 900)
    sample = pool.sample(40, random_state=0)
    pp = proxy_price(con, sample["player_id"].astype(int).tolist(), AS_OF).set_index("player_id")["price_eur"]
    np.testing.assert_allclose(pp.loc[sample["player_id"]].to_numpy(), sample["price_eur"].to_numpy(), rtol=1e-9)
    # a buyer moves the price
    rm = proxy_price(con, IDS, AS_OF, REAL_MADRID)
    assert not np.allclose(rm["ratio"], got["ratio"])
    # value-model cohorts build pools from the data start, so the fee model must price them too
    early = candidate_pool(con, date(2013, 7, 1), ["Centre-Back"], "ES1", 900)
    assert len(early) > 100 and early["price_eur"].notna().all() and (early["price_eur"] > 0).all()


def test_too_few_fees_raises(con):
    with pytest.raises(ValueError):
        fit_fee_model(con, date(2008, 7, 1), cache=False)  # 42 usable fees


def test_buyer_features_match_training(con):
    """Buyer features derived from buyer_club_id at as_of are the ones a summer fee is trained with,
    so the walk-forward "model" column measures the proxy_price(..., buyer_club_id) path."""
    as_of = date(2022, 7, 1)
    test = _fee_frame(con, date(2022, 9, 1), since=as_of)
    feats = price._with_buyer(con, test[["player_id"]].copy(), test["to_club_id"].to_numpy(), as_of, True)
    pd.testing.assert_series_equal(feats["buyer_strength"], test["buyer_strength"], check_names=False)
    assert (feats["buyer_league"].fillna("-") == test["buyer_league"].fillna("-")).all()


def test_rich_english_buyer_pays_more_than_danish(con):
    """Same player, two buyers at 2021-07-01: Manchester City (GB1, the strongest GB1 club, mean
    value about 28m) and FC Copenhagen (DK1). The data says the English buyer pays a higher ratio."""
    mv = mv_as_of(con, IDS, AS_OF)
    city = price.model_ratio(con, mv, AS_OF, MAN_CITY)
    cph = price.model_ratio(con, mv, AS_OF, COPENHAGEN)
    print("\nratio Man City vs Copenhagen:", np.round(city, 3), np.round(cph, 3))
    assert (city > cph).all()


def test_per_buyer_prices_agree(con, monkeypatch):
    """Pool, proxy_price and a per-row-buyer model_ratio call (the backtest's form) give the same price."""
    monkeypatch.setattr(price, "PRICE_MODEL", "fee_model")
    pool = candidate_pool(con, AS_OF, ["Centre-Forward"], None, 900, buyer_club_id=MAN_CITY)
    sample = pool.sample(30, random_state=1)
    ids = sample["player_id"].astype(int).tolist()
    pp = proxy_price(con, ids, AS_OF, MAN_CITY).set_index("player_id")["price_eur"]
    np.testing.assert_allclose(pp.loc[ids].to_numpy(), sample["price_eur"].to_numpy(), rtol=1e-9)
    # the backtest's one-call form: the same players for two buyers, one buyer id per row
    pairs = pd.concat([sample, sample], ignore_index=True)
    buyers = np.repeat([float(MAN_CITY), float(COPENHAGEN)], len(sample))
    both = pairs["mv_eur"].to_numpy(dtype=float) * price.model_ratio(con, pairs, AS_OF, buyers)
    np.testing.assert_allclose(both[: len(sample)], sample["price_eur"].to_numpy(), rtol=1e-9)
    pc = proxy_price(con, ids, AS_OF, COPENHAGEN).set_index("player_id")["price_eur"]
    np.testing.assert_allclose(both[len(sample):], pc.loc[ids].to_numpy(), rtol=1e-9)
