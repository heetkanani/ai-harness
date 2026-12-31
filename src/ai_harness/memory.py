"""Memory: facts that are still known in brand new conversations.

There is no magic here. A fact is a line in a text file. The harness reads the
file when a conversation starts and shows the facts to the model first.
"""

import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .sessions import SessionError, lock
from .text import one_clean_line
from .tools import Tool, ToolError

MAX_FACT_CHARS = 300
MAX_TOTAL_CHARS = 6_000  # About 1,500 tokens. Every fact is sent with every single request.

# Small models use these tools at odd moments, such as deleting a fact when you only asked a
# question. So the tools are only offered when your own message is about remembering.
MEMORY_WORDS = ("remember", "forget", "memor", "keep in mind", "note that")

HEADER = """\
# What the harness remembers about you.
# One fact per line. You can edit or delete lines. Lines starting with # are ignored.
"""


class MemoryProblem(ToolError):
    """The memory file can't be used, or a fact can't be saved or found."""


@dataclass
class Fact:
    text: str
    saved: str  # The date, or "" for a line you typed yourself.

    @classmethod
    def parse(cls, line: str) -> "Fact | None":
        line = line.strip()
        if not line or line.startswith("#"):
            return None
        found = re.fullmatch(r"(?:- )?(?:\[(\d{4}-\d\d-\d\d)\] )?(.+)", line)
        return cls(one_clean_line(found[2]), found[1] or "") if found else None

    def __str__(self) -> str:
        return f"- [{self.saved}] {self.text}" if self.saved else f"- {self.text}"


class Memory:
    def __init__(self, file: Path):
        self.file = file

    def _lines(self) -> list[str]:
        # Always read again, because you or another window may have changed the file.
        try:
            return self.file.read_text(encoding="utf-8-sig").splitlines()
        except FileNotFoundError:
            return HEADER.splitlines()
        except (OSError, UnicodeDecodeError) as error:
            raise MemoryProblem(f"Can't read {self.file}: {error}")

    def _save(self, lines: list[str]) -> None:
        # Write a new file, then swap it in, so a crash can't leave half a memory.
        file_to_replace = self.file.resolve()  # If it is a link, change the real file.
        temporary = file_to_replace.with_suffix(".tmp")
        try:
            data = ("\n".join(lines) + "\n").encode("utf-8")
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
                file.write(data)
            os.replace(temporary, file_to_replace)
        except (OSError, UnicodeEncodeError) as error:
            temporary.unlink(missing_ok=True)
            raise MemoryProblem(f"Can't save {self.file}: {error}")

    @contextmanager
    def _only_one_window(self):
        """Two windows saving at the same moment would lose one of the facts, so wait your turn."""
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            lock_file = open(self.file.with_suffix(".lock"), "a+b")
        except OSError as error:
            raise MemoryProblem(f"Can't save {self.file}: {error}")
        with lock_file:
            give_up = time.monotonic() + 10  # A busy computer can need a few seconds.
            while True:
                try:
                    lock(lock_file)
                    break
                except SessionError:
                    if time.monotonic() > give_up:
                        raise MemoryProblem("Another window is changing the memory. Try again.")
                    time.sleep(0.02)
            yield

    def facts(self) -> list[Fact]:
        return [fact for fact in map(Fact.parse, self._lines()) if fact]

    def add(self, text: str) -> str:
        with self._only_one_window():
            text = self.check_new(text)
            new = Fact(text, date.today().isoformat())
            if sum(len(str(fact)) + 1 for fact in [*self.facts(), new]) > MAX_TOTAL_CHARS:
                raise MemoryProblem("Memory is full. Forget something first.")
            self._save([*self._lines(), str(new)])
        return f"Remembered: {text}"

    def check_new(self, text: str) -> str:
        """The text as it would be saved. Checked before asking you, so you only see real choices."""
        text = one_clean_line(text)
        if not text:
            raise MemoryProblem("There is nothing to remember.")
        if len(text) > MAX_FACT_CHARS:
            raise MemoryProblem(f"A fact can be {MAX_FACT_CHARS} characters at most. Make it shorter.")
        if any(same(fact.text, text) for fact in self.facts()):
            raise MemoryProblem("That is already remembered, so there is nothing to save.")
        return text

    def find(self, text: str) -> str:
        """The one saved fact that is, or contains, this text."""
        given = Fact.parse(text)  # Also accepts a whole line, such as "- [2026-12-30] Has a dog".
        wanted = given.text.lower() if given else ""
        facts = {fact.text.lower(): fact.text for fact in self.facts()}
        if wanted in facts:
            return facts[wanted]
        found = [fact for lower, fact in facts.items() if wanted and wanted in lower]
        if len(found) == 1:
            return found[0]
        problem = "More than one fact matches" if found else "No fact matches"
        raise MemoryProblem(f"{problem} '{text}'. Saved facts: {found or list(facts.values()) or 'none'}")

    def remove(self, fact: str) -> str:
        """Delete exactly this fact. Use find() first to get it from a part of its text."""
        with self._only_one_window():
            lines = self._lines()
            kept = [line for line in lines if (Fact.parse(line) or Fact("", "")).text.lower() != fact.lower()]
            if len(kept) == len(lines):
                raise MemoryProblem(f"That fact is no longer there: {fact}")
            self._save(kept)
        return f"Forgot: {fact}"

    def for_prompt(self) -> tuple[str, int]:
        """The facts as text for the system prompt, and how many had to be left out."""
        used, total = [], 0
        facts = [str(fact) for fact in self.facts()]
        for fact in facts:
            if total + len(fact) + 1 <= MAX_TOTAL_CHARS:
                used.append(fact)
                total += len(fact) + 1
        return "\n".join(used), len(facts) - len(used)

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="remember",
                description=(
                    "Save one fact so you still know it in future conversations. Use it when the user "
                    "asks you to remember something, not when they ask a question. Never save passwords."
                ),
                parameters={
                    "fact": "One short, complete sentence, such as 'The user's exam is on 2027-01-14.' "
                    "Write full dates, never 'tomorrow'."
                },
                function=lambda fact: self.add(fact),
                target=lambda arguments: self.check_new(arguments["fact"]),
                target_name="fact",
                target_argument="fact",
                stop_if_denied=False,
                only_if_you_say=MEMORY_WORDS,
            ),
            Tool(
                name="forget",
                description="Delete one saved fact, when the user asks you to forget it or it is no longer true.",
                parameters={"fact": "The saved fact to delete, or a unique part of it."},
                function=lambda fact: self.remove(fact),
                target=lambda arguments: self.find(arguments["fact"]),
                target_name="fact",
                target_argument="fact",
                stop_if_denied=False,
                only_if_you_say=MEMORY_WORDS,
            ),
        ]


def same(one: str, other: str) -> bool:
    return one.lower().rstrip(". ") == other.lower().rstrip(". ")
