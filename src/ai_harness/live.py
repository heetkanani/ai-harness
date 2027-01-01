"""Printing in the terminal, with a few lines at the bottom that still change.

Those lines are the end of the answer that is being written, and "Thinking... 12 s". To change them, the
cursor goes back to the first one, and everything from there is printed again. Lines above
them are never touched, so the terminal's own scrolling and copying keep working.

While something is live, only one thread writes to the terminal. That isn't the main thread, because
Ctrl+C can stop the main thread anywhere, also halfway a line.
"""

import queue
import re
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterable, Iterator

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from .markdown import Block, Writer

try:
    import termios
except ImportError:  # Windows only shows keys while a program asks for them.
    termios = None

SECONDS_BETWEEN_DRAWS = 0.08
COLOR_CODES = re.compile("\x1b\\[[0-9;]*m")
ERASE_BELOW, HIDE_CURSOR, SHOW_CURSOR = "\x1b[J", "\x1b[?25l", "\x1b[?25h"


@dataclass(frozen=True)
class Marks:
    """The special characters. An old Windows terminal can't show all of them."""

    dot: str = "●"
    choice: str = "❯"
    to_do: str = "☐"
    done: str = "☑"
    yes: str = "✓"
    no: str = "✗"
    spinner: str = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    corners: str = "╭╮╰╯"


SIMPLE_MARKS = Marks("*", ">", "[ ]", "[x]", "+", "x", "|/-\\", "┌┐└┘")


class Live:
    def __init__(self, console: Console, marks: Marks):
        self.console = console
        self.marks = marks
        self.margin = "  "  # Before everything the model writes. Only the harness itself writes in the first column.
        self.label = ""  # What is being waited for.
        self.since = 0.0
        self._drawn: list[str] = []  # The lines that can still change, as they are on the screen now.
        self._width = 0  # Of the window, when they were made.
        self._writer = Writer()
        self._incoming: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._ended = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None

    def start(self, label: str, since: float | None = None) -> None:
        """Show that something is going on, until `end`."""
        self.end()
        self.label, self.since = label, time.monotonic() if since is None else since
        self._ended.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def write(self, text: str) -> None:
        """The next piece of what the model writes."""
        self._incoming.put(text)

    def end(self) -> None:
        """Print everything for good. It's fine to call this twice, also when Ctrl+C stopped the first one."""
        if self._thread:
            self._ended.set()
            self._thread.join()
            self._thread = None
        if self._error:
            error, self._error = self._error, None
            raise error

    def show(self, content: object, gap: bool = False, margin: str = "") -> None:
        """Print something for good."""
        self.end()
        self._put(self.lines(Block(content, gap), margin))

    def show_answer(self, text: str) -> None:
        """Text from the model that didn't come in piece by piece."""
        self.end()
        writer = Writer()
        self._put(self._lines([*writer.add(text), *writer.end()]))

    def lines(self, block: Block, margin: str) -> list[str]:
        """What to print, one string for each line of the screen."""
        width = max(10, self.console.width - 1 - cell_len(margin))  # Some terminals do odd things in the last column.
        with self.console.capture() as captured:
            self.console.print(block.content, width=width)
        text = captured.get()
        lines = [f"{margin}{line}" for line in text.removesuffix("\n").split("\n")] if text else []
        return [margin.rstrip(), *lines] if block.gap else lines

    def _lines(self, blocks: Iterable[Block]) -> list[str]:
        return [line for block in blocks for line in self.lines(block, self.margin)]

    def _run(self) -> None:
        try:
            with keys_not_shown():
                self._send(HIDE_CURSOR)
                try:
                    while not self._ended.wait(SECONDS_BETWEEN_DRAWS):
                        self.draw()
                    self.draw(last=True)
                finally:
                    self._send(SHOW_CURSOR)
        except BaseException as error:
            self._error = error

    def draw(self, last: bool = False) -> None:
        """Print what is finished for good, and then the lines that can still change."""
        pieces = []
        while not self._incoming.empty():
            pieces.append(self._incoming.get_nowait())
        done = self._writer.add("".join(pieces)) if pieces else []
        if last:
            self._put(self._lines([*done, *self._writer.end()]))
            return
        changed = pieces or self._width != self.console.width
        self._width = self.console.width
        tail = self._lines(self._writer.tail()) if changed else self._drawn[:-2]
        # Never higher than the window, because the cursor can't go back to a line that has scrolled away.
        room = max(1, self.console.height - 4)
        self._put(self._lines(done), [*tail[-room:], self.margin.rstrip(), self._status()])

    def _status(self) -> str:
        seconds = int(time.monotonic() - self.since)
        turning = self.marks.spinner[int(time.monotonic() / SECONDS_BETWEEN_DRAWS) % len(self.marks.spinner)]
        text = Text(f"{turning} {self.label}... {seconds} s", style="cyan", no_wrap=True, overflow="crop")
        text.append("   (Ctrl+C to stop)", style="dim")
        return self.lines(Block(text, gap=False), self.margin)[0]

    def _put(self, lines: list[str], live: list[str] = []) -> None:
        """One write for everything, so that you never see it half done."""
        if not lines and live[:-1] == self._drawn[:-1] and live:
            self._send(f"{self._back_to_start(self._drawn[-1:])}{ERASE_BELOW}{live[-1]}")
        elif lines or live or self._drawn:
            start = f"{self._back_to_start(self._drawn)}{ERASE_BELOW}" if self._drawn else ""
            self._send(start + "".join(f"{line}\n" for line in lines) + "\n".join(live))
        self._drawn = live

    def _back_to_start(self, drawn: list[str]) -> str:
        """If you made the window narrower, the terminal has broken long lines into more than one."""
        width = max(1, self.console.width)
        rows = sum(max(1, -(-cell_len(COLOR_CODES.sub("", line)) // width)) for line in drawn)
        up = min(rows, self.console.height) - 1
        return f"\r\x1b[{up}A" if up > 0 else "\r"

    def _send(self, text: str) -> None:
        self.console.file.write(text)
        self.console.file.flush()


@contextmanager
def keys_not_shown() -> Iterator[None]:
    """On Mac and Linux, a key you press would appear in the middle of the live lines, and push them around."""
    if termios is None or not sys.stdin.isatty():
        yield
        return
    keyboard = sys.stdin.fileno()
    before = termios.tcgetattr(keyboard)
    quiet = [*before]
    quiet[3] &= ~termios.ECHO
    termios.tcsetattr(keyboard, termios.TCSANOW, quiet)
    try:
        yield
    finally:
        termios.tcsetattr(keyboard, termios.TCSANOW, before)
