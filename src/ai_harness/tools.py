"""Tools: the actions the model may ask for.

A tool is a Python function plus a description the model can read. The model
never runs anything itself. It asks, and the harness decides and runs it.
"""

import os
import platform
import subprocess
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
    target_argument: str = "path"  # The argument that holds the target.
    stop_if_denied: bool = True  # Does your "no" end the whole request?
    only_if_you_say: tuple[str, ...] = ()  # Offered only if your message has one of these words.

    def schema(self) -> dict:
        """The description sent to the model, in the OpenAI-style format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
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

    def __init__(self, root: Path, protected: Path | None = None):
        self.root = root.resolve()
        self.protected = protected  # The harness's own folder: off limits to file tools.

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
        content = content.replace("\r\n", "\n")
        if file.is_file() and b"\r\n" in file.read_bytes():
            content = content.replace("\n", "\r\n")  # Keep the file's Windows line endings.
        data = content.encode("utf-8")  # Before opening, so bad text can't leave an empty file.
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return f"Wrote {len(content)} characters to {path}."

    def run_command(self, command: str) -> str:
        # Don't hand the API key to whatever program the model starts.
        env = {k: v for k, v in os.environ.items() if k != "HARNESS_API_KEY"}
        on_windows = platform.system() == "Windows"
        if on_windows:
            if "\n" in command or "\r" in command:
                raise ToolError("Only the first line would run. Send one command at a time.")
            # Otherwise a "git.bat" in the workspace would run instead of the real git.
            env["NoDefaultCurrentDirectoryInExePath"] = "1"
        process = subprocess.Popen(
            command,
            shell=True,
            cwd=self.root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            start_new_session=not on_windows,
        )
        try:
            output, _ = process.communicate(timeout=COMMAND_TIMEOUT_SECONDS)
        except BaseException as error:  # Timeout or Ctrl+C: stop the command either way.
            stop_process_tree(process, on_windows)
            if isinstance(error, subprocess.TimeoutExpired):
                raise ToolError(f"Stopped: it ran longer than {COMMAND_TIMEOUT_SECONDS} seconds.")
            raise
        return f"Exit code: {process.returncode}\n{shorten(output) or '(no output)'}"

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
            ),
            Tool(
                name="write_file",
                description="Create a text file, or replace the whole content of an existing one.",
                parameters={"path": "File to write.", "content": "The full new content."},
                function=self.write_file,
                target=self.path_target,
            ),
            Tool(
                name="run_command",
                description="Run a shell command in the workspace and get its output.",
                parameters={"command": "The command to run."},
                function=self.run_command,
                target=lambda arguments: arguments["command"],
                target_name="command",
                target_argument="command",
            ),
        ]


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
