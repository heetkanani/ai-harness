"""Asking you something: the box you type in, and menus with arrow keys.

prompt_toolkit does the hard part: reading single keys on every system, and editing text.
"""

import json
import math
import os
import re
import sys
import textwrap
import time
from pathlib import Path
from typing import Iterable

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.history import History
from prompt_toolkit.input.typeahead import clear_typeahead
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import (
    BufferControl,
    ConditionalContainer,
    Dimension,
    FormattedTextControl,
    HSplit,
    Layout,
    VSplit,
    Window,
)

from .live import Marks
from .text import printable

QUIET_SECONDS = 0.3  # How long no key may be pressed before a menu accepts an answer.
MAX_MATCHES = 8
MAX_HISTORY = 500
MAX_HISTORY_CHARS = 10_000  # A longer message is probably a pasted file.


class TypedBefore(History):
    """What you typed earlier, for the Up key. Kept in a file, so it is still there next time."""

    def __init__(self, file: Path):
        super().__init__()
        self.file = file

    def load_history_strings(self) -> Iterable[str]:
        """Newest first. If the file can't be read, there is simply no history."""
        try:
            lines = self.file.read_text(encoding="utf-8").splitlines()
            if len(lines) > 2 * MAX_HISTORY:
                self._write(lines[-MAX_HISTORY:], os.O_TRUNC)
        except (OSError, ValueError):
            return []
        return reversed([text for line in lines[-MAX_HISTORY:] if (text := self._read(line))])

    def _read(self, line: str) -> str:
        try:
            text = json.loads(line)
        except ValueError:
            return ""
        return text if isinstance(text, str) else ""

    def store_string(self, string: str) -> None:
        if len(string) <= MAX_HISTORY_CHARS:
            try:
                self._write([json.dumps(string)], os.O_APPEND)
            except OSError:
                pass  # Not worth stopping for.

    def _write(self, lines: list[str], how: int) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # On Mac and Linux, 0o600 means only you can read the file.
        with open(os.open(self.file, os.O_WRONLY | os.O_CREAT | how, 0o600), "w", encoding="utf-8") as file:
            file.write("".join(f"{line}\n" for line in lines))


def forget_typed_keys() -> None:
    """Keys from before a question were not an answer to it. The system may still have some."""
    if sys.platform == "win32":
        import ctypes

        # -10 is the keyboard.
        ctypes.windll.kernel32.FlushConsoleInputBuffer(ctypes.windll.kernel32.GetStdHandle(-10))
    else:
        import termios

        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


def choose(options: list[tuple[str, str]], marks: Marks, keyboard=None, screen=None) -> str:
    """A menu. Each option has a letter and a text. Returns the letter, or the last one for Esc.

    You may still be typing when it appears. So it only listens once no key was pressed for a moment.
    """
    keys = KeyBindings()
    chosen, listens_at, shown = 0, math.inf, False
    is_listening = Condition(lambda: time.monotonic() >= listens_at)

    def lines() -> list[tuple[str, str]]:
        parts = []
        width = max(20, app.output.get_size().columns - 6)
        for number, (_, text) in enumerate(options):
            here = number == chosen
            text = "\n    ".join(textwrap.wrap(printable(text), width))
            parts.append(("bold fg:ansicyan" if here else "", f"  {marks.choice if here else ' '} {text}\n"))
        return [*parts[:-1], (parts[-1][0], parts[-1][1].rstrip("\n"))]

    def wait_for_quiet(_) -> None:
        nonlocal listens_at
        if shown:
            listens_at = time.monotonic() + QUIET_SECONDS

    def now_visible(app) -> None:
        nonlocal shown
        if not shown:
            shown = True
            wait_for_quiet(app)

    def move(steps: int):
        def handler(event) -> None:
            nonlocal chosen
            chosen = (chosen + steps) % len(options)

        return handler

    keys.add(Keys.Any)(wait_for_quiet)
    keys.add(Keys.BracketedPaste)(wait_for_quiet)
    for key in ("enter", "escape", "up", "down", "tab", "c-j", "c-d"):
        keys.add(key, filter=~is_listening, eager=True)(wait_for_quiet)
    keys.add("up", filter=is_listening)(move(-1))
    keys.add("down", filter=is_listening)(move(1))
    keys.add("tab", filter=is_listening)(move(1))
    keys.add("enter", filter=is_listening)(lambda event: event.app.exit(result=options[chosen][0]))
    for key in ("escape", "c-d"):
        keys.add(key, filter=is_listening, eager=True)(lambda event: event.app.exit(result=options[-1][0]))
    for letter, _ in options:
        keys.add(letter, filter=is_listening)(lambda event: event.app.exit(result=event.data))
    keys.add("c-c")(lambda event: event.app.exit(exception=KeyboardInterrupt))

    menu = Window(FormattedTextControl(lines), wrap_lines=True, dont_extend_height=True, always_hide_cursor=True)
    app = Application(Layout(menu), key_bindings=keys, erase_when_done=True, input=keyboard, output=screen)
    app.ttimeoutlen = 0.05  # How long after Esc another key can make it an arrow key.
    app.after_render += now_visible
    clear_typeahead(app.input)  # Keys that prompt_toolkit has read already.
    if keyboard is None:
        forget_typed_keys()
    return app.run()


