"""The screen with colors, live text and menus, for a person in a real terminal.

It prints in the normal flow of the terminal, so scrolling and copying work as you are used to.

What the model, files and commands say is untrusted. It must never look like a question from the harness, or hide
something from you. So it always goes through `printable`, rich never gets it as its own markup, and
it never starts in the first column. There you only see what the harness itself prints.
"""

import json
import os
import sys
import time
from typing import Iterator

from rich import box
from rich.cells import cell_len, chop_cells
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text
from rich.theme import Theme

from .agent import NO_ROOM, OUTSIDE_TEXT, SKIPPED
from .config import home_folder
from .git import TOOL_NAMES as GIT_TOOLS
from .live import SIMPLE_MARKS, Live, Marks
from .model import Reply
from .plan import DOING, DONE, ONLY_PLANNING, TO_DO
from .plan import TOOL_NAME as UPDATE_PLAN
from .prompts import InputBox, TypedBefore, choose
from .screen import Screen
from .sessions import brief, one_line
from .text import printable
from .tools import Tool

NAMES = {
    "list_files": "List",
    "read_file": "Read",
    "write_file": "Write",
    "edit_file": "Edit",
    "run_command": "Run",
    "search_text": "Search",
    "git_changes": "Git changes",
    "git_history": "Git history",
    "use_skill": "Skill",
    "delegate": "Helper",
    "remember": "Remember",
    "forget": "Forget",
}
WRITING_TOOLS = ("write_file", "edit_file")
NOT_DONE = ("Blocked by the user's", "Not run.", "The user denied", SKIPPED, NO_ROOM, ONLY_PLANNING)
MAX_CHANGED_LINES = 40  # Of a change that one of your rules allowed. If you are asked, you see everything.
OUTPUT_LINES = 3


