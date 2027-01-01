"""Tools: the actions the model may ask for.

A tool is a Python function plus a description the model can read. The model
never runs anything itself. It asks, and the harness decides and runs it.
"""

import difflib
import os
import platform
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Callable, Iterator

from .diff import changed_lines

MAX_OUTPUT_CHARS = 8_000  # Keeps one big file from filling the model's context.
MAX_FILES_LISTED = 200
COMMAND_TIMEOUT_SECONDS = 60
SKIPPED_FOLDERS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache"}


class ToolError(Exception):
    """A problem the model should be told about so it can try something else."""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, str]  # Argument name -> description. All are strings.
    function: Callable[..., str]
    target: Callable[[dict], str]  # Arguments -> what permission rules are matched against.
    optional: tuple[str, ...] = ()
    target_name: str = "file"  # What to call the target when asking you.
    target_argument: str | None = "path"  # The argument that holds the target, if it is just one.
    stop_if_denied: bool = True  # Does your "no" end the whole request?
    only_if_you_say: tuple[str, ...] = ()  # Offered only if your message has one of these words.
    safe: bool = False  # Runs without asking you, unless one of your rules says otherwise.
    keep_result: bool = False  # Still needed after older messages were summarized.
    max_uses: int | None = None  # The most times it can be used for one request.
    outside_text: bool = False  # The result is text that anyone could have written.
    raw_schema: dict | None = None  # Used instead of `parameters` for a tool that isn't ours.
    only_looks: bool = False  # Changes nothing, so it may also run while the agent is only planning.
    prepare: Callable[[dict], dict] | None = None  # Checks the arguments before you are asked, and may replace them.
    counts_as: str | None = None  # The tool whose rules and hooks count for this one.
    preview: Callable[[dict], list[str] | None] | None = None  # The changed lines. None if there is no old text.

    def schema(self) -> dict:
        """The description sent to the model, in the OpenAI-style format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.raw_schema
                or {
                    "type": "object",
                    "properties": {
                        name: {"type": "string", "description": text}
                        for name, text in self.parameters.items()
                    },
                    "required": [n for n in self.parameters if n not in self.optional],
                },
            },
        }

    def check_arguments(self, arguments: dict) -> None:
        if self.raw_schema:
            return  # Whoever made the tool checks them.
        missing = [n for n in self.parameters if n not in self.optional and n not in arguments]
        unknown = [n for n in arguments if n not in self.parameters]
        wrong_type = [n for n, value in arguments.items() if not isinstance(value, str)]
        if missing or unknown or wrong_type:
            raise ToolError(
                f"Bad arguments for {self.name}. Missing: {missing}. Unknown: {unknown}. "
                f"Not text: {wrong_type}. Expected: {list(self.parameters)}."
            )


def is_secret(name: str) -> bool:
    if name in (".env.example", ".env.sample", ".env.template"):
        return False
    return name in (".env", ".envrc") or name.startswith(".env.")


def shorten(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[cut: showing {limit} of {len(text)} characters]"


class Part(str):
    """A part of a text, with a note from the harness that is not in the text itself."""

    note = ""


def part_of(lines: list[str], start: int) -> Part:
    """As many whole lines as fit, from line `start` on, and how to get the next part."""
    shown, size = [], 0
    for line in lines[start - 1 :]:
        size += len(line) + 1
        if size > MAX_OUTPUT_CHARS and shown:
            break
        shown.append(line)
    end = start + len(shown) - 1
    text = "\n".join(shown)
    if len(text) > MAX_OUTPUT_CHARS:  # One very long line.
        text = text[:MAX_OUTPUT_CHARS] + f"\n[cut: line {start} has {len(shown[0])} characters, too many to show]"
    part = Part(text)
    if end < len(lines):
        part.note = (
            f"[This is only line {start} to {end} of {len(lines)}. You have not seen the rest. "
            f'If you need it, use read_file with start_line "{end + 1}".]'
        )
    elif start > 1:
        part.note = f"[This was line {start} to {end}, the end of the file.]"
    return part


def closest(text: str, old: str) -> str:
    """The part of the file that looks most like `old`, so the model can copy it correctly."""
    lines, wanted = text.replace("\r\n", "\n").split("\n"), old.strip("\n").split("\n")
    stripped = [line.strip() for line in lines]
    for number, line in enumerate(wanted):
        found = difflib.get_close_matches(line.strip(), stripped, n=1, cutoff=0.7) if line.strip() else []
        if found:
            start = max(0, stripped.index(found[0]) - number)
            return "\nThe closest part of the file is:\n" + shorten("\n".join(lines[start : start + len(wanted)]))
    return " Read the file again."


class Workspace:
    """File and command tools for one folder."""

    def __init__(
        self,
        root: Path,
        protected: Path | None = None,
        sandbox=None,  # A Sandbox. Without it, commands run directly on your computer.
        before_write: Callable[[Path], None] = lambda file: None,
        after_write: Callable[[Path], None] = lambda file: None,
    ):
        self.root = root.resolve()
        self.protected = protected  # The harness's own folder: off limits to file tools.
        self.sandbox = sandbox
        self.before_write = before_write
        self.after_write = after_write
        # An edit that goes wrong shows a piece of the file, so your rules for read_file count too.
        self.may_read: Callable[[str], bool] = lambda path: True
        self.may_quote: Callable[[str], bool] = lambda path: True  # Not if you have a hook that checks reading.
        self.seen: tuple[Path, str | None] | None = None  # The file, and its text when you were asked about it.
        self.edited: tuple[Path, str, str] | None = None  # The file, its old text and what to say about the edit.

    def resolve(self, path: str) -> Path:
        """Turn a path from the model into a real one, refusing anything outside the folder."""
        outside = ToolError(f"'{path}' is outside the workspace, so it is not allowed.")
        if path.replace("\\", "/").startswith("//"):
            raise outside  # A network address. Even looking it up would contact that computer.
        full = (self.root / path).resolve()
        if not full.is_relative_to(self.root):
            raise outside
        for part in full.relative_to(self.root).parts:
            # Windows treats "x.py." and ".env::$DATA" as other names for "x.py" and ".env".
            if ":" in part or part != part.rstrip(". "):
                raise ToolError("File names can't contain ':' or end with a dot or space.")
        if is_secret(full.name.lower()):
            raise ToolError(f"{full.name} may hold secrets, so it is not allowed.")
        if any(self.is_protected(folder) for folder in (full, *full.parents)):
            raise ToolError("The harness's own settings folder is off limits.")
        return full

    def is_protected(self, folder: Path) -> bool:
        # samefile, because on a Mac ".AI-HARNESS" and ".ai-harness" are the same folder.
        try:
            return self.protected is not None and folder.samefile(self.protected)
        except OSError:
            return False  # One of them doesn't exist.

    def path_target(self, arguments: dict) -> str:
        """The real path, so "a/../secret.txt" is checked as "secret.txt"."""
        return self.resolve(arguments.get("path", ".")).relative_to(self.root).as_posix()

    def write_target(self, arguments: dict) -> str:
        target = self.path_target(arguments)
        if ".git" in target.lower().split("/"):
            raise ToolError("Git runs programs that are in .git, so write_file can't change that folder.")
        return target

    def list_files(self, path: str = ".") -> str:
        folder = self.resolve(path)
        if not folder.is_dir():
            raise ToolError(f"'{path}' is not a folder.")
        found = []
        for here, files in self.walk(folder):
            for name in files:
                if len(found) == MAX_FILES_LISTED:
                    return "\n".join(found) + f"\n[cut: only the first {MAX_FILES_LISTED} files]"
                found.append((here / name).relative_to(self.root).as_posix())
        return "\n".join(found) or "(no files)"

    def walk(self, folder: Path) -> Iterator[tuple[Path, list[str]]]:
        """Each folder inside this one that the model may look in, with the names of its files."""
        for current, folders, files in os.walk(folder):
            here = Path(current)
            # A folder that is really a link could lead outside the workspace, so skip those.
            folders[:] = sorted(
                f
                for f in folders
                if f not in SKIPPED_FOLDERS
                and (here / f).resolve() == here / f
                and not self.is_protected(here / f)
            )
            yield here, sorted(files)

    def read_file(self, path: str, start_line: str = "1") -> str:
        file = self.resolve(path)
        if not file.is_file():
            raise ToolError(f"'{path}' does not exist or is not a file.")
        try:
            lines = file.read_text(encoding="utf-8").split("\n")
        except UnicodeDecodeError:
            raise ToolError(f"'{path}' is not a text file.")
        if not start_line.strip().isdecimal() or not 1 <= int(start_line) <= len(lines):
            raise ToolError(f"start_line must be a number from 1 to {len(lines)}, the last line of this file.")
        return part_of(lines, int(start_line)) if lines != [""] else "(empty file)"

    def prepare_write(self, arguments: dict) -> dict:
        """Refuse what would lose text, before you are asked about it."""
        file = self.resolve(arguments["path"])
        old = self.old_text(file)
        if old is None and file.is_file():  # You couldn't see what you would lose.
            raise ToolError(f"'{arguments['path']}' exists, but it is not UTF-8 text, so it can't be changed or replaced.")
        if old is not None and len(old) > MAX_OUTPUT_CHARS:
            # The model has never seen all of it at once, so it would leave something out.
            raise ToolError("This file is too long to write again as a whole. Use edit_file to change a part of it.")
        self.seen = (file, old)
        return arguments

    def write_file(self, path: str, content: str) -> str:
        file = self.resolve(path)
        if file.is_dir():
            raise ToolError(f"'{path}' is a folder. Choose a file name.")
        if self.seen and self.seen != (file, self.old_text(file)):  # You may have saved it in your editor.
            raise ToolError(f"{path} was changed by someone else in the meantime. Read it again.")
        content = content.replace("\r\n", "\n")
        if file.is_file() and b"\r\n" in file.read_bytes():
            content = content.replace("\n", "\r\n")  # Keep the file's Windows line endings.
        self._save(file, content)
        return f"Wrote {len(content)} characters to {path}."

    def prepare_edit(self, arguments: dict) -> dict:
        """Turn "replace this by that" into the whole new text of the file.

        From here on an edit is the same as a write_file, so every rule and hook you have for
        write_file also counts for an edit, and a hook can look at the whole new text.
        """
        path, old, new = (arguments[name].replace("\r\n", "\n") for name in ("path", "old_text", "new_text"))
        file = self.resolve(path)
        if not self.may_read(self.path_target(arguments)):
            raise ToolError(f"edit_file must read {path}, and the user's rules don't allow that without asking.")
        text = self.old_text(file)
        if text is None and file.is_file():
            raise ToolError(f"'{path}' is not UTF-8 text, so it can't be changed.")
        if text is None:
            raise ToolError(f"'{path}' does not exist. Use write_file to make a new file.")
        if not old:
            raise ToolError("old_text is empty. Give the exact lines that must change.")
        if old == new:
            raise ToolError("old_text and new_text are the same, so nothing would change.")
        if "\r\n" in text and old.replace("\n", "\r\n") in text:  # Keep the file's Windows line endings.
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        found = text.count(old)
        if found == 0:
            hint = closest(text, old) if self.may_quote(self.path_target(arguments)) else ""
            raise ToolError(f"old_text is not in {path}. It must be exactly the same, with all spaces.{hint}")
        if found > 1:
            raise ToolError(f"old_text is in {path} {found} times. Add the line before or after it to show which one.")
        before, _, after = text.partition(old)
        first = before.count("\n") + 1
        last = first + new.rstrip("\r\n").count("\n")
        self.edited = (file, text, f"Changed {path}, line {first}" + (f" to {last}." if last > first else "."))
        return {"path": arguments["path"], "content": before + new + after}

    def save_edit(self, path: str, content: str) -> str:
        file, text, said = self.edited
        if self.resolve(path) != file or self.old_text(file) != text:  # You may have saved it in your editor.
            raise ToolError(f"{path} was changed by someone else in the meantime. Read it again.")
        self._save(file, content)
        return said

    def _save(self, file: Path, content: str) -> None:
        data = content.encode("utf-8")  # Before opening, so bad text can't leave an empty file.
        self.before_write(file)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        self.after_write(file)

    def old_text(self, file: Path) -> str | None:
        """What is in the file now, with its own line endings. None if there is no such text file."""
        try:
            return file.read_bytes().decode("utf-8") if file.is_file() else None
        except UnicodeDecodeError:
            return None

    def preview(self, arguments: dict) -> list[str] | None:
        old = self.old_text(self.resolve(arguments["path"]))
        return None if old is None else changed_lines(old, arguments["content"])

    def run_command(self, command: str) -> str:
        if self.sandbox:
            exit_code, output = self.sandbox.run(command, self.root, COMMAND_TIMEOUT_SECONDS)
        elif platform.system() == "Windows" and ("\n" in command or "\r" in command):
            raise ToolError("Only the first line would run. Send one command at a time.")
        else:
            exit_code, output = run_process(command, shell=True, cwd=self.root, timeout=COMMAND_TIMEOUT_SECONDS)
        return f"Exit code: {exit_code}\n{shorten(output) or '(no output)'}"

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="list_files",
                description="List all files in a workspace folder, including subfolders.",
                parameters={"path": "Folder to list. Leave out for the whole workspace."},
                function=self.list_files,
                target=self.path_target,
                optional=("path",),
                only_looks=True,
            ),
            Tool(
                name="read_file",
                description="Read a text file. Of a long file you get one part at a time.",
                parameters={"path": "File to read.", "start_line": "Only for the next part of a long file: its first line."},
                function=self.read_file,
                target=self.path_target,
                optional=("start_line",),
                outside_text=True,
                only_looks=True,
            ),
            Tool(
                name="write_file",
                description="Create a text file, or replace the whole content of an existing one.",
                parameters={"path": "File to write.", "content": "The full new content."},
                function=self.write_file,
                target=self.write_target,
                prepare=self.prepare_write,
                preview=self.preview,
            ),
            Tool(
                name="edit_file",
                description="Change a part of an existing text file. The rest stays as it is.",
                parameters={
                    "path": "File to change.",
                    "old_text": "The exact lines to replace, copied from the file.",
                    "new_text": "The lines that come in their place.",
                },
                function=self.save_edit,
                target=self.write_target,
                prepare=self.prepare_edit,
                counts_as="write_file",
                preview=self.preview,
            ),
            Tool(
                name="run_command",
                description="Run a shell command in the workspace and get its output.",
                parameters={"command": "The command to run."},
                function=self.run_command,
                target=lambda arguments: arguments["command"],
                target_name="command",
                target_argument="command",
                outside_text=True,
            ),
        ]


def run_process(
    command: str | list[str],
    *,
    shell: bool,
    cwd: Path,
    timeout: float,
    stdin_text: str | None = None,
    env: dict[str, str] | None = None,
    stderr: int | IO = subprocess.STDOUT,
) -> tuple[int, str]:
    """Run a program to its end and return its exit code and everything it printed.

    Its error messages are mixed in, unless `stderr` is a file to keep them apart.
    """
    on_windows = platform.system() == "Windows"
    with input_file(stdin_text) as stdin:
        process = subprocess.Popen(
            command,
            shell=shell,
            cwd=cwd,
            env=env or environment(),
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=stderr,
            encoding="utf-8",
            errors="replace",
            start_new_session=not on_windows,
        )
        try:
            output = wait_for(process, timeout)
        except BaseException as error:  # Timeout or Ctrl+C: stop the program either way.
            stop_process_tree(process, on_windows)
            if isinstance(error, subprocess.TimeoutExpired):
                raise ToolError(f"Stopped: it ran longer than {timeout} seconds.")
            raise
    return process.returncode, output


def environment() -> dict[str, str]:
    """The environment variables for a program we start."""
    # Don't hand over the API key.
    env = {k: v for k, v in os.environ.items() if k != "HARNESS_API_KEY"}
    env["PYTHONIOENCODING"] = "utf-8"  # On Windows, Python would otherwise fail to print "日本".
    if platform.system() == "Windows":
        # Otherwise a "git.bat" in the workspace would run instead of the real git.
        env["NoDefaultCurrentDirectoryInExePath"] = "1"
    return env


def wait_for(process: subprocess.Popen, timeout: float) -> str:
    """Everything the program prints. Waits in short steps, or Windows would ignore Ctrl+C."""
    give_up = time.monotonic() + timeout
    while True:
        try:
            return process.communicate(timeout=max(0.01, min(0.2, give_up - time.monotonic())))[0]
        except subprocess.TimeoutExpired:
            if time.monotonic() >= give_up:
                raise


@contextmanager
def input_file(text: str | None):
    """What a program reads as its input: this text, or nothing at all."""
    if text is None:
        yield subprocess.DEVNULL
        return
    # A file, not a pipe: on Windows, a program that never reads a full pipe would block us
    # before the timeout even starts.
    with tempfile.TemporaryFile() as file:
        file.write(text.encode("utf-8"))
        file.seek(0)
        yield file


def stop_process_tree(process: subprocess.Popen, on_windows: bool) -> None:
    """Stop a command and everything it started, not just the shell."""
    if on_windows:
        # The full path, so a fake taskkill.exe in the current folder can't run instead.
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        subprocess.run([str(taskkill), "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        import signal

        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait()
