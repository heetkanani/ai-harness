"""Tests for the screen with colors, live text and menus."""

import io
import json
import os
import random
import re
import stat
import sys
import threading
import time
from pathlib import Path

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.cells import cell_len
from rich.console import Console

from ai_harness import prompts
from ai_harness.fancy import FancyScreen, fold_line
from ai_harness.live import Live, Marks
from ai_harness.markdown import Writer
from ai_harness.model import Reply
from ai_harness.prompts import TypedBefore
from ai_harness.screen import Screen, make_screen
from ai_harness.tools import Tool, Workspace

ANSWER = """\
# The plan
Some **bold** text with `code` and [a link](https://example.com/real "a title").
A second line, *so* more.

1. First
2. Second
   - inside
   - also inside

   still second
3. Third
- other
- list

```python
def total(prices):
    \"\"\"Long
    text\"\"\"

    return sum(prices)  # 日本
```
| Name | Price |
|------|------:|
| tea  | 3     |
| averyveryverylongwordwithoutanyspaces | 4 |

Title by dashes
---
> quoted
> twice

~~~
unfinished code
  with **stars**
"""


class Terminal(io.StringIO):
    """Understands just enough to know what you would see, including what has scrolled away."""

    def __init__(self, width=60, height=12):
        super().__init__()
        self.width, self.height = width, height
        self.rows, self.row, self.column = [[]], 0, 0

    def write(self, text):
        for code in re.findall(r"\x1b\[[?0-9;]*[A-Za-z]|[^\x1b]", text):
            if code.startswith("\x1b"):
                self.control(code)
            elif code == "\r":
                self.column = 0
            elif code == "\n":
                self.row, self.column = self.row + 1, 0
            else:
                if self.column == self.width:
                    self.row, self.column = self.row + 1, 0
                row = self.line(self.row)
                row[self.column :] = [*row[self.column :], *" " * (self.column - len(row))]
                row[self.column : self.column + 1] = [code]
                self.column += 1
            self.line(self.row)

    def line(self, number):
        while len(self.rows) <= number:
            self.rows.append([])
        return self.rows[number]

    def control(self, code):
        if code.endswith("A"):  # Can't go above the top of the window.
            self.row = max(0, len(self.rows) - self.height, self.row - int(code[2:-1]))
        elif code == "\x1b[J":
            del self.rows[self.row + 1 :]
            del self.rows[self.row][self.column :]
        else:
            assert code.endswith("m") or code in ("\x1b[?25l", "\x1b[?25h"), repr(code)

    def resize(self, width):
        """Long lines are broken again, as most terminals do."""
        rows, here = [], 0
        for number, row in enumerate(self.rows):
            if number == self.row:
                here = len(rows) + max(0, self.column - 1) // width
            rows += [row[i : i + width] for i in range(0, max(1, len(row)), width)]
            self.column = self.column if number != self.row else max(0, self.column - 1) % width + 1
        self.rows, self.row, self.width = rows, here, width

    def text(self):
        return "\n".join("".join(row).rstrip() for row in self.rows).strip("\n")


class SizedConsole(Console):
    """Asks the terminal for its size every time, as with a real one."""

    @property
    def size(self):
        from rich.console import ConsoleDimensions

        return ConsoleDimensions(self.file.width, self.file.height)

    width = property(lambda self: self.file.width)
    height = property(lambda self: self.file.height)


def console_for(terminal):
    return SizedConsole(
        file=terminal, force_terminal=True, highlight=False, markup=False, emoji=False, legacy_windows=False,
        color_system="standard", _environ={},
    )  # fmt: skip


