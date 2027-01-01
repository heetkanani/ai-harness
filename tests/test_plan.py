import json
from dataclasses import replace

import pytest

from ai_harness.agent import MAX_STEPS
from ai_harness.plan import DO_THE_PLAN, read_steps
from conftest import calls, says

PLAN = calls("update_plan", steps="1. write a.txt\n2. write b.txt")
WRITE = calls("write_file", path="a.txt", content="x")


def results(sent):
    return [m["content"] for m in sent[-1] if m["role"] == "tool"]


def test_nothing_is_changed_before_you_agree(harness, capsys):
    run = calls("run_command", command="echo hi")
    helper = calls("delegate", task="write a.txt")
    typed = ["/plan make two files", "n"]
    _, sent = harness(typed=typed, replies=[WRITE, run, helper, PLAN, says("That is the plan.")])
    assert all("only making a plan" in text for text in results(sent)[:3])
    assert "Saved" in results(sent)[3] and not list(harness.work.iterdir())
    shown = capsys.readouterr().out
    assert "[ ] 2. write b.txt" in shown and "Allow this" not in shown and "Nothing was changed" in shown


def test_after_a_yes_it_does_the_work_and_still_asks(harness, capsys):
    done = calls("update_plan", done=1)
    typed = ["/plan make two files", "y", "y"]
    _, sent = harness(typed=typed, replies=[PLAN, says("Plan."), WRITE, done, says("Ready")])
    assert (harness.work / "a.txt").read_text() == "x"
    assert any(m["content"].startswith(f"{DO_THE_PLAN}\n\nYour plan:\n[ ] 1.") for m in sent[-1] if m["content"])
    assert "Next is step 2: write b.txt" in results(sent)[-1]
    shown = capsys.readouterr().out
    assert shown.count("Allow this") == 1 and "[x] 1. write a.txt" in shown


def test_planning_ends_after_an_error(harness):
    from ai_harness.model import ModelError

    harness(typed=["/plan x", "make a.txt", "y"], replies=[ModelError("down"), WRITE, says("ok")])
    assert (harness.work / "a.txt").exists()


@pytest.mark.parametrize("plan, steps", [([], MAX_STEPS), ([PLAN], 40)])
def test_a_planned_task_may_take_more_steps(harness, plan, steps):
    look = calls("list_files")
    _, sent = harness("go", replies=plan + [look] * 60)
    assert len(sent) == steps


def test_a_plan_survives_a_summary(harness, monkeypatch):
    monkeypatch.setenv("HARNESS_CONTEXT_TOKENS", "8000")
    (harness.work / "big.txt").write_text("word " * 1500)
    read = calls("read_file", path="big.txt")
    _, sent = harness("go", replies=[PLAN, read, read, read, says("A summary"), says("ok")])
    assert "Your plan:\n[ ] 1. write a.txt" in sent[-1][-1]["content"]


def test_a_plan_survives_a_summary_just_before_the_work(harness, monkeypatch):
    monkeypatch.setenv("HARNESS_CONTEXT_TOKENS", "8000")
    (harness.work / "big.txt").write_text("word " * 1000)
    read = calls("read_file", path="big.txt")
    plan = replace(says("This is my plan"), input_tokens=7000)  # So the context is almost full when you say yes.
    replies = [read, PLAN, plan, says("A summary"), says("ok")]
    _, sent = harness(typed=["/plan write two files", "y", "/exit"], replies=replies)
    assert "A summary" in str(sent[-1]) and "[ ] 2. write b.txt" in sent[-1][-1]["content"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1. [x] one\n2. [ ] two", [("[x]", "one"), ("[ ]", "two")]),
        ("- [X] one\n\n* two\n[>] three", [("[x]", "one"), ("[ ]", "two"), ("[>]", "three")]),
        (r"[ ] one\n[ ] two", [("[ ]", "one"), ("[ ]", "two")]),
        ("[x] 1. one\n[ ] 2. two", [("[x]", "one"), ("[ ]", "two")]),
        ("[] one\n3) two", [("[ ]", "one"), ("[ ]", "two")]),
        (" \n", []),
    ],
)
def test_steps_are_understood_in_many_ways(text, expected):
    assert read_steps(text) == expected


@pytest.mark.parametrize(
    "first, arguments, expected",
    [
        ([], {"done": "1"}, "no plan yet"),
        ([PLAN], {"done": "3"}, "from 1 to 2"),
        ([PLAN], {"done": "first"}, "from 1 to 2"),
        ([PLAN], {"done": "1, 2"}, "All steps are done"),
        ([PLAN], {"steps": "[x] 1. write a.txt\n[ ] 2. write b.txt"}, "Next is step 2"),  # Also fine.
        ([], {}, "Give the steps"),
        ([], {"steps": "step\n" * 16}, "at most 15"),
    ],
)
def test_ticking_off(harness, first, arguments, expected):
    _, sent = harness("go", replies=[*first, calls("update_plan", **arguments), says("ok")])
    assert expected in results(sent)[-1]


def test_a_rule_can_be_about_the_plan_tool(harness):
    home = harness.sessions.parent
    home.mkdir()
    (home / "permissions.json").write_text(json.dumps({"block": ["update_plan"]}))
    assert "Blocked" in results(harness("go", replies=[PLAN, says("ok")])[1])[0]
