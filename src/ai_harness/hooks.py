"""Hooks: your own programs that the harness runs at set moments.

A prompt asks the model to do something. A hook makes sure it happens, because the
harness runs it and the model has no say in it. There are three moments:

    before_tool   exit code 0 lets the tool run, anything else blocks it
    after_tool    what the program prints is added to the result the model sees
    after_reply   what the program prints is shown to you

They are written in hooks.json, in the harness's own folder:

    {"before_tool": [{"when": "write_file: *.env*", "run": ["{python}", "C:/scripts/check.py"]}],
     "after_tool":  [{"when": "write_file: *.py", "run": ["ruff", "format", "{target}"]}]}

"when" is a rule as in permissions.json. Without it, the hook runs for every tool.
"{target}" becomes the file or command, and "{python}" the Python that runs the harness.
The program can read all details as JSON from its input.

Programs start in the workspace, which may be a project you don't trust. So write full paths to
your scripts: "check.py" alone would run the project's own check.py. And "{python} -m name" may
load name.py from the project. Use "{python} -I -m name" instead.

The target comes from the model. It is given as one separate argument, so its spaces, quotes
and & mean nothing. That is only true if no shell reads it, so "cmd /c ... {target}" and
"sh -c ...{target}..." are refused. Don't start a script that does the same.
"""

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .permissions import FILE_TOOLS, Rule, RulesError, is_known, parse_json
from .tools import ToolError, environment, run_process

HOOK_TIMEOUT_SECONDS = 30
MAX_HOOK_OUTPUT_CHARS = 2_000
BEFORE_TOOL, AFTER_TOOL, AFTER_REPLY = MOMENTS = ("before_tool", "after_tool", "after_reply")
BATCH_FILES = (".bat", ".cmd")
PYTHON = "{python}"
SHELLS = ("cmd", "powershell", "pwsh")  # These read their arguments as code.
CODE_OPTION = re.compile(r"-[A-Za-z]*[ce]|--(eval|command)")  # "sh -c CODE", "node -e CODE"
SCRIPTS = (".py", ".sh", ".js", ".ps1")


class HooksError(Exception):
    """A hook can't be used. In hooks.json, that means the harness refuses to start."""


@dataclass(frozen=True)
class Hook:
    run: list[str]
    when: Rule | None = None  # None means every tool.

    def __str__(self) -> str:
        return " ".join(self.run)

    def is_for(self, tool: str, target: str) -> bool:
        return self.when is None or self.when.matches_anywhere(tool, target)


@dataclass(frozen=True)
class Outcome:
    exit_code: int | None  # None if it never finished.
    problem: str  # Why it failed, or "" if all went well.
    output: str = ""


