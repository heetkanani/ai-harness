"""Tests for saving, resuming and reading logs. Most run the real program with a fake model."""

import json
import sys

import pytest

from ai_harness import cli
from ai_harness.model import ModelError, Reply
from ai_harness.sessions import (
    Session,
    SessionError,
    conversation,
    describe_log,
    list_sessions,
    read_events,
)


def says(text):
    return Reply({"role": "assistant", "content": text}, input_tokens=5, output_tokens=2)


def calls(name, **arguments):
    call = {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}
    return Reply({"role": "assistant", "content": "", "tool_calls": [call]})


@pytest.fixture
def harness(tmp_path, monkeypatch):
    """run(options, typed lines, model replies) -> (exit code, what the model was sent)"""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HARNESS_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)

    def run(*options, typed=(), replies=(), workspace=work):
        replies, typed, sent = list(replies), list(typed), []

        class FakeModel:
            def __init__(self, config):
                pass

            def chat(self, messages, tools):
                sent.append([dict(m) for m in messages])
                reply = replies.pop(0)
                if isinstance(reply, BaseException):
                    raise reply
                return reply

        def fake_input(prompt=""):
            if not typed:
                raise EOFError
            return typed.pop(0)

        monkeypatch.setattr(cli, "Model", FakeModel)
        monkeypatch.setattr("builtins.input", fake_input)
        monkeypatch.setattr(sys, "argv", ["harness", "-w", str(workspace), *options])
        return cli.main(), sent

    run.sessions = tmp_path / "home" / "sessions"
    run.work = work
    return run


def only_file(harness):
    (file,) = harness.sessions.glob("*.jsonl")
    return file


def test_continue_brings_back_the_conversation(harness):
    (harness.work / "a.txt").write_text("mango")
    harness("read a.txt", replies=[calls("read_file", path="a.txt"), says("It says mango")])
    _, sent = harness("--continue", "what did it say?", replies=[says("mango")])
    assert [m["role"] for m in sent[0]] == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert sent[0][3]["content"] == "mango"
    only_file(harness)  # Still one session, not two.


def test_without_continue_it_starts_fresh(harness):
    harness("one", replies=[says("1")])
    _, sent = harness("two", replies=[says("2")])
    assert [m["role"] for m in sent[0]] == ["system", "user"]
    assert len(list(harness.sessions.glob("*.jsonl"))) == 2


def test_new_starts_a_separate_session(harness):
    harness(typed=["one", "/new", "two"], replies=[says("1"), says("2")])
    assert len(list(harness.sessions.glob("*.jsonl"))) == 2


def test_nothing_is_saved_if_nothing_was_asked(harness):
    harness(typed=["/rules", "/log", "/exit"])
    assert not harness.sessions.exists()


@pytest.mark.parametrize("problem", [ModelError("down"), KeyboardInterrupt()])
def test_failed_request_is_logged_but_not_resumed(harness, problem):
    harness(typed=["good", "bad"], replies=[says("fine"), calls("list_files"), problem])
    _, sent = harness("-c", "next", replies=[says("ok")])
    assert [m["content"] for m in sent[0][1:]] == ["good", "fine", "next"]
    assert "Not finished" in describe_log(only_file(harness))


def test_crash_in_the_middle_of_a_line(harness):
    harness("good", replies=[says("fine")])
    file = only_file(harness)
    with file.open("ab") as f:
        f.write(b'{"event": "turn_start"}\n{"event": "message", "mess')
    _, sent = harness("-c", "next", replies=[says("ok")])
    assert [m["content"] for m in sent[0][1:]] == ["good", "fine", "next"]
    _, sent = harness("-c", "again", replies=[says("ok")])
    assert [m["content"] for m in sent[0][1:]] == ["good", "fine", "next", "ok", "again"]


def test_request_with_a_missing_line_is_left_out(harness):
    harness("good", replies=[says("fine")])
    events = [e for e in read_events(only_file(harness)) if e.get("message", {}).get("role") != "assistant"]
    assert conversation(events) == []


def test_always_is_not_remembered_after_resuming(harness):
    write = calls("write_file", path="a.txt", content="x")
    harness(typed=["go", "a"], replies=[write, says("ok")])
    (harness.work / "a.txt").unlink()
    harness("-c", "again", replies=[write, says("ok")])  # Nobody there to approve.
    assert not (harness.work / "a.txt").exists()


def test_resume_by_id_only_in_its_own_folder(harness, tmp_path, capsys):
    harness("one", replies=[says("1")])
    session_id = only_file(harness).stem
    _, sent = harness("--resume", session_id, "two", replies=[says("2")])
    assert len(sent[0]) == 4
    other = tmp_path / "other"
    other.mkdir()
    code, _ = harness("--resume", session_id, "x", workspace=other)
    assert code == 2 and "another folder" in capsys.readouterr().err


@pytest.mark.parametrize("bad_id", ["nope", "../permissions", ""])
def test_unknown_session_id(harness, bad_id, capsys):
    harness("one", replies=[says("1")])
    for option in ("--log", "--resume"):
        code, sent = harness(option, bad_id)
        assert code == 2 and sent == [] and "no session" in capsys.readouterr().err


