"""Tests for PlayStation Network: the NPSSO login, the game list (pagination, durations), the daily snapshots and the month
difference, trophies of the month (platinum = completed game), how both reach the story and that no key leaks.
No network: Sony's hosts and the picture CDN are simulated with respx."""

import datetime as dt
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import respx

from fh_plugin_recap import build, collectors, plugin as mod, store, story, views
from fh_plugin_recap.plugin import RecapPlugin

from helpers import ANNA, JPEG
from test_plugin import MONTH, TZ, build_for, people, run, services  # noqa: F401 - fixtures

NPSSO = "n" * 63 + "x"
TOKEN = "access-token-secret-1"
AUTH = "https://ca.account.sony.com/api/authz/v3/oauth/authorize"
TOKEN_URL = "https://ca.account.sony.com/api/authz/v3/oauth/token"
NP = "https://m.np.playstation.com"
LIST = f"{NP}/api/gamelist/v2/users/me/titles"
TITLES = f"{NP}/api/trophy/v1/users/me/trophyTitles"
START, END = dt.datetime(2026, 10, 1, tzinfo=TZ), dt.datetime(2026, 11, 1, tzinfo=TZ)
CFG = collectors.Config(psn_npsso=NPSSO)
IMG = "https://image.api.playstation.com/cover.png"


