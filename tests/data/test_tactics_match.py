"""API-Football to Transfermarkt matching on tricky names, shared dates of birth and team mapping; page reading."""

from __future__ import annotations

import json

import pandas as pd

from backend.data.tactics.apif import entries_from_pages, scan
from backend.data.tactics.match import fold, match_players, match_rates, name_tokens


def test_folds_letters_nfkd_does_not_decompose():
    assert fold("Ødegaard") == "odegaard"
    assert fold("Højbjerg") == "hojbjerg"
    assert fold("Kadıoğlu") == "kadioglu"
    assert fold("Łukasz Piszczek") == "lukasz piszczek"
    assert fold("Strauß") == "strauss" and fold("Đoković") == "dokovic" and fold("Æbelø") == "aebelo"
    assert name_tokens("M. Ødegaard", "Martin", "Ødegaard") == {"martin", "odegaard"}
    assert name_tokens("Virgil van Dijk") == {"virgil", "dijk"}


def _api(pid, name, first, last, dob, team, league=39, season=2018, minutes=1800):
    return dict(api_player_id=pid, name=name, firstname=first, lastname=last, birth_date=pd.Timestamp(dob),
                api_league_id=league, api_season=season, team_id=team, team_name=f"team{team}", minutes=minutes)


def _tm(pid, name, first, last, dob):
    return dict(player_id=pid, name=name, first_name=first, last_name=last, date_of_birth=pd.Timestamp(dob))


KEYS = pd.DataFrame([dict(api_league_id=39, api_season=2018, competition_id="GB1", season=2018)])
NAMES = pd.DataFrame([dict(club_id=c, club_name=f"Club {c}", competition_id="GB1", season=2018) for c in (100, 200)])


def test_tricky_names_and_same_birth_date():
    ent = pd.DataFrame([
        _api(1, "M. Ødegaard", "Martin", "Ødegaard", "1998-12-17", 50),
        _api(2, "P. Højbjerg", "Pierre-Emile Kordt", "Højbjerg", "1995-08-05", 51),
        _api(3, "F. Kadıoğlu", "Ferdi", "Kadıoğlu", "1999-10-07", 52),
        # two Transfermarkt players share this date of birth and the surname: first names decide
        _api(4, "J. Silva", "João", "Silva", "1994-03-01", 50),
        # two candidates with the same name and date of birth: the club breaks the tie
        _api(5, "A. Costa", "André", "Costa", "1996-01-01", 51),
        _api(6, "B. Nobody", "Bob", "Nobody", "1990-01-01", 50),     # no date-of-birth match
        _api(7, "Zed Unrelated", "Zed", "Unrelated", "1998-12-17", 50),  # same date as Ødegaard, no name match
        _api(8, "C. Teammate", "Carl", "Teammate", "1993-02-02", 51),
        _api(9, "D. Teammate", "Dan", "Teammate", "1992-02-02", 50),
    ])  # fmt: skip
    tm = pd.DataFrame([
        _tm(11, "Martin Ødegaard", "Martin", "Ødegaard", "1998-12-17"),
        _tm(12, "Pierre-Emile Højbjerg", "Pierre-Emile", "Højbjerg", "1995-08-05"),
        _tm(13, "Ferdi Kadioglu", "Ferdi", "Kadioglu", "1999-10-07"),
        _tm(14, "João Silva", "João", "Silva", "1994-03-01"),
        _tm(15, "Pedro Silva", "Pedro", "Silva", "1994-03-01"),
        _tm(16, "André Costa", "André", "Costa", "1996-01-01"),
        _tm(17, "André Costa", "André", "Costa", "1996-01-01"),
        _tm(18, "Carl Teammate", "Carl", "Teammate", "1993-02-02"),
        _tm(19, "Dan Teammate", "Dan", "Teammate", "1992-02-02"),
    ])  # fmt: skip
    clubs = pd.DataFrame([
        dict(player_id=11, club_id=100), dict(player_id=14, club_id=100), dict(player_id=19, club_id=100),
        dict(player_id=12, club_id=200), dict(player_id=18, club_id=200), dict(player_id=17, club_id=200),
        dict(player_id=16, club_id=100), dict(player_id=13, club_id=100),
    ]).assign(competition_id="GB1", season=2018, minutes=1800)  # fmt: skip
    players, teams = match_players(ent, tm, clubs, KEYS, NAMES)
    got = players.set_index("api_player_id")
    assert got.loc[1, "player_id"] == 11 and got.loc[1, "method"] == "name"
    assert got.loc[2, "player_id"] == 12
    assert got.loc[3, "player_id"] == 13
    assert got.loc[4, "player_id"] == 14
    # team 51 maps to club 200 (Højbjerg and Teammate), so André Costa is player 17, who played there
    t = teams.set_index("team_id")["club_id"]
    assert t[50] == 100 and t[51] == 200
    assert got.loc[5, "player_id"] == 17 and got.loc[5, "method"] == "club"
    assert pd.isna(got.loc[6, "player_id"]) and got.loc[6, "method"] == "no_dob_match"
    assert pd.isna(got.loc[7, "player_id"]) and got.loc[7, "method"] == "no_name_match"
    # one to one
    assert players["player_id"].dropna().is_unique

    rates = match_rates(ent, players, KEYS, clubs).iloc[0]
    assert rates["api_900"] == 9 and rates["api_900_matched"] == 7
    assert rates["tm_900"] == 8 and rates["tm_900_matched"] == 7


