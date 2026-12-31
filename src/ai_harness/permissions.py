"""Permissions: decide if a tool request is allowed, blocked, or needs your approval.

Rules are checked in this order, and the first match wins:

    1. block   -> never runs
    2. "always for this session" answers you already gave -> runs
    3. ask     -> asks you
    4. allow   -> runs
    5. nothing matched -> asks you (except use_skill, which only reads your own instructions)

A rule is a tool name, or a tool name and a pattern where * means "anything":

    "read_file"               every use of read_file
    "write_file: notes/*"     only files in the notes folder
    "run_command: git status" only this exact command

Be careful with * in allow rules for commands: it also allows every option.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

ALLOW, ASK, BLOCK = "allow", "ask", "block"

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
        if tool not in ("list_files", "read_file", "write_file"):
            pattern = " ".join(pattern.split())
        else:  # Write paths the way the harness does: "secrets/a.txt".
            pattern = pattern.replace("\\", "/").removeprefix("./")
            if pattern.endswith("/"):
                pattern += "*"
        return cls(text, tool, pattern or "*")

    def matches_exactly(self, tool: str, target: str) -> bool:
        """Strict match, for allow rules: when in doubt, it does NOT match."""
        if tool != self.tool:
            return False
        if self.pattern == "*":
            return True
        if tool == "run_command" and COMMAND_JOINERS.search(target):
            return False
        return matches(self.pattern, target.lower().strip())

    def matches_anywhere(self, tool: str, target: str) -> bool:
        """Wide match, for block and ask rules: when in doubt, it DOES match."""
        if tool != self.tool:
            return False
        texts = command_parts(target) if tool == "run_command" else [target.lower()]
        return any(matches(self.pattern, text) for text in texts)


def matches(pattern: str, text: str) -> bool:
    """Compare the whole text. Only * is special. "del *" also matches a plain "del"."""
    regex = ".*".join(re.escape(piece) for piece in pattern.split("*"))
    return bool(re.fullmatch(regex, text, re.DOTALL)) or (
        pattern.endswith(" *") and text == pattern[:-2]
    )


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
        lines.append("  anything else: ask (except use_skill, which only reads your own skills)")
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
            if Rule.parse(text).tool not in tool_names:
                raise RulesError(f"{file}: no such tool in rule '{text}'. Tools: {', '.join(tool_names)}.")
    return Permissions(rules, str(file))
