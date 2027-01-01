"""The terminal interface: reads your input, shows progress, asks for approval."""

import argparse
import signal
import sys
import time
from pathlib import Path
from typing import Callable

from .agent import Agent
from .build import build
from .config import NO_FILE, Config, ConfigError, home_folder, is_trusted, load_config, project_settings, trust
from .context import SUMMARIZE_AT, estimate
from .doctor import check_setup
from .git import changes_for_you
from .hooks import HooksError
from .mcp import McpError
from .memory import Memory, MemoryProblem
from .model import Model, ModelError
from .permissions import RulesError
from .plan import DO_THE_PLAN, PLAN_FIRST
from .sandbox import SandboxError, make_sandbox
from .screen import About, Screen, make_screen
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
from .setup import run_setup
from .skills import Skill, SkillProblem, find_skill, skill_request
from .text import printable
from .tools import ToolError, Workspace
from .undo import Changes

PACKAGE = "learn-ai-harness"  # Our name on PyPI, as in pyproject.toml.
COMMANDS = {
    "/help": "Show these commands",
    "/new": "Start a fresh conversation",
    "/plan": "TASK  Make a plan first, and do it once you agree",
    "/undo": "Take back the last file changes",
    "/diff": "Show what changed in git",
    "/log": "Show every step so far",
    "/rules": "Show your permission rules",
    "/memory": "Show what is remembered",
    "/remember": "TEXT  Remember a fact",
    "/forget": "TEXT  Forget a fact",
    "/context": "Show how full the model's context is",
    "/compact": "Summarize older messages now",
    "/skills": "Show your skills. /NAME TEXT uses one",
    "/hooks": "Show your hooks",
    "/mcp": "Show your outside tools",
    "/exit": "Quit. Ctrl+C stops the current task",
}
HELP = "\n".join(f"{name:<10} {what}" for name, what in COMMANDS.items())


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="harness", description="A small AI agent harness.")
    parser.add_argument("task", nargs="?", help="Do one task and exit. Leave out to chat.")
    parser.add_argument(
        "-w", "--workspace", type=Path, default=Path("."), help="Folder to work in (default: here)."
    )
    parser.add_argument(
        "--sandbox", action="store_true", help="Run commands in a closed-off space, without internet."
    )
    parser.add_argument("--plain", action="store_true", help="Plain text, without colors and menus.")
    which = parser.add_mutually_exclusive_group()
    which.add_argument(
        "-c", "--continue", dest="latest", action="store_true",
        help="Continue the last conversation in this workspace.",
    )
    which.add_argument("-r", "--resume", metavar="ID", help="Continue a specific conversation.")
    which.add_argument("--sessions", action="store_true", help="List saved conversations and exit.")
    which.add_argument("--log", metavar="ID", help="Show every step of a conversation and exit.")
    which.add_argument("--check", action="store_true", help="Check your setup and exit.")
    which.add_argument("--setup", action="store_true", help="Choose a model, get everything ready and exit.")
    which.add_argument("--version", action="store_true", help="Show the version and exit.")
    args = parser.parse_args()
    if args.version:
        from importlib.metadata import version  # Slow to load, and only needed here.

        print(f"{PACKAGE} {version(PACKAGE)}")
        return 0
    if not args.workspace.is_dir():
        parser.error(f"'{args.workspace}' is not a folder.")
    if args.task and (args.sessions or args.check or args.setup or args.log is not None):
        parser.error("--sessions, --log, --check and --setup don't start the agent, so they can't be used with a task.")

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


def open_session(
    args: argparse.Namespace, folder: Path, root: Path, config: Config, screen: Screen
) -> tuple[Session, list[dict]]:
    """Returns the session to save to, and the earlier messages to continue from."""
    chosen = choose_session(args, folder, root)
    if chosen is None:
        return Session.new(folder, root, config.model, config.base_url), []

    if chosen.servers and config.base_url not in chosen.servers:
        print("This conversation was held with: " + printable(", ".join(sorted(chosen.servers))))
        print(f"Continuing sends all of it to: {printable(config.base_url)}")
        if not screen.agrees("Continue?"):
            raise SessionError("Not continued, so nothing was sent.")

    session = Session(chosen.path, root, config.model, config.base_url)
    session.write("resumed", model=config.model, server=config.base_url)
    print(f"Continuing {session.id} ({len(chosen.messages)} earlier messages)")
    asked = [m.get("content") for m in chosen.messages if m.get("role") == "user"]
    if asked:
        print(f"  You last asked: {printable(brief(asked[-1], 100))}")
        print(f"  It answered: {printable(brief(chosen.messages[-1].get('content'), 100))}")
    return session, chosen.messages


