"""The terminal interface: reads your input, shows progress, asks for approval."""

import argparse
import sys
import time
from pathlib import Path

from .agent import Agent
from .config import load_config
from .model import Model, ModelError, Reply
from .prompt import build_system_prompt
from .tools import Tool, Workspace

HELP = "Commands: /new starts a fresh conversation, /exit quits. Ctrl+C stops the current task."


def printable(text: str) -> str:
    """Replace control characters, so model text can't hide things on your screen."""
    return "".join(c if c.isprintable() or c in "\n\t" else "?" for c in text)


def ask_approval(tool: Tool, arguments: dict) -> bool:
    print(f"\n  The model wants to use {tool.name}:")
    for name, value in arguments.items():
        lines = printable(value).splitlines()
        if len(lines) <= 1:
            print(f"    {name}: {''.join(lines)}")
        else:  # Start on a new line, so the indentation of code stays readable.
            print(f"    {name}:")
            for line in lines:
                print(f"      | {line}")
    try:
        return input("  Allow this? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        print("(no input, so denied)")
        return False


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
    workspace = Workspace(args.workspace)
    progress = Progress()
    agent = Agent(
        model=Model(config),
        tools=workspace.tools(),
        system_prompt=build_system_prompt(workspace.root),
        approve=ask_approval,
        on_thinking=progress.thinking,
        on_reply=progress.reply,
        on_tool=progress.tool,
    )

    print(f"Model: {config.model} at {config.base_url}")
    print(f"Workspace: {workspace.root}")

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
