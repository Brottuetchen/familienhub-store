"""Familienhub plugin: a baby monitor card on "Today", through Home Assistant.

- The card has a switch. It moves one helper or switch in Home Assistant (``input_boolean.babyphon``); what happens
  then (sound, notifications, camera privacy) stays in your automations there.
- While it is on, the card shows the camera live across the whole width.
- ``GET /api/plugins/babyphon/sound`` passes the sound on (AAC, ``BABYPHON_SOUND_URL``) for an app of your own, such as
  a display in the kitchen. The Familienhub app itself stays silent.

Only grown-ups (partner, admin) see the card: the camera stands in a bedroom. The hub's own Home Assistant connection
is used, its address and token are not entered again. The app gets neither addresses nor passwords.
"""

from __future__ import annotations

import base64
import logging
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.plugins import Plugin, Setting, get_setting

try:
    from app.plugins import Live  # hubs after 1.1.1: cards with a switch and a moving picture

    COMPATIBLE = True
except ImportError:  # pragma: no cover - older hub: see is_configured()
    Live = None
    COMPATIBLE = False

logger = logging.getLogger("familienhub.plugin.babyphon")

PLUGIN_ID = "babyphon"
CARD_ID = "babyphon"
NEEDS_HUB = "a Familienhub newer than 1.1.1 (cards with a switch and a moving picture)"
REFRESH_SECONDS = 10
TIMEOUT = 3.0
STREAM_TEST_TIMEOUT = 6.5  # a camera that sleeps needs a few seconds for its first picture
SWITCH_RE = re.compile(r"^(input_boolean|switch)\.[a-z0-9_]+$")
CAMERA_RE = re.compile(r"^camera\.[a-z0-9_]+$")
SOUND_TYPES = ("audio/aac", "audio/aacp", "audio/x-aac")
SOUND_SECONDS = 30 * 60  # then the app connects again, which checks its login again

router = APIRouter(prefix=f"/api/plugins/{PLUGIN_ID}", tags=[PLUGIN_ID])

TEXTS = {
    "de": {"title": "Babyphon", "on": "An", "off": "Aus", "confirm_off": "Babyphon wirklich ausschalten?",
           "down": "Home Assistant antwortet nicht", "unknown": "Zustand unbekannt",
           "failed": "Home Assistant hat nicht geschaltet"},
    "en": {"title": "Baby monitor", "on": "On", "off": "Off", "confirm_off": "Really switch the baby monitor off?",
           "down": "Home Assistant does not answer", "unknown": "State unknown",
           "failed": "Home Assistant did not switch"},
}


def _texts(user) -> Dict[str, str]:
    return TEXTS["en" if str(getattr(user, "language", "") or "de").lower().startswith("en") else "de"]


def _grown_up(user) -> bool:
    return bool(getattr(user, "is_admin", False)) or getattr(user, "role", None) in ("partner", "admin")


def _value(key: str) -> str:
    return str(get_setting(key) or "").strip()


def _ha() -> tuple:
    """Address and headers of the hub's own Home Assistant connection."""
    return _value("HOMEASSISTANT_URL").rstrip("/"), {"Authorization": f"Bearer {_value('HOMEASSISTANT_TOKEN')}"}


def _basic(name: str, password: str) -> Dict[str, str]:
    if not name and not password:
        return {}
    return {"Authorization": "Basic " + base64.b64encode(f"{name}:{password}".encode()).decode()}


def _login() -> Dict[str, str]:
    return _basic(_value("BABYPHON_STREAM_USER"), _value("BABYPHON_STREAM_PASSWORD"))


class _Sound(StreamingResponse):
    """Passes the sound on and lets go of the source however the answer ends."""

    def __init__(self, upstream: httpx.Response, client: httpx.AsyncClient, request: Request) -> None:
        self._upstream, self._client, self._request = upstream, client, request
        super().__init__(self._parts(), media_type="audio/aac",
                         headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})

    async def _parts(self):
        started = checked = time.monotonic()
        try:
            async for chunk in self._upstream.aiter_raw():
                yield chunk
                now = time.monotonic()
                if now - checked >= 1:
                    checked = now
                    if now - started > SOUND_SECONDS or await self._request.is_disconnected():
                        return
        except httpx.HTTPError as exc:
            logger.info("Sound ended: %s", type(exc).__name__)

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._upstream.aclose()
            await self._client.aclose()


