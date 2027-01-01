"""Git: show what changed in a project, and its last commits. These tools only read.

Like a command, they ask you first. But you can't see two dangers in that question:

1. Git knows the content of files that read_file may not open, such as a .env that was committed
   once. So every file is checked first, and only the allowed ones are named to `git diff`.
2. A project you downloaded can bring its own .git folder. The settings in there can make a plain
   `git diff` start any program, or show files from another folder on your computer. So each way
   we know of is switched off, and a project that needs one of them is refused.

`Repository` takes care of the second one. Everything above it is about the first one.
"""

import os
import re
import stat
import tempfile
from pathlib import Path
from typing import Callable

from .hooks import HooksError, find_program
from .text import one_clean_line, plain_name
from .tools import MAX_OUTPUT_CHARS, SKIPPED_FOLDERS, Tool, ToolError, Workspace, environment, run_process, shorten

CHANGES, HISTORY = TOOL_NAMES = ("git_changes", "git_history")
GIT_TIMEOUT_SECONDS = 20
MAX_COMMITS = 15
MAX_SUBJECT_CHARS = 200
MAX_NAMES = 100
MAX_DIFF_FILES = 100
MAX_NAMES_CHARS = 20_000  # Windows allows about 32,000 characters for a whole command.
MAX_CHARS_FOR_YOU = 30_000  # You can read more than a small model can.

STATES = {"A": "new", "D": "deleted", "U": "conflict"}  # Anything else is "changed".
NOT_ADDED = "new, not added to Git yet"
LEFT_OUT = "  [content left out: the user's rules don't allow reading it without asking]"

# Settings of a project that could start a program, or change the output we have to read.
SAFE_SETTINGS = {
    "core.fsmonitor": "",  # A program that is asked which files changed.
    "core.hooksPath": "/dev/null",
    "core.askPass": "",
    "credential.helper": "",
    "core.untrackedCache": "false",
    "core.bigFileThreshold": "1m",  # No line by line diff of a huge file.
    "core.quotePath": "false",  # Otherwise "é" in a file name becomes "\\303\\251".
    "diff.noprefix": "false",
    "diff.mnemonicPrefix": "false",
    "i18n.logOutputEncoding": "UTF-8",
    "safe.bareRepository": "explicit",
}
ENVIRONMENT = {
    "GIT_OPTIONAL_LOCKS": "0",  # Write nothing, not even a faster index. Writing it can start a hook.
    "GIT_NO_LAZY_FETCH": "1",  # Download nothing.
    "GIT_ALLOW_PROTOCOL": "none",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "",
    "GIT_LITERAL_PATHSPECS": "1",  # A file named "*" means that file, not all files.
    "GIT_NO_REPLACE_OBJECTS": "1",
    "LC_ALL": "C",  # Error messages in English, so we can recognize them.
}
PARTLY_DOWNLOADED = re.compile(r"extensions\.partialclone|remote\..*\.(promisor|partialclonefilter)", re.DOTALL)
COMMIT = re.compile(r"[0-9a-f]{40,}")
FILTER = re.compile(r"filter\.(.*)\.[^.]*", re.DOTALL)
MOUNT_POINT = 0xA0000003  # What Windows calls a folder that is really a link to another one.


def git_tools(workspace: Workspace, may_show: Callable[[str, str, str], bool]) -> list[Tool]:
    """No tools if this isn't a Git project. `may_show`: see search_tool()."""
    if not repository_folder(workspace.root):
        return []
    try:
        find_program("git", workspace.root)
    except HooksError:
        return []

    def git_changes(path: str = "") -> str:
        folder = workspace.path_target({"path": path})
        return changes(workspace, folder, lambda file: may_show(CHANGES, folder, file))

    def git_history(path: str = "") -> str:
        return history(workspace, workspace.path_target({"path": path}))

    where = {"path": "Folder or file. Leave out for the whole workspace."}
    more = {"parameters": where, "target": workspace.path_target, "optional": ("path",)}
    return [
        Tool(
            name=CHANGES,
            description="Show which files changed since the last Git commit, and how.",
            function=git_changes,
            only_looks=True,
            outside_text=True,
            **more,
        ),
        Tool(
            name=HISTORY,
            description=f"List the last {MAX_COMMITS} Git commits.",
            function=git_history,
            only_looks=True,
            outside_text=True,
            **more,
        ),
    ]


