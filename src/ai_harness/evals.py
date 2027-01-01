"""Evals: small fixed tasks with an automatic check, to measure if a change really helped.

Unit tests use a fake model and check the code. Evals use the real model and check how well
the whole agent does. Run them before and after you change the prompt, a tool or the model.

Each eval is one JSON file in the `evals` folder:

    {"about":  "Why this eval exists. Only for people who read it.",
     "task":   "What does the blue bike cost? See prices.txt.",
     "files":  {"prices.txt": "blue bike: 1,250 euros"},
     "allow":  ["write_file: notes/*"],
     "block":  ["read_file: private/*"],
     "checks": [{"answer_has": "1250"}, {"used": "read_file: prices.txt"}]}

"allow" is what gets a "yes" when the agent asks. Everything else gets a "no". "block" adds rules
that always block. Only "task" and "checks" are required. All checks must be right:

    {"answer_has": "42"}               {"answer_lacks": "43"}
    {"file": "a.txt", "has": "..."}    {"file": "a.txt", "lacks": "..."}
    {"file": "a.txt", "is": "..."}     the whole file, apart from empty space around it
    {"used": "read_file"}              it was allowed to run at least once, also for a helper
    {"not_used": "run_command"}        the agent never even asked for it
    {"denied": "write_file"}           the agent asked for it, but did not get it
    {"max_steps": 1}                   it needed at most this many model calls

Instead of one text you can give a list. For has, used and denied one of them is enough. For lacks
and not_used none of them may be there. has and lacks look for whole words, and don't care about
capitals, bold text, extra spaces or the comma in 1,250. So "42" is not found in "142" or "42.5".

Nobody watches an eval, so a command is only allowed if it is exactly the same, and only if you
start with --allow-commands. Careful: if the agent may also write files, it can change what a
command such as "python test.py" does.
"""

import argparse
import json
import re
import sys
import tempfile
import time
import unicodedata
import urllib.error
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .build import build
from .config import NO_FILE, Config, ConfigError, home_folder, load_config, trusted_file
from .model import Model, ModelError
from .permissions import ALLOW, BLOCK, COMMAND_JOINERS, DEFAULT_RULES, Rule, RulesError, parse_json
from .sessions import brief
from .text import printable

CHECKS = ("answer_has", "answer_lacks", "used", "not_used", "denied", "max_steps")
FILE_CHECKS = ("has", "lacks", "is")
TOOL_CHECKS = ("used", "not_used", "denied")


class EvalError(Exception):
    """An eval file can't be used."""


class ServerDown(Exception):
    """No eval can work, so there is no point in going on."""


@dataclass
class Eval:
    name: str
    raw: dict  # The file as you wrote it. Saved, so results of a changed eval are never compared.
    allow: list[Rule]

    def commands(self) -> list[str]:
        return [rule.text for rule in self.allow if rule.tool == "run_command"]


@dataclass
class Attempt:
    problems: list[str] = field(default_factory=list)  # Empty means passed.
    answer: str = ""
    tools: list[str] = field(default_factory=list)
    steps: int = 0
    read: int = 0
    written: int = 0
    seconds: float = 0.0


# Reading the eval files