class FancyScreen(Screen):
    def __init__(self, console: Console | None = None, keyboard=None, screen=None):
        """The arguments are for tests. Raises an error if this terminal can't do it."""
        super().__init__()
        self.marks = best_marks()
        if console is None:
            turn_on_colors()
            # Without COLUMNS, because that doesn't change when you resize the window.
            environment = {name: value for name, value in os.environ.items() if name not in ("COLUMNS", "LINES")}
            # Without rich's black background for `code`, which looks bad in a light terminal.
            theme = Theme({"markdown.code": "bold cyan", "markdown.code_block": "none"})
            console = Console(highlight=False, markup=False, emoji=False, theme=theme, _environ=environment)
            if console.legacy_windows:
                raise OSError("This terminal is too old for colors.")
        self.console = console
        self.live = Live(console, self.marks)
        self.keyboard, self.screen = keyboard, screen
        self.typed_before = TypedBefore(home_folder() / "history.jsonl")
        self.doing = "Thinking"
        self.streamed = ""  # What you have already seen of this reply.
        self.asked_about = ""  # The tool you just saw a question about.
        self.after_tool = False  # Was a tool the last thing on the screen?

    # While the model works

    def thinking(self) -> None:
        self.streamed = self.asked_about = ""
        self.live.start(self.doing)

    def text(self, piece: str) -> None:
        if not self.streamed:
            self.live.label = "Writing"
        self.streamed += piece
        self.live.write(piece)
        self.after_tool = False

    def reply(self, reply: Reply) -> None:
        self.live.end()
        if not reply.message.get("tool_calls"):
            return  # It comes in `answer`, unless it was a summary.
        if not self.streamed and reply.message["content"].strip():
            self.live.show_answer(reply.message["content"])
            self.after_tool = False
        self.streamed = ""
        self.live.start("Working")

    def answer(self, text: str) -> None:
        self.live.end()
        if not text.startswith(self.streamed):
            self.streamed = ""
        if not self.streamed:
            self.live.show_answer(text if text.strip() else "(an empty answer)")
        elif text[len(self.streamed) :].strip():  # Such as "[cut off: reply length limit]".
            self._say(text[len(self.streamed) :].strip(), "yellow")
        self.streamed, self.after_tool = "", False

    def full(self, percent: int) -> None:
        self._say(f"The context is {percent}% full, so older messages are being summarized.", "dim")
        self.doing = "Summarizing"

    def summary(self, percent: int) -> None:
        self._say(f"Summarized. The context is now about {percent}% full.", "dim")
        self.doing = "Thinking"

    def plan(self, steps: str) -> None:
        marks = self.marks
        looks = {DONE: (marks.done, "green"), DOING: (marks.to_do, "bold cyan"), TO_DO: (marks.to_do, "")}
        lines = [Text("Plan", style="bold")]
        for line in printable(steps).splitlines():
            mark, style = looks.get(line[:3], ("", ""))
            lines += self._fold(f"  {mark} ", line[3:].strip() if mark else line, style)
        self._show(*lines)
        self.after_tool = False

    def helper_start(self, task: str) -> None:
        self._show_tool(*self._fold(f"{self.marks.dot} Helper: ", brief(task, 300)))
        self.live.margin = "  │ "
        self.asked_about = ""
        self.after_tool = False

    def helper_end(self) -> None:
        self.live.end()
        self.live.margin = "  "
        self.after_tool = False

    def servers_start(self, names: list[str]) -> None:
        self._say(f"Starting MCP servers: {', '.join(names)}...", "dim")

    def note(self, text: str) -> None:
        """Something from your own hook. It may come in the middle of a tool."""
        was_running, label, since = self.live.running, self.live.label, self.live.since
        self._say(f"[hook] {text}", "magenta")
        if was_running:
            self.live.start(label, since)

    def stop(self) -> None:
        self.live.end()
        self.live.margin = "  "
        self.doing, self.asked_about = "Thinking", ""

    # Tools

    def tool(self, name: str, arguments: str, result: str) -> None:
        self.live.end()
        was_asked, self.asked_about = name == self.asked_about, ""
        failed = result.startswith("Error:")
        not_done = result.startswith(NOT_DONE)
        if (name == UPDATE_PLAN and not failed and not not_done) or (was_asked and not_done):
            return  # You see the plan itself, or said no a moment ago.
        color = "yellow" if not_done else "green"
        if failed or (name == "run_command" and not not_done and not ran_well(result)):
            color = "red"
        values = read_arguments(arguments)
        lines = [] if was_asked else self._heading(name, describe(name, arguments, values), color)
        if failed or not_done:
            lines += self._fold(f"  {self.marks.no} ", brief(result, 300), color, words=True)
        else:
            if name in WRITING_TOOLS and not was_asked:
                lines += self._changes(list(changed_lines(values)), MAX_CHANGED_LINES)
            for line in short_result(name, result):
                lines += self._fold("    ", line, "dim" if color == "green" else color)
        self._show_tool(*lines)

    def approve(self, tool: Tool, arguments: dict, target: str) -> str:
        """Everything that will happen, in full, and then the question. `target` is the real path or command."""
        self.live.end()
        self.asked_about = tool.name
        line = "=" if self.marks == SIMPLE_MARKS else "━"
        title = f"{line * 3} Your permission is needed ".ljust(self.console.width - 1, line)
        lines = [Text(title, style="bold yellow", no_wrap=True)]
        lines += self._heading(tool.name, target if tool.target_argument else "", "yellow")
        others = {name: value for name, value in arguments.items() if name != tool.target_argument}
        changes = tool.preview(arguments) if tool.preview else None
        if changes is None and tool.name == "write_file":
            changes = list(changed_lines(others)) or ["(an empty file)"]
        if changes is not None:
            lines += self._changes(changes or ["(nothing changes)"])
        else:
            for name, value in others.items():
                lines += self._argument(name, value)
        lines.append(Text())
        self.live.show(Group(*lines), gap=True)
        thing = printable(tool.target_name)
        answer = self._choose(
            f"Allow this {'change' if tool.name in WRITING_TOOLS else thing}?",
            [("y", "Yes"), ("a", f"Yes, and always for this exact {thing} until you exit"), ("n", "No")],
        )
        self.after_tool = True
        if answer != "n":
            self.live.start("Working")
        return {"y": "yes", "a": "always"}.get(answer, "no")

    def _argument(self, name: str, value: object) -> list[Text]:
        name = one_line(printable(name))  # For a tool from another program, the model chooses these too.
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
        return self._fold(f"    {name}: ", text)

    def _changes(self, changes: list[str], most: int | None = None) -> list[Text]:
        """Removed lines in red and new ones in green."""
        colors = {"-": "red", "+": "green", "@": "cyan"}
        lines = []
        for change in changes[:most]:
            sign, text = (change[:1], change[1:]) if change[:1] in ("-", "+", " ") else ("", change)
            lines += self._fold(f"    {sign} " if sign else "    ", text, colors.get(change[:1], ""))
        if most and len(changes) > most:
            lines.append(Text(f"    ... and {len(changes) - most} more lines", style="dim"))
        return lines

    # Questions

    def agrees(self, question: str) -> bool:
        try:
            return self._choose(question, [("y", "Yes"), ("n", "No")]) == "y"
        except KeyboardInterrupt:
            return False

    def _choose(self, question: str, options: list[tuple[str, str]]) -> str:
        self.live.show(Text(f"  {printable(question)}", style="bold"))
        try:
            answer = choose(options, self.marks, self.keyboard, self.screen)
        except EOFError:
            answer = options[-1][0]
        no = answer == options[-1][0]
        said = {"y": "Yes", "a": "Yes, always"}.get(answer, "No")
        self.live.show(Text(f"  {self.marks.no if no else self.marks.yes} {said}", style="yellow" if no else "green"))
        return answer

    def read(self) -> str:
        self.live.end()
        percent, sandbox = self.about.context_percent, self.about.sandbox
        status = f"context {percent}% full · sandbox {f'on ({sandbox})' if sandbox else 'off'}"
        self.live.show(Text())
        text = InputBox(self.commands, self.typed_before, printable(status), self.marks).ask(self.keyboard, self.screen)
        text = text.strip()
        if text:
            self.live.show(Group(*self._fold("> ", text, "bold")))
        self.after_tool = False
        return text

    def welcome(self, lines: list[str]) -> None:
        """A short version of `lines`. Only what is the same every time is left out."""
        address = next((line.partition(" at ")[2] for line in lines if line.startswith("Model:")), "")
        is_local = address.startswith(("http://localhost", "http://127.0.0.1"))
        model, folder = f"{self.about.model} ({'local' if is_local else address})", short_path(self.about.folder)
        inside = self.console.width - 5
        content = self._fold("", f"Model: {model}   Folder: {folder}", width=inside)
        if len(content) > 1:
            content = self._fold("Model:  ", model, width=inside) + self._fold("Folder: ", folder, width=inside)
        shape = box.SQUARE if self.marks == SIMPLE_MARKS else box.ROUNDED
        panel = Panel(Group(*content), title="ai-harness", title_align="left", box=shape, border_style="cyan")
        self.live.show(panel)
        for line in lines:
            if not line.startswith(("Model:", "Workspace:", "Rules:", "Memory:")):
                self.live.show(Group(*self._fold("  ", line.strip(), "yellow" if line.startswith(" ") else "dim", words=True)))

    # Printing

    def _say(self, text: str, style: str) -> None:
        self._show(*self._fold("", text, style, words=True))
        self.after_tool = False

    def _show(self, *lines: Text, gap: bool = True) -> None:
        self.live.show(Group(*lines), gap=gap, margin=self.live.margin)

    def _show_tool(self, *lines: Text) -> None:
        """In the first column, or in that of the helper. Tools that follow each other stay together."""
        margin = self.live.margin if self.live.margin.strip() else ""  # Only a helper has a line next to everything.
        self.live.show(Group(*lines), gap=not self.after_tool, margin=margin)
        self.after_tool = True

    def _heading(self, name: str, text: str, color: str) -> list[Text]:
        label = NAMES.get(name) or printable(brief(name, 100))
        first, *rest = self._fold(f"{self.marks.dot} {label} ", text)
        first.stylize("bold", 0, len(label) + 2)
        first.stylize(color, 0, 1)
        return [first, *rest]

    def _fold(self, start: str, text: str, style: str = "", width: int = 0, words: bool = False) -> list[Text]:
        """The whole text, in lines that fit. The next lines start under the first one.

        A command or a change is folded anywhere, so you see exactly which spaces it has. `words` is for messages.
        """
        room = max(10, (width or self.console.width - 1 - cell_len(self.live.margin)) - cell_len(start))
        rows = []
        for line in printable(text).split("\n"):
            line = line.expandtabs(4)
            rows += fold_line(line, room) if words else chop_cells(line, room) or [""]
        space = " " * cell_len(start)
        return [Text(f"{space if number else start}{row}", style=style) for number, row in enumerate(rows)]


