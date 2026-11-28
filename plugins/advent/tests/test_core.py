"""Doors, answers, attempts, per-person isolation, rewards and the admin edits."""
import json

import pytest

from fh_plugin_advent import core, store, timing


def right(day):
    r = core.riddle(day)
    return r["options"].index(r["answer"])


def wrong(day):
    return (right(day) + 1) % 4


def st():
    return timing.status()


def test_locked_doors_and_unknown_days(at):
    at(2026, 12, 5)
    with pytest.raises(core.Locked):
        core.door(1, st(), 6)
    with pytest.raises(core.Locked):
        core.answer(1, st(), 6, 0)
    for bad in (0, 25, -1, "3", None, True):
        with pytest.raises(core.NotFound):
            core.door(1, st(), bad)
    assert core.door(1, st(), 5)["day"] == 5
    assert store.read_progress(1, 2026)["days"] == {}  # a locked try is not an attempt


def test_nothing_opens_before_december_or_after_january(at):
    at(2026, 11, 28)
    with pytest.raises(core.Locked):
        core.door(1, st(), 1)
    at(2027, 1, 7)
    with pytest.raises(core.Locked):
        core.door(1, st(), 1)


def test_catching_up_on_old_doors(at):
    at(2026, 12, 5)
    assert core.answer(1, st(), 2, right(2))["correct"] is True
    at(2026, 12, 20)
    assert core.answer(1, st(), 3, right(3))["correct"] is True
    at(2027, 1, 6, 23)
    assert core.answer(1, st(), 24, right(24))["correct"] is True  # the last day to catch up
    at(2027, 1, 7)
    with pytest.raises(core.Locked):
        core.answer(1, st(), 4, right(4))


def test_calendar_states(at):
    at(2026, 12, 3)
    core.answer(1, st(), 1, right(1))
    cal = core.calendar(1, st())
    states = [d["state"] for d in cal["doors"]]
    assert states[:4] == ["solved", "open", "open", "locked"] and set(states[3:]) == {"locked"}
    assert (cal["phase"], cal["today"], cal["unlocked"], cal["solved"]) == ("open", 3, 3, 1)


def test_the_answer_never_leaks_before_solving(at):
    at(2026, 12, 24)
    for day in range(1, 25):
        door = core.door(1, st(), day)
        blob = json.dumps(door, ensure_ascii=False)
        r = core.riddle(day)
        assert set(door) == {"day", "question", "options", "solved", "attempts"}
        assert all(set(o) == {"i", "t"} for o in door["options"]) and len(door["options"]) == 4
        assert r["note"] not in blob
        assert door["solved"] is False
        reply = core.answer(1, st(), day, wrong(day))
        assert reply == {"correct": False, "attempts": 1}  # nothing else in a wrong answer
    cal = json.dumps(core.calendar(1, st()))
    assert "answer" not in cal and "question" not in cal


def test_right_answer_reveals_note_and_reward(at):
    at(2026, 12, 7)
    core.admin_apply({"op": "reward", "day": 7, "text": "Ein Gutschein fürs Kino"})
    reply = core.answer(1, st(), 7, right(7))
    assert reply["correct"] is True and reply["already"] is False
    assert reply["answer"] == "Zimtstern" and reply["reward"] == "Ein Gutschein fürs Kino"
    assert reply["note"] and reply["attempts"] == 1 and reply["solved_at"].startswith("2026-12-07T12:00")
    again = core.door(1, st(), 7)
    assert again["solved"] is True and again["reward"] == "Ein Gutschein fürs Kino" and again["answer"] == "Zimtstern"


def test_attempts_are_counted_and_a_solved_door_stops_counting(at):
    at(2026, 12, 9)
    assert core.answer(1, st(), 9, wrong(9)) == {"correct": False, "attempts": 1}
    assert core.answer(1, st(), 9, wrong(9)) == {"correct": False, "attempts": 2}
    reply = core.answer(1, st(), 9, right(9))
    assert reply["correct"] and reply["attempts"] == 3
    again = core.answer(1, st(), 9, wrong(9))  # after solving nothing changes
    assert again["correct"] is True and again["already"] is True and again["attempts"] == 3
    rec = store.read_progress(1, 2026)["days"]["9"]
    assert rec["attempts"] == 3 and rec["solved_at"]
    assert core.calendar(1, st())["doors"][8]["attempts"] == 3


def test_invalid_options_are_refused_without_counting(at):
    at(2026, 12, 9)
    for bad in (4, -1, "1", None, 1.5, True):
        with pytest.raises(core.NotFound):
            core.answer(1, st(), 9, bad)
    assert store.read_progress(1, 2026)["days"] == {}


def test_people_are_isolated(at):
    at(2026, 12, 4)
    core.answer(1, st(), 4, right(4))
    assert core.door(2, st(), 4)["solved"] is False and core.calendar(2, st())["solved"] == 0
    assert core.answer(2, st(), 4, wrong(4)) == {"correct": False, "attempts": 1}
    assert core.door(1, st(), 4)["attempts"] == 1 and core.door(2, st(), 4)["attempts"] == 1
    assert store.progress_path(1, 2026) != store.progress_path(2, 2026)