def has_text_after(what: str) -> bool:
    """Is this a command like "/plan TASK", or a skill? Then you aren't done after its name."""
    return what.startswith("Skill:") or bool(re.match(r"[A-Z]+  ", what))


class InputBox:
    """The box at the bottom, with the list of commands and the status under it."""

    def __init__(self, commands: dict[str, str], history: History, status: str, marks: Marks):
        self.commands, self.status, self.marks = commands, status, marks
        self.chosen = 0  # In the list of commands.
        self.buffer = Buffer(history=history, multiline=True, on_text_changed=lambda _: self._start_at_top())

    def _start_at_top(self) -> None:
        self.chosen = 0

    def matches(self) -> list[str]:
        text = self.buffer.text
        return [name for name in self.commands if name.startswith(text)] if re.fullmatch(r"/\S*", text) else []

    def _is_choosing(self) -> bool:
        return bool(self.matches()) and self.buffer.text not in self.commands

    def ask(self, keyboard=None, screen=None) -> str:
        """Raises KeyboardInterrupt or EOFError if you want to leave."""
        app = Application(
            Layout(self._layout()), key_bindings=self._keys(), erase_when_done=True, input=keyboard, output=screen
        )
        app.ttimeoutlen = 0.05
        return app.run()

    def _keys(self) -> KeyBindings:
        keys, buffer = KeyBindings(), self.buffer
        choosing = Condition(self._is_choosing)

        @keys.add("enter")
        def _(event) -> None:
            if self._is_choosing() and self._complete():
                return  # Now type the rest.
            buffer.append_to_history()
            event.app.exit(result=buffer.text)

        @keys.add("tab")
        def _(event) -> None:
            if self._is_choosing():
                self._complete()

        @keys.add("c-j")  # Ctrl+J. In many terminals, Alt+Enter and Ctrl+Enter work too.
        @keys.add("escape", "enter")
        def _(event) -> None:
            buffer.newline(copy_margin=False)

        @keys.add("up", filter=choosing)
        def _(event) -> None:
            self.chosen = (self.chosen - 1) % len(self.matches())

        @keys.add("down", filter=choosing)
        def _(event) -> None:
            self.chosen = (self.chosen + 1) % len(self.matches())

        @keys.add("c-c")
        def _(event) -> None:
            if buffer.text:
                buffer.reset()
            else:
                event.app.exit(exception=KeyboardInterrupt)

        @keys.add("c-d", filter=Condition(lambda: not buffer.text))
        def _(event) -> None:
            event.app.exit(exception=EOFError)

        return keys

    def _complete(self) -> bool:
        """Fill in the chosen command. Returns True if you can type more after it."""
        name = self.matches()[self.chosen]
        more = has_text_after(self.commands[name])
        self.buffer.text = f"{name} " if more else name
        self.buffer.cursor_position = len(self.buffer.text)
        return more

    def _layout(self) -> HSplit:
        left, right, low_left, low_right = self.marks.corners
        edge = lambda text, **size: Window(char=text, style="fg:ansibrightblack", **size)
        line = lambda start, stop: VSplit(
            [edge(start, width=1), edge("─", height=1), edge(stop, width=1)], height=1
        )
        typed = Window(
            BufferControl(self.buffer),
            wrap_lines=True,
            dont_extend_height=True,
            height=Dimension(min=1, max=10),
            get_line_prefix=lambda number, wrapped: [("bold", "  " if number or wrapped else "> ")],
        )
        box = VSplit([edge("│", width=1), Window(width=1), typed, Window(width=1), edge("│", width=1)])
        commands = Window(FormattedTextControl(self._command_list), dont_extend_height=True)
        status = Window(FormattedTextControl([("fg:ansibrightblack", f"  {self.status}")]), height=1)
        return HSplit([
            line(left, right),
            box,
            line(low_left, low_right),
            ConditionalContainer(commands, Condition(lambda: bool(self.matches()))),
            status,
        ])

    def _command_list(self) -> list[tuple[str, str]]:
        names = self.matches()
        first = max(0, self.chosen - MAX_MATCHES + 1)
        width = max(map(len, self.commands))
        parts = []
        for number, name in enumerate(names[first : first + MAX_MATCHES], first):
            here = number == self.chosen and self._is_choosing()
            what = printable(self.commands[name]).replace("\n", " ")
            parts += [("bold fg:ansicyan" if here else "", f"  {name:<{width}}  "), ("fg:ansibrightblack", f"{what}\n")]
        if len(names) > first + MAX_MATCHES:
            parts.append(("fg:ansibrightblack", f"  ... {len(names) - first - MAX_MATCHES} more\n"))
        return [*parts[:-1], (parts[-1][0], parts[-1][1].rstrip("\n"))] if parts else []
