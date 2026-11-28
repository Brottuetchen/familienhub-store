"""Advent calendar ("Adventskalender"): one riddle per door, 24 doors, every person has their own progress.

What it does:

- A **plugin page** with the 24-door grid (``pages``). Door N opens on Dec N (Europe/Berlin), missed doors can be
  caught up until Jan 6. The page is one HTML file; a plugin page can only issue GET requests below its signed link, so
  the page talks to ``page()`` through paths (``api/state``, ``api/door/5``, ``api/answer/5/2`` ...). The right answer
  is checked here and never sent before the door is solved.
- **Admins** edit riddles and reward texts ("Überraschung", for everybody or per person) on the same page. Edits arrive
  as small base64url pieces in the path (paths are limited to 300 characters), the admin role is checked on every call.
- A **scheduled job** (every 10 minutes) sends the daily push "Türchen N ist offen" on Dec 1..24 from the configured hour
  to everybody who has not solved that door. What was sent is remembered per person in the plugin's data folder.
- A **Today card** with the status of today's door.
- The same logic is available as authenticated REST endpoints below ``/api/plugins/advent`` (state, door, answer, admin).

State lives in files below ``<DATA_DIR>/plugin-data/advent/`` (see ``store``), not in the database.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.logging_config import get_logger
from app.core.security import get_current_admin_user, get_current_user
from app.plugins import Page, Plugin, Setting, get_setting

try:  # the personal-settings helpers and notify() came with plugin pages in the same hub release
    from app.plugins.api import get_personal_setting, notify
except ImportError:  # pragma: no cover - only on hubs without personal settings
    get_personal_setting = notify = None

from . import core, timing

logger = get_logger("plugin.advent")

PLUGIN_ID = "advent"
PAGE_ID = "calendar"
NEEDS_HUB = "a Familienhub with personal plugin settings, plugin pages and Today cards"
COMPATIBLE = (get_personal_setting is not None and hasattr(Plugin, "page") and hasattr(Plugin, "personal_settings")
              and hasattr(Plugin, "today_cards"))
DEFAULT_HOUR = 7
LATEST_HOUR = 22  # a push is not sent after this hour (unless the admin asked for a later one)
OFF = ("false", "0", "no", "off")

DAY_RE = re.compile(r"^\d{1,2}$")
OPEN_RE = re.compile(r"^open/\d{1,2}/?$")
TOKEN_RE = re.compile(r"^[a-z0-9]{8,24}$")
PIECE_RE = re.compile(r"^[A-Za-z0-9_-]{1,200}$")
MAX_PIECES, STAGE_SECONDS, MAX_STAGED = 40, 120, 40

router = APIRouter(prefix=f"/api/plugins/{PLUGIN_ID}", tags=[PLUGIN_ID])
_staged: Dict[Tuple[int, str], Dict[str, Any]] = {}


# --- helpers ---------------------------------------------------------------------------------------------------

def is_admin(user: Any) -> bool:
    """Admins as the hub defines them (``get_current_admin_user``): the ``is_admin`` flag or the admin role."""
    return bool(getattr(user, "is_admin", False) or getattr(user, "role", None) == "admin")


def language(user: Any) -> str:
    lang = str(getattr(user, "language", "") or "")[:2].lower()
    return lang if lang in ("de", "en") else "de"


def route_for(day: int) -> str:
    return f"/plugin-page/{PLUGIN_ID}/{PAGE_ID}?path=open/{int(day)}"


def notify_enabled() -> bool:
    return str(get_setting("ADVENT_NOTIFY_ENABLED", "true")).strip().lower() not in OFF


def notify_hour() -> int:
    try:
        return min(23, max(0, int(float(str(get_setting("ADVENT_NOTIFY_HOUR", DEFAULT_HOUR)).strip()))))
    except ValueError:
        return DEFAULT_HOUR


def wants_push(user_id: int, db=None) -> bool:
    """The person's own switch (default: on)."""
    if get_personal_setting is None:
        return True
    value = get_personal_setting(user_id, "ADVENT_NOTIFY", plugin_id=PLUGIN_ID, db=db)
    return str(value if value is not None else "true").strip().lower() not in OFF


def list_people() -> List[Dict[str, Any]]:
    """Active people for the admin's per-person texts."""
    try:
        from app.core.database import SessionLocal
        from app.models.user import User

        with SessionLocal() as db:
            rows = db.query(User).filter(User.is_active == True).order_by(User.id).all()  # noqa: E712
            return [{"id": u.id, "name": (u.display_name or u.full_name or u.username or f"#{u.id}")[:40]} for u in rows]
    except Exception as exc:  # noqa: BLE001 - the page still works without the list
        logger.warning("Advent: could not list people: %s", type(exc).__name__)
        return []


