"""Which doors are open when. All dates are Europe/Berlin, whatever the server's own time zone is.

* Dec 1 .. Dec 31: the calendar is **open**. Door N opens on Dec N; doors 1..24 stay open for catching up. From Dec 24
  on, all 24 doors are open.
* Jan 1 .. Jan 6: still open (last chance to catch up), all doors available, no new door.
* Nov 1 .. Nov 30: **before** the calendar starts (countdown).
* Jan 7 .. Oct 31: **closed** (see you next year).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Optional
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Berlin")
DOORS = 24
LAST_CATCH_UP = (1, 6)  # month, day: the last day on which doors can still be opened


def now() -> dt.datetime:
    """The current Berlin time (tests replace this function)."""
    return dt.datetime.now(TZ)


@dataclass(frozen=True)
class Status:
    phase: str  # "before" | "open" | "closed"
    year: int  # the advent year (the year of the December)
    unlocked: int  # number of doors that can be opened (0 unless open)
    today: int  # the door of today, 0 outside Dec 1..24
    days_until: Optional[int]  # days until Dec 1 (before/closed), else None
    date: dt.date


def status(moment: Optional[dt.datetime] = None) -> Status:
    moment = moment or now()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=TZ)
    day = moment.astimezone(TZ).date()
    if day.month == 12:
        return Status("open", day.year, min(day.day, DOORS), day.day if day.day <= DOORS else 0, None, day)
    if day.month == LAST_CATCH_UP[0] and day.day <= LAST_CATCH_UP[1]:
        return Status("open", day.year - 1, DOORS, 0, None, day)
    until = (dt.date(day.year, 12, 1) - day).days
    return Status("before" if day.month == 11 else "closed", day.year, 0, 0, until, day)


def is_notification_day(st: Status) -> bool:
    """The daily push goes out on Dec 1..24 only."""
    return st.phase == "open" and st.today > 0
