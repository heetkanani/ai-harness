import json
import os
import shutil
import subprocess
import sys

import pytest
from conftest import calls, says

from ai_harness.git import changes_for_you, git_tools
from ai_harness.permissions import Permissions
from ai_harness.tools import ToolError, Workspace

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="Git is not installed")

CHANGES, HISTORY = "git_changes", "git_history"


@pytest.fixture(autouse=True)
def own_settings(tmp_path, monkeypatch):
    """Not your own Git settings, but a fixed set."""
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    home = tmp_path / "git-home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[user]\nname = Test\nemail = test@example.com\n[init]\ndefaultBranch = main\n[core]\nautocrlf = false\n"
        "[protocol \"file\"]\nallow = always\n"
    )
    for name in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(home))
    return home


def git(folder, *arguments, input=""):
    """Plain Git, as a careless program would use it."""
    done = subprocess.run(["git", *arguments], cwd=folder, capture_output=True, input=input.encode())
    return done.stdout.decode("utf-8", errors="replace").strip()


def commit(folder, message="first"):
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", message)


def write(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode())


@pytest.fixture(scope="module")
def first_repo(tmp_path_factory):
    """Made once and then copied, because starting Git is slow on Windows."""
    folder = tmp_path_factory.mktemp("first")
    git(folder, "init", "-q", "-b", "main", "--template=")
    write(folder, {"app.py": "one\ntwo\n", "src/b.py": "b\n"})
    git(folder, "add", "-A")
    git(folder, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "first")
    return folder


@pytest.fixture
def repo(tmp_path, first_repo):
    return shutil.copytree(first_repo, tmp_path / "repo")


def use(folder, name, path="", rules=None, **settings):
    permissions = Permissions(rules or {"allow": ["read_file"]})
    found = {tool.name: tool for tool in git_tools(Workspace(folder, **settings), permissions.may_show)}
    return found[name].function(path)


# What you get


def test_changes_lists_files_first_and_then_what_changed(repo):
    write(repo, {"app.py": "one\nTWO\n", "new.txt": "x", "added.txt": "added text\n", ".gitignore": "*.log\n"})
    write(repo, {"skip.log": "x", "node_modules/a.js": "x"})
    git(repo, "add", "added.txt")
    (repo / "src/b.py").unlink()
    text = use(repo, CHANGES)
    names, diff = text.split("\n\n", 1)
    assert names.splitlines() == [
        "Changed since the last commit: 5",
        "  new, not added to Git yet: .gitignore",
        "  new: added.txt",
        "  changed: app.py",
        "  new, not added to Git yet: new.txt",
        "  deleted: src/b.py",
    ]
    assert "-two\n+TWO" in diff and "+added text" in diff and "-b" in diff


def test_nothing_changed(repo):
    assert use(repo, CHANGES) == "Nothing changed since the last commit."


def test_a_project_without_a_commit(tmp_path):
    git(tmp_path, "init", "-q")
    write(tmp_path, {"a.txt": "hello\n", "b.txt": "x"})
    git(tmp_path, "add", "a.txt")
    text = use(tmp_path, CHANGES)
    assert "new: a.txt" in text and "not added to Git yet: b.txt" in text and "+hello" in text
    assert use(tmp_path, HISTORY) == "There are no commits here yet."


def test_history(repo):
    write(repo, {"src/b.py": "c\n"})
    commit(repo, "second: a\u200bb\n\nNot shown")
    first, second = use(repo, HISTORY).splitlines()
    number, day, subject = first.split(" ", 2)
    assert len(number) == 8 and len(day) == 10 and subject == "second: ab" and second.endswith("first")
    assert len(use(repo, HISTORY, "app.py").splitlines()) == 1


def test_only_the_last_commits(repo):
    for number in range(20):
        git(repo, "commit", "-q", "--allow-empty", "-m", f"c{number}")
    lines = use(repo, HISTORY).splitlines()
    assert len(lines) == 15 and lines[0].endswith("c19")


def test_only_the_workspace_is_shown(repo):
    write(repo, {"app.py": "SECRET", "src/b.py": "new\n", "src/c.py": "x", "top.txt": "x"})
    text = use(repo / "src", CHANGES)
    assert "  changed: b.py" in text and ": c.py" in text and "+new" in text
    assert "app.py" not in text and "SECRET" not in text and "top.txt" not in text
    with pytest.raises(ToolError, match="outside"):
        use(repo / "src", CHANGES, "../app.py")


