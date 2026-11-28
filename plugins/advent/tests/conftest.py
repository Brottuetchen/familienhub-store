import datetime as dt

import pytest

from fh_plugin_advent import plugin as mod, store, timing


@pytest.fixture(autouse=True)
def clean_state(monkeypatch, tmp_path):
    """Own data folder per test, no leftover settings, a fixed (settable) clock."""
    for key in ("ADVENT_NOTIFY_ENABLED", "ADVENT_NOTIFY_HOUR"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(store, "base_dir", lambda: tmp_path / "plugin-data" / "advent")
    monkeypatch.setattr(mod, "list_people", lambda: [{"id": 1, "name": "Anna"}, {"id": 2, "name": "Ben"}])
    monkeypatch.setattr(mod, "get_personal_setting", lambda *a, **k: None)
    mod._staged.clear()
    clock = {"now": dt.datetime(2026, 12, 5, 12, 0, tzinfo=timing.TZ)}
    monkeypatch.setattr(timing, "now", lambda: clock["now"])
    yield clock


@pytest.fixture
def at(clean_state):
    """``at(2026, 12, 5, 7)`` sets the Berlin time of the test."""
    def setter(year, month, day, hour=12, minute=0):
        clean_state["now"] = dt.datetime(year, month, day, hour, minute, tzinfo=timing.TZ)
        return clean_state["now"]
    return setter