class Hooks:
    def __init__(self, hooks: dict[str, list[Hook]] | None = None, file: Path = Path("hooks.json")):
        hooks = hooks or {}
        self.hooks = {moment: hooks.get(moment, []) for moment in MOMENTS}
        self.file = file
        # The harness sets these three once it knows them.
        self.workspace = Path()
        self.log: Callable[..., None] = lambda event, **details: None
        self.show: Callable[[str], None] = lambda text: None

    def before_tool(self, tool: str, target: str, arguments: dict) -> str | None:
        """None means go ahead. Otherwise the tool must not run, and this is the reason."""
        for hook in self.hooks[BEFORE_TOOL]:
            if hook.is_for(tool, target):
                outcome = self._run(BEFORE_TOOL, hook, tool, target, arguments=arguments)
                if outcome.exit_code is None:  # A broken guard must not leave the door open.
                    return f"The hook '{hook}' could not check this, so it is blocked. {outcome.problem}"
                if outcome.problem:
                    return outcome.output or f"The hook '{hook}' blocked this without a reason."
        return None

    def may_show(self, tool: str, folder: str, file: str) -> bool:
        """May this tool, which your hooks already allowed for this folder, show a file inside it?

        Not if a hook wants to check that file. Starting your program for every file would take too long.
        """
        return not any(
            hook.is_for("read_file", file) or (hook.is_for(tool, file) and not hook.is_for(tool, folder))
            for hook in self.hooks[BEFORE_TOOL]
        )

    def after_tool(self, tool: str, target: str, arguments: dict, result: str) -> str:
        """Text to add to the tool's result, or "" if there is nothing to add."""
        added = []
        for hook in self.hooks[AFTER_TOOL]:
            if hook.is_for(tool, target):
                outcome = self._run(AFTER_TOOL, hook, tool, target, arguments=arguments, result=result)
                if outcome.problem:
                    self.show(failure(hook, outcome))
                    added.append(failure(hook, outcome))
                elif outcome.output:
                    added.append(f"The hook '{hook}' says:\n{outcome.output}")
        return "\n".join(added)

    def after_reply(self, answer: str) -> None:
        for hook in self.hooks[AFTER_REPLY]:
            outcome = self._run(AFTER_REPLY, hook, answer=answer)
            if outcome.problem:
                self.show(failure(hook, outcome))
            elif outcome.output:
                self.show(outcome.output)

    def all_rules(self) -> list[Rule]:
        return [hook.when for hooks in self.hooks.values() for hook in hooks if hook.when]

    def count(self) -> int:
        return sum(map(len, self.hooks.values()))

    def describe(self) -> str:
        if not self.count():
            return f"No hooks. You can add them in {self.file}"
        lines = [f"Hooks from {self.file}"]
        for moment, hooks in self.hooks.items():
            lines.append(f"  {moment}:")
            for hook in hooks:
                lines.append(f"    {hook.when.text} -> {hook}" if hook.when else f"    {hook}")
            if not hooks:
                lines.append("    (none)")
        return "\n".join(lines)

    def _run(self, moment: str, hook: Hook, tool: str = "", target: str = "", **details) -> Outcome:
        """Run one hook and log it. A hook that can't run is an outcome, not a crash."""
        workspace = self.workspace.resolve()
        if tool in FILE_TOOLS:
            target = str(workspace / target)
        about_tool = {"tool": tool, "target": target} if tool else {}
        facts = {"event": moment, **about_tool, "workspace": str(workspace), **details}
        outcome = Outcome(None, "It was stopped.")  # What the log says after Ctrl+C.
        try:
            program = find_program(hook.run[0], workspace)
            exit_code, output = run_process(
                # The target stays one item of the list, so its spaces, quotes and & mean nothing.
                [program, *(item.replace("{target}", target) for item in hook.run[1:])],
                shell=False,
                cwd=workspace,
                timeout=HOOK_TIMEOUT_SECONDS,
                stdin_text=json.dumps(facts),
                env=hook_environment(),
            )
            problem = f"Exit code: {exit_code}." if exit_code else ""
            outcome = Outcome(exit_code, problem, cut(output.strip()))
        except (HooksError, ToolError, OSError, ValueError) as error:  # ValueError: a NUL in the target.
            outcome = Outcome(None, str(error))
        finally:
            self.log(
                "hook",
                moment=moment,
                tool=tool,
                target=target,
                program=str(hook),
                exit_code=outcome.exit_code,
                problem=outcome.problem,
                output=outcome.output,
            )
        return outcome


def hook_environment() -> dict[str, str]:
    env = environment()
    # An empty or relative entry means the workspace, so a project's json.py would be loaded.
    folders = [f for f in env.pop("PYTHONPATH", "").split(os.pathsep) if Path(f).is_absolute()]
    return {**env, "PYTHONPATH": os.pathsep.join(folders)} if folders else env


def failure(hook: Hook, outcome: Outcome) -> str:
    return f"The hook '{hook}' failed. {outcome.problem}" + (f"\n{outcome.output}" if outcome.output else "")


def cut(text: str) -> str:
    if len(text) <= MAX_HOOK_OUTPUT_CHARS:
        return text
    note = f"\n[cut: showing {MAX_HOOK_OUTPUT_CHARS} of {len(text)} characters]"
    return text[:MAX_HOOK_OUTPUT_CHARS] + note


def find_program(name: str, workspace: Path, batch_files: bool = False) -> str:
    """The full path of a program, never one that a project slipped in."""
    if name == PYTHON:
        return sys.executable
    if Path(name).is_absolute():
        if not os.path.exists(name):
            raise HooksError(f"There is no program {name}.")
        return name
    endings = (".com", ".exe", *BATCH_FILES) if os.name == "nt" else ("",)
    if name.lower().endswith(endings):
        endings = ("",)
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not Path(folder).is_absolute():
            continue  # Such as ".", which is wherever you happen to be.
        for ending in endings:
            # One full path at a time. Given only a name, which() may try the current folder first.
            found = shutil.which(os.path.join(folder, name + ending))
            if found:
                if not batch_files:
                    refuse_batch_file(found)
                refuse_untrusted_folder(Path(found), [workspace, Path.cwd()])
                return found
    raise HooksError(f"The program '{name}' was not found.")


def refuse_untrusted_folder(program: Path, folders: list[Path]) -> None:
    # Both where it is and where it leads, because either one could be a link.
    places = [program.parent.resolve(), program.resolve()]
    if any(place.is_relative_to(folder.resolve()) for place in places for folder in folders):
        raise HooksError(
            f"{program} is inside the workspace or the current folder, so it may not be the program "
            "you meant. If it is, write its full path instead."
        )


