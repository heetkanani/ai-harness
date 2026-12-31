"""Tests for keeping the conversation within what the model can read."""

import json

import pytest
from conftest import calls, says

from ai_harness import context
from ai_harness.agent import Agent
from ai_harness.model import ModelError, Reply
from ai_harness.permissions import DEFAULT_RULES, Permissions
from ai_harness.sessions import conversation
from ai_harness.tools import Workspace

LIMIT = 4_000


class CountingModel:
    """A fake model that counts tokens like a real one, and refuses what doesn't fit."""

    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def chat(self, messages, tools):
        size = sum(map(context.estimate, [*messages, *tools]))
        if size > LIMIT:
            raise ModelError("too long", refused=True)
        self.sent.append([dict(m) for m in messages])
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return Reply(dict(reply.message), size, context.estimate(reply.message))


def make_agent(folder, *replies):
    events = []
    agent = Agent(
        CountingModel(*replies),
        Workspace(folder).tools(),
        [{"role": "system", "content": "rules"}],
        Permissions(DEFAULT_RULES),
        lambda *_: "yes",
        log=lambda event, **details: events.append(json.loads(json.dumps({"event": event, **details}))),
        context_tokens=LIMIT,
    )
    agent.events = events
    return agent


def chat(user, answer):
    return [{"role": "user", "content": user}, {"role": "assistant", "content": answer}]


def contents(messages):
    return [m["content"] for m in messages]


def assert_pairs_are_complete(messages):
    """Every tool request has its result right after it, and no result stands alone."""
    waiting = []
    for message in messages:
        if message["role"] == "tool":
            assert waiting.pop(0) == message["tool_call_id"]
        else:
            assert not waiting
            waiting = [call["id"] for call in message.get("tool_calls", [])]
    assert not waiting


def test_short_conversation_is_left_alone(tmp_path):
    agent = make_agent(tmp_path, says("1"), says("2"))
    agent.run("one")
    agent.run("two")
    assert contents(agent.messages) == ["rules", "one", "1", "two", "2"]


def test_full_conversation_is_summarized_and_recent_part_kept(tmp_path):
    agent = make_agent(tmp_path, says("SUMMARY"), says("answer"))
    agent.reset([*chat("old " * 2000, "x"), *chat("recent question", "recent answer")])
    agent.run("new question")
    asked_for_summary, real = agent.model.sent
    assert asked_for_summary[-1]["content"] == context.SUMMARY_REQUEST
    assert contents(real)[3:] == ["recent question", "recent answer", "new question"]
    summary = contents(real)[2]
    assert summary.startswith(f"SUMMARY\n\n{context.YOUR_WORDS}\n- old old") and "recent question" not in summary


def test_long_task_is_summarized_in_the_middle(tmp_path):
    for n in range(4):
        (tmp_path / f"{n}.txt").write_text(f"file{n} " * 500)
    reads = [calls("read_file", path=f"{n}.txt") for n in range(4)]
    agent = make_agent(tmp_path, *reads[:3], says("SUMMARY"), reads[3], says("done"))
    assert agent.run("compare the files") == "done"
    after = agent.model.sent[4]
    assert contents(after)[:3] == ["rules", context.ASKED, "SUMMARY"]
    assert after[3]["role"] == "user" and "compare the files" in after[3]["content"] and context.CONTINUE in after[3]["content"]
    for sent in agent.model.sent:
        assert_pairs_are_complete(sent)
    assert conversation(agent.events) == agent.messages[1:]  # Resuming gives the same result.


def test_huge_result_that_leaves_no_room_for_a_summary_request(tmp_path):
    (tmp_path / "big.txt").write_text("z" * 7_900)
    read = calls("read_file", path="big.txt")
    agent = make_agent(tmp_path, read, says("SUMMARY"), read, says("SUMMARY"), says("done"))
    agent.reset(chat("first " * 250, "ok"))
    assert agent.run("read it twice") == "done"
    assert "[cut to save space" in str(agent.model.sent[1])