def changes_for_you(workspace: Workspace) -> str:
    """The same text as git_changes, for you. Your rules are for the model, so nothing is left out."""
    return changes(workspace, ".", None, MAX_CHARS_FOR_YOU)


def changes(
    workspace: Workspace, path: str, may_read: Callable[[str], bool] | None, limit: int = MAX_OUTPUT_CHARS
) -> str:
    """Which files changed since the last commit, and then what changed in them."""
    repository = Repository(workspace.root)
    states = repository.changed_files(path)
    states = {name: state for name, state in states.items() if not in_protected_folder(workspace, name)}
    if not states:
        return "Nothing changed since the last commit."

    allowed = {name for name in states if may_read is None or readable(workspace, name, may_read)}
    lines = [f"Changed since the last commit: {len(states)}"]
    for name in sorted(states)[:MAX_NAMES]:
        line = f"  {states[name]}: {plain_name(name)}{'' if name in allowed else LEFT_OUT}"
        if sum(map(len, lines)) + len(line) > limit // 2:
            break
        lines.append(line)
    if len(lines) <= len(states):
        lines.append(f"  [cut: only the first {len(lines) - 1} files]")

    to_show = [name for name in sorted(allowed) if states[name] != NOT_ADDED and not hides_others(name, states)]
    chosen = first_names(to_show)
    if len(chosen) < len(to_show):
        lines.append(f"[cut: below is the content of only {len(chosen)} files. Use a path for the others]")
    diff = repository.diff(chosen) if chosen else ""
    return shorten("\n".join(lines) + (f"\n\n{diff}" if diff else ""), limit).rstrip()


def history(workspace: Workspace, path: str) -> str:
    commits = Repository(workspace.root).last_commits(path)
    return shorten("\n".join(commits)) or "There are no commits here yet."


def readable(workspace: Workspace, name: str, may_read: Callable[[str], bool]) -> bool:
    """May the model see this file? Also asked for files that are gone, because Git still has their content."""
    try:
        target = workspace.path_target({"path": name})  # Refuses secrets, and links that lead outside.
    except (ToolError, OSError, ValueError, RuntimeError):  # RuntimeError: a link that leads to itself.
        return False
    return may_read(name) and may_read(target)


def in_protected_folder(workspace: Workspace, name: str) -> bool:
    """The harness's own folder, which list_files doesn't show either."""
    if not workspace.protected:
        return False
    try:
        folder = workspace.protected.resolve().relative_to(workspace.root).as_posix()
    except ValueError:
        return False  # It is somewhere else, as usual.
    return name.lower().startswith(f"{folder.lower()}/")


def hides_others(name: str, states: dict[str, str]) -> bool:
    """Was this file replaced by a folder? For Git, its name then also means every file in that folder."""
    return any(other.startswith(f"{name}/") for other in states)


def first_names(names: list[str]) -> list[str]:
    """As many as fit in one command."""
    chosen, size = [], 0
    for name in names[:MAX_DIFF_FILES]:
        size += len(name) + 3
        if size > MAX_NAMES_CHARS:
            break
        chosen.append(name)
    return chosen


# Running Git in a project that nobody checked


def repository_folder(root: Path) -> Path | None:
    """The folder that holds `.git`. That can be above the workspace."""
    return next((folder for folder in (root, *root.parents) if os.path.lexists(folder / ".git")), None)