def is_batch_file(program: str) -> bool:
    # Windows ignores dots and spaces at the end of a name.
    return os.name == "nt" and program.lower().rstrip(". ").endswith(BATCH_FILES)


def refuse_batch_file(program: str) -> None:
    if is_batch_file(program):
        raise HooksError(
            f"{program} is a batch file. Windows runs those through cmd.exe, where a strange file name "
            "could start another command. Use an .exe or a Python script."
        )


def load_hooks(file: Path, tool_names: list[str]) -> Hooks:
    """Read hooks.json. No file means no hooks."""
    try:
        content = parse_json(file.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return Hooks(file=file)
    except (OSError, UnicodeDecodeError) as error:
        raise HooksError(f"Can't read {file}: {error}")
    except (ValueError, RecursionError) as error:
        raise HooksError(f"{file} is not valid JSON: {error}")

    if not isinstance(content, dict):
        raise HooksError(f"{file} must contain an object with {', '.join(MOMENTS)} lists.")
    hooks = {}
    for moment, entries in content.items():
        if moment not in MOMENTS:
            raise HooksError(f"{file}: unknown event '{moment}'. Use {', '.join(MOMENTS)}.")
        if not isinstance(entries, list):
            raise HooksError(f"{file}: '{moment}' must be a list of hooks.")
        try:
            hooks[moment] = [parse_hook(moment, entry, tool_names) for entry in entries]
        except (HooksError, RulesError) as error:
            raise HooksError(f"{file}: in {moment}: {error}")
    return Hooks(hooks, file)


def parse_hook(moment: str, entry: object, tool_names: list[str]) -> Hook:
    if not isinstance(entry, dict):
        raise HooksError('Each hook must be an object, such as {"run": ["{python}", "C:/scripts/check.py"]}.')
    unknown = [key for key in entry if key not in ("when", "run")]
    if unknown:
        raise HooksError(f"Unknown key '{unknown[0]}'. Use when and run.")
    run = entry.get("run")
    check_run(run, has_target=moment != AFTER_REPLY)
    if "when" not in entry:
        return Hook(run)
    if moment == AFTER_REPLY:
        raise HooksError("'when' is about tools, so it can't be used here.")
    if not isinstance(entry["when"], str):
        raise HooksError("'when' must be a text rule, such as \"write_file: *.py\".")
    rule = Rule.parse(entry["when"])
    if not is_known(rule.tool, tool_names):
        raise HooksError(f"No such tool in '{rule.text}'. Tools: {', '.join(tool_names)}.")
    return Hook(run, rule)


def check_run(run: object, has_target: bool) -> None:
    if not isinstance(run, list) or not run or not all(isinstance(item, str) for item in run):
        raise HooksError("'run' must be a list of texts: the program, then its arguments.")
    program = run[0]
    if not program.strip():
        raise HooksError("'run' must start with a program.")
    if "{target}" in program:
        raise HooksError("The program can't be {target}, or the model would choose what runs.")
    if not Path(program).is_absolute() and Path(program).name != program:
        raise HooksError(f"Write the full path of '{program}', or only its name.")
    refuse_batch_file(program)
    for name in re.findall(r"\{[A-Za-z_]+\}", " ".join(run[1:] if program == PYTHON else run)):
        if name == PYTHON:
            raise HooksError("{python} can only be the program, so the first item of 'run'.")
        if name != "{target}":
            raise HooksError(f"Unknown placeholder {name}. Use {{target}}, or {{python}} as the program.")
        if not has_target:
            raise HooksError("There is no {target} here, because this is not about a tool.")
    for before, item in zip(run, run[1:]):
        if "{target}" in item and could_be_code(program, before, item):
            raise HooksError(
                f"In '{' '.join(run)}', the {{target}} would be read as code, so the model could run anything. "
                "Let the program read it from its JSON input instead."
            )
        if item.endswith(SCRIPTS) and not item.startswith("-") and not Path(item).is_absolute():
            raise HooksError(f"Write the full path of '{item}', or the project's own file could run.")


def could_be_code(program: str, before: str, item: str) -> bool:
    """Only a separate item, or --option={target}, is certain to stay plain text."""
    name = Path(program).name.lower().removesuffix(".exe")
    plain = re.fullmatch(r"(--?[\w-]+=)?\{target\}", item)
    return name in SHELLS or not plain or bool(CODE_OPTION.fullmatch(before))