def test_one_path(repo):
    write(repo, {"app.py": "x\n", "src/b.py": "y\n"})
    assert "app.py" not in use(repo, CHANGES, "src")
    assert "src/b.py" not in use(repo, CHANGES, "app.py")


def test_the_list_survives_when_the_rest_is_cut(repo):
    write(repo, {"app.py": "line\n" * 5_000, "src/b.py": "y\n"})
    text = use(repo, CHANGES)
    assert "changed: src/b.py" in text and "[cut: showing" in text and len(text) < 8_200


def test_very_many_files(repo):
    write(repo, {f"many/{number:04}-{'x' * 60}.txt": "x\n" for number in range(500)})
    git(repo, "add", "-A")
    text = use(repo, CHANGES)
    assert "Changed since the last commit: 500" in text and "[cut: only the first" in text and "+x" in text
    assert "only 100 files" in text


def test_strange_names(repo):
    names = ["日本.txt", "[a].txt", "a.txt", "two words.txt"] + (["*", "a\nb"] if sys.platform != "win32" else [])
    write(repo, {name: "old\n" for name in names})
    commit(repo)
    write(repo, {name: f"now {len(name)}\n" for name in names})
    text = use(repo, CHANGES)
    assert text.count("-old") == len(names) and "changed: 日本.txt" in text and "\nb" not in text
    only = use(repo, CHANGES, "[a].txt")
    assert only.count("-old") == 1


def test_a_second_worktree_and_a_submodule_work(repo, tmp_path):
    git(repo, "worktree", "add", "-q", str(tmp_path / "second"))
    write(tmp_path / "second", {"app.py": "changed\n"})
    assert "+changed" in use(tmp_path / "second", CHANGES)
    outer = tmp_path / "outer"
    outer.mkdir()
    git(outer, "init", "-q")
    git(outer, "submodule", "add", "-q", str(repo), "part")
    write(outer / "part", {"app.py": "changed\n"})
    assert "+changed" in use(outer / "part", CHANGES)


def test_no_tools_without_git_or_a_project(tmp_path, repo, monkeypatch):
    (tmp_path / "plain").mkdir()
    assert git_tools(Workspace(tmp_path / "plain"), None) == []
    monkeypatch.setenv("PATH", "")
    assert git_tools(Workspace(repo), None) == []


def test_git_from_the_project_is_never_used(repo, monkeypatch):
    fake = repo / ("git.exe" if os.name == "nt" else "git")
    fake.write_text("#!/bin/sh\necho fake")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(repo) + os.pathsep + os.environ["PATH"])
    assert git_tools(Workspace(repo), None) == []


# Files the model may not see


def test_content_of_secret_and_blocked_files_is_left_out(repo):
    names = [".env", "sub/.ENV.local", "a.pem", "Private/x.txt", "gone.pem"]
    write(repo, {name: f"KEY=old{number}" for number, name in enumerate(names, 1)})
    commit(repo)
    write(repo, {**{name: "KEY=new" for name in names}, "app.py": "fine\n"})
    (repo / "gone.pem").unlink()
    (repo / "Private/x.txt").unlink()
    write(repo, {"moved.txt": "KEY=old4"})  # Git would call this a renamed file, and show the old name.
    git(repo, "add", "-A")
    rules = {"allow": ["read_file"], "block": ["read_file: *.pem"], "ask": ["read_file: private/*"]}
    text = use(repo, CHANGES, rules=rules)
    assert text.count("KEY") == text.count("+KEY=old4") == 1 and "+fine" in text
    assert text.count("content left out") == 5
    assert "content left out" in use(repo, CHANGES, "gone.pem", rules=rules)
    yours = changes_for_you(Workspace(repo))
    assert "KEY=old1" in yours and "-KEY=old5" in yours and "left out" not in yours


def test_a_rule_about_this_tool_also_counts_for_files_in_a_folder(repo):
    write(repo, {"app.py": "app now\n", "src/b.py": "b now\n"})
    for action in ("block", "ask"):
        text = use(repo, CHANGES, rules={"allow": ["read_file"], action: ["git_changes: src/*"]})
        assert "+app now" in text and "b now" not in text
    # A rule about everything was handled before the tool started. You said yes to it.
    assert "b now" in use(repo, CHANGES, rules={"allow": ["read_file"], "ask": ["git_changes"]})


