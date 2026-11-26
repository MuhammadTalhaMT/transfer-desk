"""Build the solver test fixture `pool_2022_lb.parquet` from the pinned raw CSVs.

TEST-ONLY. This script exists because the data layer (Task 3) and the models
(Task 5) are built in parallel with the solver. It must never feed product output.

What is real (as of 2022-07-01, nothing on or after that date is read):
- identity, sub_position, foot, height and date of birth from `players`
  (age is completed years at 2022-07-01);
- mv_eur, valuation date, club and league from the latest `player_valuations`
  row dated before 2022-07-01 (club name joined from `clubs` on that row's club id);
- mv slopes: mv_eur over the latest valuation before as_of minus 6, 12 and 24
  months, minus 1 (NaN when no earlier valuation exists);
- prev_minutes, ga_per90, cards_per90 from `appearances` dated
  2021-07-01 to 2022-06-30;
- citizenship from `players.country_of_citizenship`, is_eu from `backend.data.eu` at 2022-07-01.

What is a fixture stand-in (documented, deterministic, not a model):
- price_eur = PRICE_RATIO * mv_eur, PRICE_RATIO = 0.9;
- prev_starts_share = share of 2021/22 appearances with at least 60 minutes;
- club_strength, league_strength, adaptation_rate, adaptation_n are constants
  (LEAGUE_STRENGTH map, 0.5, 0.5, 0);
- score columns come from `fixture_scores(mv_eur, age)` below, a hand-written
  function of value and age chosen so the objective is not monotone in price
  (young players grow, old players carry downside). It is not a trained model.

Selection: Left-Backs and Centre-Forwards valued in ES1 or PO1, valuation in the
12 months before as_of, at least 900 minutes in 2021/22, foot known, value
between EUR 0.3M and 25M. Within each position, rows are sorted by value and
taken at evenly spaced ranks (16 Left-Backs, 14 Centre-Forwards).

Run from the repo root:  uv run python tests/solver/fixtures/make_pool.py
"""

from __future__ import annotations

import math
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from backend.data.eu import is_eu
from backend.data.schema import SCORED_COLUMNS

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / "data" / "raw"
OUT = Path(__file__).resolve().parent / "pool_2022_lb.parquet"

AS_OF = "2022-07-01"
SEASON_START = "2021-07-01"
DATA_VERSION = "fixture-raw-2022-07-01"
PRICE_RATIO = 0.9
LEAGUES = ("ES1", "PO1")
LEAGUE_STRENGTH = {"ES1": 0.85, "PO1": 0.6}
N_PER_POSITION = {"Left-Back": 16, "Centre-Forward": 14}


def fixture_scores(mv_eur: float, age: int) -> dict[str, float]:
    """Deterministic TEST-ONLY scores. Not a model; never use outside tests.

    growth_q50 = clip(0.35 - 0.03 * (age - 20) - 0.04 * log10(mv_eur / 1e6), -0.5, 1.0)
    growth_q10 = growth_q50 - 0.25,  growth_q90 = growth_q50 + 0.30
    ev_eur      = mv_eur * (1 + growth_q50)
    downside_eur = mv_eur * max(0, -growth_q10)
    p_fit       = clip(0.85 - 0.02 * |age - 26| - 0.05 * log10(mv_eur / 1e6), 0.05, 0.95)
    p_beat_pool = clip(0.5 + growth_q50, 0.05, 0.95)
    p_left      = clip(0.03 + 0.02 * |age - 25| + 0.03 * max(0, -log10(mv_eur / 1e6)), 0.01, 0.40)

    p_left was added after the pool was first written (the beat floor reads it); it was appended to the
    saved parquet with this same function of mv_eur and age, so the other columns are unchanged.
    """
    lmv = math.log10(mv_eur / 1e6)
    q50 = float(np.clip(0.35 - 0.03 * (age - 20) - 0.04 * lmv, -0.5, 1.0))
    q10, q90 = q50 - 0.25, q50 + 0.30
    return {
        "growth_q10": q10,
        "growth_q50": q50,
        "growth_q90": q90,
        "ev_eur": mv_eur * (1 + q50),
        "downside_eur": mv_eur * max(0.0, -q10),
        "p_fit": float(np.clip(0.85 - 0.02 * abs(age - 26) - 0.05 * lmv, 0.05, 0.95)),
        "p_beat_pool": float(np.clip(0.5 + q50, 0.05, 0.95)),
        "p_left": float(np.clip(0.03 + 0.02 * abs(age - 25) + 0.03 * max(0.0, -lmv), 0.01, 0.40)),
    }


