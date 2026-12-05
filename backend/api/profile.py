"""The player profile page (`GET /players/{player_id}`): one player as of the panel clock, every figure cited.

`profile_context(con, player_id, as_of)` returns the keys `frontend/templates/player.html` reads (frontend/CONTEXT.md,
"Player profile"). Everything is read strictly before `as_of`, the date asks are decided as of
(`routes.decision_date`):

- Known player. A player is shown only when he has a valuation or an appearance dated before `as_of` (the "known on
  as_of" set of backend/data/ea.py). Otherwise `UnknownPlayer`, which the route turns into a 404, so the page never
  reveals a player who only appears later.
- Head. Club and league on `as_of` from `asof.player_history` (latest transfer or appearance before it; league from
  the club's domestic league games in the 365 days before). Age in completed years on `as_of`. Citizenship through
  `citizenship.citizenships` (present-day values, display only, as on the result card).
- Value chart. Every `player_valuations` row dated before `as_of`, drawn on a time axis that ends at `as_of`.
- Minutes strip. `minutes.monthly_minutes`, the 365 days before `as_of`, through the result card's `minutes_view`.
- Seasons. Appearances dated before `as_of`, grouped by `games.season`: appearances, minutes, goals, assists, cards.
  The season `as_of` falls in is marked "so far".
- Club path. `transfers` dated before `as_of`, latest first.
- Injuries. `injuries.injuries_as_of` (display only; never a model input). Missing values read "not tracked".
  In public mode (`public.is_public`) the key is None and the page has no injuries section.
- EA ratings. `ea.ea_as_of`: the latest EA row dated before `as_of`. The radar shows six attribute groups, each the
  mean of that group's EA attributes (`EA_GROUPS`, the prefixes of the `attr_` columns); a goalkeeper's radar shows
  his six goalkeeping attributes instead. The EA file ends with the edition of 2022-09-26, so later dates show that
  edition and say so.
- Plays like. The five highest `style.similarity_to` scores among the style population (the 900-minute as-of pool
  with an EA row, `style.population_frame`) in his position group, himself excluded.
- API-Football. `api_football.player_record`, display only; "not connected" without a key.
"""

from __future__ import annotations

import logging
import math
from datetime import date, timedelta
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from backend.agent import memory
from backend.api import flags
from backend.api import minutes as minutes_mod
from backend.api.context import day_label, minutes_view, photo_view, season_label
from backend.api.public import is_public
from backend.data import api_football
from backend.data.asof import cite, mv_as_of, player_history
from backend.data.citation import Citation
from backend.data.citizenship import cite as citizenship_cite
from backend.data.citizenship import citizenships
from backend.data.duck import data_version_of
from backend.data.ea import ATTR_COLUMNS, MATCHED, ea_as_of, ea_citations
from backend.data.injuries import COVERAGE_MIN, injuries_as_of
from backend.models import style

EA_LAST_EDITION = date(2022, 9, 26)  # the last fifa_update_date in the EA file (.claude/rules/data-leakage.md)
EA_GROUPS: list[tuple[str, str]] = [
    ("attacking", "Attacking"), ("skill", "Skill"), ("movement", "Movement"),
    ("power", "Power"), ("mentality", "Mentality"), ("defending", "Defending"),
]  # fmt: skip
GK_ATTRS: list[tuple[str, str]] = [
    ("attr_goalkeeping_diving", "Diving"), ("attr_goalkeeping_handling", "Handling"),
    ("attr_goalkeeping_kicking", "Kicking"), ("attr_goalkeeping_reflexes", "Reflexes"),
    ("attr_goalkeeping_speed", "Speed"), ("attr_goalkeeping_positioning", "Positioning"),
]  # fmt: skip
N_SIMILAR = 5

_KNOWN_SQL = """
select exists (select 1 from player_valuations where player_id = $pid and date < $as_of)
    or exists (select 1 from appearances where player_id = $pid and date < $as_of)
"""