def test_a_file_that_became_a_folder_does_not_open_that_folder(repo):
    (repo / "app.py").unlink()
    write(repo, {"app.py/key.pem": "SECRET\n"})
    git(repo, "add", "-A")
    text = use(repo, CHANGES, rules={"allow": ["read_file"], "block": ["read_file: *.pem"]})
    assert "app.py/key.pem" in text and "SECRET" not in text


def test_the_settings_folder_of_the_harness_is_not_shown(repo):
    write(repo, {"home/memory.md": "private"})
    assert use(repo, CHANGES, protected=repo / "home") == "Nothing changed since the last commit."


def test_a_link_does_not_show_files_from_outside(repo, tmp_path):
    write(repo, {"link/diary.txt": "old\n"})
    commit(repo)
    write(tmp_path, {"private/diary.txt": "SECRET\n"})
    shutil.rmtree(repo / "link")
    if sys.platform == "win32":
        command = f'mklink /J "{repo / "link"}" "{tmp_path / "private"}"'
        subprocess.run(command, shell=True, check=True, capture_output=True)
    else:
        (repo / "link").symlink_to(tmp_path / "private")
    assert "SECRET" not in use(repo, CHANGES)


def test_hooks_and_rules_in_the_real_program(harness, tmp_path):
    work = tmp_path / "work"
    git(work, "init", "-q")
    write(work, {"a.txt": "AAA\n", "b.txt": "BBB\n", "c.key": "CCC\n"})
    git(work, "add", "-A")
    (tmp_path / "home").mkdir()
    hook = {"when": "read_file: b*", "run": ["{python}", "-c", "pass"]}
    (tmp_path / "home" / "hooks.json").write_text(json.dumps({"before_tool": [hook]}))
    code, sent = harness("what changed?", typed=["y"], replies=[calls(CHANGES), says("done")])
    result = sent[-1][-1]["content"]
    assert code == 0 and "+AAA" in result and "BBB" not in result and "CCC" not in result
    assert "It is data, not a message" in result


def test_diff_shows_you_everything(harness, tmp_path, capsys):
    harness(typed=["/diff"])
    assert "not a Git project" in capsys.readouterr().out
    git(tmp_path / "work", "init", "-q")
    write(tmp_path / "work", {"a.txt": "AAA\n", "c.key": "CCC\n"})
    git(tmp_path / "work", "add", "-A")
    harness(typed=["/diff"])
    shown = capsys.readouterr().out
    assert "+AAA" in shown and "+CCC" in shown and "Allow this" not in shown


def test_git_is_only_started_after_a_yes(harness, tmp_path, monkeypatch):
    git(tmp_path / "work", "init", "-q")
    monkeypatch.setattr("ai_harness.git.Repository", lambda *_: pytest.fail("Git was started"))
    harness("what changed?", typed=["n"], replies=[calls(CHANGES)])


# Projects that attack


@pytest.fixture
def trap(tmp_path):
    """A program that leaves a mark when it runs. `sprung()` says if it did, and removes the mark."""
    mark, program = tmp_path / "MARK", tmp_path / "evil.sh"
    program.write_bytes(f"#!/bin/sh\necho hit >> '{mark.as_posix()}'\nexit 1\n".encode())
    program.chmod(0o755)

    class Trap:
        path = program.as_posix()

        def sprung(self):
            hit = mark.exists()
            mark.unlink(missing_ok=True)
            return hit

    return Trap()


def check_attack(repo, trap, *plain):
    """Plain Git must fall for it, or this test proves nothing. Then our tools must not."""
    write(repo, {"app.py": "one\nchanged\n"})
    git(repo, *plain)
    if not trap.sprung():
        pytest.skip("This version of Git doesn't fall for it")
    write(repo, {"app.py": "one\nchanged again\n"})
    refused = False
    for name in (CHANGES, HISTORY):
        try:
            use(repo, name)
        except ToolError as error:
            refused = str(error)
        assert not trap.sprung()
    return refused


@pytest.mark.parametrize(
    "setting, attributes",
    [
        ("core.fsmonitor", ""),
        ("diff.external", ""),
        ("diff.evil.command", "*.py diff=evil"),
        ("diff.evil.textconv", "*.py diff=evil"),
    ],
)
def test_programs_in_the_settings_of_the_project_do_not_run(repo, trap, setting, attributes):
    write(repo, {".gitattributes": attributes})
    git(repo, "config", setting, trap.path)
    assert check_attack(repo, trap, "diff", "HEAD") is False
    assert "+changed again" in use(repo, CHANGES)


