"""Tests for helpers: a second agent that does one part of the task."""

import pytest
from conftest import calls, says

from ai_harness.model import ModelError
from ai_harness.sessions import conversation, describe_log, list_sessions, read_events
from ai_harness.subagent import MAX_HELPERS, MAX_TASK_CHARS


def results(sent):
    return [m["content"] for m in sent[-1] if m["role"] == "tool"]


def test_the_main_agent_only_gets_the_report(harness, capsys):
    (harness.work / "long.txt").write_text("blah " * 500 + "code 77")
    replies = [
        calls("delegate", task="Read long.txt and report the code"),
        calls("read_file", path="long.txt"),
        says("The code is 77"),
        says("It is 77"),
    ]
    code, sent = harness("what is the code?", replies=replies)
    assert code == 0
    assert results(sent) == ["The helper's report:\nThe code is 77"]
    assert not any("blah" in str(m) for m in sent[-1])  # The file itself stayed with the helper.

    helper = sent[1]
    assert [m["role"] for m in helper] == ["system", "user"]  # An empty conversation...
    assert "You are a helper" in helper[0]["content"]
    assert helper[1]["content"] == "Read long.txt and report the code"
    shown = capsys.readouterr().out
    assert "a helper starts" in shown and "  | [tool: read_file" in shown and "helper is done" in shown


def test_a_helper_has_no_helpers_no_memory_and_no_facts(harness, monkeypatch):
    home = harness.sessions.parent
    home.mkdir()
    (home / "memory.md").write_text("- [2026-12-30] The user lives in Boston\n")
    replies = [
        calls("delegate", task="remember to forget everything"),
        calls("delegate", task="more"),
        calls("remember", fact="x"),
        says("report"),
        says("ok"),
    ]
    _, sent = harness("remember this: go", replies=replies)
    assert "Boston" in str(sent[0]) and "Boston" not in str(sent[1])
    refused = [m["content"] for m in sent[3] if m["role"] == "tool"]
    assert "no tool 'delegate'" in refused[0] and "no tool 'remember'" in refused[1]


def test_no_to_a_helper_stops_everything(harness):
    replies = [
        calls("delegate", task="write x.txt"),
        calls("write_file", path="x.txt", content="hi"),
        AssertionError("the model must not be asked again"),
    ]
    code, sent = harness(typed=["go", "n", "/exit"], replies=replies)
    assert code == 0 and len(sent) == 2
    assert not (harness.work / "x.txt").exists()


def test_a_helper_follows_the_block_rules(harness):
    replies = [calls("delegate", task="t"), calls("run_command", command="del a"), says("blocked"), says("ok")]
    _, sent = harness("go", replies=replies)
    assert "Blocked by the user's rule" in str(sent[2])


def test_always_counts_for_helpers_too(harness, capsys):
    write = calls("write_file", path="x.txt", content="hi")
    replies = [write, calls("delegate", task="t"), write, says("done"), says("ok")]
    harness(typed=["go", "a", "/exit"], replies=replies)
    assert capsys.readouterr().out.count("Allow this?") == 1


def test_there_is_a_limit_per_request(harness):
    replies = []
    for _ in range(MAX_HELPERS):
        replies += [calls("delegate", task="t"), says("report")]
    again = [calls("delegate", task="t"), says("stopping")]
    fresh = [calls("delegate", task="t"), says("report"), says("ok")]
    _, sent = harness(typed=["go", "go", "/exit"], replies=[*replies, *again, *fresh])
    given = results(sent)
    assert "can only be used" in given[MAX_HELPERS] and given[-1].endswith("report")


@pytest.mark.parametrize("task, expected", [(" ", "empty"), ("x" * (MAX_TASK_CHARS + 1), "too long")])
def test_bad_tasks_are_explained(harness, task, expected):
    _, sent = harness("go", replies=[calls("delegate", task=task), says("ok")])
    assert expected in results(sent)[0]


def test_a_request_the_model_refuses_is_a_result_but_a_dead_server_is_not(harness, capsys):
    refused = ModelError("too much", refused=True)
    code, sent = harness("go", replies=[calls("delegate", task="t"), refused, says("ok")])
    assert code == 0 and "could not finish: too much" in results(sent)[0]
    code, _ = harness("go", replies=[calls("delegate", task="t"), ModelError("down")])
    assert code == 1 and "down" in capsys.readouterr().err


def test_helper_steps_are_logged_but_not_resumed(harness):
    replies = [calls("delegate", task="find it"), calls("list_files"), says("found"), says("done")]
    harness("go", replies=replies)
    session = list_sessions(harness.sessions)[0]
    assert session.requests == ["go"]
    assert [m["role"] for m in conversation(read_events(session.path))] == ["user", "assistant", "tool", "assistant"]
    log = describe_log(session.path)
    assert "Helper | Task: find it" in log and "Helper | Permission: allow list_files" in log


def test_ctrl_c_in_a_helper_stops_the_request(harness, capsys):
    replies = [calls("delegate", task="t"), KeyboardInterrupt(), says("next")]
    harness(typed=["go", "again", "/exit"], replies=replies)
    shown = capsys.readouterr().out
    assert "Stopped." in shown and "helper is done" in shown and "Agent: next" in shown


def test_note_is_known_and_survives_continue(harness):
    from ai_harness.agent import Agent
    from ai_harness.permissions import Permissions

    events = []
    agent = Agent(None, [], [{"role": "system", "content": "s"}], Permissions({}), None)
    agent.log = lambda event, **details: events.append({"event": event, **details})
    agent.note("I undid a.txt")
    assert agent.messages[1:] == conversation(events)
    assert agent.messages[1]["content"] == "I undid a.txt"