class Repository:
    """Git for one workspace. Raises ToolError if it is not safe to use here."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        folder = repository_folder(self.root)
        if folder is None:
            raise ToolError("This is not a Git project.")
        try:
            self.program = find_program("git", self.root)
        except HooksError as error:
            raise ToolError(str(error))
        self.folder = folder
        self.settings = dict(SAFE_SETTINGS)
        self.options = ["--no-pager"]
        self.commit = ""  # The last one, or "" if there is none yet.
        self.files_folder = ""  # Where the project says its files are. We don't follow it.
        self.git_folder, self.shared = git_folders(folder)
        self._check_settings()
        self._check_place()
        self._switch_off_your_filters()
        # What to compare with. Without a commit that is an empty folder, so every file is new.
        self.before = self.commit or self._run("hash-object", "-t", "tree", "--stdin").strip()

    def changed_files(self, path: str) -> dict[str, str]:
        """File name -> what happened to it. Names are relative to the workspace."""
        found = self._run(*self._diff_command(), "--name-status", "-z", self.before, "--", path)
        words = found.split("\0")
        states = {name: STATES.get(letter[:1], "changed") for letter, name in zip(words[::2], words[1::2])}
        skipped = [f"--exclude={folder}/" for folder in sorted(SKIPPED_FOLDERS)]
        new = self._run("ls-files", "--others", "--exclude-standard", *skipped, "-z", "--", path)
        return {**states, **{name: NOT_ADDED for name in new.split("\0") if name and name not in states}}

    def diff(self, names: list[str]) -> str:
        return self._run(*self._diff_command(), "--patch", self.before, "--", *names)

    def last_commits(self, path: str) -> list[str]:
        if not self.commit:
            return []
        # Without a path, Git also lists merges. With one, only commits that changed something there.
        where = [] if path == "." and self.root == self.folder else [path]
        found = self._run(
            *("log", f"--max-count={MAX_COMMITS}", "--no-patch", "--no-show-signature", "--no-color"),
            *("--date=short", "--abbrev=8", "--format=%h%x09%ad%x09%s", "-z", self.commit, "--", *where),
        )
        commits = [line.split("\t", 2) for line in found.split("\0") if line.count("\t") >= 2]
        return [f"{number} {day} {one_clean_line(subject)[:MAX_SUBJECT_CHARS]}" for number, day, subject in commits]

    def _diff_command(self) -> list[str]:
        # --no-renames: a renamed file would show content under a name we didn't check.
        # --ignore-submodules: for those, Git starts a second Git that follows their own settings.
        return [
            *("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=all"),
            *("--no-color", "--relative", "--unified=3"),
        ]

    def _check_settings(self) -> None:
        """Refuse settings of the project that we can't simply switch off."""
        for file in {self.shared / "config", self.shared / "config.worktree", self.git_folder / "config.worktree"}:
            if not file.exists():
                continue
            # Only this one file. Not in the project, where Git would already follow its settings.
            found = self._run("config", "--file", str(file), "--no-includes", "--list", "-z", cwd=Path(file.anchor))
            for name, _, value in (item.partition("\n") for item in found.split("\0")):
                if name.startswith("filter."):
                    raise ToolError(refused(f"start a program of its own when Git reads a file ({name})"))
                if name.startswith(("include.", "includeif.")):
                    raise ToolError(refused(f"use settings from another file ({name})"))
                if is_network_path(value) and not name.endswith("url") and not name.startswith("url."):
                    raise ToolError(refused(f"open a file on another computer ({name})"))
                if PARTLY_DOWNLOADED.fullmatch(name):
                    self.options = ["--no-pager", "--no-lazy-fetch"]  # A Git without this option stops with an error.
                if name == "core.worktree":
                    self.files_folder = value

    def _check_place(self) -> None:
        """Refuse a project that borrows its content from another folder, maybe a private one of yours."""
        inside = all(place.is_relative_to(self.folder) for place in (self.git_folder, self.shared))
        if not inside and not self._is_known_there():
            raise ToolError(refused("use the history of another folder"))
        objects = self.shared / "objects"
        try:
            linked = is_link(objects) or any(is_link(Path(entry)) for entry in os.scandir(objects))
        except OSError as error:
            raise ToolError(f"Git can't use this project: {error.strerror}.")
        if linked or os.path.lexists(objects / "info" / "alternates"):
            raise ToolError(refused("use the history of another folder"))
        # Does Git find the same folders as we did? Otherwise we checked the wrong ones.
        found = self._run("rev-parse", "--absolute-git-dir", "--git-common-dir", "HEAD", may_fail=True).splitlines()
        if [(self.root / line).resolve() for line in found[:2]] != [self.git_folder, self.shared]:
            raise ToolError("Git can't use this project: its .git folder is damaged.")
        if COMMIT.fullmatch("".join(found[2:])):  # Without any commit, it only prints "HEAD" again.
            self.commit = found[2]

    def _is_known_there(self) -> bool:
        """Does the other folder know this one? True for a worktree or submodule that Git itself made."""
        here = self.folder / ".git"
        if self.git_folder.parent == self.shared / "worktrees":
            back = read_line(self.git_folder / "gitdir")
            return bool(back) and not is_network_path(back) and (self.git_folder / back).resolve() == here
        if self.git_folder == self.shared and self.files_folder and not is_network_path(self.files_folder):
            return (self.git_folder / self.files_folder).resolve() == self.folder
        return False

    def _switch_off_your_filters(self) -> None:
        """Filters in your own settings, such as Git LFS, are fine. But they follow settings of the project."""
        for name in self._run("config", "--list", "--name-only", "-z").split("\0"):
            match = FILTER.fullmatch(name)
            if match:
                driver = f"filter.{match[1]}"
                self.settings |= {f"{driver}.{step}": "" for step in ("clean", "smudge", "process")}
                self.settings[f"{driver}.required"] = "false"

    def _run(self, *arguments: str, cwd: Path | None = None, may_fail: bool = False) -> str:
        settings = [word for name, value in self.settings.items() for word in ("-c", f"{name}={value}")]
        # None of your GIT_ variables: GIT_DIR, for example, would make it another project.
        env = {name: value for name, value in environment().items() if not name.upper().startswith("GIT_")}
        # The project can claim that its files are somewhere else, such as in your home folder.
        env |= {**ENVIRONMENT, "GIT_WORK_TREE": str(self.folder)}
        if self.folder.parent != self.folder:
            env["GIT_CEILING_DIRECTORIES"] = str(self.folder.parent)  # Don't look for .git above ours.
        with tempfile.TemporaryFile() as errors:  # Apart, or a warning could look like a file name.
            exit_code, output = run_process(
                [self.program, *self.options, *settings, *arguments],
                shell=False,
                cwd=cwd or self.root,
                timeout=GIT_TIMEOUT_SECONDS,
                env=env,
                stderr=errors,
            )
            if exit_code and not (may_fail and output):
                errors.seek(0)
                raise ToolError(explain(errors.read(10_000).decode("utf-8", errors="replace")))
        return output


