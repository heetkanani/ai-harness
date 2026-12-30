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
    needs_approval: bool = False
    optional: tuple[str, ...] = ()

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


def shorten(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n[cut: showing {MAX_OUTPUT_CHARS} of {len(text)} characters]"


class Workspace:
    """File and command tools for one folder."""

    def __init__(self, root: Path):
        self.root = root.resolve()

    def resolve(self, path: str) -> Path:
        """Turn a path from the model into a real one, refusing anything outside the folder."""
        full = (self.root / path).resolve()
        if not full.is_relative_to(self.root):
            raise ToolError(f"'{path}' is outside the workspace, so it is not allowed.")
        if full.name.lower() == ".env":
            raise ToolError(".env files hold secrets, so they are not allowed.")
        return full

    def list_files(self, path: str = ".") -> str:
        folder = self.resolve(path)
        if not folder.is_dir():
            raise ToolError(f"'{path}' is not a folder.")
        found = []
        for current, folders, files in os.walk(folder):
            folders[:] = sorted(f for f in folders if f not in SKIPPED_FOLDERS)
            for name in sorted(files):
                if len(found) == MAX_FILES_LISTED:
                    return "\n".join(found) + f"\n[cut: only the first {MAX_FILES_LISTED} files]"
                found.append((Path(current) / name).relative_to(self.root).as_posix())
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
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} characters to {path}."

    def run_command(self, command: str) -> str:
        # Don't hand the API key to whatever program the model starts.
        env = {k: v for k, v in os.environ.items() if k != "HARNESS_API_KEY"}
        on_windows = platform.system() == "Windows"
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
                optional=("path",),
            ),
            Tool(
                name="read_file",
                description="Read a text file.",
                parameters={"path": "File to read."},
                function=self.read_file,
            ),
            Tool(
                name="write_file",
                description="Create a text file, or replace the whole content of an existing one.",
                parameters={"path": "File to write.", "content": "The full new content."},
                function=self.write_file,
                needs_approval=True,
            ),
            Tool(
                name="run_command",
                description="Run a shell command in the workspace and get its output.",
                parameters={"command": "The command to run."},
                function=self.run_command,
                needs_approval=True,
            ),
        ]


def stop_process_tree(process: subprocess.Popen, on_windows: bool) -> None:
    """Stop a command and everything it started, not just the shell."""
    if on_windows:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        import signal

        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait()