def best_marks() -> Marks:
    """The terminal of Windows 10 can't show all special characters. Windows Terminal and VS Code can."""
    if sys.platform == "win32" and sys.getwindowsversion().build < 22000:
        if not os.environ.get("WT_SESSION") and not os.environ.get("TERM_PROGRAM"):
            return SIMPLE_MARKS
    return Marks()


def turn_on_colors() -> None:
    """A Windows terminal only understands color codes after you ask for it. Raises OSError if it can't."""
    if sys.platform != "win32":
        return
    import ctypes

    windows = ctypes.windll.kernel32
    for number in (-10, -11):  # The keyboard and the screen.
        mode = ctypes.c_ulong()
        handle = windows.GetStdHandle(number)
        if not windows.GetConsoleMode(handle, ctypes.byref(mode)):
            raise OSError("This is not a Windows terminal.")
        if number == -11 and not windows.SetConsoleMode(handle, mode.value | 4):
            raise OSError("This terminal is too old for colors.")


def fold_line(line: str, room: int) -> list[str]:
    """Between two words if possible. Every character stays."""
    rows = []
    while cell_len(line) > room:
        row = chop_cells(line[: 4 * room], room)[0]
        words = row[: row.rfind(" ") + 1]
        row = words if words.strip() else row
        rows.append(row)
        line = line[len(row) :]
    return [*rows, line]


