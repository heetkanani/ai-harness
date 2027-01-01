"""Puts all the parts together: one agent for one folder, with your rules, memory, skills and hooks.

The chat and the evals both use this, so the evals test the same agent that you use.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .agent import Agent
from .config import Config
from .git import TOOL_NAMES as GIT_TOOLS
from .git import git_tools
from .hooks import Hooks, load_hooks
from .mcp import Servers, load_servers
from .memory import Memory, MemoryProblem
from .permissions import ALLOW, Permissions, load_permissions
from .plan import plan_tool
from .prompt import build_opening
from .sandbox import Sandbox
from .search import search_tool
from .skills import TOOL_NAME as USE_SKILL
from .skills import Skill, load_skills, skill_tool, skills_prompt
from .subagent import delegate_tool, helper_opening
from .tools import Tool, Workspace
from .undo import Changes


class Progress:
    """What to do when something happens. Does nothing; the terminal has a version that prints."""

    # Gets the model's text piece by piece, while it is being written. None means: only the whole reply.
    text: Callable[[str], None] | None = None

    def thinking(self) -> None: ...
    def reply(self, reply) -> None: ...
    def plan(self, steps: str) -> None: ...
    def tool(self, name: str, arguments: str, result: str) -> None: ...
    def full(self, percent: int) -> None: ...
    def summary(self, percent: int) -> None: ...
    def helper_start(self, task: str) -> None: ...
    def helper_end(self) -> None: ...
    def servers_start(self, names: list[str]) -> None: ...


@dataclass
class Harness:
    agent: Agent
    workspace: Workspace
    memory: Memory
    permissions: Permissions
    hooks: Hooks
    skills: list[Skill]
    skill_problems: list[str]
    opening: Callable[[], list[dict]]  # Rebuilds the first messages with the newest facts.
    servers: Servers  # The outside programs from mcp.json. Close them at the end.
    changes: Changes | None = None  # Copies for /undo. None means nothing is kept.

    def log_to(self, log: Callable[..., None]) -> None:
        """Save every step with this function."""
        self.agent.log = self.hooks.log = log


def build(
    config: Config,
    root: Path,
    home: Path,
    model,
    approve: Callable[[Tool, dict, str], str],
    progress: Progress | None = None,
    sandbox: Sandbox | None = None,
) -> Harness:
    """Raises RulesError, HooksError, McpError or MemoryProblem if one of your files can't be used."""
    progress = progress or Progress()
    # The copies go to `harness.changes`. Which conversation they belong to is known later.
    workspace = Workspace(
        root,
        protected=home,
        sandbox=sandbox,
        before_write=lambda file: harness.changes and harness.changes.before_write(file),
        after_write=lambda file: harness.changes and harness.changes.after_write(file),
    )
    memory = Memory(home / "memory.md")
    skills, skill_problems = load_skills(home / "skills")

    servers = load_servers(home / "mcp.json")

    def may_show(tool: str, folder: str, file: str) -> bool:
        """For tools that show many files at once, and so can't ask you about each one."""
        return permissions.may_show(tool, folder, file) and hooks.may_show(tool, folder, file)

    helper_tools = workspace.tools() + [search_tool(workspace, may_show), *git_tools(workspace, may_show)]
    helper_tools += [skill_tool(skills)] if skills else []
    tools = helper_tools + memory.tools()
    tools.append(plan_tool(lambda: agent.plan, lambda steps: save_plan(steps)))
    tools.append(delegate_tool(lambda: make_helper(), progress.helper_start, progress.helper_end))
    # These always count, so a rule about them is still fine without skills, or outside a Git project.
    own_names = [tool.name for tool in tools if not tool.counts_as]
    tool_names = [*dict.fromkeys([*own_names, USE_SKILL, *GIT_TOOLS, *servers.names])]
    permissions = load_permissions(home / "permissions.json", tool_names)
    hooks = load_hooks(home / "hooks.json", tool_names)
    hooks.workspace = workspace.root
    workspace.may_read = lambda path: permissions.decide("read_file", path).action == ALLOW
    workspace.may_quote = lambda path: hooks.may_show("read_file", path, path)

    def opening() -> list[dict]:
        return build_opening(workspace.root, memory.for_prompt()[0], skills_prompt(skills), sandbox.shell if sandbox else "")

    def renew_opening() -> list[dict]:
        try:
            return opening()
        except MemoryProblem:  # Not worth stopping a task for.
            return agent.opening

    def save_plan(steps: str) -> None:
        agent.plan = steps
        progress.plan(steps)

    def make_agent(tools: list[Tool], opening: list[dict], **more) -> Agent:
        return Agent(
            model=model,
            tools=tools,
            opening=opening,
            permissions=permissions,
            approve=approve,
            hooks=hooks,
            on_thinking=progress.thinking,
            on_text=progress.text,
            on_reply=progress.reply,
            on_tool=progress.tool,
            on_full=progress.full,
            on_summary=progress.summary,
            context_tokens=config.context_tokens,
            **more,
        )

    def make_helper() -> Agent:
        # Inside one "helper" event, so its messages never mix with the main conversation.
        log = lambda event, **details: agent.log("helper", inner={"event": event, **details})
        return make_agent(helper_tools, helper_opening(agent.opening), log=log)

    first_opening = opening()
    if servers.servers:  # Last, so a mistake in one of your files can't leave programs running.
        progress.servers_start([server.name for server in servers.servers])
    outside_tools = servers.start(workspace.root)
    helper_tools += outside_tools
    servers.check_rules([*permissions.all_rules(), *hooks.all_rules()])
    agent = make_agent(tools + outside_tools, first_opening, renew_opening=renew_opening)
    harness = Harness(agent, workspace, memory, permissions, hooks, skills, skill_problems, opening, servers)
    return harness
