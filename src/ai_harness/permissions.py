"""Permissions: decide if a tool request is allowed, blocked, or needs your approval.

Rules are checked in this order, and the first match wins:

    1. block   -> never runs
    2. "always for this session" answers you already gave -> runs
    3. ask     -> asks you
    4. allow   -> runs
    5. nothing matched -> asks you, except for tools that are harmless themselves: search_text,
       update_plan, use_skill and delegate

A rule is a tool name, or a tool name and a pattern where * means "anything":

    "read_file"               every use of read_file
    "write_file: notes/*"     only files in the notes folder
    "run_command: git status" only this exact command

search_text and git_changes show text from many files at once. So they leave out every file that
read_file may not open without asking, and every file that a block or ask rule of their own is about:

    "search_text: drafts/*"   as a block rule: never show text from the drafts folder

Tools from other programs (see mcp.py) are called "server__tool". Their pattern is compared with all
arguments as JSON. Block and ask rules also look at each text and each argument in it on its own:

    "notes__*"                every tool of the server "notes"
    "notes__add: *password*"  every note with this word in it
    "db__run: {\"db\":\"prod\"}"  every request with this argument, whatever else is in it

Be careful with * in allow rules for commands: it also allows every option. The same goes for
"server__tool": allow the whole tool, or an exact request, as /rules shows it after "always".
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

ALLOW, ASK, BLOCK = "allow", "ask", "block"
# Tools whose target is a path in the workspace.
FILE_TOOLS = ("list_files", "read_file", "write_file", "search_text", "git_changes", "git_history")

DEFAULT_RULES = {
    BLOCK: [
        "run_command: del *",
        "run_command: erase *",
        "run_command: rd *",
        "run_command: rmdir *",
        "run_command: rm *",
        "run_command: remove-item *",
        "run_command: shutdown *",
        "read_file: *.pem",
        "read_file: *.key",
        "read_file: *id_rsa",
    ],
    # Git can write its output to any file, even with a harmless-looking "git log".
    ASK: ["run_command: git *--output*"],
    ALLOW: ["list_files", "read_file"],
}

# These can join commands together or insert the output of another one, so
# "git log & something-bad" must not count as just "git log".
COMMAND_JOINERS = re.compile(r"[&|;<>`$%^()\r\n]")

# Words that start another command, such as "cmd /c del x" or "if exist x del x".
LAUNCHERS = set(
    "cmd powershell pwsh sh bash call start if else for do then sudo env exec nohup time "
    "xargs find forfiles".split()
)


class RulesError(Exception):
    """The rules file can't be used. The harness refuses to start rather than guess."""


@dataclass(frozen=True)
class Rule:
    text: str
    tool: str
    pattern: str = "*"

    @classmethod
    def parse(cls, text: str) -> "Rule":
        tool, colon, pattern = text.partition(":")
        tool, pattern = tool.strip(), pattern.strip().lower()
        if colon and not pattern:
            raise RulesError(f"The rule '{text}' has nothing after the colon.")
        if tool not in FILE_TOOLS:
            pattern = " ".join(pattern.split())
        else:  # Write paths the way the harness does: "secrets/a.txt".
            pattern = pattern.replace("\\", "/").removeprefix("./")
            if pattern.endswith("/"):
                pattern += "*"
        return cls(text, tool, pattern or "*")

    def matches_exactly(self, tool: str, target: str) -> bool:
        """Strict match, for allow rules: when in doubt, it does NOT match."""
        if not matches(self.tool, tool):
            return False
        if self.pattern == "*":
            return True
        if tool == "run_command" and COMMAND_JOINERS.search(target):
            return False
        return matches(self.pattern, target.lower().strip())

    def matches_anywhere(self, tool: str, target: str) -> bool:
        """Wide match, for block and ask rules: when in doubt, it DOES match."""
        if not matches(self.tool, tool):
            return False
        if tool == "run_command":
            texts = command_parts(target)
        elif "__" in tool:
            texts = request_texts(target)
        else:
            texts = [target.lower()]
        return any(matches(self.pattern, text) for text in texts)


def matches(pattern: str, text: str) -> bool:
    """Compare the whole text. Only * is special. "del *" also matches a plain "del"."""
    regex = ".*".join(re.escape(piece) for piece in pattern.split("*"))
    return bool(re.fullmatch(regex, text, re.DOTALL)) or (
        pattern.endswith(" *") and text == pattern[:-2]
    )


def is_known(tool: str, tool_names: list[str]) -> bool:
    """`tool_names` may contain "notes__*", because a server's tools are only known once it runs."""
    return any(matches(name, tool) for name in tool_names)


