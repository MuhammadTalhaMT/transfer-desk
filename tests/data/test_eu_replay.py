"""Replay of the non-EU cap on real LaLiga squads, 2018/19 to 2023/24.

A squad is every player with 15 or more LaLiga appearances for the club in the season (`games.season`, competition
ES1). Status is read on 1 September of the season's start year (the summer window has closed), so UK players count
as EU through 2020/21 and as non-EU from 2021/22. A squad "breaks the cap" when more than three of its players
count as non-EU. LaLiga clubs did register these squads, so a broken squad is mostly the data's error, not the club's
(mid-season turnover and the three-or-five cap question account for some).

Rules compared:
- before: Transfermarkt's one citizenship, `eu.is_eu` (the rule before this change);
- second passport: every recorded citizenship (`citizenship.citizenships`), `eu.is_eu_any`;
- after: the same plus LaLiga's Cotonou (ACP) treatment, `eu.cap_status(..., "ES1")`, which the pool now uses.

`reports/registration.md` records the table; the last test keeps it in step with the data. Print it with
`uv run python -m tests.data.test_eu_replay`.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from backend.config import settings
from backend.data.citizenship import citizenships, wikidata_pin
from backend.data.duck import data_version_of
from backend.data.eu import cap_status, is_eu, is_eu_any

SEASONS = range(2018, 2024)
MIN_APPS = 15
CAP = 3
RULES = ("before", "second_passport", "after")
REPORT = settings.root / "reports" / "registration.md"

_SQUADS = """
select g.season, a.player_club_id as club_id, a.player_id, p.country_of_citizenship as tm
from appearances a join games g using (game_id) join players p using (player_id)
where g.competition_id = 'ES1' and g.season between $lo and $hi
group by all having count(*) >= $min_apps
"""


def as_of_for(season: int) -> date:
    return date(season, 9, 1)


def squads(con) -> pd.DataFrame:
    """One row per (season, club, player) with 15+ LaLiga appearances, and whether he counts as non-EU per rule."""
    df = con.execute(_SQUADS, {"lo": min(SEASONS), "hi": max(SEASONS), "min_apps": MIN_APPS}).df()
    cits = citizenships(con, df["player_id"].unique().tolist())
    by_id = dict(zip(cits["player_id"], cits["citizenships"]))
    d = df["season"].map(as_of_for)
    lists = df["player_id"].map(by_id)
    df["before"] = [is_eu(c if isinstance(c, str) else None, day) is not True for c, day in zip(df["tm"], d)]
    df["second_passport"] = [is_eu_any(c, day) is not True for c, day in zip(lists, d)]
    df["after"] = [cap_status(c, day, "ES1")[0] is not True for c, day in zip(lists, d)]
    return df


def shares(con) -> pd.DataFrame:
    """Per season: squads, and for each rule the share of squads over the cap and the mean non-EU count."""
    df = squads(con)
    per_club = df.groupby(["season", "club_id"])[list(RULES)].sum()
    out = per_club.groupby("season").agg(
        squads=("before", "size"),
        **{f"{r}_over": (r, lambda s: float((s > CAP).mean())) for r in RULES},
        **{f"{r}_mean": (r, "mean") for r in RULES},
    )
    out.loc["all"] = [
        len(per_club),
        *[float((per_club[r] > CAP).mean()) for r in RULES],
        *[float(per_club[r].mean()) for r in RULES],
    ]
    return out


def table(con) -> str:
    """The markdown table recorded in reports/registration.md."""
    s = shares(con)
    lines = [
        "| Season | Squads | Over 3 non-EU: before | Second passport | After (plus ACP) | Mean non-EU: before | After |",
        "|---|---|---|---|---|---|---|",
    ]
    for season, r in s.iterrows():
        label = "2018 to 2023" if season == "all" else f"{season}/{(int(season) + 1) % 100:02d}"
        lines.append(
            f"| {label} | {int(r['squads'])} | {r['before_over']:.0%} | {r['second_passport_over']:.0%} | "
            f"{r['after_over']:.0%} | {r['before_mean']:.2f} | {r['after_mean']:.2f} |"
        )
    return "\n".join(lines)


def test_every_season_has_twenty_squads(con):
    s = shares(con)
    assert (s.loc[list(SEASONS), "squads"] == 20).all()


def test_the_share_over_the_cap_drops_in_every_season(con):
    s = shares(con)
    for season in SEASONS:
        r = s.loc[season]
        assert r["second_passport_over"] <= r["before_over"], season
        assert r["after_over"] < r["before_over"], season
        assert r["after_mean"] < r["before_mean"], season
    assert s.loc["all", "after_over"] < s.loc["all", "second_passport_over"] < s.loc["all", "before_over"]


def test_report_records_the_current_table(con):
    text = REPORT.read_text(encoding="utf-8")
    assert table(con) in text, "reports/registration.md is stale: rerun `uv run python -m tests.data.test_eu_replay`"
    assert data_version_of(con) in text
    on, sha = wikidata_pin()
    assert f"pinned {on}, sha256\n{sha}" in text or f"pinned {on}, sha256 {sha}" in text, "Wikidata pin is stale"


if __name__ == "__main__":
    from backend.data.duck import open_duck

    c = open_duck()
    print(f"data_version {data_version_of(c)}\n")
    print(table(c))