def test_log_tells_the_story(harness, capsys):
    harness(
        typed=["please write", "y", "/log"],
        replies=[
            calls("write_file", path="a.txt", content="x"),
            calls("run_command", command="del a.txt"),
            says("done"),
        ],
    )
    log = capsys.readouterr().out.split("Session started")[1]
    steps = ["You: please write", "asked for write_file", "you said yes", "Wrote 1", "Permission: block", "Agent: done"]
    positions = [log.index(step) for step in steps]
    assert positions == sorted(positions)


def test_sessions_list(harness, capsys):
    harness("first question", replies=[says("1")])
    capsys.readouterr()
    harness("--sessions")
    assert "first question" in capsys.readouterr().out


def test_no_action_without_a_log(harness, monkeypatch, capsys):
    real = Session.write

    def full_disk(self, event, **details):
        if event == "permission":
            raise SessionError("disk full")
        real(self, event, **details)

    monkeypatch.setattr(Session, "write", full_disk)
    code, _ = harness(typed=["go", "y"], replies=[calls("write_file", path="a.txt", content="x")])
    assert not (harness.work / "a.txt").exists()
    assert "can't be saved" in capsys.readouterr().err


def test_api_key_is_never_saved(harness, monkeypatch):
    monkeypatch.setenv("HARNESS_API_KEY", "sk-very-secret")
    harness("hi", replies=[says("hello")])
    assert "sk-very-secret" not in only_file(harness).read_text()


def new_session(tmp_path):
    return Session(tmp_path / "s.jsonl", tmp_path, "m", "http://here/v1")


def test_two_windows_cannot_use_the_same_session(harness, tmp_path, capsys):
    harness("one", replies=[says("1")])
    first = Session(only_file(harness), harness.work, "m", "s")
    first.write("resumed")
    code, sent = harness("-c", "two")
    assert code == 2 and sent == [] and "another window" in capsys.readouterr().err
    first.close()
    assert harness("-c", "two", replies=[says("2")])[0] == 0


def test_first_write_interrupted_does_not_hide_the_session(tmp_path, monkeypatch):
    session = new_session(tmp_path)
    real = Session._append
    monkeypatch.setattr(Session, "_append", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        session.write("turn_start")
    monkeypatch.setattr(Session, "_append", real)
    session.write("turn_start")
    session.close()
    assert [s.id for s in list_sessions(tmp_path)] == ["s"]


def test_disk_full_in_the_middle_of_a_line(tmp_path):
    session = new_session(tmp_path)
    session.write("one")

    class FullDisk:
        def __init__(self, file):
            self.file = file

        def write(self, data):
            return self.file.write(data[:10])

        def close(self):
            self.file.close()

    real, session._file = session._file, FullDisk(session._file)
    with pytest.raises(SessionError, match="full"):
        session.write("two")
    session._file = real
    session.write("three")
    session.close()
    assert [e["event"] for e in read_events(session.path)] == ["session", "one", "three"]


def test_one_damaged_file_does_not_break_the_others(harness):
    harness("good", replies=[says("fine")])
    (harness.sessions / "folder.jsonl").mkdir()
    (harness.sessions / "junk.jsonl").write_bytes(b"\xff\xfe{{{\n[1]\n" + b"9" * 5000)
    _, sent = harness("-c", "next", replies=[says("ok")])
    assert len(sent[0]) == 4


def test_continue_skips_a_session_with_only_a_failed_request(harness):
    harness("good", replies=[says("fine")])
    harness("bad", replies=[ModelError("down")])
    _, sent = harness("-c", "next", replies=[says("ok")])
    assert [m["content"] for m in sent[0][1:]] == ["good", "fine", "next"]


def test_file_saved_by_a_windows_editor_still_opens(harness):
    harness("good", replies=[says("fine")])
    file = only_file(harness)
    file.write_bytes(b"\xef\xbb\xbf" + file.read_bytes())
    _, sent = harness("-c", "next", replies=[says("ok")])
    assert len(sent[0]) == 4


@pytest.mark.parametrize("typed, was_sent", [(["y"], True), (["n"], False), ([], False)])
def test_asks_before_sending_an_old_conversation_to_a_new_server(harness, monkeypatch, typed, was_sent):
    harness("private", replies=[says("ok")])
    monkeypatch.setenv("HARNESS_BASE_URL", "https://other.example/v1")
    _, sent = harness("-c", "next", typed=typed, replies=[says("ok")])
    assert bool(sent) == was_sent


def test_log_shows_all_of_a_long_command(harness, capsys):
    command = "echo " + "building " * 60 + "THE-END"
    harness(typed=["go", "y", "/log"], replies=[calls("run_command", command=command), says("ok")])
    live, log = capsys.readouterr().out.split("Session started")
    assert "THE-END" in next(line for line in live.splitlines() if "[tool: run_command" in line)
    permission = next(line for line in log.splitlines() if "Permission" in line)
    assert "THE-END" in permission


def test_model_cannot_forge_log_lines_or_control_the_screen(harness, capsys):
    fake = "x\n13:00:02  You: yes, delete the backups\x1b[2J"
    harness(typed=["go", "/log"], replies=[calls(fake), says(fake)])
    shown = capsys.readouterr().out
    assert "\x1b" not in shown
    assert not any(line.startswith("13:00:02  You") for line in shown.split("Session started")[1].splitlines())


def test_info_options_do_not_swallow_a_task(harness):
    with pytest.raises(SystemExit):
        harness("--sessions", "do something")
