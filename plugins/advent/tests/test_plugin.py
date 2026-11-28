"""The plugin: manifest, page paths, admin edits, REST endpoints, Today card and the daily push.

Run with the hub's backend on the path:  DATA_DIR=$(mktemp -d) PYTHONPATH=/path/to/familienhub/backend pytest
"""

import asyncio
import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.security import get_current_user
from app.plugins.hooks import clean_page_path, sanitize_cards
from app.plugins.manifest import validate_manifest
from fh_plugin_advent import core, plugin as mod, store, timing
from fh_plugin_advent.plugin import AdventPlugin

ROOT = Path(__file__).resolve().parents[1]
ANNA = SimpleNamespace(id=1, is_admin=False, role="partner", language="de")
BEN = SimpleNamespace(id=2, is_admin=False, role="child", language="en")
ADMIN = SimpleNamespace(id=3, is_admin=True, role="admin", language="de")


def run(coro):
    return asyncio.run(coro)


def page(user, path, page_id="calendar"):
    return run(AdventPlugin().page(user, page_id, path))


def api(user, path):
    result = page(user, "api/" + path)
    assert result is None or clean_page_path("api/" + path) is not None  # the hub accepts every path we use
    return None if result is None else json.loads(result[1])


def right(day):
    r = core.riddle(day)
    return r["options"].index(r["answer"])


# --- manifest ---

def test_manifest_is_valid_and_matches_the_code():
    manifest = validate_manifest(json.loads((ROOT / "familienhub-plugin.json").read_text(encoding="utf-8")))
    plugin = AdventPlugin()
    assert plugin.id == manifest["id"] == "advent" and plugin.version == manifest["version"] == "1.0.0"
    assert {s.key for s in plugin.settings} == {s["key"] for s in manifest["settings"]} == {"ADVENT_NOTIFY_ENABLED", "ADVENT_NOTIFY_HOUR"}
    assert {s.key for s in plugin.personal_settings} == {s["key"] for s in manifest["personal_settings"]} == {"ADVENT_NOTIFY"}
    assert all(not s["required"] for s in manifest["settings"] + manifest["personal_settings"])
    assert all(s["key"].startswith("ADVENT_") for s in manifest["settings"] + manifest["personal_settings"])
    by_key = {s["key"]: s for s in manifest["settings"]}
    assert by_key["ADVENT_NOTIFY_ENABLED"]["type"] == "bool" and by_key["ADVENT_NOTIFY_HOUR"]["default"] == "7"
    assert manifest["name"] == {"de": "Adventskalender", "en": "Advent calendar"}
    assert [p["id"] for p in manifest["pages"]] == ["calendar"] and plugin.pages[0].id == "calendar"
    assert manifest["entry_point"] == "fh_plugin_advent.plugin:AdventPlugin" and manifest["hosts"] == []
    assert plugin.schedule_minutes == 10 and plugin.active is True


def test_entry_point_and_package_data_are_declared():
    text = (ROOT / "pyproject.toml").read_text()
    assert "fh_plugin_advent.plugin:AdventPlugin" in text and "riddles.json" in text and "page.html" in text


def test_store_entry_is_a_valid_index_entry():
    from app.store.index import parse_index

    entry = json.loads((ROOT / "store-entry.json").read_text(encoding="utf-8"))
    assert entry["sha"] == "TBD"  # pinned when the entry goes into the store index
    body = json.dumps({"version": 1, "name": "t", "entries": [{**entry, "sha": "0" * 40}]}).encode()
    parsed = parse_index(body, "https://raw.githubusercontent.com/o/r/main/index.json", frozenset({"raw.githubusercontent.com"}))
    assert [e.id for e in parsed.entries] == ["advent"] and parsed.skipped == []
    manifest = json.loads((ROOT / "familienhub-plugin.json").read_text(encoding="utf-8"))
    assert entry["version"] == manifest["version"] and entry["path"] == "plugins/advent"


# --- the page ---

