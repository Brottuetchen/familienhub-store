"""Tests for the baby monitor plugin. Run with the hub's backend on the path:

    DATA_DIR=$(mktemp -d) PYTHONPATH=/path/to/familienhub/backend pytest

Home Assistant and the camera are simulated with respx.
"""

import asyncio
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.security import get_current_user
from app.plugins.hooks import sanitize_cards
from app.plugins.manifest import validate_manifest
from fh_plugin_babyphon.plugin import BabyphonPlugin

ROOT = Path(__file__).resolve().parents[1]
HA = "http://ha.test:8123"
SWITCH = "input_boolean.babyphon"
STREAM = "http://go2rtc.test:1984/api/stream.mjpeg?src=baby"
SOUND = "http://go2rtc.test:1984/api/stream.aac?src=baby"
MJPEG = {"content-type": "multipart/x-mixed-replace; boundary=frame"}
PARENT = SimpleNamespace(id=1, is_admin=False, role="partner", language="de")


@pytest.fixture
def ha(monkeypatch):
    """Home Assistant with one helper that really switches."""
    monkeypatch.setenv("BABYPHON_SWITCH", SWITCH)
    world = SimpleNamespace(state="off", stuck=False)
    with respx.mock(using="httpx", assert_all_called=False) as http:
        world.http = http
        http.get(f"{HA}/api/states/{SWITCH}").mock(side_effect=lambda _: httpx.Response(200, json={"state": world.state}))

        def turn(on):
            def answer(request):
                assert json.loads(request.content) == {"entity_id": SWITCH}
                assert request.headers["authorization"] == "Bearer ha-token"
                if not world.stuck:
                    world.state = on
                return httpx.Response(200, json=[])
            return answer

        http.post(f"{HA}/api/services/homeassistant/turn_on").mock(side_effect=turn("on"))
        http.post(f"{HA}/api/services/homeassistant/turn_off").mock(side_effect=turn("off"))
        yield world


def cards(user=PARENT):
    plugin = BabyphonPlugin()
    return sanitize_cards(plugin, asyncio.run(plugin.today_cards(user, None)))


def test_manifest_is_valid_and_matches_the_code():
    manifest = json.loads((ROOT / "familienhub-plugin.json").read_text("utf-8"))
    validate_manifest(manifest)
    plugin = BabyphonPlugin()
    assert manifest["id"] == plugin.id and manifest["version"] == plugin.version
    assert [(s["key"], s["required"], s["type"] == "password") for s in manifest["settings"]] == \
        [(s.key, s.required, s.secret) for s in plugin.settings]
    entry = json.loads((ROOT / "store-entry.json").read_text("utf-8"))
    assert entry["id"] == plugin.id and entry["version"] == plugin.version and entry["sha"] == "TBD"
    assert entry["min_hub_version"] == manifest["min_hub_version"]


def test_off_is_a_small_card_with_a_switch(ha, monkeypatch):
    monkeypatch.setenv("BABYPHON_STREAM_URL", STREAM)
    card, = cards()
    assert card["title"] == "Babyphon" and [line["text"] for line in card["lines"]] == ["Aus"]
    assert card["switch"] == {"on": False, "confirm_off": "Babyphon wirklich ausschalten?"}
    assert card["refresh"] == 10 and "live" not in card and "wide" not in card


def test_on_shows_the_camera_wide(ha, monkeypatch):
    monkeypatch.setenv("BABYPHON_STREAM_URL", STREAM)
    ha.state = "on"
    card, = cards(SimpleNamespace(id=1, is_admin=True, role="admin", language="en"))
    assert card["title"] == "Baby monitor" and card["lines"] == []
    assert card["switch"]["on"] is True and card["live"] is True and card["wide"] is True


def test_on_without_a_camera_says_so_in_words(ha):
    ha.state = "on"
    card, = cards()
    assert [line["text"] for line in card["lines"]] == ["An"] and "live" not in card


@pytest.mark.parametrize("role", ["child", "guest", None])
def test_only_grown_ups_see_switch_or_watch(ha, role, monkeypatch):
    monkeypatch.setenv("BABYPHON_STREAM_URL", STREAM)
    ha.state = "on"
    user, plugin = SimpleNamespace(id=9, is_admin=False, role=role, language="de"), BabyphonPlugin()
    assert cards(user) == []
    assert asyncio.run(plugin.card_live(user, "babyphon")) is None
    assert asyncio.run(plugin.card_switch(user, "babyphon", False, None))["ok"] is False
    assert ha.state == "on"


def test_switching_believes_the_state_not_the_answer(ha):
    plugin = BabyphonPlugin()
    assert asyncio.run(plugin.card_switch(PARENT, "babyphon", True, None)) == {"ok": True}
    assert ha.state == "on"
    ha.stuck = True  # Home Assistant says 200, but nothing moves
    assert asyncio.run(plugin.card_switch(PARENT, "babyphon", False, None)) == \
        {"ok": False, "message": "Home Assistant hat nicht geschaltet"}


def test_home_assistant_down_or_unknown_state(ha):
    ha.http.get(f"{HA}/api/states/{SWITCH}").mock(side_effect=httpx.ConnectError("boom ha-token"))
    card, = cards()
    assert card["lines"][0]["text"] == "Home Assistant antwortet nicht" and "switch" not in card
    ha.http.get(f"{HA}/api/states/{SWITCH}").mock(return_value=httpx.Response(200, json={"state": "unavailable"}))
    card, = cards()
    assert card["lines"][0]["text"] == "Zustand unbekannt" and "switch" not in card