def choose_settings(screen: Screen, home: Path, env_file: Path = Path(".env")) -> Config:
    """Your settings. A project's own .env only counts if you agree, because it could send your chat anywhere."""
    wanted = project_settings(env_file)
    if not wanted or is_trusted(wanted, env_file, home):
        return load_config(env_file)
    config = load_config(env_file)
    print(f"The file {printable(str(env_file.resolve()))} has settings for the harness: {', '.join(wanted)}")
    print(f"Then all you type, and every file it reads, goes to {printable(config.model)} at {printable(config.base_url)}")
    if screen.agrees("Did you make this file yourself, or do you trust it?"):
        trust(wanted, env_file, home)
        return config
    print("It is not used. Your own settings are.")
    return load_config(NO_FILE)


def start(args: argparse.Namespace) -> int:
    for name in ("SIGTERM", "SIGHUP"):  # Such as closing the terminal. Exit in the normal way, so all is cleaned up.
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: sys.exit(1))
    home = home_folder()
    folder = home / "sessions"
    if args.sessions:
        print_sessions(folder)
        return 0
    if args.setup:
        return run_setup(home)
    if args.check:
        return check_setup(home)
    if args.log is not None:
        print(printable(describe_log(find_session(folder, args.log).path)))
        return 0

    screen = make_screen(args.plain)
    try:
        config = choose_settings(screen, home)
    except ConfigError as error:
        print(f"Problem with your settings: {printable(str(error))}", file=sys.stderr)
        return 2
    screen.context_tokens = config.context_tokens
    try:
        if args.sandbox:
            print("Testing the sandbox...", flush=True)
        sandbox = make_sandbox(home, args.workspace) if args.sandbox else None
        harness = build(config, args.workspace, home, Model(config), screen.approve, screen, sandbox)
        memory, skills = harness.memory, harness.skills
        remembered, left_out = len(memory.facts()), memory.for_prompt()[1]
    except (RulesError, HooksError, McpError, MemoryProblem, SandboxError) as error:
        what = {
            RulesError: "permission rules",
            HooksError: "hooks",
            McpError: "MCP servers",
            MemoryProblem: "memory",
            SandboxError: "sandbox",
        }[type(error)]
        print(f"Problem with your {what}: {printable(str(error))}", file=sys.stderr)
        return 2
    agent, hooks, workspace = harness.agent, harness.hooks, harness.workspace

    lines = [
        one_line(f"Model: {config.model} at {config.base_url}"),
        one_line(f"Workspace: {workspace.root}"),
        f"Rules: {harness.permissions.source}",
        f"Memory: {remembered} fact(s) in {memory.file}",
    ]
    if left_out:
        lines.append(f"  Memory is too long, so the last {left_out} fact(s) are not used. Delete some lines.")
    if skills:
        lines.append(f"Skills: {', '.join(skill.name for skill in skills)}")
    lines += [f"  Not usable: {problem}" for problem in harness.skill_problems]
    if hooks.count():
        lines.append(f"Hooks: {hooks.count()} in {hooks.file}")
    if sandbox:
        lines.append(f"Sandbox: commands run in {sandbox.name}")
    lines += [f"  MCP: {problem}" for problem in harness.servers.problems]
    screen.about = About(config.model, str(workspace.root), sandbox.name if sandbox else "")
    screen.commands = COMMANDS | {f"/{skill.name}": f"Skill: {skill.description}" for skill in skills}
    screen.welcome(lines)

    session, earlier = open_session(args, folder, workspace.root, config, screen)
    # Looks up `session` each time, because /new replaces it.
    keep_copies = lambda: Changes(home / "undo" / session.id, workspace.root)
    harness.changes = keep_copies()
    harness.log_to(lambda event, **details: session.write(event, **details))
    hooks.show = screen.note
    try:
        agent.reset(earlier)

        if args.task:
            harness.changes.start_request()
            return 0 if handle(agent, screen, skills, args.task) else 1

        print("Type what you want, or /help to see all commands.")
        while True:
            try:
                screen.about.context_percent = agent.meter.percent(agent.meter.used(agent.messages, agent.schemas()))
                text = screen.read()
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
            if text == "/help":
                print(HELP)
            elif text == "/new":
                session.close()
                session = Session.new(folder, workspace.root, config.model, config.base_url)
                harness.changes = keep_copies()
                agent.reset()
                refresh_memory(agent, harness.opening)
                print("Started a new conversation.")
            elif text == "/log":
                print(printable(describe_log(session.path)) if session.path.exists() else "Nothing yet.")
            elif text == "/undo":
                run_undo(agent, harness.changes, screen)
            elif text == "/diff":
                show_diff(workspace)
            elif text == "/context":
                print(describe_context(agent))
            elif text == "/compact":
                run_compact(agent, screen)
            elif text == "/rules":
                print(printable(harness.permissions.describe()))
            elif text.split()[0] in ("/memory", "/remember", "/forget"):
                if memory_command(memory, text):
                    refresh_memory(agent, harness.opening)
            elif text == "/skills":
                print(describe_skills(skills, harness.skill_problems, home / "skills"))
            elif text == "/mcp":
                print(printable(harness.servers.describe()))
            elif text == "/hooks":
                print(printable(hooks.describe()))
            else:
                harness.changes.start_request()
                handle(agent, screen, skills, text)
    finally:
        harness.servers.close()
        session.close()


