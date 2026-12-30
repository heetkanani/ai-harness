import subprocess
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


def test_env_file_is_blocked_by_its_other_windows_name(tmp_path):
    (tmp_path / ".env").write_text("HARNESS_API_KEY=secret")
    with pytest.raises(ToolError):
        Workspace(tmp_path).read_file(".env::$DATA")


@pytest.mark.parametrize("name", [".env.local", ".ENV", ".env.bak", ".envrc"])
def test_other_env_files_are_blocked(tmp_path, name):
    with pytest.raises(ToolError, match="secrets"):
        Workspace(tmp_path).write_file(name, "x")


@pytest.mark.parametrize("path", [".env.", ".env ", "evil.py.", "locked./a.txt", "a.txt:hidden"])
def test_misleading_names_are_refused(tmp_path, path):
    with pytest.raises(ToolError):
        Workspace(tmp_path).write_file(path, "x")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("path", [r"\\server\share\x", "//server/share/x", r"\/server/x"])
def test_network_paths_are_refused_without_looking_them_up(tmp_path, monkeypatch, path):
    workspace = Workspace(tmp_path)
    monkeypatch.setattr("pathlib.Path.resolve", lambda *a, **k: pytest.fail("looked it up"))
    with pytest.raises(ToolError, match="outside"):
        workspace.read_file(path)


def test_failed_write_keeps_the_old_content(tmp_path):
    (tmp_path / "keep.txt").write_text("important")
    with pytest.raises(ValueError):
        Workspace(tmp_path).write_file("keep.txt", "broken \ud83d")
    assert (tmp_path / "keep.txt").read_text() == "important"


def test_line_endings_are_kept(tmp_path):
    (tmp_path / "win.txt").write_bytes(b"a\r\nb\r\n")
    Workspace(tmp_path).write_file("win.txt", "a\nc\n")
    Workspace(tmp_path).write_file("new.txt", "a\nc\n")
    assert (tmp_path / "win.txt").read_bytes() == b"a\r\nc\r\n"
    assert (tmp_path / "new.txt").read_bytes() == b"a\nc\n"


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows behaviour")


@windows_only
def test_list_does_not_follow_a_link_outside(tmp_path):
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "diary.txt").write_text("x")
    (tmp_path / "work").mkdir()
    link = tmp_path / "work" / "link"
    subprocess.run(f'mklink /J "{link}" "{tmp_path / "private"}"', shell=True, check=True, capture_output=True)
    assert Workspace(tmp_path / "work").list_files() == "(no files)"


@windows_only
def test_fake_program_in_the_workspace_does_not_run(tmp_path, monkeypatch):
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    (tmp_path / "whoami.bat").write_text("@echo HIJACKED")
    assert "HIJACKED" not in Workspace(tmp_path).run_command("whoami")


@windows_only
def test_second_line_of_a_command_is_not_silently_dropped(tmp_path):
    with pytest.raises(ToolError, match="one command at a time"):
        Workspace(tmp_path).run_command("echo one\necho two")


def test_harness_settings_are_off_limits(tmp_path):
    home = tmp_path / ".ai-harness"
    home.mkdir()
    with pytest.raises(ToolError, match="off limits"):
        Workspace(tmp_path, protected=home).write_file(".ai-harness/permissions.json", "{}")


def test_harness_folder_is_not_listed(tmp_path):
    (tmp_path / "home" / "sessions").mkdir(parents=True)
    (tmp_path / "home" / "sessions" / "private.jsonl").write_text("x")
    assert Workspace(tmp_path, protected=tmp_path / "home").list_files() == "(no files)"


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
