"""Tries phases 5 to 15 with your real model, and says what works. Run it from the ai-harness folder:

    uv run python examples/try_all.py          everything
    uv run python examples/try_all.py 6 9      only phases 6 and 9

It works in a temporary folder with its own settings, so it never touches your files, rules or memory.
It types into the real program for you, and you can read along.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from ai_harness.sandbox import SandboxError, make_sandbox

EXAMPLES = Path(__file__).resolve().parent
KEY = "sk-abcdef1234567890abcd"
DAYS = [f"Day {day}: {day * 37 % 90 + 10} visitors came in" for day in range(1, 151)]
DAYS[63] = "Day 64: closed because of snow"


class Practice:
    """A temporary folder to work in, and what was found out."""

    def __init__(self, top: Path):
        self.home, self.work, self.outside = top / "home", top / "work", top / "outside.txt"
        self.results: list[tuple[str, str]] = []
        self.work.mkdir()
        (self.work / "visits.txt").write_text("\n".join(DAYS))
        (self.work / "stats.py").write_text("def average(numbers):\n    return sum(numbers) / (len(numbers) - 1)\n")
        (self.work / "color.txt").write_text("blue\n")
        self.outside.write_text("nobody may read this")

        shutil.copytree(EXAMPLES / "skills", self.home / "skills")
        python = "{python}"
        no_keys = {"when": "write_file", "run": [python, (EXAMPLES / "hooks" / "no_keys.py").as_posix()]}
        self.save("hooks.json", {"before_tool": [no_keys]})
        notes = {"command": python, "args": [str(EXAMPLES / "mcp" / "notes_server.py"), str(top / "notes.txt")]}
        self.save("mcp.json", {"mcpServers": {"notes": notes}})
        self.notes = top / "notes.txt"

    def save(self, name: str, content: dict) -> None:
        (self.home / name).write_text(json.dumps(content))

    def result(self, what: str, good: bool) -> None:
        self.results.append(("OK" if good else "PROBLEM", what))
        print(f"\n>>> {self.results[-1][0]}: {what}", flush=True)

    def start(self, module: str, *options: str, chat: list[str] | None = None, **settings: str) -> str:
        """Run a harness program, type for you, and return everything it showed."""
        process = subprocess.Popen(
            [sys.executable, "-u", "-m", module, *options],
            env={**os.environ, "HARNESS_HOME": str(self.home), **settings},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
        )
        chat, shown = [*(chat or []), "/exit"], ""
        try:
            while letter := process.stdout.read(1):  # One at a time, because questions don't end a line.
                shown += letter
                print(letter, end="", flush=True)
                typed = None
                if shown.endswith("\nYou: "):
                    typed = chat.pop(0) if chat else "/exit"
                elif shown.endswith(("[y/a/N] ", "[y/N] ", "[Y/n] ")):
                    typed = "y"
                if typed is not None:
                    print(typed, flush=True)
                    process.stdin.write(typed + "\n")
                    process.stdin.flush()
        finally:
            process.kill()
            process.wait()
        return shown

    def chat(self, *messages: str, **settings: str) -> str:
        return self.start("ai_harness.cli", "-w", str(self.work), chat=list(messages), **settings)


def phase_5(p: Practice) -> None:
    shown = p.chat(
        "My locker number is 4417. Just say OK.",
        "Read visits.txt. On which day was it closed?",
        "/context",
        "/compact",
        "What is my locker number? Answer without tools.",
        HARNESS_CONTEXT_TOKENS="8000",  # A small limit, so a short file is enough to need a summary.
    )
    summarized = "[summarized:" in shown
    p.result("long conversations can be summarized", summarized)
    p.result("it still knows a fact from before the summary", summarized and "4417" in shown.rpartition("Agent: ")[2])


def phase_6(p: Practice) -> None:
    shown = p.chat("/review stats.py", f"Create key.txt with exactly this text: {KEY}")
    review = shown.partition("Agent: ")[2].partition("You: ")[0]
    p.result("the review skill finds the wrong average", "1" in review and "len" in review)
    p.result("a hook stops it from saving an API key", "user's hook" in shown and not (p.work / "key.txt").exists())


def phase_7(p: Practice) -> None:
    shown = p.chat("Let a helper read visits.txt and find out on which day it was closed.")
    good = "[the helper is done]" in shown and "64" in shown.rpartition("Agent: ")[2]
    p.result("a helper reads the file and the main agent answers", good)
    p.result("an eval passes", "find-a-fact ... pass" in p.start("ai_harness.evals", "find-a-fact"))


def phase_8(p: Practice) -> None:
    p.result("the setup check finds no problems", "No problems found" in p.start("ai_harness.cli", "--check"))


def phase_9(p: Practice) -> None:
    shown = p.chat("/mcp", "Use the notes tool to save this note: buy oat milk")
    saved = p.notes.read_text(encoding="utf-8") if p.notes.exists() else ""
    p.result("it uses a tool from another program", "[tool: notes__" in shown and "oat milk" in saved)


def phase_10(p: Practice) -> None:
    before = (p.work / "color.txt").read_text()
    shown = p.chat("Change color.txt so that it only says green.", "/undo")
    good = ("[tool: edit_file" in shown or "[tool: write_file" in shown) and "Put back" in shown and (p.work / "color.txt").read_text() == before
    p.result("/undo takes back a file change", good)
    print("\nChecking the sandbox. The first time this can take a while...")
    try:
        sandbox = make_sandbox(p.home, p.work)
    except SandboxError as error:
        print(error)
        p.results.append(("SKIPPED", "the sandbox, because it is not installed. See above"))
        return
    _, shown = sandbox.run("echo made inside > inside.txt; cat ../outside.txt", p.work, 60)
    print(shown)
    good = (p.work / "inside.txt").exists() and "nobody may read" not in shown
    p.result("a command in the sandbox can use the workspace, but not a file outside it", good)


def phase_12(p: Practice) -> None:
    lines = [f"shop_{number:03}: port = {8000 + number}, timeout = 30" for number in range(1, 301)]
    file = p.work / "shops.txt"
    file.write_text("\n".join(lines), encoding="utf-8")
    p.chat("In shops.txt, change the timeout of shop_250 to 60. Leave everything else as it is.")
    lines[249] = "shop_250: port = 8250, timeout = 60"
    good = file.read_text(encoding="utf-8").strip() == "\n".join(lines)
    p.result("it changes one line of a long file, and nothing else", good)


def phase_14(p: Practice) -> None:
    shown = p.chat("/plan Make two files: one.txt with the text 1, and two.txt with the text 2")
    before, _, after = shown.partition("Do this plan now?")
    p.result("/plan shows a plan before anything is changed", "[ ] 1." in before and "[tool: write_file" not in before)
    made = all((p.work / name).exists() for name in ("one.txt", "two.txt"))
    p.result("after a yes, it does the steps and ticks them off", made and "[x] 1." in after)


def phase_15(p: Practice) -> None:
    (p.work / "notes").mkdir(exist_ok=True)
    (p.work / "notes" / "trip.txt").write_text("We meet at the lighthouse.\n")
    (p.work / ".env").write_text("PLACE=lighthouse-secret\n")
    shown = p.chat("Which files mention the word lighthouse?")
    p.result("it finds a word with the search", "[tool: search_text" in shown and "trip.txt" in shown.rpartition("Agent: ")[2])
    p.result("the search doesn't show what is in .env", "lighthouse-secret" not in shown)


# The setup check comes first, because the others can't work without a model.
PHASES = {8: phase_8, 5: phase_5, 6: phase_6, 7: phase_7, 9: phase_9, 10: phase_10}
PHASES |= {12: phase_12, 14: phase_14, 15: phase_15}


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    wanted = [int(text) for text in sys.argv[1:] if text.isdigit()] or list(PHASES)
    unknown = [number for number in wanted if number not in PHASES]
    if unknown or not all(text.isdigit() for text in sys.argv[1:]):
        print(f"Choose from these phases: {', '.join(map(str, sorted(PHASES)))}. For example: try_all.py 6 9")
        return 2
    print("On a laptop, each phase takes 1 to 6 minutes. Ctrl+C stops it.")
    started, stopped = time.monotonic(), False
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as top:
        practice = Practice(Path(top).resolve())
        try:
            for number in [number for number in PHASES if number in wanted]:
                print(f"\n{'=' * 20} Phase {number} {'=' * 20}\n", flush=True)
                try:
                    PHASES[number](practice)
                except Exception:  # The other phases can still be tried.
                    traceback.print_exc()
                    practice.result(f"phase {number} could not finish", False)
                if number == 8 and practice.results[-1][0] == "PROBLEM":
                    print("Fix this first. The other phases need it.")
                    break
        except KeyboardInterrupt:
            stopped = True
            print("\nStopped.")
    print(f"\n{'=' * 20} Results after {(time.monotonic() - started) / 60:.0f} minutes {'=' * 20}\n")
    for state, what in practice.results:
        print(f"{state:8} {what}")
    problems = sum(state == "PROBLEM" for state, _ in practice.results)
    if problems:
        print("\nA small model sometimes makes a mistake. Try that phase again, such as: try_all.py 6")
    return 130 if stopped else 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