def test_where_the_picture_comes_from(ha, monkeypatch):
    plugin = BabyphonPlugin()
    assert asyncio.run(plugin.card_live(PARENT, "babyphon")) is None
    monkeypatch.setenv("BABYPHON_CAMERA", "camera.nursery")
    live = asyncio.run(plugin.card_live(PARENT, "babyphon"))
    assert live.url == f"{HA}/api/camera_proxy_stream/camera.nursery" and live.headers["Authorization"] == "Bearer ha-token"
    monkeypatch.setenv("BABYPHON_CAMERA", "camera.x/../../config")
    assert asyncio.run(plugin.card_live(PARENT, "babyphon")) is None
    monkeypatch.setenv("BABYPHON_STREAM_URL", STREAM)
    live = asyncio.run(plugin.card_live(PARENT, "babyphon"))
    assert live.url == STREAM and live.headers == {}  # the Home Assistant token never goes to another server
    monkeypatch.setenv("BABYPHON_STREAM_USER", "cam")
    monkeypatch.setenv("BABYPHON_STREAM_PASSWORD", "p:w")
    live = asyncio.run(plugin.card_live(PARENT, "babyphon"))
    assert base64.b64decode(live.headers["Authorization"].removeprefix("Basic ")) == b"cam:p:w"


def test_sound_route_only_while_on_and_only_for_grown_ups(ha, monkeypatch):
    who = {"user": PARENT}
    app = FastAPI()
    app.include_router(BabyphonPlugin().routers()[0])
    app.dependency_overrides[get_current_user] = lambda: who["user"]
    closed = []
    app.dependency_overrides[get_db] = lambda: SimpleNamespace(close=lambda: closed.append(1))
    ha.http.route(host="testserver").pass_through()
    client = TestClient(app)
    path = "/api/plugins/babyphon/sound"
    assert client.get(path).status_code == 404  # no address
    monkeypatch.setenv("BABYPHON_SOUND_URL", SOUND)
    monkeypatch.setenv("BABYPHON_STREAM_USER", "cam")
    assert client.get(path).status_code == 404  # switched off
    ha.state = "on"
    # a real server, because a mocked answer cannot be passed on piece by piece
    seen = []

    class Camera(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers["Authorization"])
            self.send_response(200)
            self.send_header("Content-Type", "audio/aac")
            self.end_headers()
            self.wfile.write(b"\xff\xf1abc")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Camera)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ha.http.route(host="127.0.0.1").pass_through()
    monkeypatch.setenv("BABYPHON_SOUND_URL", f"http://127.0.0.1:{server.server_port}/sound")
    r = client.get(path)
    server.shutdown()
    assert r.status_code == 200 and r.content == b"\xff\xf1abc" and r.headers["content-type"] == "audio/aac" and closed
    assert seen[0].startswith("Basic ")
    monkeypatch.setenv("BABYPHON_SOUND_URL", SOUND)
    ha.http.get(SOUND).mock(return_value=httpx.Response(200, headers={"content-type": "text/html"}))
    assert client.get(path).status_code == 502
    ha.http.get(SOUND).mock(side_effect=httpx.ConnectError("boom http://go2rtc.test"))
    r = client.get(path)
    assert r.status_code == 502 and "go2rtc" not in r.text
    who["user"] = SimpleNamespace(id=3, is_admin=False, role="child", language="de")
    assert client.get(path).status_code == 404


def test_needs_the_hubs_connection_to_home_assistant(ha, monkeypatch):
    from app.config import settings

    assert BabyphonPlugin().is_configured()
    monkeypatch.setattr(settings, "homeassistant_token", None)
    monkeypatch.delenv("HOMEASSISTANT_TOKEN", raising=False)
    plugin = BabyphonPlugin()
    assert not plugin.is_configured() and "Home Assistant" in plugin.missing_settings()[0]


@pytest.mark.parametrize("state,values,stream,ok,part", [
    ("on", {}, None, True, "no picture"),
    ("on", {"BABYPHON_SWITCH": "light.kitchen"}, None, False, "must look like"),
    ("off", {"BABYPHON_STREAM_URL": STREAM}, None, True, "Switch the baby monitor on"),
    ("on", {"BABYPHON_STREAM_URL": STREAM}, httpx.Response(200, headers=MJPEG), True, "live picture runs"),
    ("on", {"BABYPHON_STREAM_URL": STREAM}, httpx.Response(200, headers={"content-type": "text/html"}), False, "no motion JPEG"),
    ("on", {"BABYPHON_STREAM_URL": STREAM}, httpx.Response(401), False, "user name or password"),
    ("on", {"BABYPHON_STREAM_URL": "ftp://x"}, None, False, "http://"),
    ("on", {"BABYPHON_SOUND_URL": SOUND}, None, False, "sends no AAC"),
    ("on", {"BABYPHON_CAMERA": "camera.nursery"}, None, False, "does not know camera.nursery"),
])
def test_connection_test(ha, state, values, stream, ok, part):
    ha.state = state
    ha.http.get(f"{HA}/api/states/camera.nursery").mock(return_value=httpx.Response(404))
    ha.http.get(SOUND).mock(return_value=httpx.Response(200, headers={"content-type": "audio/mpeg"}))
    if stream is not None:
        ha.http.get(STREAM).mock(return_value=stream)
    result = asyncio.run(BabyphonPlugin().test_settings({"BABYPHON_SWITCH": SWITCH, **values}))
    assert result["ok"] is ok and part in result["message"], result