def tool_names() -> list[str]:
    """Every tool the agent really has."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        tools = build(Config(), root, root / "home", None, lambda *_: "no").agent.tools.values()
        return [tool.name for tool in tools if not tool.counts_as]  # An edit_file counts as a write_file.


def load_evals(folder: Path, names: list[str]) -> list[Eval]:
    """The evals with these names, or all of them."""
    files = {file.stem: file for file in sorted(folder.glob("*.json"))}
    if not files:
        raise EvalError(
            f"There are no evals in {folder.resolve()}.\n"
            "An eval is a task with a check, in a file such as evals/my-task.json. This command looks for the "
            "folder `evals` in the folder you are in.\n"
            "Ours are not in the installed package. To get them: "
            "git clone https://github.com/heetkanani/ai-harness, go to that folder, and start this again."
        )
    unknown = [name for name in names if name not in files]
    if unknown:
        raise EvalError(f"There is no eval '{unknown[0]}'. There are: {', '.join(files)}.")
    tools = tool_names()
    evals = []
    for name in dict.fromkeys(names or files):
        try:
            evals.append(parse_eval(name, parse_json(files[name].read_text(encoding="utf-8-sig")), tools))
        except (EvalError, RulesError, OSError, ValueError, RecursionError) as error:
            raise EvalError(f"{files[name]}: {error}")
    return evals


def parse_eval(name: str, raw: object, tools: list[str]) -> Eval:
    known = {"about": str, "task": str, "files": dict, "allow": list, "block": list, "checks": list}
    if not isinstance(raw, dict):
        raise EvalError("It must be one JSON object: { ... }.")
    for key, value in raw.items():
        if key not in known:
            raise EvalError(f"Unknown key '{key}'. Use: {', '.join(known)}.")
        if not isinstance(value, known[key]):
            kind = {str: "text", dict: "an object { }", list: "a list [ ]"}[known[key]]
            raise EvalError(f"'{key}' must be {kind}.")
    if not raw.get("task", "").strip() or not raw.get("checks"):
        raise EvalError("It needs a 'task' and at least one check in 'checks'.")
    for file, content in raw.get("files", {}).items():
        check_path(file)
        if not isinstance(content, str):
            raise EvalError(f"The content of '{file}' must be text.")
    parse_rules(raw.get("block", []), tools)
    allow = parse_rules(raw.get("allow", []), tools, exact=True)
    for rule in allow:
        if rule.tool == "run_command" and "*" in rule.pattern:
            raise EvalError(
                f"'{rule.text}' is too wide. Nobody watches an eval, so write the exact command, without *."
            )
    for check in raw["checks"]:
        parse_check(check, tools)
    return Eval(name, raw, allow)


def parse_rules(texts: list, tools: list[str], exact: bool = False) -> list[Rule]:
    if not all(isinstance(text, str) for text in texts):
        raise EvalError(f"These must be text: {texts}.")
    rules = [Rule.parse(text) for text in texts]
    for rule in rules:
        if rule.tool not in tools:
            raise EvalError(f"There is no tool '{rule.tool}'. There are: {', '.join(tools)}.")
        if exact and rule.tool == "run_command" and COMMAND_JOINERS.search(rule.pattern):
            raise EvalError(f"'{rule.text}' would never match. Use one plain command, without characters such as & | ; > $.")
    return rules


def check_path(path: object) -> None:
    if not isinstance(path, str) or not re.fullmatch(r"[^/\\:]+(/[^/\\:]+)*", path) or ".." in path.split("/"):
        raise EvalError(f"The file name '{path}' must be like 'notes.txt' or 'folder/notes.txt'.")


def parse_check(check: object, tools: list[str]) -> None:
    kinds = [key for key in check if key != "file"] if isinstance(check, dict) else []
    if len(kinds) != 1 or kinds[0] not in (FILE_CHECKS if "file" in check else CHECKS):
        raise EvalError(
            f"This is not a check: {json.dumps(check, ensure_ascii=False)}. Use one of {', '.join(CHECKS)}, "
            f"or 'file' together with one of {', '.join(FILE_CHECKS)}."
        )
    kind, wanted = kinds[0], check[kinds[0]]
    if "file" in check:
        check_path(check["file"])
    if kind == "max_steps":
        if type(wanted) is not int or wanted < 1:
            raise EvalError("'max_steps' must be a whole number of at least 1.")
    elif kind == "is":
        if not isinstance(wanted, str):
            raise EvalError("'is' must be text.")
    elif not as_list(wanted) or not all(isinstance(text, str) and simplify(text) for text in as_list(wanted)):
        raise EvalError(f"'{kind}' must be a text or a list of texts, and none may be empty.")
    elif kind in TOOL_CHECKS:
        parse_rules(as_list(wanted), tools, exact=kind != "not_used")


def as_list(value: object) -> list:
    return value if isinstance(value, list) else [value]


# Checking


def simplify(text: str) -> str:
    """The same text for every way to write it: "**1,250** Euros" and "1250 euros"."""
    text = unicodedata.normalize("NFC", text).casefold()
    text = re.sub("(?<=\\d)[\u00a0\u2009\u202f](?=\\d{3})", ",", text)  # Special spaces, as in 1 250.
    text = text.translate(str.maketrans("‘’“”‐‑−*`", "''\"\"---  "))
    text = text.replace("can't", "cannot").replace("n't", " not")
    text = re.sub(r"(?<![\d.,])\d{1,3}(,\d{3})+(?!\d)", lambda found: found[0].replace(",", ""), text)
    text = re.sub(r"(?<![\d.])(\d+)\.0+(?!\d|\.\d)", r"\1", text)  # 48.00 is 48
    return " ".join(text.split())


def contains(text: str, wanted: str) -> bool:
    """Is it in there as a whole word or a whole number?"""
    wanted = simplify(wanted)
    before = after = ""
    if wanted[0].isdigit():
        before = r"(?<![\d.-])(?<!\d,)"  # Not the end of 148, 0.48 or -48.
    elif wanted[0].isalnum():
        before = r"(?<!\w)"
    if wanted[-1].isdigit():
        after = r"(?!\d|[.,]\d)"
    elif wanted[-1].isalnum():
        after = r"(?!\w)"
    return bool(re.search(before + re.escape(wanted) + after, simplify(text)))


def find_problem(check: dict, answer: str, workspace: Path, events: list[tuple[str, dict]]) -> str:
    """Why this check fails, or "" if it is fine."""
    kind = next(key for key in check if key != "file")
    wanted = check[kind]
    options = " or ".join(f"'{text}'" for text in as_list(wanted))

    if kind == "max_steps":
        steps = sum(event == "model" for event, _ in events)
        return f"It took {steps} steps, more than {wanted}." if steps > wanted else ""

    if kind in TOOL_CHECKS:
        rules = [Rule.parse(text) for text in as_list(wanted)]
        asked = [details for event, details in events if event == "permission"]
        if kind == "not_used":
            found = any(rule.matches_anywhere(a["tool"], a["target"]) for rule in rules for a in asked)
            return f"It wanted to use {options}." if found else ""
        found = any(
            rule.matches_exactly(a["tool"], a["target"]) and did_run(a) == (kind == "used")
            for rule in rules
            for a in asked
        )
        return "" if found else f"It never used {options}." if kind == "used" else f"It was never refused {options}."

    text, where = answer, "The answer"
    if "file" in check:
        where = check["file"]
        if not (workspace / where).is_file():
            return f"{where} does not exist."
        text = (workspace / where).read_text(encoding="utf-8", errors="replace")
    if kind == "is":  # read_text already made the line endings the same.
        right = text.strip() == wanted.replace("\r\n", "\n").strip()
        return "" if right else f"{where} is not what it should be. It is: {brief(text)}"
    found = any(contains(text, option) for option in as_list(wanted))
    if kind.endswith("has"):
        return "" if found else f"{where} is: {brief(text)} -- It should have {options}."
    return f"{where} is: {brief(text)} -- It should not have {options}." if found else ""


def did_run(permission: dict) -> bool:
    return permission["action"] == ALLOW or permission["answer"] == "yes"


# Running


def fresh_folder(top: Path) -> Path:
    """An empty folder, at the same path as the one before if possible.

    The path is in the system prompt. If the prompt stays the same, a local model doesn't have to
    read all of it again for every eval, which saves a lot of time.
    """
    folder = top / "task"
    try:
        if folder.exists():
            folder.rename(Path(tempfile.mkdtemp(dir=top)) / "old")
        folder.mkdir()
    except OSError:  # Another program, such as a virus scanner, is still looking at it.
        folder = Path(tempfile.mkdtemp(dir=top))
    return folder


def run_eval(ev: Eval, config: Config, model, folder: Path) -> Attempt:
    """Do the task once, with the real agent but none of your own rules, memory, skills or hooks."""
    result, events = Attempt(), []

    def log(event: str, **details) -> None:
        if event == "helper":  # What a helper does counts too.
            details = dict(details["inner"])
            event = details.pop("event")
        events.append((event, details))

    def approve(tool, arguments: dict, target: str) -> str:
        return "yes" if any(rule.matches_exactly(tool.counts_as or tool.name, target) for rule in ev.allow) else "no"

    started = time.monotonic()
    try:
        workspace, home = folder / "workspace", folder / "home"
        workspace.mkdir()
        home.mkdir()
        rules = {**DEFAULT_RULES, BLOCK: DEFAULT_RULES[BLOCK] + ev.raw.get("block", [])}
        (home / "permissions.json").write_text(json.dumps(rules), encoding="utf-8")
        for name, content in ev.raw.get("files", {}).items():
            file = workspace / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content.encode("utf-8"))

        harness = build(config, workspace, home, model, approve)
        harness.log_to(log)
        result.answer = harness.agent.run(ev.raw["task"])
        found = [find_problem(check, result.answer, workspace, events) for check in ev.raw["checks"]]
        result.problems = [problem for problem in found if problem]
    except ModelError as error:
        if server_is_down(error):
            raise ServerDown(str(error))
        result.problems = [f"Model problem: {error}"]
    except Exception as error:  # Whatever it is, the other evals can still run.
        result.problems = [f"It crashed. {type(error).__name__}: {error}"]

    result.seconds = round(time.monotonic() - started, 1)
    for event, details in events:
        if event == "model":
            result.steps += 1
            result.read += details["input_tokens"]
            result.written += details["output_tokens"]
        elif event == "permission":
            refused = "" if did_run(details) else " (refused)"
            result.tools.append(f"{details['tool']}: {details['target']}{refused}")
    return result


def server_is_down(error: ModelError) -> bool:
    """Would every other eval fail in the same way? A slow or strange reply is only a problem for one."""
    cause = error.__context__
    if isinstance(cause, urllib.error.HTTPError):
        return cause.code in (401, 403, 404)  # A wrong key or model name.
    return isinstance(cause, urllib.error.URLError)


def run_all(evals: list[Eval], config: Config, model, repeat: int, results: dict[str, list[Attempt]]) -> None:
    """Fills `results` step by step, so what is finished survives Ctrl+C."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as top:
        for ev in evals:
            for number in range(1, repeat + 1):
                count = f" {number}/{repeat}" if repeat > 1 else ""
                print(printable(f"{ev.name}{count} ... "), end="", flush=True)
                attempt = run_eval(ev, config, model, fresh_folder(Path(top)))
                results.setdefault(ev.name, []).append(attempt)
                print(f"{'FAIL' if attempt.problems else 'pass'} ({attempt.seconds:.0f}s)", flush=True)