def test_unresolved_tie_is_never_guessed():
    ent = pd.DataFrame([_api(5, "A. Costa", "André", "Costa", "1996-01-01", 51)])
    tm = pd.DataFrame([_tm(16, "André Costa", "André", "Costa", "1996-01-01"),
                       _tm(17, "André Costa", "André", "Costa", "1996-01-01")])  # fmt: skip
    clubs = pd.DataFrame([dict(player_id=16, club_id=100), dict(player_id=17, club_id=200)]).assign(
        competition_id="GB1", season=2018, minutes=1800)
    players, _ = match_players(ent, tm, clubs, KEYS, NAMES)
    assert pd.isna(players["player_id"].iloc[0]) and players["method"].iloc[0] == "ambiguous"


def test_two_api_players_claiming_one_transfermarkt_player():
    ent = pd.DataFrame([_api(1, "Martin Ødegaard", "Martin", "Ødegaard", "1998-12-17", 50),
                        _api(2, "Martin Odegaard", "Martin", "Odegaard", "1998-12-17", 51)])  # fmt: skip
    tm = pd.DataFrame([_tm(11, "Martin Ødegaard", "Martin", "Ødegaard", "1998-12-17")])
    clubs = pd.DataFrame([dict(player_id=11, club_id=100, competition_id="GB1", season=2018, minutes=1800)])
    players, _ = match_players(ent, tm, clubs, KEYS, NAMES)
    assert players["player_id"].isna().all() and set(players["method"]) == {"conflict"}
    # a lower score loses the claim and says so (review M3)
    ent3 = pd.concat([ent.iloc[[0]], pd.DataFrame([_api(3, "Ødegaard", None, "Ødegaard", "1998-12-17", 52)])])
    got = match_players(ent3, tm, clubs, KEYS, NAMES)[0].set_index("api_player_id")
    assert got.loc[1, "player_id"] == 11 and got.loc[3, "method"] == "lost_claim"


def test_a_candidate_who_never_played_in_his_league_seasons_is_rejected():
    """Review M2: a shared surname and birth date with a player of another league is not a match."""
    ent = pd.DataFrame([_api(1, "Wanderson", "Wanderson", "Souza Carneiro", "1987-02-23", 50)])
    tm = pd.DataFrame([_tm(21, "Leandro Souza", "Leandro", "Souza", "1987-02-23")])
    clubs = pd.DataFrame([dict(player_id=21, club_id=300, competition_id="PO1", season=2014, minutes=1800)])
    got = match_players(ent, tm, clubs, KEYS, NAMES)[0]
    assert pd.isna(got["player_id"].iloc[0]) and got["method"].iloc[0] == "not_in_league"
    # under 900 minutes there is nothing to check against: the name and date decide
    got = match_players(ent.assign(minutes=300), tm, clubs, KEYS, NAMES)[0]
    assert got["player_id"].iloc[0] == 21