def state_for(user: Any) -> Dict[str, Any]:
    out = core.calendar(user.id, timing.status())
    out["admin"] = is_admin(user)
    return out


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, core.Locked):
        return HTTPException(403, "This door is not open yet")
    if isinstance(exc, core.NotFound):
        return HTTPException(404, "No such door")
    return HTTPException(422, "Invalid input")


# --- REST endpoints (logged-in app or API clients) -------------------------------------------------------------

class AnswerBody(BaseModel):
    option: int


@router.get("/state")
async def state(user=Depends(get_current_user)):
    return state_for(user)


@router.get("/door/{day}")
async def get_door(day: int, user=Depends(get_current_user)):
    try:
        return core.door(user.id, timing.status(), day)
    except (core.Locked, core.NotFound) as exc:
        raise _http(exc) from None


@router.post("/answer/{day}")
async def post_answer(day: int, body: AnswerBody, user=Depends(get_current_user)):
    try:
        return core.answer(user.id, timing.status(), day, body.option)
    except (core.Locked, core.NotFound) as exc:
        raise _http(exc) from None


@router.get("/admin/data")
async def admin_data(_=Depends(get_current_admin_user)):
    return core.admin_overview(list_people())


@router.post("/admin/edit")
async def admin_edit(op: Dict[str, Any], _=Depends(get_current_admin_user)):
    try:
        return core.admin_apply(op)
    except ValueError as exc:
        raise _http(exc) from None


# --- the page --------------------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _html() -> str:
    return Path(__file__).with_name("page.html").read_text(encoding="utf-8")


def _json(data: Any) -> Tuple[str, bytes]:
    return "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")


def _error(status: int, key: str) -> Tuple[str, bytes]:
    return _json({"error": key, "status": status})


def _stage(user_id: int, token: str, index: int, total: int, piece: str) -> Optional[str]:
    """Collects the pieces of one admin edit; returns the whole text when the last piece arrived."""
    now = time.monotonic()
    for key in [k for k, v in _staged.items() if now - v["t"] > STAGE_SECONDS]:
        del _staged[key]
    key = (user_id, token)
    if key not in _staged and len(_staged) >= MAX_STAGED:
        return None
    entry = _staged.setdefault(key, {"n": total, "parts": {}, "t": now})
    if entry["n"] != total:
        del _staged[key]
        return None
    entry["parts"][index] = piece
    if len(entry["parts"]) < total:
        return ""
    del _staged[key]
    return "".join(entry["parts"][i] for i in range(total))


def _admin_save(user: Any, rest: str) -> Tuple[str, bytes]:
    parts = rest.split("/")
    if len(parts) != 4 or not TOKEN_RE.match(parts[0]) or not DAY_RE.match(parts[1]) or not DAY_RE.match(parts[2]) \
            or not PIECE_RE.match(parts[3]):
        return _error(400, "bad_request")
    index, total = int(parts[1]), int(parts[2])
    if not 1 <= total <= MAX_PIECES or index >= total:
        return _error(400, "bad_request")
    whole = _stage(user.id, parts[0], index, total, parts[3])
    if whole is None:
        return _error(400, "bad_request")
    if whole == "":
        return _json({"ok": True, "done": False})
    try:
        op = json.loads(base64.urlsafe_b64decode(whole + "=" * (-len(whole) % 4)).decode("utf-8"))
        return _json({**core.admin_apply(op), "done": True})
    except (ValueError, binascii.Error):  # json errors, bad base64 and invalid edits are all ValueErrors
        return _error(400, "invalid")


def _api(user: Any, rest: str) -> Optional[Tuple[str, bytes]]:
    parts = rest.split("/")
    if parts == ["state"]:
        return _json(state_for(user))
    if len(parts) == 2 and parts[0] == "door" and DAY_RE.match(parts[1]):
        try:
            return _json(core.door(user.id, timing.status(), int(parts[1])))
        except core.Locked:
            return _error(404, "locked")
        except core.NotFound:
            return _error(404, "not_found")
    if len(parts) == 3 and parts[0] == "answer" and DAY_RE.match(parts[1]) and DAY_RE.match(parts[2]):
        try:
            return _json(core.answer(user.id, timing.status(), int(parts[1]), int(parts[2])))
        except core.Locked:
            return _error(404, "locked")
        except core.NotFound:
            return _error(404, "not_found")
    if parts[0] == "admin":
        if not is_admin(user):
            return None  # a person without the admin role gets "not found"
        if parts == ["admin", "data"]:
            return _json(core.admin_overview(list_people()))
        if len(parts) == 6 and parts[1] == "save":
            return _admin_save(user, "/".join(parts[2:]))
    return None


# --- Today card and notifications ------------------------------------------------------------------------------

def _door_text(lang: str, day: int) -> str:
    return f"Door {day}" if lang == "en" else f"Türchen {day}"


