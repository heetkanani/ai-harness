"""MCP servers and the sandbox in the real program, with a scripted fake model."""

import json
from pathlib import Path

import pytest
from conftest import calls, says

from ai_harness import cli, doctor
from ai_harness.sandbox import SandboxError
from ai_harness.tools import ToolError

EXAMPLE = Path(__file__).parent.parent / "examples" / "mcp" / "notes_server.py"
ADD = calls("notes__add_note", text="buy milk")


@pytest.fixture
def notes(harness, tmp_path):
    """The example server. Returns its notes file."""
    save(harness, {"notes": {"command": "{python}", "args": [str(EXAMPLE), str(tmp_path / "notes.txt")]}})
    return tmp_path / "notes.txt"


def save(harness, servers, file="mcp.json", key="mcpServers"):
    home = harness.sessions.parent
    home.mkdir(exist_ok=True)
    (home / file).write_text(json.dumps({key: servers}), encoding="utf-8")


def test_an_outside_tool_asks_first(harness, notes, capsys):
    harness(typed=["/mcp", "save it", "n", "save it", "y", "/exit"], replies=[ADD, ADD, says("Saved")])
    shown = capsys.readouterr().out
    assert "notes: working, 2 tools" in shown and "text: buy milk" in shown
    assert notes.read_text() == "buy milk\n"  # Once: the first time you said no.


def test_a_helper_can_use_it_and_a_rule_can_allow_it(harness, notes, capsys):
    save(harness, ["notes__add_note"], "permissions.json", "allow")
    code, _ = harness("go", replies=[calls("delegate", task="t"), ADD, says("report"), says("ok")])
    assert code == 0 and notes.read_text() == "buy milk\n"
    assert "Allow this?" not in capsys.readouterr().out


def test_a_broken_server_is_reported_and_a_broken_file_stops(harness, capsys):
    save(harness, {"bad": {"command": "no-such-program"}})
    code, _ = harness("hi", replies=[says("hello")])
    assert code == 0 and "MCP: bad:" in capsys.readouterr().out
    save(harness, {"bad": {}})
    assert harness("hi")[0] == 2
    assert "Problem with your MCP servers" in capsys.readouterr().err


class FakeSandbox:
    name, shell = "a fake one", "sh in a sandbox"

    def run(self, command, root, timeout):
        if command == "break":
            raise SandboxError("it broke")
        return 0, f"ran {command} in {root.name}"


def test_sandbox_runs_the_commands_and_the_model_is_told(harness, monkeypatch, capsys):
    monkeypatch.setattr(cli, "make_sandbox", lambda home, workspace: FakeSandbox())
    replies = [calls("run_command", command="ls\nls"), calls("run_command", command="break"), says("ok")]
    _, sent = harness("--sandbox", "go", typed=["y", "y"], replies=replies)
    assert "sh in a sandbox" in sent[0][0]["content"]
    results = [m["content"] for m in sent[-1] if m["role"] == "tool"]
    assert results[0].startswith("Exit code: 0\nran ls\nls in work\n") and results[1] == "Error: it broke"
    assert "Sandbox: commands run in a fake one" in capsys.readouterr().out


def test_no_sandbox_means_no_start(harness, monkeypatch, capsys):
    def missing(home, workspace):
        raise SandboxError("not installed")

    monkeypatch.setattr(cli, "make_sandbox", missing)
    code, sent = harness("--sandbox", "go")
    assert code == 2 and sent == [] and "not installed" in capsys.readouterr().err


@pytest.mark.parametrize("works", [True, False])
def test_the_setup_check_never_needs_a_sandbox(monkeypatch, capsys, tmp_path, works):
    def make(home, workspace):
        if not works:
            raise SandboxError("not installed")
        return FakeSandbox()

    monkeypatch.setattr(doctor, "make_sandbox", make)
    report = doctor.Report()
    doctor.check_sandbox(report, tmp_path)
    assert report.problems == 0
    assert ("OK   The sandbox works" if works else "SKIP The sandbox.") in capsys.readouterr().out
    assert issubclass(SandboxError, ToolError)  # So a problem during a command is told to the model.
