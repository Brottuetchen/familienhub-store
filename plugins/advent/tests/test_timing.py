"""Berlin dates and which doors are open."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from fh_plugin_advent import timing


def st(y, m, d, h=12):
    return timing.status(dt.datetime(y, m, d, h, tzinfo=timing.TZ))


def test_before_december_counts_down():
    s = st(2026, 11, 28)
    assert (s.phase, s.unlocked, s.today, s.days_until) == ("before", 0, 0, 3)
    assert st(2026, 11, 30, 23).days_until == 1


def test_dec_1_to_24_opens_one_door_a_day():
    for day in range(1, 25):
        s = st(2026, 12, day)
        assert (s.phase, s.unlocked, s.today, s.year) == ("open", day, day, 2026)


def test_after_christmas_everything_stays_open_until_jan_6():
    for month, day in ((12, 25), (12, 31), (1, 1), (1, 6)):
        year = 2026 if month == 12 else 2027
        s = st(year, month, day)
        assert (s.phase, s.unlocked, s.today, s.year) == ("open", 24, 0, 2026)


def test_closed_from_jan_7():
    s = st(2027, 1, 7)
    assert s.phase == "closed" and s.unlocked == 0 and s.today == 0
    assert st(2027, 6, 1).phase == "closed" and st(2027, 10, 31).phase == "closed"
    assert st(2027, 11, 1).phase == "before"


def test_berlin_midnight_not_utc():
    # 23:30 UTC on Nov 30 is already Dec 1 in Berlin (UTC+1)
    s = timing.status(dt.datetime(2026, 11, 30, 23, 30, tzinfo=ZoneInfo("UTC")))
    assert s.phase == "open" and s.today == 1
    # 22:59 UTC on Dec 1 is still Dec 1 23:59 in Berlin, 23:00 UTC is Dec 2
    assert timing.status(dt.datetime(2026, 12, 1, 22, 59, tzinfo=ZoneInfo("UTC"))).today == 1
    assert timing.status(dt.datetime(2026, 12, 1, 23, 0, tzinfo=ZoneInfo("UTC"))).today == 2
    # a US time zone is converted, too
    assert timing.status(dt.datetime(2026, 12, 1, 18, 30, tzinfo=ZoneInfo("America/New_York"))).today == 2


def test_naive_time_is_taken_as_berlin():
    assert timing.status(dt.datetime(2026, 12, 3, 8)).today == 3


@pytest.mark.parametrize("args,expected", [((2026, 12, 1), True), ((2026, 12, 24), True), ((2026, 12, 25), False),
                                           ((2027, 1, 2), False), ((2026, 11, 30), False)])
def test_notification_days(args, expected):
    year, month, day = args
    assert timing.is_notification_day(st(year, month, day)) is expected