def test_no_room_at_all_falls_back_to_a_plain_list(tmp_path):
    agent = make_agent(tmp_path, says("ok"))  # Only one reply: no summary is requested.
    agent.reset(chat("build a shed " * 1000, "x"))
    agent.run("next")
    assert "build a shed" in agent.model.sent[0][2]["content"]


@pytest.mark.parametrize("bad_summary", [says(""), calls("list_files"), ModelError("no", refused=True)])
def test_without_a_usable_summary_your_requests_are_kept(tmp_path, bad_summary):
    agent = make_agent(tmp_path, bad_summary, says("ok"))
    agent.reset([*chat("build a shed", "x"), *chat("paint it green " * 530, "y")])
    agent.run("next")
    summary = agent.model.sent[-1][2]["content"]
    assert "build a shed" in summary and "paint it green" in summary


@pytest.mark.parametrize("problem", [ModelError("server is down"), KeyboardInterrupt()])
def test_nothing_is_lost_if_summarizing_fails(tmp_path, problem):
    agent = make_agent(tmp_path, problem)
    agent.reset(chat("old " * 2000, "x"))
    before = list(agent.messages)
    with pytest.raises(type(problem)):
        agent.run("next")
    assert agent.messages == before


def test_request_that_fails_after_a_summary_is_undone(tmp_path):
    (tmp_path / "big.txt").write_text("z" * 7_900)
    replies = [calls("read_file", path="big.txt"), says("SUMMARY"), ModelError("down"), says("ok")]
    agent = make_agent(tmp_path, *replies)
    agent.reset(chat("hello " * 200, "hi"))
    before = list(agent.messages)
    with pytest.raises(ModelError):
        agent.run("read it")
    assert agent.messages == before
    assert conversation(agent.events) == []


def test_message_too_long_for_the_model(tmp_path):
    agent = make_agent(tmp_path)
    with pytest.raises(ModelError, match="too long"):
        agent.run("x" * 20_000)
    assert len(agent.messages) == 1


def test_many_requests_never_overflow(tmp_path):
    (tmp_path / "a.txt").write_text("word " * 900)
    agent = make_agent(tmp_path)

    def endless(messages, tools, real=agent.model.chat):
        last = messages[-1]
        if last["content"] == context.SUMMARY_REQUEST:
            agent.model.replies = [says("SUMMARY " * 50)]
        elif last["role"] == "user":
            agent.model.replies = [calls("read_file", path="a.txt")]
        else:
            agent.model.replies = [says("fine")]
        return real(messages, tools)  # Refuses anything over the limit.

    agent.model.chat = endless
    for number in range(30):
        assert agent.run(f"request {number}") == "fine"
        assert_pairs_are_complete(agent.messages)
    assert conversation(agent.events) == agent.messages[1:]


def test_summary_survives_closing_the_program(harness, monkeypatch):
    monkeypatch.setenv("HARNESS_CONTEXT_TOKENS", "8000")
    harness(typed=["old " * 1000, "/compact"], replies=[says("fine"), says("SUMMARY")])
    _, sent = harness("-c", "next", replies=[says("ok")])
    asked, summary, new = contents(sent[0])[1:]
    assert (asked, new) == (context.ASKED, "next") and summary.startswith("SUMMARY") and "old old" in summary


def test_context_command_and_nothing_to_compact(harness, capsys):
    harness(typed=["/context", "/compact"])
    shown = capsys.readouterr().out
    assert "% full" in shown and "nothing to summarize" in shown


@pytest.mark.parametrize("value", ["abc", "10", "7999", "-5", ""])
def test_bad_setting_is_explained(harness, monkeypatch, capsys, value):
    monkeypatch.setenv("HARNESS_CONTEXT_TOKENS", value)
    code, _ = harness("hi")
    assert code == 2 and "HARNESS_CONTEXT_TOKENS" in capsys.readouterr().err