def short_path(folder: str) -> str:
    """The home folder as "~", as most terminals show it."""
    home = os.path.expanduser("~")
    return f"~{folder[len(home) :]}" if folder.startswith((home + os.sep, home + "/")) else folder


def read_arguments(arguments: str) -> dict:
    try:
        values = json.loads(arguments)
    except (ValueError, RecursionError):
        return {}
    return values if isinstance(values, dict) else {}


def describe(name: str, arguments: str, values: dict) -> str:
    """What the tool was used for, on one line if possible. A command is never shortened."""
    if name == "run_command" and isinstance(values.get("command"), str):
        return values["command"]  # It may have run without asking you.
    if name in WRITING_TOOLS and isinstance(values.get("path"), str):
        return brief(values["path"], 300)
    limit = 400 if name in ("remember", "forget") else 100  # Facts are always shown in full.
    if len(values) == 1 and isinstance(value := next(iter(values.values())), str):
        return brief(value, limit)
    return "" if arguments.strip() == "{}" else brief(arguments, limit)


def changed_lines(arguments: dict) -> Iterator[str]:
    """What a write or an edit changes, as far as its arguments say that."""
    for name, value in arguments.items():
        if name != "path" and isinstance(value, str) and value:
            sign = "-" if name.startswith("old") else "+"
            yield from (f"{sign}{line}" for line in value.removesuffix("\n").split("\n"))


def ran_well(result: str) -> bool:
    return result.startswith("Exit code: 0\n")


def short_result(name: str, result: str) -> list[str]:
    result = result.partition(f"\n\n{OUTSIDE_TEXT}")[0]
    lines = result.splitlines()
    if name == "read_file":
        return [f"{len(lines)} lines"]
    if name == "list_files":
        return [f"{len(lines)} files"]
    if name in ("search_text", *GIT_TOOLS):
        more = [f"... {len(lines) - OUTPUT_LINES} more lines"] if len(lines) > OUTPUT_LINES else []
        return [*(brief(line, 200) for line in lines[:OUTPUT_LINES]), *more]
    if name == "run_command":
        start, *output = lines
        left_out = [f"... {len(output) - OUTPUT_LINES} lines"] if len(output) > OUTPUT_LINES else []
        start = [] if ran_well(result) else [start]
        return [*start, *left_out, *(brief(line, 200) for line in output[-OUTPUT_LINES:])]
    return [brief(result, 400 if name in ("remember", "forget") else 100)]