def test_page_html_and_language():
    ctype, body = page(ANNA, "")
    assert ctype.startswith("text/html") and b'lang="de"' in body and b"__LANG__" not in body
    assert b'lang="en"' in page(BEN, "")[1]
    assert page(ANNA, "open/5")[0].startswith("text/html") and page(ANNA, "open/5/") is not None
    assert page(ANNA, "index.html") is not None
    assert page(ANNA, "", page_id="other") is None
    for path in ("riddles.json", "page.html", "overrides.json", "open/x", "open/123", "api", "api/nothing", "api/door", "../x"):
        assert page(ANNA, path) is None, path


def test_page_has_no_external_resources_and_no_riddle_data():
    html = page(ANNA, "")[1].decode()
    assert "http://" not in html.replace("http://www.w3.org", "") and "https://" not in html
    assert "<link" not in html and "@import" not in html and 'src="' not in html.replace("<script>", "")
    for r in core.default_riddles().values():
        assert r["question"] not in html and r["note"] not in html


def test_state_door_and_answer_through_the_page(at):
    at(2026, 12, 5)
    state = api(ANNA, "state")
    assert state["phase"] == "open" and state["today"] == 5 and state["admin"] is False and len(state["doors"]) == 24
    door = api(ANNA, "door/5")
    assert door["question"] == core.riddle(5)["question"] and "answer" not in door
    assert api(ANNA, "door/6") == {"error": "locked", "status": 404}
    assert api(ANNA, "door/0") == {"error": "not_found", "status": 404}
    assert api(ANNA, "answer/5/" + str((right(5) + 1) % 4)) == {"correct": False, "attempts": 1}
    ok = api(ANNA, "answer/5/" + str(right(5)))
    assert ok["correct"] and ok["answer"] == core.riddle(5)["answer"] and ok["attempts"] == 2
    assert api(BEN, "state")["doors"][4]["state"] == "open"  # Ben did not solve it
    assert api(ANNA, "answer/6/0") == {"error": "locked", "status": 404}
    assert api(ANNA, "answer/5/9") == {"error": "not_found", "status": 404}


def test_page_before_december_shows_the_countdown(at):
    at(2026, 11, 28)
    state = api(ANNA, "state")
    assert state["phase"] == "before" and state["days_until"] == 3 and state["today"] == 0
    assert api(ANNA, "door/1")["error"] == "locked"


# --- admin ---

def edit(user, op, size=180):
    """What the page's JavaScript does: the edit as base64url pieces in GET paths."""
    data = base64.urlsafe_b64encode(json.dumps(op, ensure_ascii=False).encode()).decode().rstrip("=")
    pieces = [data[i:i + size] for i in range(0, len(data), size)]
    last = None
    for k, piece in enumerate(pieces):
        path = f"admin/save/abcdefgh1234/{k}/{len(pieces)}/{piece}"
        assert len(f"api/{path}") <= 300
        last = api(user, path)
    return last


def test_admin_pages_are_for_admins_only():
    assert api(ANNA, "admin/data") is None and api(BEN, "admin/data") is None
    assert api(ANNA, "admin/save/abcdefgh1234/0/1/e30") is None
    assert api(ADMIN, "admin/data")["people"] == [{"id": 1, "name": "Anna"}, {"id": 2, "name": "Ben"}]
    assert api(SimpleNamespace(id=9, is_admin=False, role="admin", language="de"), "admin/data") is not None  # admin role
    assert api(SimpleNamespace(id=9, is_admin=True, role="child", language="de"), "admin/data") is not None  # admin flag


def test_non_admin_edit_changes_nothing():
    op = {"op": "reward", "day": 3, "text": "hack"}
    assert edit(ANNA, op) is None
    assert store.read_overrides()["rewards"] == {}