def show_diff(workspace: Workspace) -> None:
    try:
        print(printable(changes_for_you(workspace)))
    except (ToolError, OSError) as error:
        print(printable(str(error)))
    except KeyboardInterrupt:
        print("\nStopped.")


def run_undo(agent: Agent, changes: Changes, screen: Screen) -> None:
    """Show what would be taken back, and do it if you agree."""
    try:
        found = changes.last()
        if not found:
            print("Nothing to undo. This only takes back files that the agent wrote itself, not what a command did.")
            return
        print("The last request that changed files:")
        for change in found:
            what = "goes back to how it was" if change.copy else "is new, so it will be deleted"
            later = ". It was CHANGED AFTER that, and those changes are lost too" if changes.changed_since(change) else ""
            print(printable(f"  {change.file} {what}{later}"))
        if not screen.agrees("Undo this?"):
            print("Nothing was changed.")
            return
        said = "\n".join(changes.undo())
        print(printable(said))
        if changes.last() == found and screen.agrees("Skip this one, so /undo can go on to earlier changes?"):
            print(f"Skipped. The old files are in {changes.skip()}")
        agent.note(f"I undid your last file changes:\n{said}\nRead a file again before you change it.")
    except (OSError, SessionError) as error:
        print(f"Undo had a problem: {printable(str(error))}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\nStopped, maybe halfway. Type /undo again to finish.")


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


def run_compact(agent: Agent, screen: Screen) -> None:
    try:
        if not agent.summarize(agent.schemas()):
            print("This conversation is still short, so there is nothing to summarize.")
    except (ModelError, SessionError) as error:
        screen.stop()
        print(f"Not summarized: {printable(str(error))}", file=sys.stderr)
    except KeyboardInterrupt:
        screen.stop()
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


def handle(agent: Agent, screen: Screen, skills: list[Skill], text: str) -> bool:
    """A request, or a command that starts one: "/plan some task", or a skill with "/name some text"."""
    if not text.startswith("/"):
        return run_turn(agent, screen, text)
    name, *rest = text.split(maxsplit=1)
    typed = rest[0] if rest else ""
    if name == "/plan":
        return run_plan(agent, screen, typed)
    try:
        skill = find_skill(skills, name)
    except SkillProblem as error:
        print(f"{HELP}\n{printable(str(error))}")
        return False
    return run_turn(agent, screen, skill_request(skill, typed), typed)


def run_plan(agent: Agent, screen: Screen, task: str) -> bool:
    """First only a plan, and the work once you agree."""
    if not task:
        print("Say what the plan is for, such as: /plan add a discount code to the shop")
        return False
    agent.planning = True
    try:
        if not run_turn(agent, screen, PLAN_FIRST.format(task=task), task):
            return False
    finally:
        agent.planning = False
    if not screen.agrees("Do this plan now?"):
        print("Nothing was changed. Say what should be different, or use /plan again.")
        return True
    return run_turn(agent, screen, DO_THE_PLAN, task)


def run_turn(agent: Agent, screen: Screen, text: str, typed: str | None = None) -> bool:
    try:
        answer = agent.run(text, typed)
        screen.answer(answer)
        agent.hooks.after_reply(answer)
        return True
    except ModelError as error:
        screen.stop()
        print(f"\nModel problem: {printable(str(error))}", file=sys.stderr)
    except SessionError as error:
        screen.stop()
        print(f"\nStopped, because this step can't be saved. {printable(str(error))}", file=sys.stderr)
    except KeyboardInterrupt as error:  # The sandbox may have something to say.
        screen.stop()
        print(printable(f"\nStopped. {error}".rstrip()))
    finally:
        screen.stop()
    return False


if __name__ == "__main__":
    sys.exit(main())
