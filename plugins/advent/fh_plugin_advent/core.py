"""The calendar logic: riddles, doors, answers, rewards and the admin edits. No web framework in here.

Rules that matter:

* The correct answer is checked **only** here. ``door()`` hands out the question and the options of a door that is
  open; the right option is revealed only after the person has solved that door.
* Progress is per person and per advent year (``store``). ``attempts`` counts every guess, the right one included.
* Admin texts (riddles, rewards) are stored in ``overrides.json`` and win over the shipped ``riddles.json``.
"""

from __future__ import annotations

import json
import random
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import store, timing

OPTIONS = 4
MAX_QUESTION, MAX_OPTION, MAX_NOTE, MAX_REWARD = 600, 100, 400, 500
RIDDLES_FILE = Path(__file__).with_name("riddles.json")


class NotFound(Exception):
    """No such door."""


class Locked(Exception):
    """The door exists but cannot be opened (yet)."""


# --- texts -----------------------------------------------------------------------------------------------------

def clean(value: Any, limit: int, multiline: bool = False) -> str:
    """Trimmed text of at most ``limit`` characters without control characters."""
    if not isinstance(value, str):
        return ""
    keep = "\n" if multiline else ""
    text = "".join(c for c in value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
                   if c >= " " and c != "\x7f" or c in keep)
    if multiline:
        text = "\n".join(" ".join(line.split()) for line in text.split("\n")).strip()
    else:
        text = " ".join(text.replace("\n", " ").split())
    return text[:limit].rstrip()


# --- riddles ---------------------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def default_riddles() -> Dict[int, Dict[str, Any]]:
    rows = json.loads(RIDDLES_FILE.read_text(encoding="utf-8"))
    return {int(r["day"]): {"question": r["question"], "options": list(r["options"]), "answer": r["answer"],
                            "note": r.get("note", "")} for r in rows}


def _valid(rec: Any) -> Optional[Dict[str, Any]]:
    """A riddle record as stored by an admin, or None if it is not usable."""
    if not isinstance(rec, dict) or not isinstance(rec.get("options"), list):
        return None
    options = [clean(o, MAX_OPTION) for o in rec["options"]]
    question, answer = clean(rec.get("question"), MAX_QUESTION), clean(rec.get("answer"), MAX_OPTION)
    if (len(options) != OPTIONS or not all(options) or len({o.lower() for o in options}) != OPTIONS
            or not question or answer not in options):
        return None
    return {"question": question, "options": options, "answer": answer, "note": clean(rec.get("note"), MAX_NOTE)}


