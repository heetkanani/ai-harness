from pathlib import Path

import pytest

from ai_harness.cli import ask_approval
from ai_harness.tools import Workspace


@pytest.mark.parametrize(
    "typed, expected", [("y", "yes"), ("a", "always"), ("", "no"), ("n", "no"), ("yes please", "no")]
)
def test_answers(tmp_path, monkeypatch, capsys, typed, expected):
    tool = Workspace(tmp_path).tools()[2]
    monkeypatch.setattr("builtins.input", lambda prompt: typed)
    arguments = {"content": "x", "path": "notes/../setup.py"}
    assert ask_approval(tool, arguments, "setup.py") == expected
    shown = capsys.readouterr().out
    assert "file: setup.py" in shown and "notes/.." not in shown  # The real path, not the disguise.


def test_a_settings_file_with_the_wrong_encoding_is_explained(harness, capsys):
    Path(".env").write_bytes("HARNESS_MODEL=x\n".encode("utf-16"))  # What ">" in PowerShell makes.
    assert harness("hi")[0] == 2
    assert "Save it as UTF-8" in capsys.readouterr().err


def test_check_shows_what_to_fix(harness, capsys, monkeypatch):
    monkeypatch.setenv("HARNESS_BASE_URL", "http://127.0.0.1:9/v1")
    assert harness("--check")[0] == 1
    assert "Ollama is not running" in capsys.readouterr().out