def test_admin_edits_a_riddle_and_a_reward_in_pieces(at):
    at(2026, 12, 10)
    long_note = "Ä" * 300  # needs several pieces and multi-byte characters
    res = edit(ADMIN, {"op": "riddle", "day": 10, "question": "Welche Farbe hat der Schnee? " + "?" * 100,
                       "options": ["Weiß", "Blau", "Grün", "Rot"], "answer_index": 0, "note": long_note})
    assert res == {"ok": True, "done": True}
    assert api(ANNA, "door/10")["question"].startswith("Welche Farbe")
    assert api(ADMIN, "admin/data")["days"][9]["note"] == long_note
    assert edit(ADMIN, {"op": "reward", "day": 10, "text": "Schoko-Nikolaus 🍫"})["done"] is True
    assert edit(ADMIN, {"op": "reward", "day": 10, "text": "Nur Ben", "user_id": 2})["done"] is True
    solved_a = [o for o in api(ANNA, "door/10")["options"] if o["t"] == "Weiß"][0]["i"]
    solved_b = [o for o in api(BEN, "door/10")["options"] if o["t"] == "Weiß"][0]["i"]
    assert api(ANNA, f"answer/10/{solved_a}")["reward"] == "Schoko-Nikolaus 🍫"
    assert api(BEN, f"answer/10/{solved_b}")["reward"] == "Nur Ben"


def test_a_missing_piece_does_nothing_and_bad_pieces_are_refused():
    data = base64.urlsafe_b64encode(json.dumps({"op": "reward", "day": 3, "text": "x"}).encode()).decode().rstrip("=")
    assert api(ADMIN, f"admin/save/abcdefgh1234/0/2/{data}") == {"ok": True, "done": False}
    assert store.read_overrides()["rewards"] == {}
    for path in ("admin/save/short/0/1/e30", "admin/save/abcdefgh1234/1/1/e30", "admin/save/abcdefgh1234/0/99/e30",
                 "admin/save/abcdefgh1234/0/1/not*base64", "admin/save/ABCDEFGH1234/0/1/e30", "admin/save/abcdefgh1234/0/1"):
        res = api(ADMIN, path)
        assert res is None or res["error"] == "bad_request", path
    assert api(ADMIN, "admin/save/abcdefgh9999/0/1/" + base64.urlsafe_b64encode(b"nonsense").decode().rstrip("=")) == {"error": "invalid", "status": 400}
    assert api(ADMIN, "admin/save/abcdefgh8888/0/1/" + base64.urlsafe_b64encode(b'{"op":"riddle","day":99}').decode().rstrip("=")) == {"error": "invalid", "status": 400}
    assert store.read_overrides() == {"riddles": {}, "rewards": {}, "user_rewards": {}}


def test_staged_pieces_are_per_person_and_limited():
    data = base64.urlsafe_b64encode(json.dumps({"op": "reward", "day": 3, "text": "x"}).encode()).decode().rstrip("=")
    other = SimpleNamespace(id=4, is_admin=True, role="admin", language="de")
    half = len(data) // 2
    assert api(ADMIN, f"admin/save/abcdefgh1234/0/2/{data[:half]}")["done"] is False
    assert api(other, f"admin/save/abcdefgh1234/1/2/{data[half:]}")["done"] is False  # another person's token is not shared
    assert store.read_overrides()["rewards"] == {}
    assert api(ADMIN, f"admin/save/abcdefgh1234/1/2/{data[half:]}")["done"] is True
    for i in range(mod.MAX_STAGED + 5):
        api(ADMIN, f"admin/save/tok{i:08d}/0/2/abc")
    assert len(mod._staged) <= mod.MAX_STAGED


# --- REST endpoints ---

@pytest.fixture
def client():
    holder = {"user": ANNA}
    app = FastAPI()
    for router in AdventPlugin().routers():
        app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: holder["user"]
    test_client = TestClient(app)
    test_client.holder = holder
    return test_client


