"""API-Football image id map (backend/data/photos/api_football_ids): the team collapse and transfer votes on fixed
frames, the file round trip, a build over a small real slice of the /players cache, the shipped file against ids
checked by hand, and the proof that the map stays display only (no manifest pin, no model, backtest or solver
reader). Nothing here calls the API-Football API."""

from __future__ import annotations

import gzip
import json
import re
import shutil

import pandas as pd
import pytest

from backend.config import settings
from backend.data.photos import api_football_ids as afi
from backend.data.tactics import apif

K3 = ["api_league_id", "api_season", "team_id"]


def _teams(rows):
    return pd.DataFrame(rows, columns=[*K3, "club_id", "team_method"])


# ---- team collapse


def test_club_takes_its_majority_team_and_the_strongest_method():
    t = _teams([
        (39, 2018, 50, 100, "players"), (39, 2019, 50, 100, "name"), (39, 2020, 51, 100, "players"),
        (39, 2018, 60, 200, "name"), (39, 2019, 60, 200, "transfers"),
        (39, 2018, 70, 300, "transfers"),
    ])  # fmt: skip
    choice, dropped = afi.team_choice(t)
    got = {r.club_id: (r.team_id, r.method, r.seasons) for r in choice.itertuples()}
    assert got == {100: (50, "players", 2), 200: (60, "transfers", 2), 300: (70, "transfers", 1)}
    assert dropped == {"tie": 0, "conflict": 0}


def test_a_tie_or_a_shared_team_gives_no_crest():
    t = _teams([
        # club 100: one season on each of two teams, so none
        (39, 2018, 50, 100, "players"), (39, 2019, 51, 100, "players"),
        # team 60 chosen by clubs 200 (3 seasons) and 201 (1): 200 keeps it
        (39, 2018, 60, 200, "players"), (39, 2019, 60, 200, "players"), (39, 2020, 60, 200, "players"),
        (39, 2021, 60, 201, "players"),
        # team 70 chosen by clubs 300 and 301 with 2 seasons each: neither
        (39, 2018, 70, 300, "players"), (39, 2019, 70, 300, "players"),
        (39, 2020, 70, 301, "players"), (39, 2021, 70, 301, "players"),
    ])  # fmt: skip
    choice, dropped = afi.team_choice(t)
    assert dict(zip(choice["club_id"], choice["team_id"])) == {200: 60}
    assert dropped == {"tie": 1, "conflict": 3}


def test_transfer_votes_map_only_unmapped_teams_with_a_clear_majority():
    ent = pd.DataFrame([dict(api_player_id=a, api_league_id=253, api_season=2021, team_id=t)
                        for a, t in [(1, 9), (2, 9), (3, 9), (4, 9), (5, 8), (6, 8), (7, 7)]])  # fmt: skip
    players = pd.DataFrame(dict(api_player_id=[1, 2, 3, 4, 5, 6, 7], player_id=[11, 12, 13, 14, 15, 16, 17],
                                method="name", score=2.0))  # fmt: skip
    mapped = _teams([(253, 2021, 7, 700, "players")])
    tr = pd.DataFrame([
        # team 9: three players at club 900 in the season, one at 901: 900
        (11, "2020-07-01", 900), (12, "2021-02-01", 900), (13, "2019-01-10", 900), (14, "2021-03-01", 901),
        # a move after the span does not count
        (11, "2023-01-01", 999),
        # team 8: two players only, under MIN_TRANSFER_VOTES
        (15, "2021-01-05", 800), (16, "2021-01-05", 800),
        # team 7 is already mapped by the matcher
        (17, "2021-01-05", 701),
    ], columns=["player_id", "transfer_date", "to_club_id"])  # fmt: skip
    v = afi.transfer_votes(ent, players, mapped, tr)
    assert v[[*K3, "club_id", "team_method"]].values.tolist() == [[253, 2021, 9, 900, "transfers"]]