_BIO_SQL = "select name, sub_position, foot, date_of_birth, height_in_cm from players where player_id = $pid"

_SEASONS_SQL = """
select g.season, count(*) as apps, sum(a.minutes_played) as minutes, sum(a.goals) as goals,
       sum(a.assists) as assists, sum(a.yellow_cards) as yellow, sum(a.red_cards) as red,
       min(a.date) as first_date, max(a.date) as last_date,
       string_agg(distinct coalesce(c.name, 'club ' || a.player_club_id::varchar), ', ') as clubs
from appearances a
join games g using (game_id)
left join clubs c on c.club_id = a.player_club_id
where a.player_id = $pid and a.date < $as_of
group by g.season
order by g.season desc
"""


class UnknownPlayer(KeyError):
    """No such player, or nothing about him is dated before as_of."""


# ---------------------------------------------------------------- helpers


def _plain(v: Any) -> Any:
    """A plain Python value (None for NA, NaN and NaT), so the StrictUndefined templates never meet pandas types."""
    if v is None or v is pd.NA or v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
        return v.date()
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def _int(v: Any) -> int | None:
    v = _plain(v)
    return None if v is None else int(round(float(v)))


def _age(dob: date | None, as_of: date) -> int | None:
    if dob is None:
        return None
    return as_of.year - dob.year - ((as_of.month, as_of.day) < (dob.month, dob.day))