def iso(day, hour=12, month=10):
    return dt.datetime(2026, month, day, hour, tzinfo=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def unix(day, hour=12, month=10):
    return int(dt.datetime(2026, month, day, hour, tzinfo=dt.timezone.utc).timestamp())


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    collectors.PSN_TOKENS.clear()
    monkeypatch.setattr(collectors, "PSN_PAUSE", 0)
    build._PSN_WARNED.clear()


def title(tid, name, duration, category="ps5_native_game", first=iso(3, month=9), last=iso(20)):
    return {"titleId": tid, "name": name, "imageUrl": IMG, "category": category, "playCount": 3, "playDuration": duration,
            "firstPlayedDateTime": first, "lastPlayedDateTime": last}


def state(**games):
    """The stored form: name -> (seconds, category, first, last)."""
    return {tid: {"name": n, "seconds": s, "category": c, "first": f, "last": la, "image": IMG}
            for tid, (n, s, c, f, la) in games.items()}


def mock_login(http, location=None, token=TOKEN):
    loc = location or "com.scee.psxandroid.scecompcall://redirect/?code=v3.abc123&cid=1"
    http.get(AUTH).mock(return_value=httpx.Response(302, headers={"location": loc}))
    return http.post(TOKEN_URL).mock(return_value=httpx.Response(
        200, json={"access_token": token, "refresh_token": "refresh-secret", "expires_in": 3600}))


def mock_psn(http, titles=None, pictures=True):
    mock_login(http)
    titles = titles if titles is not None else [title("PPSA01_00", "Astro Bot", "PT12H34M5S"), title("CUSA02_00", "Old Game", "PT30M", "ps4_game")]
    route = http.get(LIST).mock(return_value=httpx.Response(200, json={"titles": titles, "totalItemCount": len(titles)}))
    http.get(host="image.api.playstation.com").mock(return_value=httpx.Response(
        200 if pictures else 404, content=JPEG, headers={"content-type": "image/png"}))
    http.get(host="psnobj.prod.dl.playstation.net").mock(return_value=httpx.Response(200, content=JPEG, headers={"content-type": "image/png"}))
    http.get("https://store.steampowered.com/api/storesearch/").mock(return_value=httpx.Response(200, json={"items": []}))
    return route


def go(coro_fn, setup=mock_psn):
    with respx.mock(using="httpx", assert_all_called=False) as http:
        setup(http)

        async def inner():
            async with collectors.new_client() as client:
                return await coro_fn(client)
        return run(inner())


def psn_person(people):
    people[1] = {**ANNA, "RECAP_PSN_NPSSO": NPSSO}


# --- settings and manifest ---

def test_feature_is_off_without_the_key(people):
    assert "games" not in mod.load_config(1).sources()
    psn_person(people)
    cfg = mod.load_config(1)
    assert "games" in cfg.sources() and cfg.psn_npsso == NPSSO


def test_manifest_and_code_agree():
    from app.plugins.manifest import validate_manifest
    raw = json.loads((Path(__file__).resolve().parents[1] / "familienhub-plugin.json").read_text())
    manifest = validate_manifest(raw)
    mine = {s["key"]: s for s in manifest["personal_settings"]}
    assert mine["RECAP_PSN_NPSSO"]["type"] == "password" and not mine["RECAP_PSN_NPSSO"]["required"]
    assert not mine["RECAP_PSN_NPSSO"].get("default") and "NPSSO" in mine["RECAP_PSN_NPSSO"]["label"]["de"]
    assert {"ca.account.sony.com", "m.np.playstation.com", "image.api.playstation.com", "psnobj.prod.dl.playstation.net"} <= set(manifest["hosts"])
    assert "PlayStation" in manifest["description"]["de"] and "PlayStation" in manifest["description"]["en"]
    assert RecapPlugin().version == manifest["version"] == "1.9.0"
    assert "RECAP_PSN_NPSSO" in mod.PERSONAL_KEYS


# --- login ---

def test_login_takes_the_code_from_the_redirect_and_exchanges_it():
    with respx.mock(using="httpx", assert_all_called=False) as http:
        token_route = mock_login(http)
        auth_route = http.routes[0]

        async def inner():
            async with collectors.new_client() as client:
                first = await collectors.psn_token(client, CFG)
                return first, await collectors.psn_token(client, CFG)  # cached in memory

        first, second = run(inner())
        auth_call = auth_route.calls[0].request
    assert first == second == TOKEN and token_route.call_count == 1 and auth_route.call_count == 1
    assert auth_call.headers["cookie"] == f"npsso={NPSSO}"
    assert dict(auth_call.url.params)["client_id"] == "09515159-7237-4370-9b40-3806e67c0891"
    form = token_route.calls[0].request.content.decode()
    assert "code=v3.abc123" in form and "grant_type=authorization_code" in form and "token_format=jwt" in form
    assert token_route.calls[0].request.headers["authorization"].startswith("Basic MDk1MTUx")


@pytest.mark.parametrize("location", ["com.scee.psxandroid.scecompcall://redirect/?error=login_required", "https://x/?foo=1", ""])
def test_an_expired_key_is_an_auth_error(location):
    def setup(http):
        http.get(AUTH).mock(return_value=httpx.Response(302, headers={"location": location}) if location
                            else httpx.Response(200))

    with pytest.raises(collectors.PsnAuthError):
        go(lambda c: collectors.psn_token(c, CFG), setup)


def test_a_refused_token_logs_in_again_once_then_fails():
    def setup(http):
        mock_login(http)
        http.get(LIST).mock(return_value=httpx.Response(401))

    with respx.mock(using="httpx", assert_all_called=False) as http:
        setup(http)

        async def inner():
            async with collectors.new_client() as client:
                await collectors.psn_library(client, CFG)

        with pytest.raises(collectors.PsnAuthError):
            run(inner())
        assert http.routes[2].call_count == 2 and http.routes[0].call_count == 2  # login twice, request twice


# --- game list ---

@pytest.mark.parametrize("text,seconds", [("PT12H34M5S", 45245), ("PT30M", 1800), ("PT45S", 45), ("P1DT2H", 93600), ("PT0S", 0),
                                          ("P2D", 172800), ("", 0), (None, 0), ("12 hours", 0), ("PT1H30M0.5S", 5400)])
def test_durations(text, seconds):
    assert collectors.psn_seconds(text) == seconds


def test_the_game_list_is_paginated_and_parsed():
    pages = [
        {"titles": [title("A_00", "One", "PT1H"), {"titleId": "", "name": "bad"}, "junk"], "nextOffset": 2, "totalItemCount": 3},
        {"titles": [title("B_00", "Two", "P1DT2H", "ps4_game", last=iso(2, month=9))], "totalItemCount": 3},
    ]

    def setup(http):
        mock_login(http)
        http.get(LIST).mock(side_effect=[httpx.Response(200, json=pages[0]), httpx.Response(200, json=pages[1])])

    with respx.mock(using="httpx", assert_all_called=False) as http:
        setup(http)

        async def inner():
            async with collectors.new_client() as client:
                return await collectors.psn_library(client, CFG)

        out = run(inner())
        calls = [c.request for c in http.routes[2].calls]
    assert sorted(out) == ["A_00", "B_00"] and out["B_00"]["seconds"] == 93600 and out["A_00"]["category"] == "ps5_native_game"
    assert [dict(c.url.params)["offset"] for c in calls] == ["0", "2"] and dict(calls[0].url.params)["limit"] == "200"
    assert dict(calls[0].url.params)["categories"] == "ps4_game,ps5_native_game"
    assert calls[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert out["A_00"]["last"] == unix(20) and out["A_00"]["image"] == IMG


def test_an_empty_list_is_an_error_not_a_snapshot():
    with pytest.raises(LookupError):
        go(lambda c: collectors.psn_library(c, CFG), lambda http: mock_psn(http, titles=[]))


# --- difference between snapshots ---

def test_delta_subtracts_the_baseline_and_labels_the_platform():
    base = state(A=("Astro Bot", 3600, "ps5_native_game", unix(3, month=9), unix(30, month=9)),
                 B=("Old", 7200, "ps4_game", unix(1, month=6), unix(1, month=9)))
    final = state(A=("Astro Bot", 3600 + 5400, "ps5_native_game", unix(3, month=9), unix(20)),
                  B=("Old", 7200, "ps4_game", unix(1, month=6), unix(1, month=9)),
                  C=("Fresh", 1200, "ps4_game", unix(5), unix(6)),
                  D=("Forgotten", 9000, "ps4_game", unix(1, month=5), unix(2)))  # first played long ago, not in the baseline
    out = collectors.psn_delta(base, final, START, END)
    assert out["A"]["minutes"] == 90 and out["A"]["system"] == "PS5" and not out["A"]["new"]
    assert out["C"] == {"name": "Fresh", "minutes": 20, "new": True, "system": "PS4", "image": IMG}
    assert "B" not in out and "D" not in out


def test_negative_and_absurd_deltas_are_dropped():
    base = state(A=("A", 5000, "ps4_game", 1, 1), B=("B", 0, "ps4_game", 1, 1))
    final = state(A=("A", 100, "ps4_game", 1, 1), B=("B", 60 * 60 * 24 * 40, "ps4_game", 1, 1))
    assert collectors.psn_delta(base, final, START, END) == {}


def test_without_a_baseline_only_titles_first_played_in_the_month_count():
    final = state(A=("Old", 90000, "ps5_native_game", unix(3, month=9), unix(20)),
                  B=("New", 7200, "ps5_native_game", unix(5), unix(25)),
                  C=("Later", 7200, "ps5_native_game", unix(5), unix(2, month=11)))
    out = collectors.psn_delta(None, final, START, END)
    assert list(out) == ["B"] and out["B"]["minutes"] == 120 and out["B"]["new"]


def test_year_without_a_baseline_uses_the_first_snapshot_of_the_year():
    first = state(A=("A", 600, "ps4_game", unix(1, month=2), unix(3, month=2)))
    final = state(A=("A", 600 + 1200, "ps4_game", unix(1, month=2), unix(3, month=11)))
    year = (dt.datetime(2026, 1, 1, tzinfo=TZ), dt.datetime(2027, 1, 1, tzinfo=TZ))
    out, approx = collectors.psn_year_delta(None, first, final, *year)
    assert out["A"]["minutes"] == 20 and approx
    out, approx = collectors.psn_year_delta(first, None, final, *year)
    assert out["A"]["minutes"] == 20 and not approx


def test_state_selection_around_the_month(people):
    for day in ("2026-09-20", "2026-10-01", "2026-10-15", "2026-11-02"):
        store.write_psn(1, day, state(A=("A", 1, "ps4_game", 1, 1)))
    store.write_psn(1, "2026-10-01", state(A=("A", 2, "ps4_game", 1, 1)))
    base, final = build.psn_states(1, START, END)
    assert base["A"]["seconds"] == 2 and final is not None and store.psn_days(1)[-1] == "2026-11-02"
    assert build.psn_states(2, START, END) == (None, None)


# --- snapshots ---

def test_snapshot_once_per_day_and_only_when_enabled(people, services):
    mock_psn(services)
    assert not run(build.snapshot_psn(1, mod.load_config(1), TZ)) and store.psn_days(1) == []
    psn_person(people)
    assert run(build.snapshot_psn(1, mod.load_config(1), TZ)) and not run(build.snapshot_psn(1, mod.load_config(1), TZ))
    day = store.psn_days(1)[0]
    saved = store.read_psn(1, day)
    assert saved["PPSA01_00"]["seconds"] == 45245
    assert NPSSO not in json.dumps(saved) and TOKEN not in json.dumps(saved)


def test_expired_key_is_logged_once_without_the_key(people, services, caplog):
    psn_person(people)
    services.get(AUTH).mock(return_value=httpx.Response(302, headers={"location": "x://y/?error=login_required"}))
    with caplog.at_level(logging.DEBUG):
        assert not run(build.snapshot_psn(1, mod.load_config(1), TZ))
        assert not run(build.snapshot_psn(1, mod.load_config(1), TZ))
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "PlayStation" in r.getMessage()]
    assert len(warnings) == 1 and NPSSO not in caplog.text and store.psn_days(1) == []


def test_snapshot_is_silent_on_server_errors(people, services):
    psn_person(people)
    services.get(AUTH).mock(return_value=httpx.Response(503))
    assert not run(build.snapshot_psn(1, mod.load_config(1), TZ))


def test_scheduler_takes_the_psn_snapshot(people, services, monkeypatch):
    psn_person(people)
    mock_psn(services)
    seen = []

    async def fake(uid, cfg, tz):
        seen.append((uid, cfg.psn_npsso))
        return False

    monkeypatch.setattr(build, "snapshot_psn", fake)
    db = SimpleNamespace(query=lambda *a: SimpleNamespace(filter=lambda *a: SimpleNamespace(order_by=lambda *a: SimpleNamespace(
        all=lambda: [SimpleNamespace(id=1)]))))
    monkeypatch.setattr(build, "start", lambda *a, **k: None, raising=False)
    try:
        run(RecapPlugin().scheduled(db))
    except Exception:  # noqa: BLE001 - only the first steps matter here
        pass
    assert (1, NPSSO) in seen


# --- games in the collector ---

def test_psn_titles_enter_the_ranking_with_platform_and_cover(tmp_path):
    base = state(A=("Astro Bot", 3600, "ps5_native_game", unix(3, month=9), unix(30, month=9)))
    final = state(A=("Astro Bot", 3600 + 7200, "ps5_native_game", unix(3, month=9), unix(20)),
                  B=("Gran Turismo", 1800, "ps4_game", unix(2), unix(9)))

    async def fn(client):
        return await collectors.collect_games(client, CFG, START, END, tmp_path, None, None, None, (None, None, None), None, None,
                                              (base, final))

    out = go(fn)
    assert [(g["name"], g["system"], g["minutes"]) for g in out["games"]] == [("Astro Bot", "PS5", 120), ("Gran Turismo", "PS4", 30)]
    assert all(g["cover"] and (tmp_path / Path(g["cover"]).name).exists() for g in out["games"])
    assert out["systems_count"] == 2 and out["top_system"] == "PS5" and "_psn" not in json.dumps(out)


def test_psn_title_stays_separate_from_the_same_game_in_es_de(tmp_path):
    es_final = {"pc": {"ps2/Astro Bot.zip": {"playtime": 3600, "playcount": 1, "lastplayed": "20261020T200000"}}}
    final = state(A=("Astro Bot", 3600, "ps5_native_game", unix(5), unix(20)))

    async def fn(client):
        return await collectors.collect_games(client, CFG, START, END, tmp_path, None, es_final, None, (None, None, None), None, None,
                                              (None, final))

    out = go(fn)
    assert sorted((g["name"], g["system"]) for g in out["games"]) == [("Astro Bot", "PS5"), ("Astro Bot", "PlayStation 2")]


def test_psn_error_keeps_the_other_games_and_is_recorded(tmp_path):
    es_final = {"pc": {"ps2/Game.zip": {"playtime": 3600, "playcount": 1, "lastplayed": "20261020T200000"}}}
    errors = {}

    async def fn(client):
        return await collectors.collect_games(client, CFG, START, END, tmp_path, None, es_final, None, (None, None, None), errors)

    def setup(http):
        http.get(AUTH).mock(return_value=httpx.Response(200))

    out = go(fn, setup)
    assert errors == {"psn": "PsnAuthError"} and out["games_count"] == 1


def test_psn_error_alone_raises_without_the_key(tmp_path):
    async def fn(client):
        return await collectors.collect_games(client, CFG, START, END, tmp_path, None)

    with pytest.raises(collectors.PsnAuthError) as caught:
        go(fn, lambda http: http.get(AUTH).mock(return_value=httpx.Response(200)))
    assert NPSSO not in collectors.describe_error(caught.value) + str(caught.value)


# --- trophies ---

def trophy_title(comm, name, last=iso(20), service="trophy2", platform="PS5"):
    return {"npCommunicationId": comm, "npServiceName": service, "trophyTitleName": name, "trophyTitleIconUrl": IMG,
            "trophyTitlePlatform": platform, "progress": 50, "lastUpdatedDateTime": last,
            "earnedTrophies": {"bronze": 1, "silver": 0, "gold": 0, "platinum": 0}}


def mine(*items):
    return {"trophies": [{"trophyId": i, "earned": e, "earnedDateTime": d, "trophyType": t} for i, e, d, t in items]}


def info(*items):
    return {"trophies": [{"trophyId": i, "trophyName": n, "trophyDetail": f"Do {n}", "trophyIconUrl": IMG, "trophyType": t,
                          **({"trophyEarnedRate": r} if r is not None else {})} for i, n, t, r in items]}


def mock_trophies(http):
    mock_login(http)
    http.get(host="image.api.playstation.com").mock(return_value=httpx.Response(200, content=JPEG, headers={"content-type": "image/png"}))
    http.get(host="psnobj.prod.dl.playstation.net").mock(return_value=httpx.Response(200, content=JPEG, headers={"content-type": "image/png"}))
    titles = [trophy_title("NPWR1_00", "Astro Bot"), trophy_title("NPWR2_00", "Old Title", last=iso(2, month=9), service="trophy", platform="PS4"),
              trophy_title("NPWR3_00", "Racer", platform="PS4,PSVITA", service="trophy")]
    http.get(TITLES).mock(return_value=httpx.Response(200, json={"trophyTitles": titles, "totalItemCount": 3}))
    http.get(f"{NP}/api/trophy/v1/users/me/npCommunicationIds/NPWR1_00/trophyGroups/all/trophies").mock(return_value=httpx.Response(200, json=mine(
        (0, True, iso(5), "bronze"), (1, True, iso(6), "gold"), (2, True, iso(9, month=9), "silver"), (3, False, None, "silver"),
        (4, True, iso(28), "platinum"), (5, True, iso(2, month=11), "bronze"))))
    http.get(f"{NP}/api/trophy/v1/npCommunicationIds/NPWR1_00/trophyGroups/all/trophies").mock(return_value=httpx.Response(200, json=info(
        (0, "First Steps", "bronze", 80.5), (1, "Golden", "gold", 4.2), (2, "Silver Old", "silver", 20), (3, "Missed", "silver", 1),
        (4, "Astro Master", "platinum", 2.0), (5, "Next Month", "bronze", 50))))
    http.get(f"{NP}/api/trophy/v1/users/me/npCommunicationIds/NPWR3_00/trophyGroups/all/trophies").mock(return_value=httpx.Response(200, json=mine(
        (0, True, iso(10), "bronze"))))
    http.get(f"{NP}/api/trophy/v1/npCommunicationIds/NPWR3_00/trophyGroups/all/trophies").mock(return_value=httpx.Response(200, json=info(
        (0, "Lap One", "bronze", None))))


def test_trophies_of_the_month_are_counted_and_platinum_is_a_completed_game(tmp_path):
    out = go(lambda c: collectors.collect_psn_trophies(c, CFG, START, END, tmp_path), mock_trophies)
    assert out["total"] == 4 and out["games_count"] == 2 and out["points"] == 0
    assert out["types"] == {"bronze": 2, "gold": 1, "platinum": 1}
    assert [(g["name"], g["count"], g["console"], g["source"]) for g in out["games"]] == [("Astro Bot", 3, "PS5", "psn"), ("Racer", 1, "PS4", "psn")]
    assert [x["title"] for x in out["rarest"]][:3] == ["Astro Master", "Golden", "First Steps"]
    assert out["rarest"][0]["badge"] and out["rarest"][0]["game"] == "Astro Bot" and out["rarest"][0]["source"] == "psn"
    assert [(a["title"], a["kind"], a["console"], a["hardcore"]) for a in out["awards"]] == [("Astro Bot", "platinum", "PS5", True)]
    assert out["awards"][0]["icon"] and "time" not in json.dumps(out) and "_" not in "".join(k[:1] for k in out["rarest"][0])


def test_trophy_requests_use_the_service_name_and_skip_untouched_titles(tmp_path):
    with respx.mock(using="httpx", assert_all_called=False) as http:
        mock_trophies(http)

        async def inner():
            async with collectors.new_client() as client:
                return await collectors.collect_psn_trophies(client, CFG, START, END, tmp_path)

        run(inner())
        urls = [str(c.request.url) for r in http.routes for c in r.calls if "trophyGroups" in str(c.request.url)]
    assert not any("NPWR2_00" in u for u in urls) and len(urls) == 4
    assert all("npServiceName=trophy" in u for u in urls) and any("npServiceName=trophy2" in u for u in urls)


def test_at_most_thirty_titles_are_read(tmp_path):
    def setup(http):
        mock_login(http)
        titles = [trophy_title(f"NPWR{n}_00", f"G{n}") for n in range(40)]
        http.get(TITLES).mock(return_value=httpx.Response(200, json={"trophyTitles": titles, "totalItemCount": 40}))
        http.get(host="m.np.playstation.com", path__regex=r"/api/trophy/v1/users/me/npCommunicationIds/.*").mock(
            return_value=httpx.Response(200, json=mine()))

    with respx.mock(using="httpx", assert_all_called=False) as http:
        setup(http)

        async def inner():
            async with collectors.new_client() as client:
                return await collectors.collect_psn_trophies(client, CFG, START, END, tmp_path)

        out = run(inner())
        assert http.routes[-1].call_count == collectors.PSN_MAX_TITLES and out["total"] == 0


def test_one_unreadable_title_does_not_cost_the_others(tmp_path):
    def setup(http):
        mock_trophies(http)
        http.get(f"{NP}/api/trophy/v1/users/me/npCommunicationIds/NPWR1_00/trophyGroups/all/trophies").mock(return_value=httpx.Response(500))

    out = go(lambda c: collectors.collect_psn_trophies(c, CFG, START, END, tmp_path), setup)
    assert out["total"] == 1 and out["games"][0]["name"] == "Racer"


def test_trophy_login_failure_raises_auth_error(tmp_path):
    with pytest.raises(collectors.PsnAuthError):
        go(lambda c: collectors.collect_psn_trophies(c, CFG, START, END, tmp_path), lambda http: http.get(AUTH).mock(return_value=httpx.Response(200)))


# --- merge and story ---

def ra_block():
    return {"total": 5, "points": 120, "true_points": 300, "hardcore": 5, "softcore": 0, "games_count": 2,
            "games": [{"name": "Zelda", "console": "GBC", "count": 3, "points": 80, "icon": None}],
            "rarest": [{"title": "T", "description": "", "points": 10, "true_points": 40, "hardcore": True, "game": "Zelda", "badge": None}],
            "awards": [{"title": "Zelda", "console": "GBC", "kind": "mastered", "hardcore": True, "icon": None}]}


def psn_block():
    return {"total": 4, "points": 0, "true_points": 0, "hardcore": 0, "softcore": 4, "games_count": 2,
            "games": [{"name": "Astro Bot", "console": "PS5", "count": 3, "points": 0, "icon": None, "source": "psn"}],
            "rarest": [{"title": "Astro Master", "description": "", "points": 0, "true_points": 0, "hardcore": False, "game": "Astro Bot",
                        "badge": None, "source": "psn"}],
            "awards": [{"title": "Astro Bot", "console": "PS5", "kind": "platinum", "hardcore": True, "icon": None}],
            "types": {"platinum": 1, "bronze": 3}}


def test_merge_with_retroachievements_keeps_both_sources():
    out = collectors.merge_achievements(ra_block(), None, psn_block())
    assert out["total"] == 9 and out["ra_total"] == 5 and out["psn_total"] == 4 and out["games_count"] == 4
    assert [a["kind"] for a in out["awards"]] == ["mastered", "platinum"] and out["points"] == 120
    assert {x["source"] for x in out["rarest"]} == {"ra", "psn"}
    text = story.ach_lead(out, plain=True)
    assert text == ("120 Punkte, alle im Hardcore-Modus in 2 Spielen bei RetroAchievements. "
                    "Dazu 4 Trophäen (1 Platin) in 2 Spielen auf der PlayStation.")


def test_merge_without_retroachievements_and_with_pc():
    out = collectors.merge_achievements({}, None, psn_block())
    assert out["total"] == 4 and out["ra_total"] == 0
    assert story.ach_lead(out, plain=True) == "Freigeschaltet: 4 Trophäen in 2 Spielen auf der PlayStation, darunter 1 Platin."
    pc = {"total": 2, "points": 0, "hardcore": 0, "softcore": 2, "games_count": 1, "games": [{"name": "Cult", "count": 2, "console": "PC", "source": "anker"}],
          "rarest": [], "awards": []}
    both = collectors.merge_achievements({}, pc, psn_block())
    assert both["total"] == 6
    assert story.ach_lead(both, plain=True) == ("Freigeschaltet in 1 Spiel am PC. Dazu 4 Trophäen (1 Platin) in 2 Spielen auf der PlayStation.")


def test_merge_is_unchanged_without_psn():
    assert collectors.merge_achievements(ra_block(), None, {}) == collectors.merge_achievements(ra_block(), None)
    assert collectors.merge_achievements(None, None, None) == {}


def test_tile_meta_names_the_platform():
    assert story.ach_meta({"points": 0, "source": "psn"}) == "PlayStation" and story.ach_meta({"points": 10}) == "10 Punkte"


# --- build ---

def test_build_with_snapshots_ranks_psn_and_shows_trophies(people, services, caplog):
    psn_person(people)
    store.write_psn(1, "2026-09-30", state(A=("Astro Bot", 3600, "ps5_native_game", unix(3, month=9), unix(30, month=9))))
    store.write_psn(1, "2026-11-01", state(A=("Astro Bot", 3600 + 7200, "ps5_native_game", unix(3, month=9), unix(20))))
    mock_psn(services)
    mock_trophies(services)
    with caplog.at_level(logging.DEBUG):
        data = build_for()
    assert data["errors"] == {}
    assert data["games"]["games"][0]["system"] == "PS5" and data["games"]["games"][0]["cover"] and data["games"]["minutes"] == 120
    ra = data["retroachievements"]
    assert ra["total"] == 4 and ra["psn_total"] == 4
    page = (store.month_dir(1, MONTH) / "index.html").read_text()
    obsidian = views.render_obsidian(data, "/x")
    assert "Astro Bot" in page and "auf der PlayStation" in page and "platiniert" in page and "PS5" in page
    assert "Trophäen" in obsidian
    stored = "".join(p.read_text() for p in store.user_dir(1).rglob("*.json"))
    for blob in (json.dumps(data), stored, page, obsidian, caplog.text):
        assert NPSSO not in blob and TOKEN not in blob and "refresh-secret" not in blob


def test_trophy_error_is_soft(people, services):
    psn_person(people)
    store.write_psn(1, "2026-09-30", state(A=("Astro Bot", 3600, "ps5_native_game", unix(3, month=9), unix(30, month=9))))
    store.write_psn(1, "2026-11-01", state(A=("Astro Bot", 7200, "ps5_native_game", unix(3, month=9), unix(20))))
    mock_psn(services)
    services.get(TITLES).mock(return_value=httpx.Response(500))
    data = build_for()
    assert data["errors"] == {"psn_trophies": "HTTPStatusError 500"} and data["games"]["minutes"] == 60


def test_a_psn_only_person_gets_a_recap_and_a_snapshot(people, services):
    people[2] = {"RECAP_PSN_NPSSO": NPSSO}
    store.write_psn(2, "2026-09-30", state(A=("Astro Bot", 600, "ps5_native_game", unix(3, month=9), unix(30, month=9))))
    store.write_psn(2, "2026-11-01", state(A=("Astro Bot", 600 + 3600, "ps5_native_game", unix(3, month=9), unix(20))))
    mock_psn(services)
    services.get(TITLES).mock(return_value=httpx.Response(200, json={"trophyTitles": [], "totalItemCount": 0}))
    data = run(build.build_month(2, MONTH, mod.load_config(2), TZ))
    assert data["games"]["minutes"] == 60 and not data.get("empty") and store.has_story(2, MONTH)
    assert len(store.psn_days(2)) == 3


# --- connection test ---

def test_connection_test(people, services):
    values = {"RECAP_PSN_NPSSO": NPSSO}
    mock_login(services)
    result = run(RecapPlugin().test_personal_settings(SimpleNamespace(id=2), values))
    assert result["ok"] and "PlayStation: connected" in result["message"]
    assert NPSSO not in result["message"] and TOKEN not in result["message"]
    collectors.PSN_TOKENS.clear()
    services.get(AUTH).mock(return_value=httpx.Response(302, headers={"location": "x://y/?error=login_required"}))
    result = run(RecapPlugin().test_personal_settings(SimpleNamespace(id=2), values))
    assert not result["ok"] and "PlayStation: Anmeldung abgelaufen – neuen NPSSO-Schlüssel eintragen" in result["message"]
    assert NPSSO not in result["message"]
