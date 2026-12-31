"""The terminal interface: reads your input, shows progress, asks for approval."""

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Callable

from .agent import Agent
from .config import Config, ConfigError, home_folder, load_config
from .context import SUMMARIZE_AT, estimate
from .hooks import HooksError, load_hooks
from .memory import Memory, MemoryProblem
from .model import Model, ModelError, Reply
from .permissions import RulesError, load_permissions
from .prompt import build_opening
from .sessions import (
    Session,
    SessionError,
    Summary,
    brief,
    describe_log,
    find_session,
    list_sessions,
    one_line,
)
from .skills import TOOL_NAME as USE_SKILL
from .skills import Skill, SkillProblem, find_skill, load_skills, skill_request, skill_tool, skills_prompt
from .text import printable
from .tools import Tool, Workspace

HELP = (
    "Commands: /new starts a fresh conversation, /log shows every step so far, "
    "/rules shows permissions, /exit quits. Ctrl+C stops the current task.\n"
    "Memory: /memory lists what is remembered, /remember TEXT adds a fact, /forget TEXT deletes one.\n"
    "Space: /context shows how full the model's context is, /compact summarizes older messages now.\n"
    "Yours: /skills lists your skills, /NAME TEXT uses one, /hooks shows your hooks."
)


def ask_approval(tool: Tool, arguments: dict, target: str) -> str:
    """Show exactly what will happen. `target` is the real path or command, shown last."""
    thing = tool.target_name
    shown = {k: v for k, v in arguments.items() if k != tool.target_argument}
    shown[thing] = target
    print(f"\n  The model wants to use {tool.name}:")
    for name, value in shown.items():
        lines = printable(value).splitlines()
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


