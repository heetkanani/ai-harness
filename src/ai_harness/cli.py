"""The terminal interface: reads your input, shows progress, asks for approval."""

import argparse
import json
import signal
import sys
import time
from pathlib import Path
from typing import Callable

from .agent import Agent
from .build import Progress, build
from .config import Config, ConfigError, home_folder, load_config
from .context import SUMMARIZE_AT, estimate
from .doctor import check_setup
from .hooks import HooksError
from .mcp import McpError
from .memory import Memory, MemoryProblem
from .model import Model, ModelError, Reply
from .permissions import RulesError
from .sandbox import SandboxError, make_sandbox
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
from .skills import Skill, SkillProblem, find_skill, skill_request
from .text import printable
from .tools import Tool
from .undo import Changes

HELP = (
    "Commands: /new starts a fresh conversation, /undo takes back the last file changes, "
    "/log shows every step so far, "
    "/rules shows permissions, /exit quits. Ctrl+C stops the current task.\n"
    "Memory: /memory lists what is remembered, /remember TEXT adds a fact, /forget TEXT deletes one.\n"
    "Space: /context shows how full the model's context is, /compact summarizes older messages now.\n"
    "Yours: /skills lists your skills, /NAME TEXT uses one, /hooks shows your hooks, /mcp your outside tools."
)


def ask_approval(tool: Tool, arguments: dict, target: str) -> str:
    """Show exactly what will happen. `target` is the real path or command, shown last."""
    thing = tool.target_name
    shown = {k: v for k, v in arguments.items() if k != tool.target_argument}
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


class TerminalProgress(Progress):
    """Prints what the loop is doing, so you can watch it work."""

    def __init__(self, context_tokens: int):
        self.context_tokens = context_tokens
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
    which = parser.add_mutually_exclusive_group()
    which.add_argument(
        "-c", "--continue", dest="latest", action="store_true",
        help="Continue the last conversation in this workspace.",
    )
    which.add_argument("-r", "--resume", metavar="ID", help="Continue a specific conversation.")
    which.add_argument("--sessions", action="store_true", help="List saved conversations and exit.")
    which.add_argument("--log", metavar="ID", help="Show every step of a conversation and exit.")
    which.add_argument("--check", action="store_true", help="Check your setup and exit.")
    args = parser.parse_args()
    if not args.workspace.is_dir():
        parser.error(f"'{args.workspace}' is not a folder.")
    if args.task and (args.sessions or args.check or args.log is not None):
        parser.error("--sessions, --log and --check only show information, so they can't be used with a task.")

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
    for name in ("SIGTERM", "SIGHUP"):  # Such as closing the terminal. Exit in the normal way, so all is cleaned up.
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: sys.exit(1))
    home = home_folder()
    folder = home / "sessions"
    if args.sessions:
        print_sessions(folder)
        return 0
    if args.check:
        return check_setup(home)
    if args.log is not None:
        print(printable(describe_log(find_session(folder, args.log).path)))
        return 0

    try:
        config = load_config()
    except ConfigError as error:
        print(f"Problem with your settings: {printable(str(error))}", file=sys.stderr)
        return 2
    progress = TerminalProgress(config.context_tokens)
    try:
        if args.sandbox:
            print("Testing the sandbox...", flush=True)
        sandbox = make_sandbox(home, args.workspace) if args.sandbox else None
        harness = build(config, args.workspace, home, Model(config), ask_approval, progress, sandbox)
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

    print(printable(one_line(f"Model: {config.model} at {config.base_url}")))
    print(printable(one_line(f"Workspace: {workspace.root}")))
    print(f"Rules: {harness.permissions.source}")
    print(f"Memory: {remembered} fact(s) in {memory.file}")
    if left_out:
        print(f"  Memory is too long, so the last {left_out} fact(s) are not used. Delete some lines.")
    if skills:
        print(f"Skills: {', '.join(skill.name for skill in skills)}")
    for problem in harness.skill_problems:
        print(f"  Not usable: {printable(problem)}")
    if hooks.count():
        print(f"Hooks: {hooks.count()} in {hooks.file}")
    if sandbox:
        print(f"Sandbox: commands run in {sandbox.name}")
    for problem in harness.servers.problems:
        print(f"  MCP: {printable(problem)}")

    session, earlier = open_session(args, folder, workspace.root, config)
    # Looks up `session` each time, because /new replaces it.
    keep_copies = lambda: Changes(home / "undo" / session.id, workspace.root)
    harness.changes = keep_copies()
    harness.log_to(lambda event, **details: session.write(event, **details))
    hooks.show = lambda text: print(f"  [hook] {printable(text)}")
    try:
        agent.reset(earlier)

        if args.task:
            harness.changes.start_request()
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
                harness.changes = keep_copies()
                agent.reset()
                refresh_memory(agent, harness.opening)
                print("Started a new conversation.")
            elif text == "/log":
                print(printable(describe_log(session.path)) if session.path.exists() else "Nothing yet.")
            elif text == "/undo":
                run_undo(agent, harness.changes)
            elif text == "/context":
                print(describe_context(agent))
            elif text == "/compact":
                run_compact(agent)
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
                handle(agent, skills, text)
    finally:
        harness.servers.close()
        session.close()


def run_undo(agent: Agent, changes: Changes) -> None:
    """Show what would be taken back, and do it if you agree."""
    try:
        found = changes.last()
        if not found:
            print("Nothing to undo. This only takes back files that the agent wrote with write_file.")
            return
        print("The last request that changed files:")
        for change in found:
            what = "goes back to how it was" if change.copy else "is new, so it will be deleted"
            later = ". It was CHANGED AFTER that, and those changes are lost too" if changes.changed_since(change) else ""
            print(printable(f"  {change.file} {what}{later}"))
        if not agrees("Undo this? [y/N] "):
            print("Nothing was changed.")
            return
        said = "\n".join(changes.undo())
        print(printable(said))
        if changes.last() == found and agrees("Skip this one, so /undo can go on to earlier changes? [y/N] "):
            print(f"Skipped. The old files are in {changes.skip()}")
        agent.note(f"I undid your last file changes:\n{said}\nRead a file again before you change it.")
    except (OSError, SessionError) as error:
        print(f"Undo had a problem: {printable(str(error))}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\nStopped, maybe halfway. Type /undo again to finish.")


def agrees(question: str) -> bool:
    try:
        return input(question).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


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
    except KeyboardInterrupt as error:  # The sandbox may have something to say.
        print(printable(f"\nStopped. {error}".rstrip()))
    return False


if __name__ == "__main__":
    sys.exit(main())
