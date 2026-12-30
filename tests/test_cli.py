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