def test_team_clash_most_votes_wins_and_players_beat_a_name():
    """Review M1: a second API team claiming the same club (by name or a few votes) no longer unmaps it."""
    ent = pd.DataFrame(
        [_api(i, f"A{i} Big", f"A{i}", "Big", f"1990-01-{i:02d}", 50) for i in range(1, 6)]
        + [_api(10 + i, f"B{i} Small", f"B{i}", "Small", f"1991-01-{i:02d}", 51) for i in range(1, 3)]
        + [_api(20, "C Name", "C", "Name", "1992-01-01", 52)])  # fmt: skip
    ent.loc[ent["team_id"] == 52, "team_name"] = "Club 100 U19"
    tm = pd.DataFrame([_tm(100 + i, f"A{i} Big", f"A{i}", "Big", f"1990-01-{i:02d}") for i in range(1, 6)]
                      + [_tm(110 + i, f"B{i} Small", f"B{i}", "Small", f"1991-01-{i:02d}") for i in range(1, 3)])  # fmt: skip
    clubs = pd.DataFrame([dict(player_id=100 + i, club_id=100) for i in range(1, 6)]
                         + [dict(player_id=110 + i, club_id=100) for i in range(1, 3)]).assign(
        competition_id="GB1", season=2018, minutes=1800)  # fmt: skip
    _, teams = match_players(ent, tm, clubs, KEYS, NAMES)
    t = teams.set_index("team_id")["club_id"]
    assert t.get(50) == 100  # five votes beat two, and the name claimant (team 52)
    assert 51 not in t.index and 52 not in t.index


def _page(total, n, items):
    return {"paging": {"current": n, "total": total}, "response": items}


def _item(pid, league=39, season=2018, other_league=False):
    st = {"team": {"id": 7, "name": "Seven"}, "league": {"id": 140 if other_league else league, "season": season},
          "games": {"minutes": 900, "position": "Midfielder", "appearences": 10, "lineups": 10, "rating": "7.1"},
          "passes": {"total": 400, "key": 10, "accuracy": None}, "tackles": {"total": None, "interceptions": 5},
          "duels": {"total": 50, "won": 25}, "dribbles": {"attempts": 8, "success": 4}}
    return {"player": {"id": pid, "name": f"P {pid}", "firstname": "P", "lastname": str(pid),
                       "birth": {"date": "1995-01-01"}}, "statistics": [st]}


def test_entries_keep_nulls_and_only_the_pages_league(tmp_path):
    rows = entries_from_pages([_page(1, 1, [_item(1), _item(2, other_league=True)])], 39, 2018)
    assert len(rows) == 1
    r = rows[0]
    assert r["passes"] == 400 and r["tackles"] is None and r["interceptions"] == 5 and r["position"] == "Midfielder"


def test_scan_marks_partial_league_seasons(tmp_path):
    full = tmp_path / "39" / "2018"
    full.mkdir(parents=True)
    for n in (1, 2):
        (full / f"page-{n}.json").write_text(json.dumps(_page(2, n, [_item(n)])))
    part = tmp_path / "39" / "2019"
    part.mkdir(parents=True)
    (part / "page-1.json").write_text(json.dumps(_page(3, 1, [_item(9)])))
    (part / "page-3.json").write_text(json.dumps(_page(3, 3, [_item(10)])))
    broken = tmp_path / "140" / "2018"
    broken.mkdir(parents=True)
    (broken / "page-1.json").write_text('{"paging": {"total": 1}, "resp')  # being written
    s = scan(tmp_path).set_index(["api_league_id", "api_season"])
    assert bool(s.loc[(39, 2018), "complete"]) and s.loc[(39, 2018), "pages_total"] == 2
    assert not bool(s.loc[(39, 2019), "complete"]) and s.loc[(39, 2019), "pages_on_disk"] == 2
    assert not bool(s.loc[(140, 2018), "complete"])