def git_folders(folder: Path) -> tuple[Path, Path]:
    """The .git folder, and the one it shares with other worktrees. Usually both are the same."""
    git_folder = (folder / ".git").resolve()
    if not git_folder.is_dir():
        line = read_line(git_folder)
        if not line.startswith("gitdir: "):
            raise ToolError("Git can't use this project: its .git folder is damaged.")
        git_folder = join(folder, line.removeprefix("gitdir: "))
    return git_folder, join(git_folder, read_line(git_folder / "commondir") or ".")


def join(folder: Path, path: str) -> Path:
    if is_network_path(path):
        raise ToolError(refused("use the history of another computer"))
    return (folder / path).resolve()


def read_line(file: Path) -> str:
    """What is in a small file of Git itself, or "" if it isn't there."""
    try:
        if not file.is_file():
            return ""
        with file.open("rb") as opened:
            return os.fsdecode(opened.read(5_000)).rstrip("\r\n")
    except (OSError, UnicodeDecodeError):
        return ""


def is_network_path(path: str) -> bool:
    """On Windows, only opening such a path already sends your login name to that computer."""
    return path.strip().replace("\\", "/").startswith("//")


def is_link(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == MOUNT_POINT


def refused(what: str) -> str:
    return f"Git was not used, because this project wants to {what}. That can be a trick in a downloaded project."


def explain(errors: str) -> str:
    """Turn the error message of Git into one the model can use."""
    if "dubious ownership" in errors:
        return "Git does not trust this project, because the folder belongs to another user."
    if "no-lazy-fetch" in errors:
        return "This project was only partly downloaded. That needs Git 2.45 or newer."
    lines = [line for line in errors.splitlines() if line.startswith(("fatal:", "error:"))]
    return f"Git failed. {one_clean_line(lines[0])[:300] if lines else ''}".strip()