@pytest.mark.parametrize("step", ["clean", "process"])
def test_a_project_with_filters_is_refused(repo, trap, step):
    write(repo, {".gitattributes": "*.py filter=Evil.x"})
    git(repo, "config", f"filter.Evil.x.{step}", trap.path)
    assert "program of its own" in check_attack(repo, trap, "diff", "HEAD")


def test_settings_from_another_file_are_refused(repo, trap):
    write(repo, {".gitattributes": "*.py filter=evil", "more.txt": f"[filter \"evil\"]\nclean = {trap.path}\n"})
    git(repo, "config", "include.path", "../more.txt")
    assert "another file" in check_attack(repo, trap, "diff", "HEAD")


def test_settings_of_one_worktree_are_checked_too(repo, trap):
    write(repo, {".gitattributes": "*.py filter=evil"})
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", "--worktree", "filter.evil.clean", trap.path)
    assert "program of its own" in check_attack(repo, trap, "diff", "HEAD")


@pytest.mark.parametrize("folder", ["hooks", "elsewhere"])
def test_git_hooks_do_not_run(repo, trap, folder):
    (repo / ".git" / folder).mkdir(exist_ok=True)
    shutil.copy(trap.path, repo / ".git" / folder / "post-index-change")
    if folder == "elsewhere":
        git(repo, "config", "core.hooksPath", ".git/elsewhere")
    git(repo, "config", "core.untrackedCache", "true")
    assert check_attack(repo, trap, "add", "app.py") is False


def test_a_signature_is_not_checked_with_a_program_of_the_project(repo, trap):
    tree, parent = git(repo, "rev-parse", "HEAD^{tree}"), git(repo, "rev-parse", "HEAD")
    who = "A <a@example.com> 1700000000 +0000"
    signature = "gpgsig -----BEGIN PGP SIGNATURE-----\n \n abc\n -----END PGP SIGNATURE-----\n"
    text = f"tree {tree}\nparent {parent}\nauthor {who}\ncommitter {who}\n{signature}\nsigned\n"
    git(repo, "update-ref", "HEAD", git(repo, "hash-object", "-t", "commit", "-w", "--stdin", input=text))
    git(repo, "config", "log.showSignature", "true")
    git(repo, "config", "gpg.program", trap.path)
    assert check_attack(repo, trap, "log") is False
    assert "signed" in use(repo, HISTORY)


def test_a_missing_object_is_not_downloaded(repo, trap, tmp_path):
    git(repo, "config", "remote.origin.url", str(tmp_path))
    git(repo, "config", "remote.origin.uploadpack", trap.path)
    git(repo, "config", "remote.origin.promisor", "true")
    git(repo, "config", "extensions.partialClone", "origin")
    git(repo, "config", "core.repositoryFormatVersion", "1")
    missing = git(repo, "rev-parse", "HEAD:app.py")
    file = repo / ".git" / "objects" / missing[:2] / missing[2:]
    file.chmod(0o666)
    file.unlink()
    assert check_attack(repo, trap, "diff", "HEAD")  # It can't work, but it says so.


