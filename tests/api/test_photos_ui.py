"""Player photos on the profile head and the Ask result's rail (frontend/templates/player.html,
partials/result.html, photo.css). Data, models, solver, clock and templates are real; the photos file is replaced per
test with known rows so each case is fixed. The LLM is faked and API-Football is never reached."""

from __future__ import annotations

import html as htmllib
import re
from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.agent.cost import Usage
from backend.agent.spec import Constraints, PositionSlot, Spec
from backend.api import context as cx
from backend.api import progress
from backend.api.app import create_app
from backend.data import api_football, photos
from backend.data.photos import Photo, api_football_ids, taken_on
from backend.data.photos.api_football_ids import ApiImage
from backend.store import repo
from backend.store.db import connect

ALBA = 69751
AS_OF = date(2022, 7, 1)
ORIGIN = "http://localhost"
HX = {"HX-Request": "true"}
THUMB = "https://upload.wikimedia.org/wikipedia/commons/thumb/b/ba/Russia-Spain_2017_%2811%29.jpg/"
COMMONS = "https://commons.wikimedia.org/wiki/File:Russia-Spain_2017_(11).jpg"
LICENCE = "https://creativecommons.org/licenses/by-sa/3.0"


def photo(pid: int, *, author: str = "Kirill Venediktov", taken: str = "2017-11-18", **kw) -> Photo:
    base = Photo(
        player_id=pid, qid="Q187159", file="Russia-Spain 2017 (11).jpg", thumb_url=THUMB + "250px-Russia-Spain_2017_%2811%29.jpg",
        thumb_url_small=THUMB + "120px-Russia-Spain_2017_%2811%29.jpg", author=author, licence="CC BY-SA 3.0",
        licence_url=LICENCE, taken_text=taken, taken=taken_on(taken), commons_page_url=COMMONS, fetched_at="2026-11-26",
    )  # fmt: skip
    return replace(base, **kw)


def use_api(monkeypatch, *rows: ApiImage) -> None:
    """Replace the API-Football id map with these rows (none: no API-Football image for anyone)."""
    table = {(r.kind, r.tm_id): r for r in rows}
    monkeypatch.setattr(api_football_ids, "_pinned", lambda: table)


def use_photos(monkeypatch, *rows: Photo) -> None:
    table: dict[int, list[Photo]] = {}
    for r in rows:
        table.setdefault(r.player_id, []).append(r)
    monkeypatch.setattr(photos, "_pinned", lambda: table)