@router.get("/sound")
async def sound(request: Request, user=Depends(get_current_user), db: Session = Depends(get_db)):
    """The baby monitor's sound while it is on, for grown-ups."""
    url = _value("BABYPHON_SOUND_URL")
    if not url or not _grown_up(user):
        raise HTTPException(404, "Not found")
    try:
        if await _state(_value("BABYPHON_SWITCH")) != "on":
            raise HTTPException(404, "Not found")
    except (httpx.HTTPError, ValueError):
        pass  # Home Assistant is down: rather sound than silence
    db.close()  # the sound runs for half an hour: give the database connection back now
    client = httpx.AsyncClient(timeout=httpx.Timeout(10, read=20), follow_redirects=False)
    try:
        upstream = await client.send(client.build_request("GET", url, headers=_login()), stream=True)
        kind = upstream.headers.get("content-type", "").lower()
        if upstream.status_code != 200 or not kind.startswith(SOUND_TYPES):
            logger.warning("The sound answered %s, %s", upstream.status_code, kind[:40])
            await upstream.aclose()
            raise HTTPException(502, "Sound not available")
        return _Sound(upstream, client, request)
    except BaseException as exc:
        await client.aclose()
        if isinstance(exc, (httpx.HTTPError, httpx.InvalidURL)):  # never the text: it may contain the address
            logger.warning("The sound is not reachable: %s", type(exc).__name__)
            raise HTTPException(502, "Sound not available") from None
        raise


async def _state(entity: str) -> Optional[str]:
    """The state of an entity, None if it does not exist. Raises ``httpx.HTTPError`` when Home Assistant is down."""
    base, headers = _ha()
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        r = await client.get(f"{base}/api/states/{quote(entity)}", headers=headers)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    value = r.json().get("state")
    return value if isinstance(value, str) else None


