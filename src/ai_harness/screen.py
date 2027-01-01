"""The screen: everything you see, and everything you are asked.

`Screen` is plain text. It works everywhere, also in a script or a test. `FancyScreen` in fancy.py
has colors, menus and live text. Both have the same methods, so the chat doesn't need to know which one it has.
"""

import json
import os
import sys
import time
from dataclasses import dataclass

from .build import Progress
from .model import Reply
from .plan import TOOL_NAME as UPDATE_PLAN
from .sessions import brief, one_line
from .text import printable
from .tools import Tool


@dataclass
class About:
    """What the fancy screen shows at the top and the bottom."""

    model: str = ""
    folder: str = ""
    sandbox: str = ""  # Empty means: commands run directly on your computer.
    context_percent: int = 0


class Screen(Progress):
    """Plain text, line by line."""

    def __init__(self) -> None:
        # The chat fills these in once it knows them.
        self.context_tokens = 16_384
        self.commands: dict[str, str] = {}  # What you can type after "/", and what it does.
        self.about = About()
        self.started = 0.0
        self.mark = "  "  # Starts every line, so you can see which ones are from a helper.

    def thinking(self) -> None:
        self.started = time.monotonic()
        print(f"{self.mark}... waiting for the model", flush=True)

    def reply(self, reply: Reply) -> None:
        seconds = time.monotonic() - self.started
        full = round(100 * (reply.input_tokens + reply.output_tokens) / self.context_tokens)
        print(
            f"{self.mark}[model: read {reply.input_tokens} tokens, wrote {reply.output_tokens}, {seconds:.1f}s, "
            f"context {full}% full]"
        )
        if reply.message.get("tool_calls") and reply.message["content"].strip():
            print(f"{self.mark}{printable(reply.message['content'].strip())}")

    def full(self, percent: int) -> None:
        print(f"{self.mark}[context is {percent}% full, so older messages are being summarized. This can take a while]")

    def summary(self, percent: int) -> None:
        print(f"{self.mark}[summarized: context is now about {percent}% full]")

    def tool(self, name: str, arguments: str, result: str) -> None:
        if name == UPDATE_PLAN and result.startswith("Saved"):
            return  # You have just seen the plan itself.
        limit = 400 if name in ("remember", "forget") else 100  # Facts are always shown in full.
        shown = brief(arguments, limit)
        if name == "run_command":  # Never shortened: it may have run without asking you.
            try:
                shown = one_line(str(json.loads(arguments)["command"]))
            except (ValueError, KeyError, TypeError, RecursionError):
                pass
        print(f"{self.mark}[tool: {printable(brief(name, 100))} {printable(shown)}]")
        print(f"{self.mark}    -> {printable(brief(result, limit))}")

    def servers_start(self, names: list[str]) -> None:
        print(printable(f"Starting MCP servers: {', '.join(names)}..."), flush=True)

    def helper_start(self, task: str) -> None:
        print(f"  [a helper starts: {printable(brief(task, 300))}]")
        self.mark = "  | "

    def helper_end(self) -> None:
        self.mark = "  "
        print("  [the helper is done]")

    def welcome(self, lines: list[str]) -> None:
        """`lines` are the details of this start, such as where your rules are."""
        print(printable("\n".join(lines)))

    def read(self) -> str:
        """What you type. Raises EOFError or KeyboardInterrupt if you want to leave."""
        return input("\nYou: ").strip()

    def answer(self, text: str) -> None:
        print(f"\nAgent: {printable(text)}")

    def plan(self, steps: str) -> None:
        print("\n".join(f"{self.mark}{line}" for line in ["[plan]", *printable(steps).splitlines()]))

    def agrees(self, question: str) -> bool:
        try:
            return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            print()
            return False

    def note(self, text: str) -> None:
        """Something that one of your hooks says."""
        print(f"  [hook] {printable(text)}")

    def stop(self) -> None:
        """A request has ended, also after an error or Ctrl+C. Here there is nothing to clean up."""

    def approve(self, tool: Tool, arguments: dict, target: str) -> str:
        """Show exactly what will happen. `target` is the real path or command, shown last."""
        thing = tool.target_name
        shown = {k: v for k, v in arguments.items() if k != tool.target_argument}
        changes = tool.preview(arguments) if tool.preview else None
        if changes is not None:  # An existing file: only what changes, or you would have to search for it.
            shown = {"changes": "\n".join(changes) or "(none)"}
        if tool.target_argument:
            shown[thing] = target
        print(f"\n  The model wants to use {tool.name}:")
        for name, value in shown.items():
            name = one_line(printable(name))  # For a tool from another program, the model chooses these too.
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            lines = printable(text).splitlines()
            if len(lines) <= 1:
                print(f"    {name}: {''.join(lines)}")
            else:  # Start on a new line, so the indentation of code stays readable.
                print(f"    {name}:")
                for line in lines:
                    print(f"      | {line}")
        print(f"  y = yes, a = always for this exact {thing} until you exit, Enter = no")
        try:
            answer = input("  Allow this? [y/a/N] ").strip().lower()
        except EOFError:
            print("(no input, so denied)")
            return "no"
        return {"y": "yes", "yes": "yes", "a": "always", "always": "always"}.get(answer, "no")


def make_screen(plain: bool = False) -> Screen:
    """The fancy one if a person is watching in a real terminal, otherwise plain text."""
    if plain or os.environ.get("HARNESS_PLAIN") or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return Screen()
    if os.environ.get("TERM", "" if os.name == "posix" else "windows") in ("", "dumb"):
        return Screen()
    try:
        # Only now, because this takes a moment. A script that uses the harness shouldn't have to wait for it.
        from .fancy import FancyScreen

        "●╭❯".encode(terminal_encoding())
        return FancyScreen()
    except Exception:  # Such as a terminal that is too old. Plain text always works.
        return Screen()


def terminal_encoding() -> str:
    """Which characters the terminal can show. Python always sends UTF-8, so its own setting doesn't tell."""
    if os.name != "posix":
        return "utf-8"
    import locale

    return locale.nl_langinfo(locale.CODESET) or "ascii"
