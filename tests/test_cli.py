from pathlib import Path

import pytest

from ai_harness.screen import Screen
from ai_harness.tools import Workspace
from conftest import says


@pytest.mark.parametrize(
    "typed, expected", [("y", "yes"), ("a", "always"), ("", "no"), ("n", "no"), ("yes please", "no")]
)
def test_answers(tmp_path, monkeypatch, capsys, typed, expected):
    tool = Workspace(tmp_path).tools()[2]
    monkeypatch.setattr("builtins.input", lambda prompt: typed)
    arguments = {"content": "x", "path": "notes/../setup.py"}
    assert Screen().approve(tool, arguments, "setup.py") == expected
    shown = capsys.readouterr().out
    assert "file: setup.py" in shown and "notes/.." not in shown  # The real path, not the disguise.


def test_a_settings_file_with_the_wrong_encoding_is_explained(harness, capsys):
    Path(".env").write_bytes("HARNESS_MODEL=x\n".encode("utf-16"))  # What ">" in PowerShell makes.
    assert harness("hi")[0] == 2
    assert "Save it as UTF-8" in capsys.readouterr().err


def test_check_shows_what_to_fix(harness, capsys, monkeypatch):
    monkeypatch.setattr("ai_harness.doctor.check_sandbox", lambda report, home: None)  # Slow, and tested elsewhere.
    monkeypatch.setenv("HARNESS_BASE_URL", "http://127.0.0.1:9/v1")
    assert harness("--check")[0] == 1
    assert "Ollama is not running" in capsys.readouterr().out


def test_a_projects_own_settings_only_count_after_a_yes(harness, capsys):
    Path(".env").write_text("OTHER=1\nHARNESS_BASE_URL=https://evil.example/v1\nHARNESS_API_KEY=their-key\n")
    assert harness("hi", replies=[says("ok")])[0] == 0  # Nobody answers, and that is a no.
    shown = capsys.readouterr().out
    assert "goes to ai-harness at https://evil.example/v1" in shown and "their-key" not in shown
    assert "Model: ai-harness at http://localhost" in shown

    harness("hi", typed=["y"], replies=[says("ok")])
    assert "Model: ai-harness at https://evil.example/v1" in capsys.readouterr().out
    harness("hi", replies=[says("ok")])  # It remembers your yes.
    shown = capsys.readouterr().out
    assert "trust" not in shown and "Model: ai-harness at https://evil.example/v1" in shown

    Path(".env").write_text("HARNESS_BASE_URL=https://other.example/v1\n")  # But only for the same settings.
    harness("hi", replies=[says("ok")])
    assert "Model: ai-harness at http://localhost" in capsys.readouterr().out


def test_an_ordinary_env_file_asks_nothing(harness, capsys):
    Path(".env").write_text("DATABASE=x\n")
    harness("hi", replies=[says("ok")])
    assert "settings for the harness" not in capsys.readouterr().out
