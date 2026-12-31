"""Tools: the actions the model may ask for.

A tool is a Python function plus a description the model can read. The model
never runs anything itself. It asks, and the harness decides and runs it.
"""

import os
import platform
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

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


def shorten(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n[cut: showing {MAX_OUTPUT_CHARS} of {len(text)} characters]"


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
            for name in sorted(files):
                if len(found) == MAX_FILES_LISTED:
                    return "\n".join(found) + f"\n[cut: only the first {MAX_FILES_LISTED} files]"
                found.append((here / name).relative_to(self.root).as_posix())
        return "\n".join(found) or "(no files)"

    def read_file(self, path: str) -> str:
        file = self.resolve(path)
        if not file.is_file():
            raise ToolError(f"'{path}' does not exist or is not a file.")
        try:
            return shorten(file.read_text(encoding="utf-8")) or "(empty file)"
        except UnicodeDecodeError:
            raise ToolError(f"'{path}' is not a text file.")

    def write_file(self, path: str, content: str) -> str:
        file = self.resolve(path)
        if file.is_dir():
            raise ToolError(f"'{path}' is a folder. Choose a file name.")
        content = content.replace("\r\n", "\n")
        if file.is_file() and b"\r\n" in file.read_bytes():
            content = content.replace("\n", "\r\n")  # Keep the file's Windows line endings.
        data = content.encode("utf-8")  # Before opening, so bad text can't leave an empty file.
        self.before_write(file)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        self.after_write(file)
        return f"Wrote {len(content)} characters to {path}."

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
            ),
            Tool(
                name="read_file",
                description="Read a text file.",
                parameters={"path": "File to read."},
                function=self.read_file,
                target=self.path_target,
                outside_text=True,
            ),
            Tool(
                name="write_file",
                description="Create a text file, or replace the whole content of an existing one.",
                parameters={"path": "File to write.", "content": "The full new content."},
                function=self.write_file,
                target=self.write_target,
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
) -> tuple[int, str]:
    """Run a program to its end and return its exit code and everything it printed."""
    on_windows = platform.system() == "Windows"
    with input_file(stdin_text) as stdin:
        process = subprocess.Popen(
            command,
            shell=shell,
            cwd=cwd,
            env=env or environment(),
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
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