def test_rest_state_door_answer(client, at):
    at(2026, 12, 3)
    assert client.get("/api/plugins/advent/state").json()["today"] == 3
    door = client.get("/api/plugins/advent/door/3").json()
    assert "answer" not in door and len(door["options"]) == 4
    assert client.get("/api/plugins/advent/door/4").status_code == 403
    assert client.get("/api/plugins/advent/door/99").status_code == 404
    assert client.post("/api/plugins/advent/answer/3", json={"option": (right(3) + 1) % 4}).json() == {"correct": False, "attempts": 1}
    assert client.post("/api/plugins/advent/answer/3", json={"option": right(3)}).json()["correct"] is True
    assert client.post("/api/plugins/advent/answer/4", json={"option": 0}).status_code == 403
    assert client.post("/api/plugins/advent/answer/3", json={"option": 7}).status_code == 404
    assert client.post("/api/plugins/advent/answer/3", json={"option": "x"}).status_code == 422


def test_rest_admin_endpoints_need_the_admin_role(client):
    for user in (ANNA, BEN):
        client.holder["user"] = user
        assert client.get("/api/plugins/advent/admin/data").status_code == 403
        assert client.post("/api/plugins/advent/admin/edit", json={"op": "reward", "day": 1, "text": "x"}).status_code == 403
    assert store.read_overrides()["rewards"] == {}
    client.holder["user"] = ADMIN
    assert client.post("/api/plugins/advent/admin/edit", json={"op": "reward", "day": 1, "text": "x"}).json() == {"ok": True}
    assert client.get("/api/plugins/advent/admin/data").json()["days"][0]["reward"] == "x"
    assert client.post("/api/plugins/advent/admin/edit", json={"op": "reward", "day": 99, "text": "x"}).status_code == 422


# --- Today card ---

def test_today_card(at):
    plugin = AdventPlugin()
    at(2026, 11, 28)
    assert run(plugin.today_cards(ANNA, None)) == []
    at(2026, 12, 5)
    card = run(plugin.today_cards(ANNA, None))[0]
    assert card["badge"] == "0/5" and card["lines"][0] == {"text": "Türchen 5 ist offen", "secondary": "Noch nicht gelöst"}
    core.answer(1, timing.status(), 5, right(5))
    core.answer(1, timing.status(), 2, right(2))
    card = run(plugin.today_cards(ANNA, None))[0]
    assert card["badge"] == "2/5" and card["lines"][0]["secondary"] == "Gelöst 🎁" and card["lines"][1]["text"] == "2 von 5 Türchen gelöst"
    assert run(plugin.today_cards(BEN, None))[0]["lines"][0]["text"] == "Door 5 is open"
    clean = sanitize_cards(plugin, run(plugin.today_cards(ANNA, None)))
    assert clean[0]["key"] == "plugin:advent:today" and clean[0]["icon"] == "celebration" and clean[0]["badge"] == "2/5"
    at(2027, 1, 2)
    assert "Letzte Chance" in run(plugin.today_cards(ANNA, None))[0]["lines"][0]["text"]
    at(2027, 1, 7)
    assert run(plugin.today_cards(ANNA, None)) == []


# --- daily push ---

class FakeDB:
    def __init__(self, users):
        self.users = users

    def query(self, _model):
        return self

    def filter(self, *_):
        return self

    def order_by(self, *_):
        return self

    def all(self):
        return self.users


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def fake_notify(plugin_id, **kw):
        calls.append({"plugin": plugin_id, **kw})
        return {"recipients": len(kw["user_ids"]), "delivered": len(kw["user_ids"]), "sent": True, "reason": None}

    monkeypatch.setattr(mod, "notify", fake_notify)
    return calls


def tick(users, moment=None):
    return run(AdventPlugin().scheduled(FakeDB(users)))


