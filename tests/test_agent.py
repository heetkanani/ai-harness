"""Tests for the loop. A scripted fake model stands in for the AI, so they are fast and free."""

import json

import pytest

from ai_harness.agent import MAX_STEPS, Agent
from ai_harness.model import ModelError, Reply
from ai_harness.tools import Workspace


def says(text):
    return Reply({"role": "assistant", "content": text})


def calls(name, arguments):
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments)
    call = {"id": "call_1", "type": "function", "function": {"name": name, "arguments": arguments}}
    return Reply({"role": "assistant", "content": "", "tool_calls": [call]})


class FakeModel:
    def __init__(self, *replies):
        self.replies = list(replies)

    def chat(self, messages, tools):
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def make_agent(folder, *replies, allow=True):
    return Agent(FakeModel(*replies), Workspace(folder).tools(), "system", lambda *_: allow)


def tool_results(agent):
    return [m["content"] for m in agent.messages if m["role"] == "tool"]


def test_plain_answer(tmp_path):
    assert make_agent(tmp_path, says("hi")).run("hello") == "hi"


def test_tool_result_goes_back_to_the_model(tmp_path):
    (tmp_path / "a.txt").write_text("secret word: mango")
    agent = make_agent(tmp_path, calls("read_file", {"path": "a.txt"}), says("mango"))
    assert agent.run("what is the word?") == "mango"
    assert [m["role"] for m in agent.messages] == ["system", "user", "assistant", "tool", "assistant"]
    assert tool_results(agent) == ["secret word: mango"]


def test_approved_write_happens(tmp_path):
    make_agent(tmp_path, calls("write_file", {"path": "x.txt", "content": "yo"}), says("ok")).run("go")
    assert (tmp_path / "x.txt").read_text() == "yo"


def test_denied_write_does_not_happen(tmp_path):
    agent = make_agent(
        tmp_path, calls("write_file", {"path": "x.txt", "content": "yo"}), says("ok"), allow=False
    )
    agent.run("go")
    assert not (tmp_path / "x.txt").exists()
    assert "denied" in tool_results(agent)[0]


@pytest.mark.parametrize(
    "name, arguments, expected",
    [
        ("fly", {}, "no tool"),
        ("read_file", "{broken", "not valid JSON"),
        ("read_file", "[]", "JSON object"),
        ("read_file", {}, "Missing: ['path']"),
        ("read_file", {"path": 5}, "Not text: ['path']"),
        ("read_file", {"path": "nope.txt"}, "does not exist"),
    ],
)
def test_mistakes_are_reported_to_the_model(tmp_path, name, arguments, expected):
    agent = make_agent(tmp_path, calls(name, arguments), says("sorry"))
    assert agent.run("go") == "sorry"
    assert expected in tool_results(agent)[0]


def test_stops_after_max_steps(tmp_path):
    agent = make_agent(tmp_path, *[calls("list_files", {}) for _ in range(MAX_STEPS)])
    assert "stopped" in agent.run("loop forever")


@pytest.mark.parametrize("problem", [ModelError("down"), KeyboardInterrupt()])
def test_failed_turn_leaves_a_clean_conversation(tmp_path, problem):
    agent = make_agent(tmp_path, calls("list_files", {}), problem, says("back"))
    with pytest.raises(type(problem)):
        agent.run("first")
    assert len(agent.messages) == 1
    assert agent.run("second") == "back"