class Progress:
    """Prints what the loop is doing, so you can watch it work."""

    def __init__(self, context_tokens: int):
        self.context_tokens = context_tokens
        self.started = 0.0

    def thinking(self) -> None:
        self.started = time.monotonic()
        print("  ... waiting for the model", flush=True)

    def reply(self, reply: Reply) -> None:
        seconds = time.monotonic() - self.started
        full = round(100 * (reply.input_tokens + reply.output_tokens) / self.context_tokens)
        print(
            f"  [model: read {reply.input_tokens} tokens, wrote {reply.output_tokens}, {seconds:.1f}s, "
            f"context {full}% full]"
        )
        if reply.message.get("tool_calls") and reply.message["content"].strip():
            print(f"  {printable(reply.message['content'].strip())}")

    def full(self, percent: int) -> None:
        print(f"  [context is {percent}% full, so older messages are being summarized. This can take a while]")

    def summary(self, percent: int) -> None:
        print(f"  [summarized: context is now about {percent}% full]")

    def tool(self, name: str, arguments: str, result: str) -> None:
        limit = 400 if name in ("remember", "forget") else 100  # Facts are always shown in full.
        shown = brief(arguments, limit)
        if name == "run_command":  # Never shortened: it may have run without asking you.
            try:
                shown = one_line(str(json.loads(arguments)["command"]))
            except (ValueError, KeyError, TypeError, RecursionError):
                pass
        print(f"  [tool: {printable(brief(name, 100))} {printable(shown)}]")
        print(f"      -> {printable(brief(result, limit))}")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="harness", description="A small AI agent harness.")
    parser.add_argument("task", nargs="?", help="Do one task and exit. Leave out to chat.")
    parser.add_argument(
        "-w", "--workspace", type=Path, default=Path("."), help="Folder to work in (default: here)."
    )
    which = parser.add_mutually_exclusive_group()
    which.add_argument(
        "-c", "--continue", dest="latest", action="store_true",
        help="Continue the last conversation in this workspace.",
    )
    which.add_argument("-r", "--resume", metavar="ID", help="Continue a specific conversation.")
    which.add_argument("--sessions", action="store_true", help="List saved conversations and exit.")
    which.add_argument("--log", metavar="ID", help="Show every step of a conversation and exit.")
    args = parser.parse_args()
    if not args.workspace.is_dir():
        parser.error(f"'{args.workspace}' is not a folder.")
    if args.task and (args.sessions or args.log is not None):
        parser.error("--sessions and --log only show information, so they can't be used with a task.")

    try:
        return start(args)
    except SessionError as error:
        print(f"Session problem: {printable(str(error))}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130


def print_sessions(folder: Path) -> None:
    sessions = list_sessions(folder)
    if not sessions:
        print("No saved conversations yet.")
    for s in sessions[:20]:
        when = s.last_used[:16].replace("T", " ")
        print(printable(one_line(f"{s.id}  {when}  {len(s.requests)} request(s)  {s.workspace}")))
        print(f"    {printable(brief(s.requests[0], 80)) if s.requests else '(empty)'}")
    if len(sessions) > 20:
        print(f"({len(sessions) - 20} older ones are in {folder})")


def choose_session(args: argparse.Namespace, folder: Path, root: Path) -> Summary | None:
    """The earlier conversation to continue, or None for a new one."""
    if args.resume is not None:
        chosen = find_session(folder, args.resume)
        if chosen.workspace != root:
            raise SessionError(f'That conversation belongs to another folder. Add: -w "{chosen.workspace}"')
        return chosen
    if args.latest:
        for summary in list_sessions(folder):
            if summary.workspace == root and summary.messages:
                return summary
        print("No earlier conversation in this workspace, so this is a new one.")
    return None


def open_session(args: argparse.Namespace, folder: Path, root: Path, config: Config) -> tuple[Session, list[dict]]:
    """Returns the session to save to, and the earlier messages to continue from."""
    chosen = choose_session(args, folder, root)
    if chosen is None:
        return Session.new(folder, root, config.model, config.base_url), []

    if chosen.servers and config.base_url not in chosen.servers:
        print("This conversation was held with: " + printable(", ".join(sorted(chosen.servers))))
        print(f"Continuing sends all of it to: {printable(config.base_url)}")
        try:
            agreed = input("Continue? [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            agreed = False
        if not agreed:
            raise SessionError("Not continued, so nothing was sent.")

    session = Session(chosen.path, root, config.model, config.base_url)
    session.write("resumed", model=config.model, server=config.base_url)
    print(f"Continuing {session.id} ({len(chosen.messages)} earlier messages)")
    asked = [m.get("content") for m in chosen.messages if m.get("role") == "user"]
    if asked:
        print(f"  You last asked: {printable(brief(asked[-1], 100))}")
        print(f"  It answered: {printable(brief(chosen.messages[-1].get('content'), 100))}")
    return session, chosen.messages


def start(args: argparse.Namespace) -> int:
    home = home_folder()
    folder = home / "sessions"
    if args.sessions:
        print_sessions(folder)
        return 0
    if args.log is not None:
        print(printable(describe_log(find_session(folder, args.log).path)))
        return 0

    try:
        config = load_config()
    except ConfigError as error:
        print(f"Problem with your settings: {printable(str(error))}", file=sys.stderr)
        return 2
    workspace = Workspace(args.workspace, protected=home)
    memory = Memory(home / "memory.md")
    skills, skill_problems = load_skills(home / "skills")
    tools = workspace.tools() + memory.tools()
    # use_skill always counts, so a rule about it is still fine after you deleted your last skill.
    tool_names = [*(tool.name for tool in tools), USE_SKILL]
    if skills:
        tools.append(skill_tool(skills))
    try:
        permissions = load_permissions(home / "permissions.json", tool_names)
        hooks = load_hooks(home / "hooks.json", tool_names)
    except RulesError as error:
        print(f"Problem with your permission rules: {printable(str(error))}", file=sys.stderr)
        return 2
    except HooksError as error:
        print(f"Problem with your hooks: {printable(str(error))}", file=sys.stderr)
        return 2

    def opening() -> list[dict]:
        return build_opening(workspace.root, memory.for_prompt()[0], skills_prompt(skills))

    def renew_opening() -> list[dict]:
        try:
            return opening()
        except MemoryProblem:  # Not worth stopping a task for.
            return agent.opening

    try:
        remembered, left_out = len(memory.facts()), memory.for_prompt()[1]
        first_opening = opening()
    except MemoryProblem as error:
        print(f"Memory problem: {printable(str(error))}", file=sys.stderr)
        return 2
    progress = Progress(config.context_tokens)
    agent = Agent(
        model=Model(config),
        tools=tools,
        opening=first_opening,
        permissions=permissions,
        approve=ask_approval,
        hooks=hooks,
        on_thinking=progress.thinking,
        on_reply=progress.reply,
        on_tool=progress.tool,
        on_full=progress.full,
        on_summary=progress.summary,
        context_tokens=config.context_tokens,
        renew_opening=renew_opening,
    )

    print(printable(one_line(f"Model: {config.model} at {config.base_url}")))
    print(printable(one_line(f"Workspace: {workspace.root}")))
    print(f"Rules: {permissions.source}")
    print(f"Memory: {remembered} fact(s) in {memory.file}")
    if left_out:
        print(f"  Memory is too long, so the last {left_out} fact(s) are not used. Delete some lines.")
    if skills:
        print(f"Skills: {', '.join(skill.name for skill in skills)}")
    for problem in skill_problems:
        print(f"  Not usable: {printable(problem)}")
    if hooks.count():
        print(f"Hooks: {hooks.count()} in {hooks.file}")

    session, earlier = open_session(args, folder, workspace.root, config)
    # Looks up `session` each time, because /new replaces it.
    agent.log = hooks.log = lambda event, **details: session.write(event, **details)
    hooks.workspace = workspace.root
    hooks.show = lambda text: print(f"  [hook] {printable(text)}")
    try:
        agent.reset(earlier)

        if args.task:
            return 0 if handle(agent, skills, args.task) else 1

        print(HELP)
        while True:
            try:
                text = input("\nYou: ").strip()
            except (EOFError, KeyboardInterrupt):
                try:  # On Windows, Ctrl+C can arrive just after the prompt has ended.
                    time.sleep(0.2)
                except KeyboardInterrupt:
                    pass
                print()
                return 0
            if not text:
                continue
            if text == "/exit":
                return 0
            if text == "/new":
                session.close()
                session = Session.new(folder, workspace.root, config.model, config.base_url)
                agent.reset()
                refresh_memory(agent, opening)
                print("Started a new conversation.")
            elif text == "/log":
                print(printable(describe_log(session.path)) if session.path.exists() else "Nothing yet.")
            elif text == "/context":
                print(describe_context(agent))
            elif text == "/compact":
                run_compact(agent)
            elif text == "/rules":
                print(printable(permissions.describe()))
            elif text.split()[0] in ("/memory", "/remember", "/forget"):
                if memory_command(memory, text):
                    refresh_memory(agent, opening)
            elif text == "/skills":
                print(describe_skills(skills, skill_problems, home / "skills"))
            elif text == "/hooks":
                print(printable(hooks.describe()))
            else:
                handle(agent, skills, text)
    finally:
        session.close()


def describe_context(agent: Agent) -> str:
    schemas = agent.schemas()
    used = agent.meter.used(agent.messages, schemas)
    instructions = estimate(agent.opening[0]) + estimate(schemas)
    memory = sum(map(estimate, agent.opening[1:]))
    return (
        f"Context: about {used:,} of {agent.meter.limit:,} tokens ({agent.meter.percent(used)}% full)\n"
        f"  Instructions and tools: about {instructions:,}\n"
        f"  Remembered facts: about {memory:,}\n"
        f"  This conversation: about {max(0, used - instructions - memory):,}\n"
        f"Older messages are summarized automatically at {SUMMARIZE_AT:.0%}."
    )


def run_compact(agent: Agent) -> None:
    try:
        if not agent.summarize(agent.schemas()):
            print("This conversation is still short, so there is nothing to summarize.")
    except (ModelError, SessionError) as error:
        print(f"Not summarized: {printable(str(error))}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\nStopped. Nothing was changed.")


def memory_command(memory: Memory, text: str) -> bool:
    """Your own memory commands. Returns True if something changed."""
    command, *rest = text.split(maxsplit=1)
    fact = rest[0] if rest else ""
    try:
        if command == "/memory":
            print(printable("\n".join(map(str, memory.facts()))) or "Nothing is remembered yet.")
            print(f"You can edit this in {memory.file}")
            return False
        if command == "/remember":
            print(printable(memory.add(fact)))
        elif command == "/forget":
            print(printable(memory.remove(memory.find(fact))))
        return True
    except MemoryProblem as error:
        print(printable(str(error)))
        return False


def refresh_memory(agent: Agent, opening: Callable[[], list[dict]]) -> None:
    try:
        agent.update_opening(opening())
    except MemoryProblem as error:
        print(f"Memory was not updated: {printable(str(error))}", file=sys.stderr)


def describe_skills(skills: list[Skill], problems: list[str], folder: Path) -> str:
    lines = [f"/{skill.name}  {skill.description}" for skill in skills] or ["No skills yet."]
    lines += [f"Not usable: {problem}" for problem in problems]
    return printable("\n".join([*lines, f"Your skills are in {folder}. Changes count after a restart."]))


def handle(agent: Agent, skills: list[Skill], text: str) -> bool:
    """A request, or a skill you start yourself with "/name some text"."""
    if not text.startswith("/"):
        return run_turn(agent, text)
    name, *rest = text.split(maxsplit=1)
    try:
        skill = find_skill(skills, name)
    except SkillProblem as error:
        print(f"{HELP}\n{printable(str(error))}")
        return False
    typed = rest[0] if rest else ""
    return run_turn(agent, skill_request(skill, typed), typed)


def run_turn(agent: Agent, text: str, typed: str | None = None) -> bool:
    try:
        answer = agent.run(text, typed)
        print(f"\nAgent: {printable(answer)}")
        agent.hooks.after_reply(answer)
        return True
    except ModelError as error:
        print(f"\nModel problem: {printable(str(error))}", file=sys.stderr)
    except SessionError as error:
        print(f"\nStopped, because this step can't be saved. {printable(str(error))}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\nStopped.")
    return False


if __name__ == "__main__":
    sys.exit(main())