def _nice_step(span: float, n: int) -> float:
    raw = span / max(n, 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    for f in (1, 2, 2.5, 5, 10):
        if f * mag >= raw:
            return f * mag
    return 10 * mag


def short_eur(v: float) -> str:
    """Axis tick: 0, 500k, 2.5M, 10M."""
    if v == 0:
        return "0"
    if v >= 1_000_000:
        s = f"{v / 1_000_000:.1f}".rstrip("0").rstrip(".")
        return f"{s}M"
    return f"{v / 1000:.0f}k"


def money(v: float | None) -> str:
    """EUR 14.00M, EUR 850k, as macros.money prints it."""
    if v is None:
        return "n/a"
    a = abs(v)
    body = f"{a / 1e6:.2f}M" if a >= 1e6 else (f"{a / 1e3:.0f}k" if a >= 1e3 else f"{a:.0f}")
    return f"EUR {body}"


# ---------------------------------------------------------------- value chart


def value_chart(vals: list[dict], as_of: date, *, width: float, height: float) -> dict | None:
    """Geometry for the market value line in a width x height viewBox, the time axis ending at as_of."""
    pts = [(v["date"], float(v["mv_eur"])) for v in vals if v.get("date") and v.get("mv_eur") is not None]
    if not pts:
        return None
    narrow = width < 500
    L, R, T, B = (44.0 if narrow else 52.0), 14.0, 26.0, 30.0
    pw, ph = width - L - R, height - T - B
    x0, x1 = pts[0][0], as_of
    span_days = max((x1 - x0).days, 1)
    top = max(v for _, v in pts)
    step = _nice_step(top * 1.08 or 1.0, 4)
    y_max = step * math.ceil((top * 1.08 or 1.0) / step)

    def X(d: date) -> float:
        return round(L + (d - x0).days / span_days * pw, 2)

    def Y(v: float) -> float:
        return round(T + ph - v / y_max * ph, 2)

    points = [{"x": X(d), "y": Y(v), "date": d, "label": day_label(d.isoformat()), "value": money(v)} for d, v in pts]
    line = "M" + " L".join(f"{p['x']},{p['y']}" for p in points)
    base = round(T + ph, 2)
    area = f"{line} L{points[-1]['x']},{base} L{points[0]['x']},{base} Z"
    yticks = [{"y": Y(k * step), "label": short_eur(k * step)} for k in range(int(round(y_max / step)) + 1)]
    years = list(range(x0.year + 1, x1.year + 1))
    keep = max(1, math.ceil(len(years) / (4 if narrow else 7)))
    years = [y for y in years if (x1.year - y) % keep == 0]
    xticks = [{"x": X(date(y, 1, 1)), "label": str(y)} for y in years]
    if not xticks:  # a span inside one calendar year: label its start
        xticks = [{"x": X(x0), "label": str(x0.year)}]
    last = points[-1]
    peak_i = max(range(len(pts)), key=lambda i: (pts[i][1], i))
    labels = [{"x": last["x"], "y": last["y"] - 10, "anchor": "end" if last["x"] > L + pw * 0.6 else "start",
               "text": last["value"]}]  # fmt: skip
    if peak_i != len(pts) - 1 and abs(points[peak_i]["x"] - last["x"]) > (90 if narrow else 120):
        p = points[peak_i]
        labels.append({"x": p["x"], "y": p["y"] - 10, "anchor": "middle" if p["x"] > L + 40 else "start",
                       "text": f"peak {p['value']}"})  # fmt: skip
    return {"w": width, "h": height, "l": L, "r": round(L + pw, 2), "t": T, "base": base, "line": line, "area": area,
            "points": points, "yticks": yticks, "xticks": xticks, "labels": labels,
            "dots": len(points) <= 40}  # fmt: skip


# ---------------------------------------------------------------- EA radar


def _radar(values: list[tuple[str, float | None]], *, size: float = 380, cy: float = 150, r: float = 96) -> dict:
    """Six axes on a fixed 0 to 100 scale, the first at the top, clockwise."""
    cx = size / 2
    n = len(values)

    def at(i: int, v: float) -> tuple[float, float]:
        a = -math.pi / 2 + 2 * math.pi * i / n
        return round(cx + r * v / 100 * math.cos(a), 2), round(cy + r * v / 100 * math.sin(a), 2)

    rings = [" ".join(f"{x},{y}" for x, y in (at(i, lvl) for i in range(n))) for lvl in (20, 40, 60, 80, 100)]
    axes, verts = [], []
    for i, (label, v) in enumerate(values):
        ex, ey = at(i, 100)
        lx, ly = at(i, 118)
        anchor = "middle" if abs(lx - cx) < 4 else ("start" if lx > cx else "end")
        if anchor == "middle":
            ny, vy = (ly - 14, ly + 2) if ly < cy else (ly + 4, ly + 20)
        else:
            ny, vy = ly - 3, ly + 13
        axes.append({"x2": ex, "y2": ey, "lx": lx, "ny": ny, "vy": vy, "anchor": anchor, "label": label,
                     "value": None if v is None else int(round(v))})  # fmt: skip
        if v is not None:  # a missing value gets no vertex: drawn at the centre it would read as 0
            vx, vyy = at(i, v)
            verts.append({"x": vx, "y": vyy, "label": label, "value": int(round(v))})
    poly = " ".join(f"{p['x']},{p['y']}" for p in verts) if len(verts) == n else None
    return {"w": size, "h": cy + r + 42, "cx": cx, "cy": cy, "r": r, "rings": rings, "axes": axes, "verts": verts,
            "poly": poly}  # fmt: skip


def _file_ends(as_of: date) -> str | None:
    """"26 Sep 2022", the EA file's last edition, only at a clock after it: before, naming it would print a date
    past the clock."""
    return day_label(EA_LAST_EDITION.isoformat()) if as_of > EA_LAST_EDITION else None


def ea_view(row: dict | None, sub_position: str | None, as_of: date, dv: str, frame: pd.DataFrame) -> dict:
    """The EA block: matched or not, the edition read, overall and potential, the six radar values."""
    if row is None or row.get("ea_match") != MATCHED or row.get("ea_update_date") is None:
        why = "ambiguous" if row and row.get("ea_match") == "ambiguous" else "none"
        return {"matched": False, "why": why, "citations": [], "file_ends": _file_ends(as_of)}
    edition = row["ea_update_date"]
    gk = sub_position == style.GOALKEEPER
    if gk:
        values = [(lbl, row.get(col)) for col, lbl in GK_ATTRS]
    else:
        values = []
        for prefix, lbl in EA_GROUPS:
            xs = [row.get(c) for c in ATTR_COLUMNS if c.startswith(f"attr_{prefix}_")]
            xs = [float(x) for x in xs if x is not None]
            values.append((lbl, sum(xs) / len(xs) if xs else None))
    stale = as_of > EA_LAST_EDITION and edition >= EA_LAST_EDITION
    return {
        "matched": True, "file_ends": _file_ends(as_of), "edition": edition, "edition_label": day_label(edition.isoformat()),
        "stale_note": (f"EA's file ends with the edition of {day_label(edition.isoformat())}, so these are its ratings, "
                       f"not ratings as of {day_label(as_of.isoformat())}.") if stale else None,
        "old_note": None if stale or (as_of - edition).days <= 400 else
                    f"His latest EA row before {day_label(as_of.isoformat())} is from {day_label(edition.isoformat())}.",
        "overall": _int(row.get("ea_overall")), "potential": _int(row.get("ea_potential")),
        "positions": row.get("ea_positions"), "goalkeeper": gk,
        "values": [{"label": lbl, "value": None if v is None else int(round(v))} for lbl, v in values],
        "radar": _radar(values),
        "citations": ea_citations(frame, as_of, dv),
    }  # fmt: skip


# ---------------------------------------------------------------- plays like


def similar_view(con: duckdb.DuckDBPyConnection, pid: int, sub_position: str | None, ea: dict, as_of: date,
                 dv: str) -> dict:  # fmt: skip
    """The five most similar profiles in his position group, or the reason there are none."""
    group = style.POSITION_GROUPS.get(sub_position or "")
    if not ea["matched"]:
        return {"rows": [], "reason": "no_ea"}
    if group is None:
        return {"rows": [], "reason": "no_group"}
    full = style.population_frame(con, as_of)
    pop = full[(full["sub_position"].map(style.POSITION_GROUPS) == group) & (full["player_id"] != pid)]
    ids = [int(i) for i in pop["player_id"]]
    sims, frame = style.similarity_to(con, pid, ids, as_of, population=full)
    sims = sims.dropna()
    if sims.empty:
        return {"rows": [], "reason": "no_vector"}
    top = sorted(((float(s), int(i)) for i, s in sims.items()), key=lambda t: (-t[0], t[1]))[:N_SIMILAR]
    top_ids = [i for _, i in top]
    names = dict(con.execute("select player_id, name from players where list_contains($ids, player_id)",
                             {"ids": top_ids}).fetchall())  # fmt: skip
    clubs = mv_as_of(con, top_ids, as_of).set_index("player_id")
    subpos = dict(zip(pop["player_id"].astype(int), pop["sub_position"]))
    dated = dict(zip(frame["player_id"].astype(int), frame["ea_update_date"]))
    rows = []
    for s, i in top:
        club = clubs["club_name"].get(i) if i in clubs.index else None
        ed = _plain(dated.get(i))
        rows.append({"player_id": i, "name": names.get(i) or f"player {i}", "similarity": round(s, 2),
                     "club": _plain(club), "sub_position": subpos.get(i),
                     "edition_label": day_label(ed.isoformat()) if ed else None})  # fmt: skip
    d = as_of.isoformat()
    cites = [Citation(table="ea_players", key=(
        f"style population: as-of pool with {style.POPULATION_MIN_MINUTES}+ minutes in the 365 days before {d}, "
        f"position group {group}, latest row per player with fifa_update_date<{d}; cosine of standardised, "
        f"level-removed attribute profiles (backend/models/style.py)"), as_of=as_of, data_version=dv)]
    return {"rows": rows, "reason": None, "group": group.replace("_", " "), "pool_n": len(ids), "citations": cites}


# ---------------------------------------------------------------- injuries


def injury_view(con: duckdb.DuckDBPyConnection, pid: int, as_of: date) -> dict:
    frame, cites = injuries_as_of(con, [pid], as_of)
    r = {k: _plain(v) for k, v in frame.iloc[0].items()} if len(frame) else {}
    tracked = r.get("days_missed_365") is not None
    cov = r.get("injury_cohort_coverage")
    return {
        "tracked": tracked,
        "days_365": None if not tracked else int(r["days_missed_365"]),
        "days_730": None if not tracked else int(r["days_missed_730"]),
        "muscle_730": None if not tracked else int(r["muscle_count_730"]),
        "cruciate": r.get("acl_ever"), "injured": r.get("injured_on_as_of"), "has_rows": bool(r.get("has_injury_rows")),
        "cohort_year": r.get("injury_last_app_year"), "coverage": cov, "coverage_min": COVERAGE_MIN,
        "citations": cites,
    }  # fmt: skip


# ---------------------------------------------------------------- club path


def club_path(con: duckdb.DuckDBPyConnection, h: dict) -> list[dict]:
    """Spells at each club, latest first, from the transfers and appearances in `player_history` (both dated before
    its as_of). A spell starts at a transfer into a club or at the first appearance for a club he was not already
    at; a transfer to his own club (a loan return already played out) adds nothing. Each spell: club, start, last
    appearance, appearances, and the transfer that opened it (fee, or None when none is recorded)."""
    events = [(t["date"], 1, t.get("to_club_id"), t.get("to_club_name"), t) for t in h["transfers"]]
    events += [(a["date"], 0, a.get("club_id"), None, None) for a in h["appearances"]]
    events.sort(key=lambda e: (e[0], -e[1]))
    spells: list[dict] = []
    for d, is_tr, club_id, club_name, tr in events:
        cur = spells[-1] if spells else None
        if cur is None or club_id != cur["club_id"]:
            spells.append({"club_id": club_id, "club": club_name, "start": d, "last_app": None, "apps": 0,
                           "transfer": tr, "from_club": tr.get("from_club_name") if tr else None})  # fmt: skip
            cur = spells[-1]
        if not is_tr:
            cur["apps"] += 1
            cur["last_app"] = d
    ids = [s["club_id"] for s in spells if s["club_id"] is not None]
    names = dict(con.execute("select club_id, name from clubs where list_contains($ids, club_id)",
                             {"ids": ids}).fetchall()) if ids else {}  # fmt: skip
    out = []
    for s in reversed(spells):
        tr = s["transfer"]
        out.append({"club": names.get(s["club_id"]) or s["club"] or "Club not on record",
                    "start": s["start"], "start_label": day_label(s["start"].isoformat()),
                    "last_label": day_label(s["last_app"].isoformat()) if s["last_app"] else None, "apps": s["apps"],
                    "by_transfer": tr is not None, "from_club": s["from_club"],
                    "fee_eur": _plain(tr.get("fee_eur")) if tr else None})  # fmt: skip
    return out


# ---------------------------------------------------------------- the page

# Ids above SQLite's and DuckDB's signed 64-bit range raise OverflowError / InvalidInputException in the binds;
# routes bound their path and query ids with it, and `came_from` checks it too.
MAX_ID = 2**63 - 1


def api_football_block(name: str | None, birth: date | None, as_of: date) -> dict:
    """`api_football.player_record`, which says it never raises, guarded anyway: its cache writes can
    raise OSError (an unwritable state/ folder, a full disk) and an `errors` field of an odd shape (`true`) can
    raise TypeError. Any exception becomes the block's own error status, so the page never 500s on it."""
    try:
        return api_football.player_record(name, birth, as_of)
    except Exception as exc:
        logging.getLogger(__name__).exception("API-Football block failed")
        return {"status": api_football.ERROR, "api_id": None, "api_name": None, "transfers": [], "sidelined": [],
                "citations": [], "message": f"The API-Football lookup failed ({type(exc).__name__}). The rest of the "
                                            "page does not use it."}  # fmt: skip


def came_from(state: Any, run_id: int | None, as_of: date) -> dict | None:
    """The stored answer the result card linked from (`?run_id=`): where "Back to the answer" goes, and its as-of
    date when it differs from the clock this page uses. None for no run id or an unknown run."""
    if run_id is None or not 0 < int(run_id) <= MAX_ID:
        return None
    from backend.store import repo

    run = repo.get_run(state, int(run_id))
    if run is None:
        return None
    spec = repo.get_spec(state, run.spec_id) if run.spec_id else None
    run_as_of = spec.as_of if spec is not None else None
    return {"href": f"/?run_id={run.id}", "run_id": run.id, "as_of_label": day_label(run_as_of) if run_as_of else None,
            "differs": run_as_of is not None and run_as_of != as_of}  # fmt: skip



_ROLE = {"picks": "pick", "runner_up": "runner-up", "top_alternatives": "alternative"}
_FORECAST_WHY = {
    "no_solution": "that answer stored no selection, so it holds no forecast",
    "not_in_run": "he is not among the players that answer scored and kept (its picks, runner-up and alternatives)",
    "after_clock": "that answer was decided as of {run}, after the panel clock ({clock}), so its forecast is not shown here",
    "no_forecast": "that answer stored no value range for him",
}


def forecast_view(state: Any, run_id: int | None, player_id: int, as_of: date) -> dict | None:
    """The value forecast fan from a stored answer (`?run_id=`): his value at the run's as-of date and the q10, q50
    and q90 of his value `rigor.GROWTH_HORIZON_MONTHS` later, read from the run's stored solution exactly as the
    pick card reads them (`context.solution_view`: q50 value = ev_eur, the 80% range = ev / exp(q50) * exp(q10 or
    q90), today = ev / exp(q50)). Nothing is rescored.

    None without a run id or for an unknown run. Otherwise {shown, reason, reason_text, run_id, run_as_of,
    run_as_of_label, horizon_months, ...}; when shown also role ("pick", "runner-up", "alternative"), now, q10, q50,
    q90, price_eur, model_bundle, data_version and `svg` (the drawing's geometry). A run decided after the page clock
    is not drawn (`after_clock`), so the page never shows a forecast made from a later date."""
    if run_id is None or not 0 < int(run_id) <= MAX_ID:
        return None
    from backend.api.context import rigor_horizon_months, solution_view
    from backend.store import repo

    run = repo.get_run(state, int(run_id))
    if run is None:
        return None
    spec = repo.get_spec(state, run.spec_id) if run.spec_id else None
    srow = repo.latest_solution_for_spec(state, run.spec_id) if run.spec_id else None
    run_as_of = spec.as_of if spec is not None else None
    horizon = rigor_horizon_months()
    out = {"shown": False, "run_id": run.id, "run_as_of": run_as_of, "run_as_of_label": day_label(run_as_of) if run_as_of else None,
           "horizon_months": horizon, "data_version": run.data_version}  # fmt: skip

    def why(reason: str) -> dict:
        text = _FORECAST_WHY[reason].format(run=out["run_as_of_label"], clock=day_label(as_of))
        return out | {"reason": reason, "reason_text": text}

    if srow is None or run_as_of is None:
        return why("no_solution")
    if run_as_of > as_of:
        return why("after_clock")
    view = srow.payload.get("view") or {}
    sol = solution_view(srow.solution, view.get("players"))
    found = None
    for key in ("picks", "runner_up", "top_alternatives"):
        items = sol.get(key)
        for p in ([items] if isinstance(items, dict) else (items or [])):
            if p and int(p.get("player_id") or 0) == int(player_id):
                found = (key, p)
                break
        if found:
            break
    if found is None:
        return why("not_in_run")
    key, p = found
    try:
        q50 = float(p["ev_eur"])
        now = q50 / math.exp(float(p["growth_q50"]))
        q10, q90 = float(p["value_lo"]), float(p["value_hi"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return why("no_forecast")
    if not all(map(math.isfinite, (q10, q50, q90, now))):
        return why("no_forecast")
    return out | {
        "shown": True, "reason": None, "reason_text": None, "role": _ROLE[key], "now": now, "q10": q10, "q50": q50,
        "q90": q90, "price_eur": p.get("price_eur"), "model_bundle": view.get("model_bundle"),
        "svg": _fan_svg(now, q10, q50, q90),
    }  # fmt: skip


def _fan_svg(now: float, q10: float, q50: float, q90: float, w: int = 560, h: int = 210) -> dict:
    """Geometry for the fan: x from the run's as-of date (left) to the horizon (right), y linear in EUR with a margin;
    the 80% range opens from today's value to [q10, q90], the q50 line runs through its middle."""
    left, right, top, bottom = 18, w - 150, 18, h - 34
    lo, hi = min(q10, now), max(q90, now)
    pad = (hi - lo) * 0.08 or max(hi, 1.0) * 0.1
    lo, hi = max(lo - pad, 0.0), hi + pad

    def y(v: float) -> float:
        return round(top + (1 - (v - lo) / (hi - lo)) * (bottom - top), 1)

    x0, x1 = left, right
    # labels on the right; keep them at least 14 px apart so they never overlap
    ys = [y(q90), y(q50), y(q10)]
    for i in (1, 2):
        ys[i] = max(ys[i], ys[i - 1] + 14)
    return {
        "w": w, "h": h, "x0": x0, "x1": x1, "base": bottom, "y_now": y(now), "y10": y(q10), "y50": y(q50), "y90": y(q90),
        "band": f"M{x0},{y(now)} L{x1},{y(q90)} L{x1},{y(q10)} Z", "lab90": ys[0], "lab50": ys[1], "lab10": ys[2],
    }  # fmt: skip


def _seasons(con: duckdb.DuckDBPyConnection, pid: int, as_of: date) -> list[dict]:
    rows = con.execute(_SEASONS_SQL, {"pid": pid, "as_of": as_of}).df().to_dict("records")
    out = []
    for r in rows:
        r = {k: _plain(v) for k, v in r.items()}
        season = int(r["season"])
        out.append({"season": season, "label": season_label(season), "clubs": r["clubs"], "apps": int(r["apps"]),
                    "minutes": int(r["minutes"] or 0), "goals": int(r["goals"] or 0),
                    "assists": int(r["assists"] or 0), "yellow": int(r["yellow"] or 0), "red": int(r["red"] or 0),
                    "first_date": r["first_date"], "last_date": r["last_date"],
                    "so_far": as_of <= date(season + 1, 6, 30)})  # fmt: skip
    return out


def _citizenship(con: duckdb.DuckDBPyConnection, pid: int, as_of: date, dv: str) -> dict:
    cz = citizenships(con, [pid])
    names = list(cz["citizenships"].iloc[0]) if len(cz) else []
    sources = list(cz["sources"].iloc[0]) if len(cz) else []
    items = [{"name": n, "flag": flags.country_flag(n), "source": s} for n, s in zip(names, sources)]
    cites = [cite("players", f"player_id={pid}", as_of, dv)]
    if "Wikidata" in sources:
        cites.append(citizenship_cite(as_of, dv, pid))
    return {"items": items, "citations": cites}


def profile_context(con: duckdb.DuckDBPyConnection, player_id: int, as_of: date) -> dict:
    """Template keys for player.html (frontend/CONTEXT.md, "Player profile"). Raises UnknownPlayer."""
    pid = int(player_id)
    bio = con.execute(_BIO_SQL, {"pid": pid}).fetchone()
    if bio is None or not con.execute(_KNOWN_SQL, {"pid": pid, "as_of": as_of}).fetchone()[0]:
        raise UnknownPlayer(pid)
    dv = data_version_of(con)
    d = as_of.isoformat()
    name, sub_position, foot, dob, height = bio
    dob = _plain(dob)
    if isinstance(dob, pd.Timestamp):
        dob = dob.date()
    h = player_history(con, pid, as_of)
    league_name = memory.league_name(h["league_id"]) if h["league_id"] else None  # "Major League Soccer"
    vals = h["valuations"]
    latest = vals[-1] if vals else None
    seasons = _seasons(con, pid, as_of)
    window_total = None
    try:
        mm = minutes_mod.monthly_minutes(pid, as_of)
        window_total = mm["total"]
        strip = minutes_view({"player_id": pid, "prev_minutes": window_total}, as_of=as_of, data_version=dv)
    except Exception:  # an unreadable snapshot hides the strip, never the page
        strip = None
    ea_frame = ea_as_of(con, [pid], as_of)
    ea_row = {k: _plain(v) for k, v in ea_frame.iloc[0].items()} if len(ea_frame) else None
    ea = ea_view(ea_row, sub_position, as_of, dv, ea_frame)
    base_cites = {
        "players": [cite("players", f"player_id={pid}", as_of, dv)],
        "club": [c for c in h["citations"] if c.table in ("transfers", "appearances", "games")],
        "valuations": [cite("player_valuations", f"player_id={pid};date<{d} ({len(vals)} rows)", as_of, dv)],
        "latest_value": [cite("player_valuations", f"player_id={pid};date={latest['date'].isoformat()}", as_of, dv)]
                        if latest else [],
        "seasons": [cite("appearances", f"player_id={pid};date<{d}", as_of, dv),
                    cite("games", f"season of each appearance's game_id;date<{d}", as_of, dv)],
        "transfers": [cite("transfers", f"player_id={pid};transfer_date<{d}", as_of, dv)],
        "minutes": [cite("appearances", f"player_id={pid};{(as_of - timedelta(days=365)).isoformat()}<=date<{d}",
                         as_of, dv)],
    }  # fmt: skip
    return {
        "player": {
            "player_id": pid, "name": name, "surname": (name or "").split(" ")[-1], "sub_position": sub_position,
            "foot": foot, "age": _age(dob, as_of), "height_cm": _plain(height),
            "club_name": h["club_name"], "league_id": h["league_id"], "league_name": league_name,
            "league_flag": flags.league_flag(h["league_id"]),
        },
        "as_of": as_of, "as_of_label": day_label(d),
        "photo": photo_view(pid, name or "", as_of),
        "prov": {"as_of": as_of, "data_version": dv, "model_bundle": None, "solver": None},
        "citizenship": _citizenship(con, pid, as_of, dv),
        "value": {
            "latest": None if latest is None else {"mv_eur": latest["mv_eur"], "date": latest["date"],
                                                    "label": day_label(latest["date"].isoformat())},
            "n": len(vals),
            "rows": [{"date": v["date"], "label": day_label(v["date"].isoformat()), "mv_eur": v["mv_eur"],
                      "club": v.get("club_name")} for v in reversed(vals)],
            "wide": value_chart(vals, as_of, width=680, height=230),
            "narrow": value_chart(vals, as_of, width=340, height=210),
            "first_label": day_label(vals[0]["date"].isoformat()) if vals else None,
        },  # fmt: skip
        "minutes": {"total": window_total, "strip": strip},
        "seasons": seasons,
        "club_path": club_path(con, h),
        "injuries": None if is_public() else injury_view(con, pid, as_of),  # the public demo shows no injuries
        "ea": ea,
        "similar": similar_view(con, pid, sub_position, ea, as_of, dv),
        "api_football": api_football_block(name, dob, as_of),
        "cites": base_cites,
    }