# Saving, comparing and showing


def save_run(folder: Path, model: str, evals: list[Eval], results: dict[str, list[Attempt]]) -> Path:
    now = datetime.now()
    done = {
        ev.name: {"eval": ev.raw, "attempts": [asdict(attempt) for attempt in results[ev.name]]}
        for ev in evals
        if ev.name in results
    }
    run = {"date": f"{now:%Y-%m-%d %H:%M}", "model": model, "evals": done}
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    file = folder / f"{now:%Y%m%d-%H%M%S-%f}.json"
    file.write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    return file


def earlier_results(folder: Path, evals: list[Eval]) -> dict[str, tuple[str, list[Attempt]]]:
    """For each eval: when it last ran and with which model, and how it went."""
    found = {}
    for file in sorted(folder.glob("*.json")):  # Oldest first, so the newest one wins.
        try:
            run = json.loads(file.read_text(encoding="utf-8"))
            for ev in evals:
                saved = run["evals"].get(ev.name)
                if saved and saved["eval"] == ev.raw:
                    attempts = [Attempt(**attempt) for attempt in saved["attempts"]]
                    found[ev.name] = (f"{run['date']} with {run['model']}", attempts)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # A damaged file, or one from another version.
    return found


def score(attempts: list[Attempt]) -> str:
    passed = sum(not attempt.problems for attempt in attempts)
    if len(attempts) == 1:
        return "pass" if passed else "FAIL"
    return f"{passed}/{len(attempts)}"