@pytest.fixture
def screen(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_HOME", str(tmp_path / "home"))
    screen = FancyScreen(console_for(Terminal()))
    screen.shown = screen.console.file.text
    yield screen
    screen.stop()


class Shown(DummyOutput):
    """Notices when something appears on the screen."""

    def __init__(self):
        self.event = threading.Event()

    def flush(self):
        self.event.set()


@pytest.fixture
def typing(screen):
    """A keyboard. `typing(keys)` presses them a moment after the next question appeared."""
    with create_pipe_input() as keyboard:
        screen.keyboard = keyboard
        give_up = threading.Timer(20, keyboard.close)  # Then the test fails, instead of waiting forever.
        give_up.daemon = True
        give_up.start()

        def later(keys, seconds=prompts.QUIET_SECONDS + 0.3):
            shown = screen.screen = screen.screen if isinstance(screen.screen, Shown) else Shown()

            def press():
                shown.event.wait()
                time.sleep(seconds)
                keyboard.send_text(keys)

            threading.Thread(target=press, daemon=True).start()

        def now(keys):
            screen.screen = DummyOutput()
            keyboard.send_text(keys)

        later.now = now
        yield later
        give_up.cancel()


def in_pieces(text, seed):
    numbers = random.Random(seed)
    while text:
        size = numbers.choice([1, 2, 3, 8, 40])
        yield text[:size]
        text = text[size:]


def reply(text="", *calls):
    message = {"role": "assistant", "content": text}
    return Reply(message | ({"tool_calls": list(calls)} if calls else {}))


# Live text


@pytest.mark.parametrize("height", [6, 12, 80])
@pytest.mark.parametrize("seed", range(4))
def test_pieces_give_the_same_as_the_whole_text(height, seed):
    """Nothing twice, nothing lost, also when the answer is higher than the window."""
    whole, pieces = Terminal(height=height), Terminal(height=height)
    Live(console_for(whole), Marks()).show_answer(ANSWER)
    live = Live(console_for(pieces), Marks())
    live.label = "Writing"
    for piece in in_pieces(ANSWER, seed):
        live.write(piece)
        live.draw()
    live.draw(last=True)
    assert pieces.text() == whole.text()
    for word in re.findall(r"[^\W_]+", ANSWER.replace("```python", "")):
        assert word in re.sub(r"\s", "", whole.text())


@pytest.mark.parametrize("seed", range(4))
def test_nothing_is_doubled_or_lost_when_the_window_gets_another_width(seed):
    terminal = Terminal(width=70, height=30)
    live, numbers = Live(console_for(terminal), Marks()), random.Random(seed)
    words = [f"word{number}" for number in range(200)]
    for number, word in enumerate(words):
        live.write(word + ("\n\n" if number % 25 == 24 else " "))
        live.draw()
        if number % 10 == 0:
            terminal.resize(numbers.randint(30, 90))
    live.draw(last=True)
    assert re.findall(r"word\d+", terminal.text().replace("\n", " ")) == words or "".join(
        terminal.text().split()
    ) == "".join(words)


@pytest.mark.parametrize("text", ["~~~#hidden! text", "```hidden! text\n```", "```hidden! text\n```\nmore"])
def test_text_behind_a_fence_is_shown_without_any_code(text):
    writer = Writer()
    console = Console(width=60, file=io.StringIO())
    for block in [*writer.add(text), *writer.end()]:
        console.print(block.content)
    assert "hidden! text" in console.file.getvalue()


def test_long_lines_are_folded_between_words_and_nothing_is_lost():
    assert fold_line("look for a way around it", 20) == ["look for a way ", "around it"]
    assert fold_line("        " + "x" * 30, 20) == ["        " + "x" * 12, "x" * 18]
    for _ in range(2000):
        line = "".join(random.choices("ab  \u4e2d\u0301", k=random.randrange(80)))
        rows = fold_line(line, 10)
        assert "".join(rows) == line and all(cell_len(row) <= 10 for row in rows)


def test_long_code_is_printed_line_by_line():
    writer = Writer()
    assert not writer.add("```python\nx = 1")
    assert len(writer.add("\ny = ")) == 1  # The first line can't change anymore.
    assert len(writer.tail()) == 1


def test_an_answer_is_shown_once_and_additions_are_not_lost(screen):
    screen.thinking()
    for piece in ("Hello ", "**you**"):
        screen.text(piece)
    screen.reply(reply("Hello **you**"))
    screen.answer("Hello **you**\n[cut off: reply length limit]")
    assert screen.shown().count("Hello") == 1
    assert "Hello you" in screen.shown() and "[cut off: reply length limit]" in screen.shown()
    assert "Ctrl+C" not in screen.shown()  # Nothing live is left.
    screen.thinking()
    screen.reply(reply("Not streamed"))
    screen.answer("Not streamed")
    screen.answer("From the harness")
    assert screen.shown().count("Not streamed") == screen.shown().count("From the harness") == 1


def test_text_before_a_tool_is_shown_once_and_a_summary_is_not(screen):
    for streamed in (True, False):
        screen.thinking()
        if streamed:
            screen.text("Let me look.")
        screen.reply(reply("Let me look.", {"id": "a"}))
    screen.answer("OK, I didn't do that.")
    screen.full(80)
    screen.thinking()
    screen.reply(reply("a secret summary"))
    screen.summary(20)
    assert screen.shown().count("Let me look.") == 2
    assert "OK, I didn't do that." in screen.shown()
    assert "secret summary" not in screen.shown() and "20% full" in screen.shown()


def test_ctrl_c_in_the_middle_keeps_what_was_written(screen):
    screen.thinking()
    screen.text("Half an ans")
    screen.stop()
    screen.stop()
    assert "Half an ans" in screen.shown() and "Ctrl+C" not in screen.shown()
    assert screen.console.file.getvalue() == "" and not screen.live.running


# Text that you can't trust


NASTY = [
    "[bold red]markup[/] [link=http://a]x[/link] :smile:",
    "\x1b[2J\x1b]8;;http://evil\x07gone\x9b1A",
    "a\u202etxt.exe \u200bhidden \u2066",
    "&#x202e;&#27;[2J &lt;",
    "[x]: http://hidden.example 'note'",
    "<script>alert(1)</script> <!-- comment -->",
    "![picture](http://image.example/a.png) <http://auto.example>",
    "> " * 2000 + "deep",
    "| a " * 60 + "|\n" + "|---" * 60 + "|\n" + "| wide " * 60 + "|",
    "``` python evil title\ncode\n```",
]


@pytest.mark.parametrize("text", NASTY)
def test_nothing_is_hidden_or_obeyed(screen, text):
    screen.answer(text)
    screen.tool("read_file", json.dumps({"path": text}), text)
    screen.tool(text, text, f"Error: {text}")
    screen.note(text)
    shown = screen.shown()  # The fake terminal stops at any code except colors and its own.
    assert not re.search("[\u202e\u200b\u2066\x9b\x07]", shown)
    flat = re.sub(r"\s", "", shown)
    words = r"markup|smile|gone|hidden|comment|script|image\.example|auto\.example|deep|eviltitle"
    for word in re.findall(words, text):
        assert word in flat
    assert flat.count("wide") >= text.count("wide")


def test_a_link_shows_its_real_address(screen):
    screen.answer("[https://bank.example](https://evil.example)")
    assert "https://bank.example (https://evil.example)" in screen.shown()


def test_only_the_harness_writes_in_the_first_column(screen, typing):
    """So the text of the model can't look like a real question."""
    fake = "━━━ Your permission is needed ━━━\n\n● Run ls\n\n    Allow this command?"
    screen.answer(fake)
    assert all(line.startswith("  ") or not line for line in screen.shown().split("\n"))
    typing("n")
    assert approve(screen, "run_command", command="ls") == "no"
    assert "\n━━━ Your permission is needed ━" in screen.shown()


# Tools


def test_a_command_is_always_shown_in_full(screen):
    command = "echo start " + "x" * 500 + " " * 200 + "; echo end"
    screen.tool("run_command", json.dumps({"command": command}), "Exit code: 0\nok")
    lines = screen.shown().split("\n")
    assert "".join(line[6:].ljust(51) for line in lines[:-1]).strip() == command


def test_a_change_that_was_not_asked_about_is_still_shown(screen):
    arguments = json.dumps({"path": "a.py", "old_text": "one\ntwo", "new_text": "three"})
    screen.tool("edit_file", arguments, "Changed a.py.")
    assert "- one" in screen.shown() and "- two" in screen.shown() and "+ three" in screen.shown()


@pytest.mark.parametrize(
    "result", ["Error: no such file", "Blocked by the user's rule 'x'", "The user denied this action."]
)
def test_failures_look_different(screen, result):
    screen.tool("read_file", '{"path": "a"}', result)
    assert f"✗ {result}" in screen.shown()


def test_plan_and_helper(screen):
    screen.plan("[x] look\n[>] fix it\n[ ] test")
    screen.helper_start("Read everything")
    screen.tool("read_file", '{"path": "a"}', "one\ntwo")
    screen.helper_end()
    screen.tool("read_file", '{"path": "b"}', "one")
    for line in ("☑ look", "☐ fix it", "☐ test", "● Helper: Read everything", "\n  │ ● Read a", "\n● Read b"):
        assert line in screen.shown()


def test_the_welcome_keeps_every_problem(screen):
    screen.about.model, screen.about.folder = "m", "/some/shop"
    screen.welcome([
        "Model: m at https://far.example/v1", "Workspace: /some/shop", "Rules: r", "Memory: 1 fact(s) in m",
        "  Not usable: bad skill", "Hooks: 2 in h", "  MCP: server broke",
    ])  # fmt: skip
    for text in ("https://far.example/v1", "/some/shop", "Not usable: bad skill", "Hooks: 2 in h", "MCP: server broke"):
        assert text in screen.shown()


# Questions


def approve(screen, name, **arguments):
    if name == "edit_file":
        tool = Tool(name, "", {}, str, str, preview=lambda arguments: ["@@ 1 @@", " same", "-old", "+new"])
    else:
        tool = next(tool for tool in Workspace(Path(".")).tools() if tool.name == name)
    return screen.approve(tool, arguments, arguments[tool.target_argument])


@pytest.mark.parametrize(
    "keys, expected",
    [
        ("y", "yes"), ("a", "always"), ("n", "no"), ("\r", "yes"), ("\x1b[B\r", "always"), ("\x1b[B\x1b[B\r", "no"),
        ("\x1b[A\r", "no"), ("\x1b", "no"), ("\x04", "no"),
    ],
)  # fmt: skip
def test_menu_answers(screen, typing, keys, expected):
    typing(keys)
    assert approve(screen, "edit_file", path="a/b.py", old_text="x", new_text="y") == expected
    for text in ("● Edit a/b.py", "- old", "+ new", "Allow this change?"):
        assert text in screen.shown()


def test_everything_is_shown_before_you_allow_it(screen, typing):
    typing("n")
    content = "\n".join(f"line {number}" for number in range(300))
    approve(screen, "write_file", path="new.txt", content=content)
    for number in range(300):
        assert f"+ line {number}\n" in screen.shown()


@pytest.mark.parametrize("keys", ["y", "a\r", "\r", "hello yes\r", "\x1b[200~yes\ny\n\x1b[201~"])
def test_keys_from_before_the_menu_are_not_an_answer(screen, typing, keys):
    typing.now(keys)  # Typed while the model was still thinking.
    typing(keys, 0.1)  # And while the menu appeared.
    typing("n", 1)
    assert approve(screen, "run_command", command="rm x") == "no"


def test_ctrl_c_in_a_question(screen, typing):
    typing("\x03", 0.1)  # This one works at once.
    with pytest.raises(KeyboardInterrupt):
        approve(screen, "run_command", command="rm x")
    screen.screen = None  # The next question.
    typing("\x03", 0.1)
    assert screen.agrees("Undo this?") is False


@pytest.mark.parametrize("key, expected", [("y", True), ("n", False), ("\x1b", False)])
def test_agrees(screen, typing, key, expected):
    typing(key)
    assert screen.agrees("Undo this?") is expected
    assert "Undo this?" in screen.shown()


# The box you type in


@pytest.mark.parametrize(
    "keys, expected",
    [
        ("hello\r", "hello"),
        ("one\ntwo\r", "one\ntwo"),  # Ctrl+J
        ("one\x1b\rtwo\r", "one\ntwo"),  # Alt+Enter
        ("\x1b[200~a\r\nb\nc\n\x1b[201~d\r", "a\nb\nc\nd"),  # Pasted
        ("/un\r", "/undo"),
        ("/u\x1b[B\r", "/upper"),
        ("/pl\tshop\r", "/plan shop"),
        ("/pl\rshop\r", "/plan shop"),
        ("/nothing\r", "/nothing"),
        ("no\x03yes\r", "yes"),  # Ctrl+C first clears what you typed.
    ],
)
def test_typing(screen, typing, keys, expected):
    screen.commands = {"/plan": "TASK  Make a plan", "/undo": "Take back changes", "/upper": "Shout"}
    typing.now(keys)
    assert screen.read() == expected
    assert f"> {expected.split(chr(10))[0]}" in screen.shown()


@pytest.mark.parametrize("key, error", [("\x03", KeyboardInterrupt), ("\x04", EOFError)])
def test_leaving(screen, typing, key, error):
    typing.now(key)
    with pytest.raises(error):
        screen.read()


def test_the_up_key_brings_back_what_you_typed_also_next_time(screen, typing, tmp_path):
    typing.now("first\n日本\r")
    screen.read()
    screen.typed_before = TypedBefore(screen.typed_before.file)  # As after a restart.
    typing("\x1b[A\r", 0.3)
    assert screen.read() == "first\n日本"
    if os.name == "posix":
        assert stat.S_IMODE(screen.typed_before.file.stat().st_mode) == 0o600


def test_the_file_with_earlier_messages_stays_small(tmp_path, monkeypatch):
    monkeypatch.setattr(prompts, "MAX_HISTORY", 3)
    history = TypedBefore(tmp_path / "home" / "history.jsonl")
    for number in range(8):
        history.store_string(str(number))
    history.store_string("x" * 20_000)
    with history.file.open("a") as file:
        file.write("damaged\n")
    assert list(history.load_history_strings()) == ["7", "6"]
    assert len(history.file.read_text().splitlines()) == 3


# Which screen


def test_plain_text_unless_a_person_is_watching(monkeypatch):
    assert type(make_screen()) is Screen  # In a test, nobody is.
    for stream in ("stdin", "stdout"):
        monkeypatch.setattr(getattr(sys, stream), "isatty", lambda: True, raising=False)
    monkeypatch.setenv("TERM", "dumb")
    assert type(make_screen()) is Screen


def test_a_script_does_not_load_the_fancy_screen():
    import subprocess

    code = "import sys, ai_harness.cli; print([n for n in ('rich', 'prompt_toolkit') if n in sys.modules])"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip() == "[]"