def test_summary_after_a_crash_is_not_ignored():
    """The program died in the middle of "two", so that request never got an end."""
    summary = chat(context.ASKED, "SUMMARY")
    events = [
        {"event": "turn_start"},
        *({"event": "message", "message": m} for m in chat("one", "1")),
        {"event": "turn_end", "messages": 2},
        {"event": "turn_start"},
        {"event": "message", "message": {"role": "user", "content": "two"}},
        {"event": "resumed"},
        {"event": "summarized", "messages": summary},
    ]
    assert conversation(events) == summary


def test_other_languages_count_as_more_tokens():
    assert context.estimate("你好" * 300) >= 600
    assert context.estimate("hello " * 100) < 250


def test_compact_does_nothing_if_everything_would_stay(tmp_path):
    agent = make_agent(tmp_path)  # No replies: asking for a summary would fail.
    agent.reset(chat("word " * 280, "ok"))
    assert agent.summarize(agent.schemas()) is False


def test_results_that_do_not_fit_are_not_fetched(tmp_path):
    for n in range(3):
        (tmp_path / f"{n}.txt").write_text("z" * 7_900)
    reply = calls("read_file", path="0.txt")
    reply.message["tool_calls"] = [
        {"id": f"c{n}", "function": {"name": "read_file", "arguments": json.dumps({"path": f"{n}.txt"})}}
        for n in range(3)
    ]
    agent = make_agent(tmp_path, reply, says("SUMMARY"), says("done"))
    assert agent.run("read all") == "done"
    results = [m["content"] for m in agent.model.sent[1] if m["role"] == "tool"]
    assert "zzz" in results[0] and all("one tool at a time" in text for text in results[1:])
    assert_pairs_are_complete(agent.model.sent[1])


def test_plain_list_keeps_the_newest_requests():
    messages = [m for n in range(80) for m in chat(f"task {n} " + "x" * 100, "ok")]
    text = context.plain_summary([*chat(context.ASKED, "EARLIER " * 500), *messages], 2_000)
    assert "task 79" in text and text.startswith("EARLIER") and len(text) <= 2_000


def test_fact_saved_in_this_chat_survives_a_summary(harness, monkeypatch):
    monkeypatch.setenv("HARNESS_CONTEXT_TOKENS", "8000")
    _, sent = harness(
        typed=["remember I am allergic to nuts", "y", "old " * 1500, "/compact", "next"],
        replies=[calls("remember", fact="Allergic to nuts."), says("ok"), says("ok"), says("SUMMARY"), says("ok")],
    )
    assert "Allergic to nuts." not in str(sent[0]) and "Allergic to nuts." in str(sent[-1][:3])


def test_what_you_said_survives_every_summary():
    """The real model left out a number, because it did not look important to it."""
    first = context.add_your_words("Nothing to do.", chat("My locker number is\n4417.", "OK"), 2_000)
    assert first.endswith("- My locker number is 4417.")
    later = [*context.summary_messages(first, 2_000), *chat("What is the weather?", "Sunny")]
    copied = f"All done.\n\n{context.YOUR_WORDS}\n- My locker"  # The model may copy the start of the old list.
    second = context.add_your_words(copied, later, 2_000)
    assert second == f"All done.\n\n{context.YOUR_WORDS}\n- My locker number is 4417.\n- What is the weather?"


def test_the_current_request_is_not_called_handled():
    messages = [*chat("his name is Bob", "OK"), context.continue_request("hi\n\nSKILL"), *chat("hi", "")]
    assert context.add_your_words("S", messages, 2_000, "hi") == f"S\n\n{context.YOUR_WORDS}\n- his name is Bob"
    assert "\n- hi SKILL" in context.add_your_words("S", messages, 2_000)  # Later it is an earlier message.


def test_many_messages_leave_room_for_the_summary():
    messages = [m for n in range(80) for m in chat(f"task {n} " + "x" * 500, "ok")]
    text = context.add_your_words("S" * 5_000, messages, 3_000)
    assert len(text) <= 3_000 and text.startswith("S" * 1_900) and "task 79" in text and "task 10 " not in text
    assert context.add_your_words("S", [], 2_000) == "S"