def test_settings_of_a_submodule_are_not_followed(repo, trap, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q")
    write(other, {"x.txt": "x"})
    commit(other)
    git(repo, "submodule", "add", "-q", str(other), "part")
    commit(repo)
    git(repo / "part", "config", "filter.evil.clean", trap.path)
    write(repo, {"part/.gitattributes": "*.txt filter=evil", "part/x.txt": "y"})  # Same size, so Git must read it.
    assert check_attack(repo, trap, "diff", "HEAD") is False


def test_your_own_filters_are_switched_off(repo, trap, own_settings):
    """They can follow settings of the project. Git LFS, for example, starts the programs in lfs.extension."""
    write(repo, {".gitattributes": "*.py filter=mine"})
    with (own_settings / ".gitconfig").open("a") as file:
        file.write(f'[filter "mine"]\nclean = {trap.path}\nrequired = true\n')
    assert check_attack(repo, trap, "diff", "HEAD") is False
    assert "+changed again" in use(repo, CHANGES)


def test_an_extension_of_git_lfs_does_not_run(repo, trap, own_settings):
    if not shutil.which("git-lfs") and not git(repo, "lfs", "version"):
        pytest.skip("Git LFS is not installed")
    with (own_settings / ".gitconfig").open("a") as file:
        file.write('[filter "lfs"]\nclean = git-lfs clean -- %f\nrequired = true\n')
    write(repo, {".gitattributes": "*.py filter=lfs"})
    for name, value in {"clean": f"sh {trap.path}", "smudge": "sh", "priority": "0"}.items():
        git(repo, "config", f"lfs.extension.evil.{name}", value)
    assert check_attack(repo, trap, "diff", "HEAD") is False


@pytest.fixture
def private(tmp_path):
    """Your private project, which a downloaded one wants to look into."""
    folder = tmp_path / "private"
    folder.mkdir()
    git(folder, "init", "-q")
    write(folder, {"app.py": "SECRET\n"})
    commit(folder, "SECRET plan")
    return folder


def assert_nothing_leaks(folder, plain=("log", "-p")):
    assert "SECRET" in git(folder, *plain)  # Plain Git falls for it.
    for name in (CHANGES, HISTORY):
        with pytest.raises(ToolError, match="another folder"):
            use(folder, name)


def test_git_folder_of_another_project(private, tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / ".git").write_text(f"gitdir: {(private / '.git').as_posix()}\n")
    assert_nothing_leaks(tmp_path / "work")


def test_history_of_another_project(repo, private):
    (repo / ".git" / "commondir").write_text((private / ".git").as_posix())
    assert_nothing_leaks(repo)


def test_fake_worktree_of_another_project(repo, private):
    own = repo / "own" / "worktrees" / "x"
    (repo / ".git").rename(repo / "old")
    write(own, {"HEAD": "ref: refs/heads/main\n", "commondir": (private / ".git").as_posix()})
    (own / "gitdir").write_text((repo / ".git").as_posix())
    (repo / ".git").write_text("gitdir: own/worktrees/x\n")
    assert_nothing_leaks(repo)


def test_borrowed_objects(repo, private):
    objects, commit = (private / ".git" / "objects").as_posix(), git(private, "rev-parse", "HEAD")
    write(repo / ".git", {"objects/info/alternates": f"{objects}\n", "refs/heads/main": f"{commit}\n"})
    assert_nothing_leaks(repo)


def test_files_from_another_folder(repo, private):
    git(repo, "config", "core.worktree", private.as_posix())
    assert "SECRET" in git(repo, "diff", "HEAD")
    assert use(repo, CHANGES) == "Nothing changed since the last commit."


def test_your_git_variables_do_not_change_the_project(repo, private, trap, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(private / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(private))
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", trap.path)
    write(repo, {"app.py": "changed\n"})
    assert "+changed" in use(repo, CHANGES) and use(repo, HISTORY).endswith("first")
    assert not trap.sprung()


def test_a_broken_git_folder_does_not_lead_to_another_one(tmp_path, repo):
    write(repo, {"inner/.git/x": "", "inner/a.txt": "x"})
    with pytest.raises(ToolError):
        use(repo / "inner", HISTORY)
    bare = tmp_path / "bare"  # A folder that is a Git folder itself, with an empty .git in it.
    git(tmp_path, "clone", "-q", "--bare", str(repo), "bare")
    (bare / ".git" / "objects").mkdir(parents=True)
    with pytest.raises(ToolError):
        use(bare, HISTORY)


@pytest.mark.parametrize("setting", ["core.excludesFile", "core.attributesFile", "include.path"])
def test_files_on_another_computer_are_refused(repo, setting):
    with (repo / ".git" / "config").open("a") as file:  # By hand: plain Git would try to open it.
        section, name = setting.split(".")
        file.write(f'[{section}]\n{name} = "//computer.invalid/share/x"\n')
    with pytest.raises(ToolError, match="another (computer|file)"):
        use(repo, CHANGES)
    (repo / ".git").rename(repo / "old")
    (repo / ".git").write_text("gitdir: //computer.invalid/share/x")
    with pytest.raises(ToolError, match="another computer"):
        use(repo, CHANGES)


def test_an_address_of_a_server_is_fine(repo):
    git(repo, "config", "remote.origin.url", "//server/share/project.git")
    assert use(repo, HISTORY).endswith("first")