def test_weak_matches_need_surname_and_given_name_evidence():
    """A name score of 1 with no league-checked season: kept only with surname evidence and no given-name clash."""
    ent = pd.DataFrame([
        dict(api_player_id=a, name=n, firstname=f, lastname=ln, api_league_id=262, api_season=2019, minutes=1500.0)
        for a, n, f, ln in [(1, "Thomas Doyle", "Thomas", "Doyle"), (2, "I. Vorobjev", "Ilya", "Vorobjev"),
                            (3, "Pedri", "Pedro", "González López"), (4, "T. Marijnissen", "Thomas", "Marijnissen"),
                            (5, "D. Richards", "David", "Richards"), (6, "J. Smith", "John", "Smith"),
                            (7, "Petr Ten", "Petr", "Ten")]
    ])  # fmt: skip
    tm = pd.DataFrame([
        dict(player_id=p, name=n, first_name=f, last_name=ln)
        for p, n, f, ln in [(11, "Thomas Goddeeris", "Thomas", "Goddeeris"), (12, "Ilya Vorobyev", "Ilya", "Vorobyev"),
                            (13, "Pedri", None, "Pedri"), (14, "Brandon Thomas-Asante", "Brandon", "Thomas-Asante"),
                            (15, "Dave Richards", "Dave", "Richards"), (16, "Wrong Person", "Wrong", "Person"),
                            (17, "Petr Ten", "Petr", "Ten")]
    ])  # fmt: skip
    players = pd.DataFrame(dict(api_player_id=[1, 2, 3, 4, 5, 6, 7], player_id=pd.array([11, 12, 13, 14, 15, 16, 17], dtype="Int64"),
                                method="name", score=[1.0, 1.0, 1.0, 1.0, 1.0, 2.0, 1.0]))  # fmt: skip
    # player 6 scores 2; the rest have no league-checked season (MEX1 2019 is not in these keys)
    keys = pd.DataFrame([dict(api_league_id=39, api_season=2019, competition_id="GB1", season=2019)])
    out = afi.drop_weak(players, ent, tm, keys).set_index("api_player_id")
    assert list(out.loc[[1, 4], "method"]) == ["weak_name", "weak_name"] and out.loc[[1, 4], "player_id"].isna().all()
    assert list(out.loc[[2, 3, 5, 6, 7], "player_id"]) == [12, 13, 15, 16, 17]
    # a league-checked season keeps a score-1 match whatever the names
    keys2 = pd.DataFrame([dict(api_league_id=262, api_season=2019, competition_id="MEX1", season=2019)])
    assert afi.drop_weak(players, ent, tm, keys2)["player_id"].notna().all()


def test_player_rows_keep_only_matched_players():
    p = pd.DataFrame(dict(api_player_id=[1, 2, 3], player_id=pd.array([11, None, 13], dtype="Int64"),
                          method=["name", "no_name_match", "club"], score=[2.0, None, 1.0]))  # fmt: skip
    assert afi.player_rows(p) == [["player", "11", "1", "name"], ["player", "13", "3", "club"]]


def test_hand_rejected_players_are_never_written_or_read(tmp_path):
    bad = next(iter(afi.HAND_REJECTED))
    p = pd.DataFrame(dict(api_player_id=[1, 2], player_id=pd.array([bad, 13], dtype="Int64"),
                          method=["name", "name"], score=[2.0, 2.0]))  # fmt: skip
    assert afi.player_rows(p) == [["player", "13", "2", "name"]]
    f = tmp_path / "m.csv.gz"
    afi.write([["player", str(bad), "358436", "name"], ["player", "13", "2", "name"]], f)
    assert ("player", bad) not in afi.read(f)
    assert ("player", 13) in afi.read(f)
    assert afi.headshot_for(709166) is None  # Hyun-ju Lee: the shipped map's row for him is ignored


# ---- the file


def test_write_read_round_trip_is_byte_stable(tmp_path):
    rows = [["team", "418", "541", "players"], ["player", "69751", "128", "name"], ["player", "10", "115068", "name"]]
    a, b = tmp_path / "a.csv.gz", tmp_path / "b.csv.gz"
    afi.write(rows, a)
    afi.write(list(reversed(rows)), b)
    assert a.read_bytes() == b.read_bytes()
    with gzip.open(a, "rt", encoding="utf-8") as f:
        assert f.readline().strip().split(",") == afi.COLUMNS
    m = afi.read(a)
    assert m[("player", 69751)].url == "https://media.api-sports.io/football/players/128.png"
    assert m[("team", 418)].url == "https://media.api-sports.io/football/teams/541.png"
    assert afi.read(tmp_path / "missing.csv.gz") == {}