class BabyphonPlugin(Plugin):
    def __init__(self) -> None:
        super().__init__(
            id=PLUGIN_ID,  # same as "id" in familienhub-plugin.json
            name="Baby monitor",
            version="1.0.0",
            description="Switch the baby monitor in Home Assistant and see its camera live on Today",
            capabilities=frozenset(),
            settings=(
                Setting("BABYPHON_SWITCH", "Switch in Home Assistant"),
                Setting("BABYPHON_STREAM_URL", "Address of the live picture", required=False),
                Setting("BABYPHON_SOUND_URL", "Address of the sound", required=False),
                Setting("BABYPHON_STREAM_USER", "User name for picture and sound", required=False),
                Setting("BABYPHON_STREAM_PASSWORD", "Password for picture and sound", secret=True, required=False),
                Setting("BABYPHON_CAMERA", "Camera in Home Assistant", required=False),
            ),
        )

    def routers(self):
        return [router]

    def _missing(self) -> List[str]:
        if not COMPATIBLE:
            return [f"Needs {NEEDS_HUB}"]
        base, _ = _ha()
        return [] if base and _value("HOMEASSISTANT_TOKEN") else ["The hub has no connection to Home Assistant yet"]

    def is_configured(self) -> bool:
        return not self._missing() and super().is_configured()

    def missing_settings(self) -> List[str]:
        return self._missing() or super().missing_settings()

    async def check(self) -> Optional[Dict[str, Any]]:
        missing = self._missing()
        return {"status": "error", "message": missing[0]} if missing else None

    def _source(self) -> Any:
        """The live picture: the named address, otherwise Home Assistant's own (slow) one."""
        url = _value("BABYPHON_STREAM_URL")
        if url:
            return Live(url, _login())
        camera = _value("BABYPHON_CAMERA")
        if not CAMERA_RE.match(camera):
            return None
        base, headers = _ha()
        return Live(f"{base}/api/camera_proxy_stream/{camera}", headers)

    async def today_cards(self, user, db):
        if not COMPATIBLE or not _grown_up(user):
            return []
        text = _texts(user)
        card: Dict[str, Any] = {"id": CARD_ID, "title": text["title"], "icon": "child_care", "refresh": REFRESH_SECONDS}
        try:
            state = await _state(_value("BABYPHON_SWITCH"))
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Home Assistant did not answer: %s", type(exc).__name__)
            return [{**card, "lines": [text["down"]]}]
        if state not in ("on", "off"):
            return [{**card, "lines": [text["unknown"]]}]
        on = state == "on"
        live = on and self._source() is not None
        card["switch"] = {"on": on, "confirm_off": text["confirm_off"]}
        card.update({"live": True, "wide": True, "lines": []} if live else {"lines": [text[state]]})
        return [card]

    async def card_switch(self, user, card_id, on, db):
        text = _texts(user)
        entity = _value("BABYPHON_SWITCH")
        if card_id != CARD_ID or not _grown_up(user) or not SWITCH_RE.match(entity):
            return {"ok": False, "message": text["failed"]}
        base, headers = _ha()
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(f"{base}/api/services/homeassistant/{'turn_on' if on else 'turn_off'}",
                                      json={"entity_id": entity}, headers=headers)
                r.raise_for_status()
            # Believe the state, not the answer: a baby monitor must not only look switched on
            if await _state(entity) == ("on" if on else "off"):
                logger.info("Baby monitor switched %s by user %s", "on" if on else "off", getattr(user, "id", "?"))
                return {"ok": True}
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Switching failed: %s", type(exc).__name__)
            return {"ok": False, "message": text["down"]}
        return {"ok": False, "message": text["failed"]}

    async def card_live(self, user, card_id):
        return self._source() if card_id == CARD_ID and _grown_up(user) else None

    async def test_settings(self, values):
        """Reads the switch from Home Assistant and opens the live picture, with the values as typed."""
        def fail(message: str, level: str = "error") -> Dict[str, Any]:
            return {"ok": level != "error", "level": level, "message": message}

        missing = self._missing()
        if missing:
            return fail(missing[0])
        entity = str(values.get("BABYPHON_SWITCH") or "").strip()
        if not SWITCH_RE.match(entity):
            return fail("The switch must look like input_boolean.babyphon or switch.babyphon")
        try:
            state = await _state(entity)
        except (httpx.HTTPError, ValueError):
            return fail("Home Assistant does not answer. Check its connection in the hub")
        if state is None:
            return fail(f"Home Assistant does not know {entity}")
        url = str(values.get("BABYPHON_STREAM_URL") or "").strip()
        camera = str(values.get("BABYPHON_CAMERA") or "").strip()
        sound = str(values.get("BABYPHON_SOUND_URL") or "").strip()
        headers = _basic(str(values.get("BABYPHON_STREAM_USER") or "").strip(),
                         str(values.get("BABYPHON_STREAM_PASSWORD") or ""))
        if sound and state == "on":
            problem = await self._problem(sound, headers, "The sound", SOUND_TYPES,
                                          "This address sends no AAC sound. With go2rtc it is /api/stream.aac?src=<name>")
            if problem:
                return fail(problem)
        if not url:
            if not camera:
                return fail("The switch works. Without an address or a camera the card shows no picture", "warn")
            if not CAMERA_RE.match(camera):
                return fail("The camera must look like camera.nursery")
            known = await self._known(camera)
            return fail(f"Home Assistant does not know {camera}") if not known else \
                {"ok": True, "level": "ok", "message": "Switch and camera found"}
        if not url.lower().startswith(("http://", "https://")):
            return fail("The address of the live picture must start with http:// or https://")
        if state == "off":
            return {"ok": True, "level": "info",
                    "message": "Switch found. Switch the baby monitor on to test the picture as well"}
        problem = await self._problem(url, headers, "The live picture", ("multipart/x-mixed-replace",),
                                      "This address sends no motion JPEG. With go2rtc it is /api/stream.mjpeg?src=<name>")
        if problem:
            return fail(problem)
        return {"ok": True, "level": "ok",
                "message": "Switch found, live picture and sound run" if sound else "Switch found, live picture runs"}

    @staticmethod
    async def _problem(url: str, headers: Dict[str, str], what: str, kinds: tuple, wrong: str) -> Optional[str]:
        """Opens a stream for a moment; what is wrong with it, or None."""
        if not url.lower().startswith(("http://", "https://")):
            return f"{what}: the address must start with http:// or https://"
        try:
            async with httpx.AsyncClient(timeout=STREAM_TEST_TIMEOUT, follow_redirects=False) as client:
                async with client.stream("GET", url, headers=headers) as r:
                    status, kind = r.status_code, r.headers.get("content-type", "").lower()
        except (httpx.HTTPError, httpx.InvalidURL):
            return f"{what} is not reachable. Check its address"
        if status in (401, 403):
            return f"{what} refuses user name or password"
        if status != 200:
            return f"{what} answers with error {status}"
        return None if kind.startswith(kinds) else wrong

    @staticmethod
    async def _known(entity: str) -> bool:
        try:
            return await _state(entity) is not None
        except (httpx.HTTPError, ValueError):
            return False
