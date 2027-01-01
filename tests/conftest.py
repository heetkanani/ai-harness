"""Shared test tools: run the real program with a scripted fake model."""

import json
import sys

import pytest

from ai_harness import cli
from ai_harness.model import Reply


def says(text):
    return Reply({"role": "assistant", "content": text}, input_tokens=5, output_tokens=2)


def calls(name, /, **arguments):
    call = {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}
    return Reply({"role": "assistant", "content": "", "tool_calls": [call]})


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    """No test may read or change the real folder of the harness, such as your settings.env."""
    monkeypatch.setenv("HARNESS_HOME", str(tmp_path / "home"))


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
            print(prompt, end="")  # As the real one does, so tests can see the questions.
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