# ---- a build over a small real slice of the cache

SLICE = (140, 2021)  # LaLiga 2021/22, Jordi Alba at Barcelona


@pytest.mark.skipif(not (apif.CACHE / str(SLICE[0]) / str(SLICE[1]) / "page-1.json").exists(),
                    reason="API-Football /players cache not on disk")  # fmt: skip
def test_build_over_one_real_league_season(con, tmp_path):
    cache = tmp_path / "players"
    shutil.copytree(apif.CACHE / str(SLICE[0]) / str(SLICE[1]), cache / str(SLICE[0]) / str(SLICE[1]))
    out = tmp_path / "map.csv.gz"
    counts = afi.build(con, out=out, cache=cache)
    m = afi.read(out)
    assert m[("player", 69751)].api_id == 128 and m[("player", 69751)].method == "name"
    assert m[("team", 131)].api_id == 529 and m[("team", 131)].method == "players"  # FC Barcelona
    assert counts["players"] > 400 and counts["teams"] == 20 == counts["api_teams"]
    assert all(k[0] in ("player", "team") for k in m)


# ---- the shipped file


def test_shipped_file_holds_hand_checked_ids():
    m = afi.read(settings.root / afi.PINNED)
    players = {k[1]: v for k, v in m.items() if k[0] == "player"}
    teams = {k[1]: v for k, v in m.items() if k[0] == "team"}
    assert len(players) > 25_000 and len(teams) > 600
    # players, opened by URL on 28 Nov 2026: Alba, Tiago Djalo, Todibo, Warmed Omari, Daniliuc, Pedri, Haaland
    for tm, api in {69751: 128, 420465: 1479, 605184: 138, 711996: 162265, 322655: 125715, 683840: 133609,
                    418560: 1100}.items():  # fmt: skip
        assert players[tm].api_id == api, tm
    # crests: Real Madrid (players), Boca Juniors, Malmo FF, Gamba Osaka (transfers), B SAD keeps API team 221
    for tm, api in {418: 541, 189: 451, 496: 375, 596: 293, 409: 571, 2457: 221}.items():
        assert teams[tm].api_id == api, tm
    assert 68608 not in teams  # CF Os Belenenses lost API team 221 to B SAD (4 seasons to 3)
    # a weak match dropped: Thomas Goddeeris is not API 6923 Thomas Doyle (same birth date, first name only)
    assert 234188 not in players and not any(v.api_id == 6923 for v in players.values())
    # one-to-one both ways, per kind
    for d in (players, teams):
        assert len({v.api_id for v in d.values()}) == len(d)
    assert {v.method for v in players.values()} <= set(afi.PLAYER_METHODS)
    assert {v.method for v in teams.values()} <= set(afi.TEAM_METHODS)


def test_shipped_file_holds_ids_only():
    with gzip.open(settings.root / afi.PINNED, "rt", encoding="utf-8") as f:
        lines = f.read().splitlines()
    assert lines[0] == ",".join(afi.COLUMNS)
    assert all(re.fullmatch(r"(player|team),\d+,\d+,[a-z]+", ln) for ln in lines[1:])


# ---- display only


def test_the_map_is_not_pinned_and_no_hashed_or_modelled_code_reads_it():
    manifest = json.loads((settings.root / "data/manifest.json").read_text(encoding="utf-8"))
    assert "api_football_images" not in json.dumps(manifest)
    root = settings.root
    files = [*(root / "backend/data").glob("*.py"), *(root / "backend/data/tactics").glob("*.py"),
             *(root / "backend/models").rglob("*.py"), *(root / "backend/backtest").rglob("*.py"),
             *(root / "backend/solver").rglob("*.py"), *(root / "backend/tools").rglob("*.py")]  # fmt: skip
    hits = [p.name for p in files if re.search(r"api_football_images|api_football_ids", p.read_text(encoding="utf-8"))]
    assert hits == []
