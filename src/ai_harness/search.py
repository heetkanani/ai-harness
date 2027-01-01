"""Search: find a text in all files at once.

Without it, the model has to read file after file to find something. That is slow, and it fills
the context with text that doesn't matter.

This tool runs without asking you. So it may never show what read_file could not show without
asking, and it checks that for every single file.
"""

import re
import stat
import time
from pathlib import Path
from typing import Callable, Iterator

from .text import plain_name
from .tools import MAX_OUTPUT_CHARS, Tool, ToolError, Workspace, is_secret

TOOL_NAME = "search_text"
MAX_MATCHES = 50
MAX_FILE_BYTES = 2_000_000  # Larger files are almost never written by hand.
MAX_LINE_CHARS = 160
TIME_LIMIT_SECONDS = 20
ROOM_FOR_NOTES = 600  # So the notes at the end are never cut off.


def search_tool(workspace: Workspace, may_show: Callable[[str, str, str], bool]) -> Tool:
    """`may_show` gets the tool, the folder it was allowed for, and a file inside that folder."""

    def search(text: str, path: str = "") -> str:
        folder = workspace.path_target({"path": path})
        return search_text(workspace, text, path, lambda file: may_show(TOOL_NAME, folder, file))

    return Tool(
        name=TOOL_NAME,
        description="Find a word or text in all files. Gives file names and line numbers.",
        parameters={
            "text": "Exact text to find. Upper or lower case doesn't matter.",
            "path": "Folder or file to search. Leave out for the whole workspace.",
        },
        function=search,
        target=workspace.path_target,
        optional=("path",),
        safe=True,
        only_looks=True,
        outside_text=True,
    )


def search_text(workspace: Workspace, text: str, path: str, may_read: Callable[[str], bool]) -> str:
    text = text.replace("\r\n", "\n").strip("\n")
    if not text.strip():
        raise ToolError("The text to find is empty. Use list_files to see which files there are.")
    start = workspace.resolve(path)
    if not start.exists():
        raise ToolError(f"'{path}' does not exist.")
    if start.is_file() and not may_read(name_of(start, workspace)):
        raise ToolError(f"The user's rules don't let search_text open '{path}' without asking. Use read_file for it.")

    give_up = time.monotonic() + TIME_LIMIT_SECONDS
    pattern = re.compile(re.escape(text), re.IGNORECASE)
    lines: list[str] = []
    searched = left_out = too_big = size = 0
    stopped = ""
    for file in files_in(workspace, start):
        if time.monotonic() > give_up:
            stopped = f"stopped after {TIME_LIMIT_SECONDS} seconds, so not all files were searched"
        if stopped:
            break
        if file is None:
            continue
        name = name_of(file, workspace)
        if not opens_normally(file.name) or not may_read(name):
            left_out += 1
            continue
        content = read_text(file)
        if content is None:
            too_big += is_too_big(file)
            continue
        searched += 1
        for number, line in matching_lines(content, pattern):
            found = f"{plain_name(name)}:{number}: {line}"
            if len(lines) == MAX_MATCHES or size + len(found) > MAX_OUTPUT_CHARS - ROOM_FOR_NOTES:
                stopped = f"only the first {len(lines)} matches. Search in one folder, or for a longer text"
                break
            lines.append(found)
            size += len(found) + 1

    if not lines:
        lines.append(f"No matches in {number_of_files(searched)}.")
    if stopped:
        lines.append(f"[cut: {stopped}]")
    if left_out:
        lines.append(f"[{number_of_files(left_out)} left out: the user's rules don't allow reading them without asking]")
    if too_big:
        lines.append(f"[{number_of_files(too_big)} left out: larger than {MAX_FILE_BYTES // 1_000_000} MB]")
    return "\n".join(lines)


def files_in(workspace: Workspace, start: Path) -> Iterator[Path | None]:
    """Every file to search. None after each folder, so the clock is also checked if they are all empty."""
    if not start.is_dir():
        yield start
        return
    for folder, names in workspace.walk(start):
        yield None
        for name in names:
            yield folder / name


def number_of_files(count: int) -> str:
    return "1 file" if count == 1 else f"{count} files"


def name_of(file: Path, workspace: Workspace) -> str:
    return file.relative_to(workspace.root).as_posix()


def opens_normally(name: str) -> bool:
    """The names that Workspace.resolve refuses. Resolving every file would make the search very slow."""
    return not is_secret(name.lower()) and ":" not in name and name == name.rstrip(". ")


def read_text(file: Path) -> str | None:
    """The text of a normal file, or None if there is nothing to search.

    Links are skipped, because they can lead outside the workspace. So are things such as
    pipes, because reading one could wait forever.
    """
    try:
        info = file.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
            return None
        data = file.read_bytes()
        return None if b"\0" in data else data.decode("utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError):
        return None


def is_too_big(file: Path) -> bool:
    try:
        info = file.lstat()
        return stat.S_ISREG(info.st_mode) and info.st_size > MAX_FILE_BYTES
    except OSError:
        return False


def matching_lines(content: str, pattern: re.Pattern) -> Iterator[tuple[int, str]]:
    """Each line with a match, and its number. A line counts once."""
    number, counted = 1, 0
    match = pattern.search(content)
    while match:
        number += content.count("\n", counted, match.start())
        counted = match.start()
        start = content.rfind("\n", 0, match.start()) + 1
        end = content.find("\n", match.start())
        end = len(content) if end == -1 else end
        yield number, around(content[start:end], match.start() - start)
        match = pattern.search(content, end)


def around(line: str, position: int) -> str:
    """The part of a long line that has the match in it."""
    if len(line) > MAX_LINE_CHARS:
        start = max(0, min(position - MAX_LINE_CHARS // 3, len(line) - MAX_LINE_CHARS))
        end = start + MAX_LINE_CHARS
        line = ("..." if start else "") + line[start:end] + ("..." if end < len(line) else "")
    return line.strip()