SQL = f"""
with pv as (
    select player_id, date, market_value_in_eur as mv, current_club_id as club_id,
           player_club_domestic_competition_id as league_id
    from read_csv_auto('{RAW / "player_valuations.csv.gz"}')
    where date < DATE '{AS_OF}'
),
latest as (
    select * from (
        select pv.*, row_number() over (partition by player_id order by date desc) as rn from pv
    ) where rn = 1
),
mv_then as (
    select l.player_id,
        (select p2.mv from pv p2 where p2.player_id = l.player_id
            and p2.date < DATE '{AS_OF}' - INTERVAL 6 MONTH order by p2.date desc limit 1) as mv_6m,
        (select p2.mv from pv p2 where p2.player_id = l.player_id
            and p2.date < DATE '{AS_OF}' - INTERVAL 12 MONTH order by p2.date desc limit 1) as mv_12m,
        (select p2.mv from pv p2 where p2.player_id = l.player_id
            and p2.date < DATE '{AS_OF}' - INTERVAL 24 MONTH order by p2.date desc limit 1) as mv_24m
    from latest l
),
apps as (
    select player_id,
        sum(minutes_played) as prev_minutes,
        avg(case when minutes_played >= 60 then 1.0 else 0.0 end) as prev_starts_share,
        sum(goals + assists) as ga,
        sum(yellow_cards + red_cards) as cards
    from read_csv_auto('{RAW / "appearances.csv.gz"}')
    where date >= DATE '{SEASON_START}' and date < DATE '{AS_OF}'
    group by player_id
),
pl as (
    select player_id, name, sub_position, foot, height_in_cm as height_cm, date_of_birth,
           country_of_citizenship as citizenship
    from read_csv_auto('{RAW / "players.csv.gz"}')
)
select pl.player_id, pl.name, pl.sub_position, pl.foot, pl.height_cm, pl.date_of_birth, pl.citizenship,
       l.date as valuation_date, l.mv as mv_eur, l.club_id, c.name as club_name, l.league_id,
       m.mv_6m, m.mv_12m, m.mv_24m,
       a.prev_minutes, a.prev_starts_share, a.ga, a.cards
from latest l
join pl using (player_id)
join apps a using (player_id)
join mv_then m using (player_id)
left join read_csv_auto('{RAW / "clubs.csv.gz"}') c on c.club_id = l.club_id
where l.league_id in {LEAGUES}
  and l.date >= DATE '{AS_OF}' - INTERVAL 12 MONTH
  and pl.sub_position in ('Left-Back', 'Centre-Forward')
  and pl.foot is not null and pl.date_of_birth is not null
  and a.prev_minutes >= 900
  and l.mv between 300000 and 25000000
"""


def _age(dob: pd.Timestamp, as_of: pd.Timestamp) -> int:
    return as_of.year - dob.year - ((as_of.month, as_of.day) < (dob.month, dob.day))


def build() -> pd.DataFrame:
    raw = duckdb.connect().sql(SQL).df()
    as_of = pd.Timestamp(AS_OF)
    picked = []
    for pos, n in N_PER_POSITION.items():
        sub = raw[raw.sub_position == pos].sort_values(["mv_eur", "player_id"]).reset_index(drop=True)
        idx = np.unique(np.linspace(0, len(sub) - 1, n).round().astype(int))
        picked.append(sub.iloc[idx])
    df = pd.concat(picked, ignore_index=True)

    df["age"] = [_age(pd.Timestamp(d), as_of) for d in df.date_of_birth]
    df["valuation_date"] = pd.to_datetime(df.valuation_date).dt.date
    df["days_since_valuation"] = [(as_of.date() - d).days for d in df.valuation_date]
    for m in (6, 12, 24):
        df[f"mv_slope_{m}m"] = (df.mv_eur / df[f"mv_{m}m"].astype(float) - 1.0).astype(float)
    df["ga_per90"] = df.ga / df.prev_minutes * 90
    df["cards_per90"] = df.cards / df.prev_minutes * 90
    df["club_strength"] = 0.5
    df["league_strength"] = df.league_id.map(LEAGUE_STRENGTH)
    df["price_eur"] = (df.mv_eur * PRICE_RATIO).round()
    df["adaptation_rate"] = 0.5
    df["adaptation_n"] = 0
    scores = pd.DataFrame([fixture_scores(float(mv), int(a)) for mv, a in zip(df.mv_eur, df.age)])
    df = pd.concat([df.reset_index(drop=True), scores], axis=1)
    df["data_version"] = DATA_VERSION
    df["citizenship"] = df.citizenship.astype(object).where(df.citizenship.notna(), None)
    df["is_eu"] = pd.Series([is_eu(c, as_of.date()) for c in df.citizenship], dtype=object)
    df["mv_eur"] = df.mv_eur.astype(float)
    df["prev_minutes"] = df.prev_minutes.astype(int)
    return df[SCORED_COLUMNS + ["valuation_date", "data_version"]]


if __name__ == "__main__":
    pool = build()
    pool.to_parquet(OUT, index=False)
    print(f"wrote {len(pool)} rows to {OUT}")
    print(pool[["player_id", "name", "sub_position", "foot", "age", "league_id", "mv_eur", "price_eur"]].to_string())
