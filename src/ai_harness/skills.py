"""Skills: instructions you write once, for a kind of task you do often.

A skill is a folder with a SKILL.md file: a name, a description, and the
instructions. The model always sees the names and descriptions, but only gets
the instructions when it needs them. So twenty skills cost almost no context.

    ---
    name: review
    description: Checks code for bugs. Use when the user asks for a review.
    ---
    1. Read every changed file...

Skills only come from the harness's own folder, never from the workspace.
Otherwise a project you downloaded could give the model instructions.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from .text import one_clean_line
from .tools import Tool, ToolError

TOOL_NAME = "use_skill"
MAX_DESCRIPTION_CHARS = 300
MAX_INSTRUCTIONS_CHARS = 12_000  # About 3,000 tokens.
MAX_LIST_CHARS = 4_000  # The list is sent with every single request.

# You start a skill by typing /name, so it can't have the name of a chat command.
CHAT_COMMANDS = set(
    "new log rules exit undo memory remember forget context compact skills hooks mcp help".split()
)


class SkillProblem(ToolError):
    """A skill can't be used, or there is no skill with that name."""


@dataclass
class Skill:
    name: str
    description: str
    instructions: str
    file: Path


def load_skills(folder: Path) -> tuple[list[Skill], list[str]]:
    """All usable skills, and what is wrong with the others."""
    try:
        paths = sorted(folder.iterdir())
    except FileNotFoundError:
        return [], []
    except OSError as error:
        return [], [one_clean_line(f"Can't read {folder}: {error}")]

    skills, problems = [], []
    for path in paths:
        try:
            if not path.name.startswith((".", "_")) and path.is_dir():
                skills.append(load_skill(path))
        except (SkillProblem, OSError, UnicodeDecodeError) as error:
            problems.append(one_clean_line(f"Skill '{path.name}': {error}"))
    return skills, problems


def load_skill(folder: Path) -> Skill:
    file = folder / "SKILL.md"
    try:
        text = file.read_text(encoding="utf-8-sig")  # Also turns Windows line endings into "\n".
    except FileNotFoundError:
        raise SkillProblem("there is no SKILL.md file in this folder.")
    settings, instructions = split_file(text)

    name = settings.get("name") or folder.name
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
        raise SkillProblem("the name must be 1 to 64 of a-z, 0-9 and -, and can't start with -.")
    if name != folder.name:
        raise SkillProblem(f"the name in the file is '{name}', but it must be the same as the folder name.")
    if name in CHAT_COMMANDS:
        raise SkillProblem(f"/{name} is already a chat command. Choose another name.")

    description = one_clean_line(settings.get("description", ""))[:MAX_DESCRIPTION_CHARS]
    if not description:
        raise SkillProblem("it needs a description, so the model knows when to use it.")
    if not instructions:
        raise SkillProblem("there are no instructions below the second --- line.")
    if len(instructions) > MAX_INSTRUCTIONS_CHARS:
        # Not cut, because the missing part could be the most important one.
        raise SkillProblem(
            f"the instructions have {len(instructions)} characters. The most is {MAX_INSTRUCTIONS_CHARS}."
        )
    return Skill(name, description, instructions, file)


def split_file(text: str) -> tuple[dict[str, str], str]:
    """The settings between the --- lines, and the instructions below them."""
    lines = text.split("\n")
    marks = [number for number, line in enumerate(lines) if line.rstrip() == "---"]
    if len(marks) < 2 or marks[0] != 0:
        raise SkillProblem("the file must start with a --- line, the name and description, and another --- line.")
    return parse_settings(lines[1 : marks[1]]), "\n".join(lines[marks[1] + 1 :]).strip()


def parse_settings(lines: list[str]) -> dict[str, str]:
    """Read "key: value" lines. This is the small part of the YAML format that skills need."""
    found: dict[str, list[str]] = {}
    key = ""
    for line in lines:
        if not line.strip() or line.startswith("#"):
            continue
        if line[0].isspace() or line.startswith("- "):  # More of the value above, or a list.
            if not key:
                raise SkillProblem(f"this line belongs to no setting: {line.strip()[:80]}")
            found[key].append(line.strip())
        elif ":" in line:
            key, _, value = line.partition(":")
            key = key.strip()
            found[key] = [value.strip()]
        else:
            raise SkillProblem(f"this line is not 'key: value': {line.strip()[:80]}")
    return {key: join_value(parts) for key, parts in found.items()}


def join_value(parts: list[str]) -> str:
    if re.fullmatch(r"[>|][-+\d]*", parts[0]):  # YAML for "the text is on the next lines".
        return " ".join(parts[1:])
    value = " ".join(parts).strip()
    for quote, escaped in (('"', '\\"'), ("'", "''")):
        inside = value[1:-1]
        # Only quotes around the whole value go away, so: "fix" or "repair" stays as it is.
        if len(value) > 1 and value[0] == value[-1] == quote and quote not in inside.replace(escaped, ""):
            return inside.replace(escaped, quote)
    return value


def skills_prompt(skills: list[Skill]) -> str:
    """The list of skills for the system prompt."""
    if not skills:
        return ""
    listed, total = [], 0
    for skill in skills:
        line = f"- {skill.name}: {skill.description}"
        if total + len(line) + 1 <= MAX_LIST_CHARS:
            listed.append(line)
            total += len(line) + 1
    if len(listed) < len(skills):
        listed.append(f"({len(skills) - len(listed)} more skills are not shown.)")
    return (
        "Skills are the user's instructions for some kinds of tasks. If one clearly fits the request, "
        "call use_skill with its name BEFORE you start. Otherwise ignore this list.\n" + "\n".join(listed)
    )


def find_skill(skills: list[Skill], name: str) -> Skill:
    wanted = name.strip().removeprefix("/").strip().lower()
    for skill in skills:
        if skill.name == wanted:
            return skill
    raise SkillProblem(f"There is no skill '{wanted}'. Available: {', '.join(s.name for s in skills)}.")


def skill_tool(skills: list[Skill]) -> Tool | None:
    if not skills:
        return None

    def use_skill(name: str) -> str:
        skill = find_skill(skills, name)
        return f"These are the user's instructions for this kind of task. Follow them.\n\n{skill.instructions}"

    return Tool(
        name=TOOL_NAME,
        description="Get the instructions of one skill from the skills list. Call it before starting the task.",
        parameters={"name": "The skill's name, exactly as in the list."},
        function=use_skill,
        target=lambda arguments: find_skill(skills, arguments["name"]).name,
        target_name="skill",
        target_argument="name",
        stop_if_denied=False,
        safe=True,
        only_looks=True,
        keep_result=True,
    )


def skill_request(skill: Skill, text: str) -> str:
    """The message to send when you type "/name some text" in the chat."""
    # What you typed comes first, so it is also what you see in the list of old conversations.
    request = f"{text.strip()}\n\nUse" if text.strip() else "Use"
    return f"{request} my instructions for '{skill.name}':\n\n{skill.instructions}"
