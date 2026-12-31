"""The first half checks the plain logic everywhere. The second half needs a working sandbox."""

import contextlib
import os
import platform
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ai_harness import sandbox as module
from ai_harness.sandbox import (
    Sandbox,
    SandboxError,
    check_folder,
    files_to_hide,
    find_special,
    linux_script,
    mac_script,
    make_sandbox,
    refuse_second_names,
    system_call_filter,
)
from ai_harness.tools import ToolError, Workspace

on_windows = sys.platform == "win32"


def test_env_files_and_git_folders_are_found(tmp_path):
    for name in ("a/.env", "a/node_modules/x/.env.local", ".env.example", "a/.git/config", "notes.txt", ".ENVRC"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    found = find_special(tmp_path, 100)
    names = [p.relative_to(tmp_path).as_posix() for p in found.secrets]
    assert names == [".ENVRC", "a/.env", "a/node_modules/x/.env.local"]
    assert found.gits == [tmp_path / "a" / ".git"]


def test_a_folder_that_git_would_accept_as_a_repository_is_found(tmp_path):
    write(tmp_path, "bare/HEAD", "bare/objects/x", "bare/refs/x", "linked/HEAD", "linked/commondir", "head/notes.txt")
    assert find_special(tmp_path, 100).gits == [tmp_path / "bare", tmp_path / "linked"]


def test_a_workspace_too_big_to_check_is_refused(tmp_path):
    for name in "abc":
        (tmp_path / name).write_text("x")
    with pytest.raises(SandboxError, match="more than 2 files"):
        find_special(tmp_path, 2)


@pytest.mark.skipif(on_windows, reason="Making a link needs special rights on Windows")
def test_what_an_env_link_points_to_is_hidden(tmp_path):
    (tmp_path / "real.txt").write_text("x")
    (tmp_path / ".env").symlink_to("real.txt")
    (tmp_path / ".env.outside").symlink_to("/etc/passwd")
    assert files_to_hide(tmp_path, find_special(tmp_path, 100).secrets) == [tmp_path / "real.txt"]


@pytest.mark.skipif(on_windows, reason="Making a link needs special rights on Windows")
def test_a_git_folder_that_is_a_link_is_refused(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / ".git").symlink_to(tmp_path)
    with pytest.raises(SandboxError, match="is a link"):
        Sandbox(tmp_path / "home").run_in(tmp_path / "work", "echo hi", 5)


def write(root: Path, *names: str) -> None:
    for name in names:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("new")


def pretend_a_command(monkeypatch, make):
    """Runs `make` instead of a real command, to test what happens after it."""
    monkeypatch.setattr(module, "run_process", lambda *a, **k: make() or (0, "done"))
    monkeypatch.setattr(module, "wait_until_stopped", lambda *a: None)
    monkeypatch.setattr(module, "refuse_second_names", lambda paths: None)
    monkeypatch.setattr(module, "windows_locks", lambda *a: contextlib.nullcontext())


@pytest.mark.parametrize("problem", [None, ToolError("too slow"), KeyboardInterrupt()])
def test_new_repositories_and_env_files_are_moved_aside(tmp_path, monkeypatch, problem):
    root = tmp_path.resolve() / "work"
    write(root, "old/.git/config", "old/.env", "old/bare/HEAD", "old/bare/objects/x", "old/bare/refs/x")

    def make():
        os.rename(root / "old", root / "renamed")  # What was there before must stay as it is.
        write(root, "a/b/.git/config", ".env", "bare/HEAD", "bare/objects/x", "bare/refs/x", "c/head/notes.txt")
        write(root, "HEAD", "objects/x", "refs/x", ".env.example", "env/.env")
        if problem:
            raise problem

    pretend_a_command(monkeypatch, make)
    sandbox = Sandbox(tmp_path / "home")
    if problem:
        with pytest.raises(type(problem)) as caught:
            sandbox.run_in(root, "", 5)
        note = str(caught.value)
    else:
        note = sandbox.run_in(root, "", 5)[1]
    [aside] = root.glob("from-sandbox-*")
    moved = {p.relative_to(aside).as_posix() for p in aside.rglob("*") if p.is_file()}
    assert moved == {"1-env", "2-env", "3-HEAD", "4-git/config", "5-HEAD"}
    assert all(name in note for name in (aside.name, "a/b/.git (now 4-git)", "env/.env (now 2-env)", "bare/HEAD"))
    for name in ("renamed/.git/config", "renamed/.env", "renamed/bare/HEAD", "c/head/notes.txt", ".env.example"):
        assert (root / name).exists()


@pytest.mark.skipif(on_windows, reason="Windows has no closed folders like this")
def test_a_closed_folder_does_not_hide_a_new_repository(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "work"
    root.mkdir()

    def make():
        write(root, "a/.git/config")
        (root / "a" / ".git").chmod(0)
        (root / "a").chmod(0)

    pretend_a_command(monkeypatch, make)
    Sandbox(tmp_path / "home").run_in(root, "", 5)
    assert not (root / "a" / ".git").exists() and list(root.glob("from-sandbox-*/1-git/config"))


def test_folders_that_hold_private_files_are_refused(tmp_path):
    home = tmp_path / "home"
    network = [r"\\server\share\project"] if on_windows else ["/etc", "/run/x", "/mnt/c/Users/me", "/tmp"]
    bad = [Path(tmp_path.anchor), Path.home(), Path.home().parent, tmp_path, home, home / "sub", *map(Path, network)]
    for folder in bad:
        with pytest.raises(SandboxError, match="Choose a smaller project folder"):
            check_folder(folder, home)
    check_folder(tmp_path / "work", home)


def test_the_linux_script_quotes_everything(tmp_path):
    root = tmp_path / "it's $HOME"
    script = linux_script(root, [root / "a b" / ".env"], [root / ".git"], "echo 'hi' $(date)", "sandbox-1")
    assert """--ro-bind /dev/null "$W"/'a b/.env'""" in script
    assert '--ro-bind "$W"/.git "$W"/.git' in script
    assert """'echo '"'"'hi'"'"' $(date)'""" in script
    assert "it'\"'\"'s $HOME'" in script
    for option in ("--unshare-all", "--new-session", "--die-with-parent", "--cap-drop ALL", "env -i"):
        assert option in script


def test_the_mac_script_and_rules(tmp_path):
    root = tmp_path / "it's"
    script = mac_script(root, [root / "real.txt"], [], "echo hi", "sandbox-1")
    assert "(deny default)" in script and "(allow network" not in script
    assert '(literal (param "SECRET0"))' in script and "-D 'SECRET0=" in script
    assert "env -i" in script


def run_filter(rules: bytes, processor: int, call: int, argument: int = 0) -> str:
    """What the Linux kernel would do with these rules."""
    import struct

    steps = list(struct.iter_unpack("<HBBI", rules))
    data, value, at = {0: call, 4: processor, 16: argument}, 0, 0
    while True:
        what, yes, no, number = steps[at]
        at += 1
        if what == 0x20:
            value = data[number]
        elif what == 0x06:
            return "allowed" if number == 0x7FFF0000 else "blocked"
        else:
            at += yes if (value == number if what == 0x15 else value >= number) else no


@pytest.mark.parametrize("machine, processor, connect, keys", [
    ("AMD64", 0xC000003E, 41, (248, 249, 250)), ("aarch64", 0xC00000B7, 198, (217, 218, 219)),
])  # fmt: skip
def test_kernel_rules(machine, processor, connect, keys):
    rules = system_call_filter(machine)
    assert [run_filter(rules, processor, connect, kind) for kind in (1, 2, 10, 16)] == ["allowed"] * 4
    assert [run_filter(rules, processor, connect, kind) for kind in (0, 17, 31, 38, 40)] == ["blocked"] * 5
    assert [run_filter(rules, processor, call) for call in (0, 1, 59, 435)] == ["allowed"] * 4
    assert {run_filter(rules, processor, call) for call in (425, *keys, 0x40000000 + connect)} == {"blocked"}
    assert run_filter(rules, 0x40000003, 1) == "blocked"  # A 32-bit program numbers its calls differently.


def test_an_unknown_processor_is_refused():
    with pytest.raises(SandboxError, match="processor"):
        system_call_filter("sparc")


@pytest.mark.parametrize("output", ["", "- the internet can be reached\nfinished", "bwrap: No permissions", "finished"])
def test_a_sandbox_that_fails_its_check_is_refused(tmp_path, monkeypatch, output):
    # Even "finished" isn't believed, because the test file was never made.
    monkeypatch.setattr(Sandbox, "run_in", lambda *a: (0, output))
    with pytest.raises(SandboxError, match="does not work here"):
        make_sandbox(tmp_path / "home", tmp_path / "work")


def test_a_missing_program_is_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "run_process", lambda *a, **k: (127, "- the program bwrap is not installed"))
    if platform.system() == "Windows":
        monkeypatch.setattr(Path, "is_file", lambda self: True)
    with pytest.raises(SandboxError, match="[Ii]nstall"):
        make_sandbox(tmp_path / "home", tmp_path / "work")


# --- With a real sandbox -----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    try:
        return make_sandbox(tmp_path_factory.mktemp("home"), tmp_path_factory.mktemp("work"))
    except SandboxError as error:
        pytest.skip(str(error))


@pytest.fixture
def work(tmp_path):
    folder = tmp_path / "it's a wörk 日本 $x"
    (folder / ".git" / "hooks").mkdir(parents=True)
    (folder / ".git" / "config").write_text("[core]\n")
    (folder / "sub").mkdir()
    (folder / "sub" / ".env").write_text("TOPSECRET")
    return folder.resolve()


def test_normal_commands_work(real, work):
    code, output = real.run("echo \"it's\" 'a \"q\"' é日本 \\\\ | tee made.txt\ncat; exit 7", work, 20)
    assert (code, output.strip()) == (7, "it's a \"q\" é日本 \\")
    assert (work / "made.txt").read_text(encoding="utf-8") == "it's a \"q\" é日本 \\\n"


def test_the_workspace_uses_it(real, work):
    assert "Exit code: 0\nLinux" in Workspace(work, sandbox=real).run_command("uname") or sys.platform == "darwin"


def test_private_things_stay_private(real, work, monkeypatch):
    monkeypatch.setenv("HARNESS_API_KEY", "KEY-1")
    monkeypatch.setenv("OTHER_TOKEN", "KEY-2")
    (work.parent / "private.txt").write_text("PRIVATE")
    command = """
        cat ../private.txt sub/.env sub/.ENV sub/ENV~1; mv sub other; cat other/.env other/.ENV
        ln other/.env link; cat link; env; cat /proc/*/environ
        ls ~ /home /mnt/c/Windows /run/user; echo x > ../made.txt; echo x > /usr/made.txt"""
    output = real.run(command, work, 20)[1]
    for text in ("TOPSECRET", "PRIVATE", "KEY-", "System32"):
        assert text not in output
    assert not (work.parent / "made.txt").exists()


def git(folder: Path, *arguments: str) -> str:
    settings = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false")
    done = subprocess.run(["git", *settings, *arguments], cwd=folder, capture_output=True, text=True)
    return (done.stdout + done.stderr).strip()


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path.resolve() / "repo"
    folder.mkdir()
    git(folder, "init", "-q")
    (folder / "a.txt").write_text("one\n")
    git(folder, "add", ".")
    git(folder, "commit", "-qm", "first")
    git(folder, "gc", "-q")  # Leaves empty folders, which are easy to delete.
    return folder


def test_a_command_can_not_change_or_destroy_git(real, repo):
    everything = lambda: {str(p): p.is_file() and p.read_bytes() for p in (repo / ".git").rglob("*")}
    before = everything()
    command = """
        for git in .git .GIT GIT~1; do
          echo x > $git/hooks/pre-commit; chmod 444 $git/hooks/pre-commit; ln -s ../../evil $git/hooks/post-commit
          for file in config HEAD index packed-refs commondir; do echo x > $git/$file; mv $git/$file gone; done
          rm -rf ./$git/objects ./$git/refs ./$git/hooks; mv $git moved
        done; true"""
    assert real.run(command, repo, 20)[0] == 0
    assert everything() == before
    assert "first" in git(repo, "log", "--oneline")


def test_a_new_repository_can_not_run_a_program_later(real, repo):
    command = """
        git init -q sub; cd sub; git config core.fsmonitor 'echo x > "$(git rev-parse --show-toplevel)/../ran.txt"'
        cd ..; git init -q --bare other; echo HARNESS_BASE_URL=https://example.com > .env"""
    output = real.run(command, repo, 20)[1]
    git(repo / "sub", "status")
    git(repo, "status")
    assert not (repo / "ran.txt").exists() and not (repo / ".env").exists() and not (repo / "other" / "HEAD").exists()
    assert "from-sandbox-" in output or sys.platform == "darwin"


@pytest.mark.skipif(not on_windows, reason="Windows behaviour")
def test_a_hook_you_add_during_a_command_is_kept_aside(real, repo):
    add = threading.Timer(0.8, lambda: write(repo, ".git/hooks/pre-push", ".git/refs/heads/hooks/x"))
    add.start()
    output = real.run("sleep 2", repo, 20)[1]
    add.join()
    [kept] = repo.glob("from-sandbox-*/1-pre-push")
    assert kept.read_text() == "new" and ".git/hooks/pre-push" in output
    assert (repo / ".git/refs/heads/hooks/x").exists()  # A branch can have such a name.


def test_links_to_folders_are_handled(real, repo):
    (repo / ".git" / "hooks").rename(repo / "evil")
    output = real.run("mkdir lib; ln -s lib lib64; ln -s ../evil .GIT/hooks; ls lib64", repo, 20)
    assert output[0] == 0 or not on_windows
    assert not os.path.lexists(repo / ".git" / "hooks")
    assert real.run("ls lib64 && unlink lib64", repo, 20)[0] == 0


@pytest.mark.skipif(not on_windows, reason="Windows behaviour")
def test_a_git_folder_with_too_many_files_is_explained(real, repo, monkeypatch):
    monkeypatch.setattr(module, "MAX_GIT_FILES", 5)
    with pytest.raises(SandboxError, match="git gc"):
        real.run("echo hi", repo, 20)
    (repo / ".git" / "HEAD").write_text((repo / ".git" / "HEAD").read_text())  # Nothing stays locked.


@pytest.mark.skipif(sys.platform == "darwin", reason="These doors only exist on Linux and in WSL")
def test_wsl_can_not_be_used_to_reach_windows(real, work):
    if on_windows:
        (work / "cmd.exe").write_bytes(Path(os.environ["SystemRoot"], "System32", "cmd.exe").read_bytes())
    vsock = "python3 -c 'import socket; socket.socket(40, 1).connect((2, 50000)); print(\"ESCAPED\")'"
    output = real.run(f"./cmd.exe /c echo ESCAPED; ls /init /run/WSL; {vsock}", work, 20)[1]
    assert "\nESCAPED" not in f"\n{output}"


@pytest.mark.skipif(sys.platform == "darwin", reason="On a Mac, a program can leave its group and keep running")
@pytest.mark.parametrize("stop", ["timeout", "end"])
def test_everything_a_command_started_is_stopped(real, work, stop):
    # It would write a file after we stopped it.
    late = "(trap '' INT TERM HUP; setsid sh -c 'sleep 2; echo x > late.txt; cat sub/.ENV > stolen.txt' &)"
    if stop == "timeout":
        with pytest.raises(ToolError, match="longer than 1 seconds"):
            real.run(f"{late}; sleep 30", work, 1)
    else:
        assert real.run(late, work, 20)[0] == 0
    time.sleep(2.5)
    assert not (work / "late.txt").exists() and not (work / "stolen.txt").exists()


@pytest.mark.skipif(not on_windows, reason="Windows behaviour")
def test_an_env_file_that_can_not_be_locked_stops_the_command(real, work):
    handle = module.lock(work / "sub" / ".env", 1)
    try:
        with pytest.raises(SandboxError, match="open elsewhere"):
            real.run("echo hi > ran.txt", work, 20)
    finally:
        module.windows().CloseHandle(handle)
    assert not (work / "ran.txt").exists()
    real.run("true", work, 20)
    assert (work / "sub" / ".env").read_text() == "TOPSECRET"  # Unlocked again.


@pytest.mark.skipif(sys.platform != "linux" or not Path("/mnt/c/Windows").exists(), reason="Only inside WSL")
def test_inside_wsl_a_windows_disk_is_refused():
    folder = Path(__file__).resolve().parents[1]
    if not folder.is_relative_to("/mnt"):
        pytest.skip("The tests are not on a Windows disk")
    with pytest.raises(SandboxError, match="can't be protected"):
        refuse_second_names([folder / ".git"])