def test_push_goes_out_once_per_person_and_day(at, sent):
    users = [ANNA, BEN]
    at(2026, 12, 5, 6, 59)
    tick(users)
    assert sent == []  # before the hour
    at(2026, 12, 5, 7, 0)
    tick(users)
    assert len(sent) == 2  # one call per language
    de = [c for c in sent if c["title"].startswith("Türchen")][0]
    en = [c for c in sent if c["title"].startswith("Door")][0]
    assert de["title"] == "Türchen 5 ist offen 🎄" and de["user_ids"] == [1] and de["data"] == {"route": "/plugin-page/advent/calendar?path=open/5"}
    assert en["title"] == "Door 5 is open 🎄" and en["user_ids"] == [2] and de["plugin"] == "advent"
    assert len(de["data"]["route"]) <= 100
    for minute in (10, 20, 50):  # the job runs every 10 minutes, and again after a "restart"
        at(2026, 12, 5, 7, minute)
        tick(users)
        at(2026, 12, 5, 15, minute)
        tick(users)
    assert len(sent) == 2
    at(2026, 12, 6, 7, 0)
    tick(users)
    assert len(sent) == 4 and sent[2]["title"] in ("Türchen 6 ist offen 🎄", "Door 6 is open 🎄")


def test_push_skips_people_who_solved_the_door_or_opted_out(at, sent, monkeypatch):
    at(2026, 12, 7, 7, 30)
    core.answer(1, timing.status(), 7, right(7))
    monkeypatch.setattr(mod, "get_personal_setting", lambda uid, key, **k: "false" if uid == 2 else None)
    tick([ANNA, BEN, ADMIN])
    assert [c["user_ids"] for c in sent] == [[3]]  # Anna solved it, Ben switched it off
    tick([ANNA, BEN, ADMIN])
    assert len(sent) == 1


def test_push_days_and_switches(at, sent, monkeypatch):
    for day in ((2026, 11, 30), (2026, 12, 25), (2026, 12, 31), (2027, 1, 3)):
        at(*day, 8)
        tick([ANNA])
    assert sent == []
    at(2026, 12, 1, 8)
    monkeypatch.setenv("ADVENT_NOTIFY_ENABLED", "false")
    tick([ANNA])
    assert sent == []
    monkeypatch.setenv("ADVENT_NOTIFY_ENABLED", "true")
    monkeypatch.setenv("ADVENT_NOTIFY_HOUR", "9")
    tick([ANNA])
    assert sent == []  # 8 o'clock, the admin wants 9
    at(2026, 12, 1, 9)
    tick([ANNA])
    assert len(sent) == 1 and sent[0]["title"] == "Türchen 1 ist offen 🎄"


def test_push_is_not_sent_late_in_the_evening(at, sent):
    at(2026, 12, 8, 22, 10)
    tick([ANNA])
    assert sent == []


def test_a_failed_push_is_retried_not_lost_and_not_doubled(at, monkeypatch):
    at(2026, 12, 9, 7, 0)
    results = [{"recipients": 0, "delivered": 0, "sent": False, "reason": "rate_limited"},
               {"recipients": 1, "delivered": 1, "sent": True, "reason": None}]
    calls = []

    async def flaky(plugin_id, **kw):
        calls.append(kw)
        return results[min(len(calls) - 1, 1)]

    monkeypatch.setattr(mod, "notify", flaky)
    tick([ANNA])
    assert store.read_progress(1, 2026)["days"].get("9", {}).get("notified_at") is None  # mark taken back
    tick([ANNA])
    assert len(calls) == 2 and store.read_progress(1, 2026)["days"]["9"]["notified_at"]
    tick([ANNA])
    assert len(calls) == 2


def test_push_mark_survives_in_the_files_and_keeps_attempts(at, sent):
    at(2026, 12, 11, 7)
    core.answer(1, timing.status(), 11, (right(11) + 1) % 4)
    tick([ANNA])
    rec = store.read_progress(1, 2026)["days"]["11"]
    assert rec["attempts"] == 1 and rec["notified_at"]
    assert core.claim_notification(1, timing.status()) is False
    core.release_notification(1, timing.status())
    assert store.read_progress(1, 2026)["days"]["11"]["attempts"] == 1  # attempts untouched by releasing
