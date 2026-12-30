import sys

import pytest

from ai_harness import tools
from ai_harness.tools import ToolError, Workspace


@pytest.mark.parametrize("path", ["../outside.txt", "a/../../outside.txt", "C:/Windows/win.ini", "/etc/passwd"])
def test_cannot_leave_the_workspace(tmp_path, path):
    (tmp_path / "work").mkdir()
    workspace = Workspace(tmp_path / "work")
    if sys.platform != "win32" and path.startswith("C:"):
        pytest.skip("Windows path")
    with pytest.raises(ToolError, match="outside the workspace"):
        workspace.write_file(path, "x")


def test_env_file_is_blocked(tmp_path):
    (tmp_path / ".env").write_text("HARNESS_API_KEY=secret")
    with pytest.raises(ToolError, match="secrets"):
        Workspace(tmp_path).read_file(".env")


def test_write_read_and_list(tmp_path):
    workspace = Workspace(tmp_path)
    workspace.write_file("notes/a.txt", "héllo")
    assert workspace.read_file("notes/a.txt") == "héllo"
    assert workspace.list_files() == "notes/a.txt"


def test_long_files_are_cut(tmp_path):
    (tmp_path / "big.txt").write_text("x" * 20_000)
    assert "[cut:" in Workspace(tmp_path).read_file("big.txt")


def test_command_runs_in_workspace_without_the_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_API_KEY", "secret")
    (tmp_path / "show.py").write_text(
        "import os; print(os.getcwd()); print(os.environ.get('HARNESS_API_KEY'))"
    )
    output = Workspace(tmp_path).run_command(f'"{sys.executable}" show.py')
    assert "Exit code: 0" in output
    assert tmp_path.name in output
    assert "None" in output and "secret" not in output


def test_slow_command_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "COMMAND_TIMEOUT_SECONDS", 1)
    (tmp_path / "slow.py").write_text("import time; time.sleep(30)")
    with pytest.raises(ToolError, match="longer than"):
        Workspace(tmp_path).run_command(f'"{sys.executable}" slow.py')