def request_texts(target: str) -> set[str]:
    """The JSON arguments of a tool from another program, and each text and argument inside on its own."""
    texts, todo = {target}, [json.loads(target)]
    while todo:
        value = todo.pop()
        if isinstance(value, str):
            texts.add(value)
        elif isinstance(value, list):
            todo += value
        elif isinstance(value, dict):
            todo += [*value, *value.values()]
            for name, item in value.items():
                item = " ".join(item.split()) if isinstance(item, str) else item
                texts.add(json.dumps({name: item}, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
    return {" ".join(text.lower().split()) for text in texts}


def command_parts(command: str) -> set[str]:
    """Every command inside a line, so "cd x && cmd /c del y" also gives "del y"."""
    parts = {" ".join(command.lower().split())}
    cleaned = re.sub(r"[\"'^@]", "", command.lower())
    cleaned = re.sub(r"\.(exe|cmd|bat|com)\b", "", cleaned)
    for piece in re.split(r"[&|;<>`$(){}\r\n]+", cleaned):
        words = piece.split()
        if not words:
            continue
        # Normally only the first word is a command. After "cmd", "if" etc. any word could be.
        # That way "git rm x" and "git commit -m 'del old'" don't count as deleting.
        starts = range(len(words)) if words[0] in LAUNCHERS else [0]
        for i in starts:
            rest = words[i + 1 :]
            names = [name for name in re.split(r"[/\\]", words[i]) if name]
            # The first name handles "del/q x". The last one handles "/bin/rm x".
            for first in {words[i], *names[:1], *names[-1:]}:
                parts.add(" ".join([first, *rest]))
    return parts


@dataclass(frozen=True)
class Decision:
    action: str  # ALLOW, ASK or BLOCK
    reason: str


class Permissions:
    def __init__(self, rules: dict[str, list[str]], source: str = "built-in rules"):
        self.rules = {action: [Rule.parse(t) for t in rules.get(action, [])] for action in (BLOCK, ASK, ALLOW)}
        self.source = source
        self.session: set[tuple[str, str]] = set()

    def decide(self, tool: str, target: str, otherwise: str = ASK) -> Decision:
        """`target` is what the tool acts on: a file path or a command."""
        for rule in self.rules[BLOCK]:
            if rule.matches_anywhere(tool, target):
                return Decision(BLOCK, rule.text)
        if (tool, target) in self.session:
            return Decision(ALLOW, "always for this session")
        for rule in self.rules[ASK]:
            if rule.matches_anywhere(tool, target):
                return Decision(ASK, rule.text)
        for rule in self.rules[ALLOW]:
            if rule.matches_exactly(tool, target):
                return Decision(ALLOW, rule.text)
        return Decision(otherwise, "no rule matched")

    def may_show(self, tool: str, folder: str, file: str) -> bool:
        """May this tool, which is already allowed for this folder, show a file inside it?

        A rule about the whole folder was handled before the tool started. A rule that is only about
        the file was not, and there is no moment to ask you. So then the file is left out.
        """
        for rule in self.rules[BLOCK] + self.rules[ASK]:
            if rule.matches_anywhere(tool, file) and not rule.matches_anywhere(tool, folder):
                return False
        return self.decide("read_file", file).action == ALLOW

    def all_rules(self) -> list[Rule]:
        return [rule for rules in self.rules.values() for rule in rules]

    def allow_for_session(self, tool: str, target: str) -> None:
        """Remember "always" for this exact file or command, until the program closes."""
        self.session.add((tool, target))

    def describe(self) -> str:
        lines = [f"Rules from {self.source}"]
        for action, rules in self.rules.items():
            lines.append(f"  {action}:")
            lines += [f"    {rule.text}" for rule in rules] or ["    (none)"]
        if self.session:
            lines.append("  always for this session:")
            lines += [f"    {tool}: {target}" for tool, target in sorted(self.session)]
        lines.append("  anything else: ask (except search_text, update_plan, use_skill and delegate, which change")
        lines.append("  nothing. search_text leaves out files that read_file would ask about)")
        return "\n".join(lines)


def parse_json(text: str) -> object:
    """Like json.loads, but if you wrote "block" twice, the first one is not silently dropped."""

    def check(pairs: list[tuple[str, object]]) -> dict:
        names = [name for name, _ in pairs]
        repeated = [name for name in names if names.count(name) > 1]
        if repeated:
            raise ValueError(f'"{repeated[0]}" is in there twice.')
        return dict(pairs)

    return json.loads(text, object_pairs_hook=check)


def load_permissions(file: Path, tool_names: list[str]) -> Permissions:
    """Read the rules file, creating it with safe defaults the first time."""
    try:
        if not file.exists():
            file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            file.write_text(json.dumps(DEFAULT_RULES, indent=2) + "\n", encoding="utf-8")
        rules = parse_json(file.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as error:
        raise RulesError(f"Can't read {file}: {error}")
    except (ValueError, RecursionError) as error:
        raise RulesError(f"{file} is not valid JSON: {error}")

    if not isinstance(rules, dict):
        raise RulesError(f"{file} must contain an object with allow, ask and block lists.")
    for action, texts in rules.items():
        if action not in DEFAULT_RULES:
            raise RulesError(f"{file}: unknown section '{action}'. Use allow, ask and block.")
        if not isinstance(texts, list) or not all(isinstance(text, str) for text in texts):
            raise RulesError(f"{file}: '{action}' must be a list of text rules.")
        for text in texts:
            if not is_known(Rule.parse(text).tool, tool_names):
                raise RulesError(f"{file}: no such tool in rule '{text}'. Tools: {', '.join(tool_names)}.")
    return Permissions(rules, str(file))