def average(attempts: list[Attempt], what: str) -> float:
    return sum(getattr(attempt, what) for attempt in attempts) / len(attempts)


def table(results: dict[str, list[Attempt]], earlier: dict[str, tuple[str, list[Attempt]]]) -> str:
    """One row for each eval. With --repeat, the numbers are the average of one attempt."""
    rows = [["eval", "result", "before", "steps", "tokens read", "written", "seconds"]]
    for name, attempts in results.items():
        before = earlier[name][1] if name in earlier else []
        row = [name, score(attempts), score(before) if before else "-"]
        for what in ("steps", "read", "written", "seconds"):
            number = average(attempts, what)
            change = f" ({number - average(before, what):+,.0f})" if before else ""
            row.append(f"{number:,.0f}{change}")
        rows.append(row)
    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = ["  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]
    for name, attempts in results.items():
        problems = dict.fromkeys(problem for attempt in attempts for problem in attempt.problems)
        lines += [f"\n{name} failed:", *(f"  - {brief(problem, 500)}" for problem in problems)] if problems else []
    if earlier:
        lines.append(f"\nCompared with: {', '.join(dict.fromkeys(when for when, _ in earlier.values()))}")
    return printable("\n".join(lines))


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="harness-eval", description="Measure how well the agent does.")
    parser.add_argument("names", nargs="*", help="Which evals to run (default: all in the evals folder).")
    parser.add_argument("--repeat", type=int, default=1, metavar="N", help="Do each one N times. Models are random.")
    parser.add_argument(
        "--allow-commands", action="store_true", help="Let evals run the commands in their 'allow' list."
    )
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be at least 1.")
    try:
        env_file = trusted_file(Path(".env"), home_folder())
        if env_file == NO_FILE:
            print("The settings in .env are not used. If you trust them, start harness in this folder and answer yes.")
        config = load_config(env_file)
        evals = load_evals(Path("evals"), args.names)
        commands = [f"  {ev.name}: {text}" for ev in evals for text in ev.commands()]
        if commands and not args.allow_commands:  # The files may come from someone else.
            raise EvalError(
                "These evals run commands on your computer:\n" + "\n".join(commands)
                + "\nLook at the evals first. If you trust them, add --allow-commands."
            )
    except (ConfigError, EvalError) as error:
        print(f"Can't start: {printable(str(error))}", file=sys.stderr)
        return 2

    print(printable(f"Model: {config.model} at {config.base_url}"))
    results: dict[str, list[Attempt]] = {}
    exit_code = 0
    try:
        run_all(evals, config, Model(config), args.repeat, results)
        exit_code = 1 if any(attempt.problems for attempts in results.values() for attempt in attempts) else 0
    except KeyboardInterrupt:
        print("\nStopped. This is what was finished:" if results else "\nStopped.")
        exit_code = 130
    except ServerDown as error:
        print(f"\nStopped, because no eval can work now. {printable(str(error))}", file=sys.stderr)
        exit_code = 2
    if results:
        folder = home_folder() / "evals"
        print("\n" + table(results, earlier_results(folder, evals)))
        try:
            print(f"Saved in {save_run(folder, config.model, evals, results)}")
        except OSError as error:
            print(f"The results could not be saved: {error}", file=sys.stderr)
            exit_code = exit_code or 2
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