def test_progress_is_per_advent_year(at):
    at(2026, 12, 2)
    core.answer(1, st(), 1, right(1))
    at(2027, 12, 2)
    assert core.calendar(1, st())["solved"] == 0


def test_options_are_shuffled_per_person_but_stable(at):
    at(2026, 12, 24)
    orders = {(u, d): [o["i"] for o in core.door(u, st(), d)["options"]] for u in (1, 2, 3) for d in range(1, 25)}
    assert all(sorted(v) == [0, 1, 2, 3] for v in orders.values())
    assert orders[(1, 5)] == [o["i"] for o in core.door(1, st(), 5)["options"]]
    assert any(orders[(1, d)] != orders[(2, d)] for d in range(1, 25))


def test_reward_per_person_overrides_the_general_text(at):
    at(2026, 12, 8)
    core.admin_apply({"op": "reward", "day": 8, "text": "Für alle"})
    core.admin_apply({"op": "reward", "day": 8, "text": "Nur für Anna", "user_id": 1})
    assert core.reward(1, 8) == "Nur für Anna" and core.reward(2, 8) == "Für alle"
    core.admin_apply({"op": "reward", "day": 8, "text": "", "user_id": 1})  # empty removes the override
    assert core.reward(1, 8) == "Für alle"
    core.admin_apply({"op": "reward", "day": 8, "text": ""})
    assert core.reward(1, 8) == "" and core.reward(2, 8) == ""
    assert store.read_overrides()["user_rewards"] == {}


def test_admin_can_replace_and_reset_a_riddle(at):
    at(2026, 12, 6)
    core.admin_apply({"op": "riddle", "day": 6, "question": "Wie heißt das Haustier?", "options": ["Bello", "Mia", "Max", "Tom"],
                      "answer_index": 1, "note": "Mia ist die Katze."})
    door = core.door(1, st(), 6)
    assert door["question"] == "Wie heißt das Haustier?"
    assert {o["t"] for o in door["options"]} == {"Bello", "Mia", "Max", "Tom"}
    reply = core.answer(1, st(), 6, 1)
    assert reply["correct"] and reply["answer"] == "Mia" and reply["note"] == "Mia ist die Katze."
    overview = core.admin_overview([])
    assert overview["days"][5]["customized"] is True and overview["days"][4]["customized"] is False
    core.admin_apply({"op": "reset", "day": 6})
    assert core.riddle(6)["answer"] == "Myra"


@pytest.mark.parametrize("op", [
    {"op": "riddle", "day": 3, "question": "", "options": ["a", "b", "c", "d"], "answer_index": 0},
    {"op": "riddle", "day": 3, "question": "Q", "options": ["a", "b", "c"], "answer_index": 0},
    {"op": "riddle", "day": 3, "question": "Q", "options": ["a", "b", "c", "c"], "answer_index": 0},
    {"op": "riddle", "day": 3, "question": "Q", "options": ["a", "b", "c", ""], "answer_index": 0},
    {"op": "riddle", "day": 3, "question": "Q", "options": ["a", "b", "c", "d"], "answer_index": 4},
    {"op": "riddle", "day": 3, "question": "Q", "options": ["a", "b", "c", "d"], "answer_index": True},
    {"op": "riddle", "day": 0, "question": "Q", "options": ["a", "b", "c", "d"], "answer_index": 0},
    {"op": "reward", "day": 25, "text": "x"},
    {"op": "reward", "day": 3, "text": "x", "user_id": "1"},
    {"op": "reward", "day": 3, "text": "x", "user_id": 0},
    {"op": "nope", "day": 3},
    "not a dict",
])
def test_invalid_admin_edits_are_refused_and_change_nothing(op):
    with pytest.raises(ValueError):
        core.admin_apply(op)
    assert store.read_overrides() == {"riddles": {}, "rewards": {}, "user_rewards": {}}


def test_a_broken_override_file_falls_back_to_the_defaults(at):
    at(2026, 12, 2)
    store.base_dir().mkdir(parents=True)
    (store.base_dir() / "overrides.json").write_text("{not json")
    assert core.riddle(2)["answer"] == "Deutschland"
    (store.base_dir() / "overrides.json").write_text(json.dumps({"riddles": {"2": {"question": "x", "options": ["a"], "answer": "z"}}}))
    assert core.riddle(2)["answer"] == "Deutschland"


def test_texts_are_cleaned_and_shortened():
    core.admin_apply({"op": "reward", "day": 1, "text": "  Zeile 1\r\n\r\n   Zeile\t2\x00 " + "x" * 900})
    text = core.reward(1, 1)
    assert text.startswith("Zeile 1\n\nZeile 2") and len(text) <= core.MAX_REWARD and "\x00" not in text
