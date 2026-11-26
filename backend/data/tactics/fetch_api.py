"""Download API-Football `/players` season statistics into a local cache (never committed).

Run (key in the shell environment only; nothing loads .env):
    uv run python -m backend.data.tactics.fetch_api [--seasons 2015-2024] [--leagues ES1,GB1] [--reserve 150]

Layout: data/raw-ext/api-football/players/<api league id>/<season>/page-<n>.json, one file per page as the
API returned it (gitignored: raw API-Football data may not be redistributed). A page already on disk is not
fetched again, so the command resumes after a stop or a daily quota. It stops before the plan's daily
request count leaves fewer than --reserve requests. The league map (Transfermarkt competition id to
API-Football league id, and the seasons with player statistics) is apif_leagues.json beside this file,
built from `/leagues` coverage flags on 2026-11-26.

The key travels in the `x-apisports-key` header only and is never printed or written.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]
CACHE = ROOT / "data" / "raw-ext" / "api-football" / "players"
LEAGUES = Path(__file__).with_name("apif_leagues.json")
BASE_URL = "https://v3.football.api-sports.io"
PAUSE_S = 0.25


def page_path(league_id: int, season: int, page: int) -> Path:
    return CACHE / str(league_id) / str(season) / f"page-{page}.json"


def _remaining(cli: httpx.Client) -> int:
    r = cli.get(f"{BASE_URL}/status").json().get("response") or {}
    req = r.get("requests") or {}
    return int(req.get("limit_day", 0)) - int(req.get("current", 0))


def _get(cli: httpx.Client, params: dict) -> dict:
    for attempt in range(4):
        try:
            r = cli.get(f"{BASE_URL}/players", params=params)
            if r.status_code == 429:
                time.sleep(10 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        except (httpx.TransportError, httpx.HTTPStatusError):
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"/players failed four times for {params}")


def fetch(seasons: range, only: set[str] | None, reserve: int) -> int:
    key = os.environ.get("API_FOOTBALL_KEY", "").strip()
    if not key:
        sys.exit("API_FOOTBALL_KEY is not set in this shell.")
    leagues = json.loads(LEAGUES.read_text(encoding="utf-8"))
    cli = httpx.Client(headers={"x-apisports-key": key}, timeout=60)
    left = _remaining(cli)
    used = 0
    # Season-major order: the oldest seasons (training and tune years) arrive first.
    for season in seasons:
        for tm, meta in leagues.items():
            if not meta or (only and tm not in only) or season not in meta["player_stats_seasons"]:
                continue
            lid, page, total = meta["id"], 1, None
            while total is None or page <= total:
                path = page_path(lid, season, page)
                if path.exists():
                    total = json.loads(path.read_text(encoding="utf-8")).get("paging", {}).get("total", page)
                    page += 1
                    continue
                if left - used <= reserve:
                    print(f"stopping: {used} requests used this run, reserve of {reserve} reached", flush=True)
                    return used
                body = _get(cli, {"league": lid, "season": season, "page": page})
                used += 1
                if body.get("errors"):
                    print(f"{tm} {season} page {page}: {body['errors']}", flush=True)
                    break
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(body), encoding="utf-8")
                total = body.get("paging", {}).get("total", page)
                page += 1
                time.sleep(PAUSE_S)
            print(f"{tm} {season}: {total} pages", flush=True)
    print(f"done: {used} requests used this run", flush=True)
    return used


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", default="2015-2024")
    ap.add_argument("--leagues", default="")
    ap.add_argument("--reserve", type=int, default=150)
    a = ap.parse_args()
    lo, hi = (int(x) for x in a.seasons.split("-"))
    fetch(range(lo, hi + 1), set(filter(None, a.leagues.split(","))) or None, a.reserve)


if __name__ == "__main__":
    main()