def riddle(day: int, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    overrides = overrides if overrides is not None else store.read_overrides()
    return _valid(overrides["riddles"].get(str(day))) or dict(default_riddles()[day])


def reward(user_id: int, day: int, overrides: Optional[Dict[str, Any]] = None) -> str:
    """The text a person sees after solving: their own, else the one for everybody, else nothing."""
    overrides = overrides if overrides is not None else store.read_overrides()
    mine = overrides["user_rewards"].get(str(int(user_id)))
    text = mine.get(str(day)) if isinstance(mine, dict) else None
    if not isinstance(text, str) or not text.strip():
        text = overrides["rewards"].get(str(day))
    return clean(text, MAX_REWARD, multiline=True)


def shuffled(user_id: int, year: int, day: int, options: List[str]) -> List[Dict[str, Any]]:
    """The options in a fixed order that differs per person (siblings cannot copy "the second one")."""
    order = list(range(len(options)))
    random.Random(f"advent:{user_id}:{year}:{day}").shuffle(order)
    return [{"i": i, "t": options[i]} for i in order]


# --- doors -----------------------------------------------------------------------------------------------------

def _check(day: Any, st: timing.Status) -> int:
    if isinstance(day, bool) or not isinstance(day, int) or not 1 <= day <= timing.DOORS:
        raise NotFound
    if st.phase != "open" or day > st.unlocked:
        raise Locked
    return day


def _solved(rec: Any) -> bool:
    return isinstance(rec, dict) and bool(rec.get("solved_at"))


def calendar(user_id: int, st: timing.Status) -> Dict[str, Any]:
    """Everything the calendar grid needs. No questions, no answers."""
    days = store.read_progress(user_id, st.year)["days"]
    doors = []
    for n in range(1, timing.DOORS + 1):
        rec = days.get(str(n)) if isinstance(days.get(str(n)), dict) else {}
        state = "solved" if _solved(rec) else "open" if n <= st.unlocked else "locked"
        doors.append({"day": n, "state": state, "attempts": int(rec.get("attempts") or 0)})
    return {"phase": st.phase, "year": st.year, "today": st.today, "unlocked": st.unlocked,
            "days_until": st.days_until, "date": st.date.isoformat(), "doors": doors,
            "solved": sum(d["state"] == "solved" for d in doors)}


def _solved_view(user_id: int, day: int, r: Dict[str, Any], rec: Dict[str, Any], overrides: Dict[str, Any]) -> Dict[str, Any]:
    return {"solved": True, "attempts": int(rec.get("attempts") or 0), "solved_at": rec.get("solved_at"),
            "answer_index": r["options"].index(r["answer"]), "answer": r["answer"], "note": r["note"],
            "reward": reward(user_id, day, overrides)}


def door(user_id: int, st: timing.Status, day: int) -> Dict[str, Any]:
    """Opens a door for reading: the riddle, and for a solved door also what it revealed."""
    _check(day, st)
    overrides = store.read_overrides()
    r = riddle(day, overrides)
    rec = store.read_progress(user_id, st.year)["days"].get(str(day))
    rec = rec if isinstance(rec, dict) else {}
    out = {"day": day, "question": r["question"], "options": shuffled(user_id, st.year, day, r["options"]),
           "solved": False, "attempts": int(rec.get("attempts") or 0)}
    if _solved(rec):
        out.update(_solved_view(user_id, day, r, rec, overrides))
    return out


def answer(user_id: int, st: timing.Status, day: int, option: Any) -> Dict[str, Any]:
    """Checks a guess (``option`` = the ``i`` of the chosen option) and counts the attempt."""
    _check(day, st)
    if isinstance(option, bool) or not isinstance(option, int) or not 0 <= option < OPTIONS:
        raise NotFound
    with store.lock():
        overrides = store.read_overrides()
        r = riddle(day, overrides)
        progress = store.read_progress(user_id, st.year)
        rec = progress["days"].get(str(day))
        rec = rec if isinstance(rec, dict) else {}
        if _solved(rec):  # solved before: nothing is counted
            return {"correct": True, "already": True, **_solved_view(user_id, day, r, rec, overrides)}
        rec["attempts"] = int(rec.get("attempts") or 0) + 1
        correct = r["options"][option] == r["answer"]
        if correct:
            rec["solved_at"] = timing.now().isoformat(timespec="seconds")
        progress["days"][str(day)] = rec
        store.write_progress(user_id, st.year, progress)
    if not correct:
        return {"correct": False, "attempts": rec["attempts"]}
    return {"correct": True, "already": False, **_solved_view(user_id, day, r, rec, overrides)}


# --- daily notification bookkeeping ----------------------------------------------------------------------------

def claim_notification(user_id: int, st: timing.Status) -> bool:
    """Marks today's push for this person as sent. False when it was sent before or the door is solved already.
    Marking comes first, so a crash between marking and sending loses one push rather than sending two."""
    with store.lock():
        progress = store.read_progress(user_id, st.year)
        rec = progress["days"].get(str(st.today))
        rec = rec if isinstance(rec, dict) else {}
        if _solved(rec) or rec.get("notified_at"):
            return False
        rec["notified_at"] = timing.now().isoformat(timespec="seconds")
        progress["days"][str(st.today)] = rec
        store.write_progress(user_id, st.year, progress)
        return True


def release_notification(user_id: int, st: timing.Status) -> None:
    """Takes the mark back (the push could not be sent, the next run tries again)."""
    with store.lock():
        progress = store.read_progress(user_id, st.year)
        rec = progress["days"].get(str(st.today))
        if isinstance(rec, dict) and rec.pop("notified_at", None) is not None:
            if not rec:
                progress["days"].pop(str(st.today), None)
            store.write_progress(user_id, st.year, progress)


# --- admin -----------------------------------------------------------------------------------------------------

def admin_overview(people: List[Dict[str, Any]]) -> Dict[str, Any]:
    overrides = store.read_overrides()
    days = []
    for n in range(1, timing.DOORS + 1):
        r = riddle(n, overrides)
        mine = {uid: t for uid, t in ((u, clean(v.get(str(n)), MAX_REWARD, multiline=True))
                                      for u, v in overrides["user_rewards"].items() if isinstance(v, dict)) if t}
        days.append({"day": n, "question": r["question"], "options": r["options"],
                     "answer_index": r["options"].index(r["answer"]), "note": r["note"],
                     "reward": clean(overrides["rewards"].get(str(n)), MAX_REWARD, multiline=True),
                     "user_rewards": mine, "customized": _valid(overrides["riddles"].get(str(n))) is not None})
    return {"days": days, "people": people}


def _day(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= timing.DOORS:
        raise ValueError("day")
    return value


def admin_apply(op: Any) -> Dict[str, Any]:
    """One admin edit: ``riddle`` (replace a riddle), ``reset`` (back to the shipped riddle) or ``reward``
    (text after solving, for everybody or for one person ``user_id``; empty text removes it)."""
    if not isinstance(op, dict):
        raise ValueError("op")
    kind, day = op.get("op"), _day(op.get("day"))
    with store.lock():
        data = store.read_overrides()
        if kind == "riddle":
            options = op.get("options")
            index = op.get("answer_index")
            if not isinstance(options, list) or isinstance(index, bool) or not isinstance(index, int) \
                    or not 0 <= index < len(options):
                raise ValueError("riddle")
            cleaned = [clean(o, MAX_OPTION) for o in options]
            rec = _valid({"question": op.get("question"), "options": cleaned, "answer": cleaned[index],
                          "note": op.get("note")})
            if rec is None:
                raise ValueError("riddle")
            data["riddles"][str(day)] = rec
        elif kind == "reset":
            data["riddles"].pop(str(day), None)
        elif kind == "reward":
            text = clean(op.get("text"), MAX_REWARD, multiline=True)
            uid = op.get("user_id")
            if uid is None:
                target = data["rewards"]
            else:
                if isinstance(uid, bool) or not isinstance(uid, int) or uid < 1:
                    raise ValueError("user")
                target = data["user_rewards"].setdefault(str(uid), {})
            if text:
                target[str(day)] = text
            else:
                target.pop(str(day), None)
            data["user_rewards"] = {u: v for u, v in data["user_rewards"].items() if v}
        else:
            raise ValueError("op")
        store.write_overrides(data)
    return {"ok": True}


def solved_count(user_id: int, st: timing.Status) -> int:
    days = store.read_progress(user_id, st.year)["days"]
    return sum(1 for n in range(1, st.unlocked + 1) if _solved(days.get(str(n))))


def is_solved(user_id: int, st: timing.Status, day: int) -> bool:
    return _solved(store.read_progress(user_id, st.year)["days"].get(str(day)))