@pytest.fixture(autouse=True)
def no_keys(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("API_FOOTBALL_KEY", raising=False)
    monkeypatch.setenv("TDA_NO_SCHEDULER", "1")

    def refuse(url, params, key):
        raise AssertionError(f"unexpected API-Football request to {url}")

    monkeypatch.setattr(api_football, "_http_get", refuse)
    monkeypatch.setattr(api_football, "CACHE_DIR", tmp_path / "api_football")
    # the Wikimedia cases below run with no API-Football headshot; the resolver-order tests add one
    use_api(monkeypatch)


# ---- the profile head


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("photos-profile")
    app = create_app(tmp / "app.db", outbox_dir=tmp / "outbox", warm=False, scheduler=False)
    c = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert c.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
    return c


def head(page: str) -> str:
    return page.split('<header class="pf-head', 1)[1].split("</header>", 1)[0]


def test_profile_shows_the_portrait_and_its_full_credit(client, monkeypatch):
    use_photos(monkeypatch, photo(ALBA))
    h = head(client.get(f"/players/{ALBA}").text)
    assert h.startswith(' pf-ph"')
    img = re.search(r'<img src="([^"]+)" alt="([^"]+)" width="250" height="312" loading="lazy"[^>]*onerror="this.remove\(\)">', h)
    assert img and img.group(1) == THUMB + "250px-Russia-Spain_2017_%2811%29.jpg" and img.group(2) == "Photo of Jordi Alba"
    cap = h.split("<figcaption>", 1)[1].split("</figcaption>", 1)[0]
    assert cap.startswith("Photo: Kirill Venediktov, ")
    assert f'<a href="{LICENCE}" rel="license noopener" target="_blank">CC BY-SA 3.0</a>' in cap
    assert f'<a href="{COMMONS}" rel="noopener" target="_blank">Wikimedia Commons</a>' in cap
    assert cap.endswith("Taken Nov 2017, 4 years before 1 Jul 2022.")
    assert '<svg class="ph-kit"' in h and ">JA</text>" in h  # the kit shirt under the image, for a failed load


def test_profile_without_a_photo_shows_the_kit_shirt(client, monkeypatch):
    use_photos(monkeypatch)
    h = head(client.get(f"/players/{ALBA}").text)
    assert '<svg class="ph-kit"' in h and ">JA</text>" in h and ">ALBA</textPath>" in h  # big tile: surname too
    assert "<img src=\"https://upload.wikimedia.org" not in h
    assert "<figcaption>No photo: no image on Wikidata.</figcaption>" in h


def caption(h: str) -> str:
    return h.split("<figcaption>", 1)[1].split("</figcaption>", 1)[0]


def test_profile_shows_a_photo_taken_after_the_clock_and_says_so(client, monkeypatch):
    """A photo is display only: a later photo shows, and the credit says it was taken after the as-of date."""
    use_photos(monkeypatch, photo(ALBA, taken="2023-03-01"))
    h = head(client.get(f"/players/{ALBA}").text)
    assert f'<img src="{THUMB}250px-' in h
    assert caption(h).endswith("Taken Mar 2023, after this date.")


@pytest.mark.parametrize(
    ("kw", "tail"),
    [({"taken": ""}, "Date unknown."),
     ({"taken": "2017"}, "Taken 2017, at least 4 years before 1 Jul 2022."),
     ({"taken": "2022"}, "Taken 2022, around this date."),
     ({"taken": "2022-07-01"}, "Taken Jul 2022, on this date."),
     ({"taken": "2018-02-03", "taken_from": "DateTime"},
      "Uploaded Feb 2018, 4 years before 1 Jul 2022 (date taken not recorded).")],
)  # fmt: skip
def test_profile_credit_states_the_date_against_the_clock(client, monkeypatch, kw, tail):
    use_photos(monkeypatch, photo(ALBA, **kw))
    assert caption(head(client.get(f"/players/{ALBA}").text)).endswith(tail)


def test_public_domain_links_to_the_commons_page_and_long_authors_are_cut(client, monkeypatch):
    long = "This image was uploaded from the Wikiportrait site " + " ".join(["and credited at length"] * 10)
    use_photos(monkeypatch, photo(ALBA, licence="Public domain", licence_url=None, author=long))
    cap = caption(head(client.get(f"/players/{ALBA}").text))
    assert f'<a href="{COMMONS}" rel="license noopener" target="_blank">Public domain</a>' in cap
    shown = re.search(r'<span title="([^"]+)">([^<]+)</span>', cap)
    assert shown and shown.group(1) == long and len(shown.group(2)) <= 80 and shown.group(2).endswith("\u2026")


def test_placeholder_author_counts_as_no_photo(client, monkeypatch):
    use_photos(monkeypatch, photo(ALBA, author="<none>"))
    h = head(client.get(f"/players/{ALBA}").text)
    assert "upload.wikimedia.org" not in h
    assert "No photo: no openly licensed photo with an author to credit." in h


def test_author_html_is_escaped(client, monkeypatch):
    use_photos(monkeypatch, photo(ALBA, author='<script>alert("x")</script><b>Bold</b> & Co'))
    h = head(client.get(f"/players/{ALBA}").text)
    assert "<script>alert" not in h and "<b>Bold</b>" not in h
    assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;&lt;b&gt;Bold&lt;/b&gt; &amp; Co" in h


# ---- the rail


QUERY = "We need a left-back aged 23 or younger. Budget is 15 million euros."


def parse(text, as_of, mem):
    c = Constraints(budget_eur=15_000_000, slots=[PositionSlot(position="Left-Back")], target_league="ES1", age_max=23)
    return Spec(problem_type="sign_one", as_of=as_of, constraints=c, source_text=QUERY), Usage(
        "claude-opus-5-5", input_tokens=1000, output_tokens=200
    )


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("photos-rail")
    db_path = tmp / "app.db"
    app = create_app(db_path, parse=parse, explain=lambda s, p: None, outbox_dir=tmp / "outbox", warm=False, scheduler=False)
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("ANTHROPIC_API_KEY", raising=False)
        mp.setenv("TDA_NO_SCHEDULER", "1")
        with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as c:
            con = connect(db_path)
            assert c.post("/clock", data={"date": AS_OF.isoformat(), "action": "set"}, headers=HX).status_code == 200
            progress.jobs_for(app).mode = "inline"
            r = c.post("/ask", data={"query": QUERY}, headers=HX)
            assert r.status_code == 200
            assert c.get(f"/ask/job/{r.headers['X-Job-Id']}", headers=HX).status_code == 200
            yield {"con": con, "run": repo.list_runs(con)[0], "app": app}
            con.close()


def rail(env) -> tuple[dict, str]:
    ctx = cx.ask_context(env["con"], env["run"].id)
    html = env["app"].state.templates.get_template("partials/result.html").render(**ctx)
    return ctx, html


def cards(html: str) -> list[str]:
    return [a.split("</article>", 1)[0] for a in html.split('<article class="hanger')[1:]]


def test_rail_thumbnails_and_credits_line(env, monkeypatch):
    use_photos(monkeypatch)
    ctx, _ = rail(env)
    hs = ctx["rails"][0]["hangers"]
    assert len(hs) >= 2
    pick, second = hs[0], hs[1]
    use_photos(monkeypatch, photo(second["player_id"], author="Memorino"))
    ctx, html = rail(env)
    cs = cards(html)
    # the runner-up sits beside the pick in "X or Y?": a 120px thumbnail, alt text with his name (the pick's card
    # photo is the 250px file, shown at 84px)
    h2h = html.split('<table class="h2h">', 1)[1].split("</thead>", 1)[0]
    assert f'<img src="{THUMB}120px-Russia-Spain_2017_%2811%29.jpg" alt="Photo of {htmllib.escape(second["name"])}" width="120" height="150" loading="lazy"' in h2h
    # the pick has none: the kit shirt with his initials, and a screen-reader reason
    ini = cx.initials(pick["name"])
    assert '<svg class="ph-kit"' in cs[0] and f">{ini}</text>" in cs[0] and "<img src=\"https://upload" not in cs[0]
    assert "not shown, no image on Wikidata." in cs[0]
    line = html.split('<p class="ph-credits">', 1)[1].split("</p>", 1)[0]
    who = second.get("surname") or cx.surname(second["name"])
    # the rail's short form: name, author, licence; no date wording for a photo taken before the run's as_of
    assert line.startswith(f'Photos from Wikimedia Commons: {htmllib.escape(who)}: <a href="{COMMONS}" rel="noopener" target="_blank">Memorino</a>, '
                           f'<a href="{LICENCE}" rel="license noopener" target="_blank">CC BY-SA 3.0</a>.')  # fmt: skip
    assert "years before" not in line and "Taken" not in line
    pick_who = pick.get("surname") or cx.surname(pick["name"])
    assert f"No photo: {htmllib.escape(pick_who)} (no image on Wikidata)" in line


def test_rail_uses_the_runs_as_of_and_escapes_authors(env, monkeypatch):
    use_photos(monkeypatch)
    ctx, _ = rail(env)
    pick = ctx["rails"][0]["hangers"][0]
    use_photos(monkeypatch, photo(pick["player_id"], author="<script>x</script>"), photo(pick["player_id"], taken="2022-07-01", file="Later.jpg"))  # noqa: E501
    ctx, html = rail(env)
    shown = ctx["rails"][0]["photos"][str(pick["player_id"])]
    # the photo taken before the run's as_of is preferred to the one on 1 Jul 2022
    assert shown["shown"] and shown["file"] == "Russia-Spain 2017 (11).jpg" and shown["when"] == "before"
    assert "<script>x</script>" not in html and "&lt;script&gt;x&lt;/script&gt;" in html
    # the pick's thumbnail is the 250px file
    assert f'<img src="{THUMB}250px-Russia-Spain_2017_%2811%29.jpg" alt="Photo of' in cards(html)[0]


def test_rail_credit_for_a_later_photo(env, monkeypatch):
    use_photos(monkeypatch)
    ctx, _ = rail(env)
    pick = ctx["rails"][0]["hangers"][0]
    use_photos(monkeypatch, photo(pick["player_id"], taken="2025-05-31"))
    _, html = rail(env)
    line = html.split('<p class="ph-credits">', 1)[1].split("</p>", 1)[0]
    assert "CC BY-SA 3.0</a> (taken after this date)" in line and "May 2025" not in line


@pytest.mark.parametrize(
    ("kw", "suffix"),
    [({"taken": "2025-05-31", "taken_from": "DateTime"}, " (uploaded after this date)"),
     ({"taken": "2018-02-03", "taken_from": "DateTime"}, "")],
)  # fmt: skip
def test_rail_credit_for_an_upload_only_date(env, monkeypatch, kw, suffix):
    """A photo dated only by its upload time is never said to be taken after the run's as_of."""
    use_photos(monkeypatch)
    ctx, _ = rail(env)
    pick = ctx["rails"][0]["hangers"][0]
    use_photos(monkeypatch, photo(pick["player_id"], **kw))
    _, html = rail(env)
    line = html.split('<p class="ph-credits">', 1)[1].split("</p>", 1)[0]
    assert "(taken after this date)" not in line
    assert f"CC BY-SA 3.0</a>{suffix};" in line or f"CC BY-SA 3.0</a>{suffix}." in line


# ---- API-Football headshots and crests (backend/data/photos/api_football_ids)

API_URL = "https://media.api-sports.io/football/players/128.png"


def test_resolver_prefers_the_api_headshot_then_wikimedia_then_initials(monkeypatch):
    use_photos(monkeypatch, photo(ALBA))
    use_api(monkeypatch, ApiImage("player", ALBA, 128, "name"))
    v = cx.photo_view(ALBA, "Jordi Alba", AS_OF)
    assert v["shown"] and v["source"] == "api_football" and v["src"] == API_URL == v["src_small"]
    assert v["credit"] == "Photo: API-Football" and v["initials"] == "JA" and v["alt"] == "Photo of Jordi Alba"
    # an API image has no date, author or licence: the Wikimedia keys are there, as None
    assert all(v[k] is None for k in cx._WIKIMEDIA_KEYS)

    use_api(monkeypatch)
    v = cx.photo_view(ALBA, "Jordi Alba", AS_OF)
    assert v["shown"] and v["source"] == "wikimedia" and v["src"].startswith(THUMB)
    assert v["credit"] == "Photo: Kirill Venediktov, CC BY-SA 3.0, Wikimedia Commons"
    assert v["when_text"] == "Taken Nov 2017, 4 years before 1 Jul 2022" and v["commons_url"] == COMMONS

    use_photos(monkeypatch)
    v = cx.photo_view(ALBA, "Jordi Alba", AS_OF)
    assert not v["shown"] and v["source"] is None and v["initials"] == "JA" and v["reason"] == "none"
    assert cx.photo_view(None, "Jordi Alba", AS_OF)["source"] is None


def test_profile_shows_the_api_headshot(client, monkeypatch):
    """The page renders with an API headshot (the caption wording is the template's, frontend/)."""
    use_photos(monkeypatch, photo(ALBA))
    use_api(monkeypatch, ApiImage("player", ALBA, 128, "name"))
    assert f'src="{API_URL}"' in head(client.get(f"/players/{ALBA}").text)


def test_rail_keeps_wikimedia_credits_apart_from_api_ones():
    hangers = [{"player_id": 1, "name": "Ann Api", "surname": "Api"}, {"player_id": 2, "name": "Will Wiki"},
               {"player_id": 3, "name": "Nora None"}]  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        use_api(mp, ApiImage("player", 1, 555, "name"))
        use_photos(mp, photo(1), photo(2))
        r = cx.rail_photos(hangers, AS_OF)
    assert [c["who"] for c in r["photo_credits_api"]] == ["Api"]
    assert r["photo_credits_api"][0]["credit"] == "Photo: API-Football"
    assert [c["who"] for c in r["photo_credits"]] == ["Wiki"] and r["photo_credits"][0]["source"] == "wikimedia"
    assert [c["who"] for c in r["photo_missing"]] == ["None"]
    assert r["photos"]["1"]["src"] == "https://media.api-sports.io/football/players/555.png"


def test_club_card_carries_the_crest(tmp_path, monkeypatch):
    con = connect(tmp_path / "app.db")
    try:
        use_api(monkeypatch, ApiImage("team", 418, 541, "players"))
        assert cx.club_card(con)["crest"] is None  # no club chosen
        repo.add_preference(con, repo.CLUB_PROFILE, {"club_id": 418, "club_name": "Real Madrid", "league_id": "ES1"})
        card = cx.club_card(con)
        assert card["crest"] == {"url": "https://media.api-sports.io/football/teams/541.png", "credit": "Crest: API-Football"}
        assert card["name"] == "Real Madrid" and card["club_id"] == 418  # existing keys unchanged
        use_api(monkeypatch)
        assert cx.club_card(con)["crest"] is None  # a club the map does not hold
    finally:
        con.close()
