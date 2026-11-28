"""The shipped riddles."""
import json

from fh_plugin_advent import core

ROWS = json.loads(core.RIDDLES_FILE.read_text(encoding="utf-8"))


def test_24_days_in_order():
    assert [r["day"] for r in ROWS] == list(range(1, 25))


def test_every_riddle_is_well_formed():
    for r in ROWS:
        assert len(r["options"]) == 4 and len(set(o.lower() for o in r["options"])) == 4, r["day"]
        assert r["answer"] in r["options"] and r["options"].count(r["answer"]) == 1, r["day"]
        assert r["question"].strip() and r["note"].strip(), r["day"]
        assert all(o.strip() and len(o) <= core.MAX_OPTION for o in r["options"]), r["day"]
        assert len(r["question"]) <= core.MAX_QUESTION and len(r["note"]) <= core.MAX_NOTE, r["day"]


def test_answers_are_unique():
    answers = [r["answer"].lower() for r in ROWS]
    assert len(set(answers)) == 24


def test_the_correct_option_is_not_always_in_the_same_place():
    positions = {r["options"].index(r["answer"]) for r in ROWS}
    assert positions == {0, 1, 2, 3} or len(positions) >= 3
    assert max(sum(r["options"].index(r["answer"]) == p for r in ROWS) for p in range(4)) <= 10


def test_day_four_is_the_nerd_joke():
    r = ROWS[3]
    assert "Wärmeleitung" in r["question"] and "AdS" not in r["question"] and "Ryu" not in r["question"]


def test_defaults_load_through_core():
    assert sorted(core.default_riddles()) == list(range(1, 25))
    assert core.riddle(7)["answer"] == "Zimtstern"
