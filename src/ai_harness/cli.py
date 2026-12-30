"""The terminal interface: reads your input, shows progress, asks for approval."""

import argparse
import sys
import time
from pathlib import Path

from .agent import Agent
from .config import home_folder, load_config
from .model import Model, ModelError, Reply
from .permissions import RulesError, load_permissions
from .prompt import build_system_prompt
from .tools import Tool, Workspace

HELP = (
    "Commands: /new starts a fresh conversation, /rules shows permissions, /exit quits. "
    "Ctrl+C stops the current task."
)


def printable(text: str) -> str:
    """Replace control characters, so model text can't hide things on your screen."""
    return "".join(c if c.isprintable() or c in "\n\t" else "?" for c in text)


def ask_approval(tool: Tool, arguments: dict, target: str) -> str:
    """Show exactly what will happen. `target` is the real path or command, shown last."""
    thing = "command" if tool.name == "run_command" else "file"
    shown = {k: v for k, v in arguments.items() if k not in ("path", "command")}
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

    def __init__(self):
        self.started = 0.0

    def thinking(self) -> None:
        self.started = time.monotonic()
        print("  ... waiting for the model", flush=True)

    def reply(self, reply: Reply) -> None:
        seconds = time.monotonic() - self.started
        print(f"  [model: read {reply.input_tokens} tokens, wrote {reply.output_tokens}, {seconds:.1f}s]")
        if reply.message.get("tool_calls") and reply.message["content"].strip():
            print(f"  {printable(reply.message['content'].strip())}")

    def tool(self, name: str, arguments: str, result: str) -> None:
        def one_line(text: str) -> str:
            text = printable(" ".join(text.split()))
            return text[:100] + ("..." if len(text) > 100 else "")

        print(f"  [tool: {name} {one_line(arguments)}]")
        print(f"      -> {one_line(result)}")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(prog="harness", description="A small AI agent harness.")
    parser.add_argument("task", nargs="?", help="Do one task and exit. Leave out to chat.")
    parser.add_argument(
        "-w", "--workspace", type=Path, default=Path("."), help="Folder to work in (default: here)."
    )
    args = parser.parse_args()
    if not args.workspace.is_dir():
        parser.error(f"'{args.workspace}' is not a folder.")

    config = load_config()
    home = home_folder()
    workspace = Workspace(args.workspace, protected=home)
    tools = workspace.tools()
    try:
        permissions = load_permissions(home / "permissions.json", [tool.name for tool in tools])
    except RulesError as error:
        print(f"Problem with your permission rules: {error}", file=sys.stderr)
        return 2
    progress = Progress()
    agent = Agent(
        model=Model(config),
        tools=tools,
        system_prompt=build_system_prompt(workspace.root),
        permissions=permissions,
        approve=ask_approval,
        on_thinking=progress.thinking,
        on_reply=progress.reply,
        on_tool=progress.tool,
    )

    print(f"Model: {config.model} at {config.base_url}")
    print(f"Workspace: {workspace.root}")
    print(f"Rules: {permissions.source}")

    if args.task:
        return 0 if run_turn(agent, args.task) else 1

    print(HELP)
    while True:
        try:
            text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not text:
            continue
        if text == "/exit":
            return 0
        if text == "/new":
            agent.reset()
            print("Started a new conversation.")
        elif text == "/rules":
            print(printable(permissions.describe()))
        elif text.startswith("/"):
            print(HELP)
        else:
            run_turn(agent, text)


def run_turn(agent: Agent, text: str) -> bool:
    try:
        print(f"\nAgent: {printable(agent.run(text))}")
        return True
    except ModelError as error:
        print(f"\nModel problem: {printable(str(error))}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\nStopped.")
    return False


if __name__ == "__main__":
    sys.exit(main())