def card_for(user: Any, st: timing.Status) -> Optional[Dict[str, Any]]:
    """The "Today" card: how today's door stands and how many of the open doors are solved. Only while the calendar is open."""
    if st.phase != "open":
        return None
    lang = language(user)
    solved = core.solved_count(user.id, st)
    lines: List[Dict[str, Any]] = []
    if st.today:
        done = core.is_solved(user.id, st, st.today)
        if lang == "en":
            lines.append({"text": f"{_door_text(lang, st.today)} is open", "secondary": "Solved 🎁" if done else "Not solved yet"})
        else:
            lines.append({"text": f"{_door_text(lang, st.today)} ist offen", "secondary": "Gelöst 🎁" if done else "Noch nicht gelöst"})
    elif lang == "en":
        lines.append({"text": "Last chance to catch up", "secondary": "Until 6 January"})
    else:
        lines.append({"text": "Letzte Chance zum Nachholen", "secondary": "Bis zum 6. Januar"})
    lines.append({"text": (f"{solved} of {st.unlocked} doors solved" if lang == "en"
                           else f"{solved} von {st.unlocked} Türchen gelöst")})
    return {"id": "today", "title": "Advent calendar" if lang == "en" else "Adventskalender", "icon": "celebration",
            "badge": f"{solved}/{st.unlocked}", "lines": lines}


def _push_text(lang: str, day: int) -> Tuple[str, str]:
    if lang == "en":
        return f"Door {day} is open 🎄", "Which riddle is hiding behind it today? Tap to solve it."
    return f"Türchen {day} ist offen 🎄", "Welches Rätsel steckt heute dahinter? Tippe, um es zu lösen."


async def send_daily(db, moment=None) -> Dict[str, Any]:
    """The push of the day for everybody who has not solved today's door and was not told yet. Safe to call as often as
    you like: a person is marked before the push goes out, so nobody gets two."""
    st = timing.status(moment)
    now = moment or timing.now()
    hour = notify_hour()
    if notify is None or not notify_enabled() or not timing.is_notification_day(st):
        return {"sent": 0}
    if now.hour < hour or (now.hour >= LATEST_HOUR and hour < LATEST_HOUR):
        return {"sent": 0}
    from app.models.user import User

    claimed: Dict[str, List[int]] = {"de": [], "en": []}
    for u in db.query(User).filter(User.is_active == True).order_by(User.id).all():  # noqa: E712
        if wants_push(u.id, db) and core.claim_notification(u.id, st):
            claimed[language(u)].append(u.id)
    sent = 0
    for lang, ids in claimed.items():
        if not ids:
            continue
        title, body = _push_text(lang, st.today)
        result = await notify(PLUGIN_ID, user_ids=ids, title=title, body=body, data={"route": route_for(st.today)})
        if result.get("sent") or result.get("reason") in ("no_recipients", "invalid"):
            sent += len(ids)
        else:  # rate limited, plugin switched off, error: take the marks back, the next run tries again
            for uid in ids:
                core.release_notification(uid, st)
    return {"sent": sent}


# --- the plugin ------------------------------------------------------------------------------------------------

class AdventPlugin(Plugin):
    def __init__(self) -> None:
        super().__init__(
            id=PLUGIN_ID, name="Advent calendar", version="1.0.0",
            description="An advent calendar with a riddle behind every door, a daily push and surprises set by the admin.",
            capabilities=frozenset(),
            settings=(
                Setting("ADVENT_NOTIFY_ENABLED", "Daily notification", required=False, type="bool", default="true"),
                Setting("ADVENT_NOTIFY_HOUR", "Notification hour", required=False, type="number", default="7"),
            ),
            personal_settings=(
                Setting("ADVENT_NOTIFY", "Daily reminder", required=False, type="bool", default="true"),
            ),
            pages=(Page(PAGE_ID, {"de": "Adventskalender", "en": "Advent calendar"}, "celebration"),),
        )
        self.schedule_minutes = 10

    def routers(self):
        return [router]

    def is_configured(self) -> bool:
        # Nothing is required from the admin; the calendar works out of the box.
        return COMPATIBLE

    def is_set_up(self) -> bool:
        return any(get_setting(s.key) not in (None, "") for s in self.settings)

    async def scheduled(self, db) -> None:
        await send_daily(db)

    async def today_cards(self, user, db) -> List[Dict[str, Any]]:
        card = card_for(user, timing.status())
        return [card] if card else []

    async def page(self, user, page_id: str, path: str):
        if page_id != PAGE_ID:
            return None
        if path in ("", "index.html") or OPEN_RE.match(path):
            return "text/html; charset=utf-8", _html().replace("__LANG__", language(user)).encode("utf-8")
        if path.startswith("api/"):
            return _api(user, path[4:].rstrip("/"))
        return None
