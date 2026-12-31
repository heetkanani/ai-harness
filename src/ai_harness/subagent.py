"""Subagents: the agent hands a part of its task to a helper.

A helper is simply a second Agent with an empty conversation. It may read ten long files,
but the main agent only gets its short report. That keeps the main context small.

A helper has the same tools and follows the same rules, and you are still asked before it
changes anything. It can't start helpers of its own, and it can't use your memory.
"""

from typing import Callable

from .agent import Agent, Denied
from .model import ModelError
from .prompt import HELPER_RULES
from .tools import Tool, ToolError

TOOL_NAME = "delegate"
MAX_HELPERS = 5  # For each request. Every helper can take many steps.
MAX_TASK_CHARS = 4_000


def helper_opening(opening: list[dict]) -> list[dict]:
    """The same instructions as the main agent, but without what is remembered about you."""
    return [{"role": "system", "content": f"{opening[0]['content']}\n{HELPER_RULES}"}]


def delegate_tool(
    make_helper: Callable[[], Agent],
    on_start: Callable[[str], None] = lambda task: None,
    on_end: Callable[[], None] = lambda: None,
) -> Tool:
    def delegate(task: str) -> str:
        if not task.strip():
            raise ToolError("The task is empty.")
        if len(task) > MAX_TASK_CHARS:
            raise ToolError(f"The task is too long. Use at most {MAX_TASK_CHARS} characters, and name files instead.")
        helper = make_helper()
        on_start(task)
        try:
            report = helper.run(task, typed="")  # You typed none of this, so no memory tools.
        except ModelError as error:
            if error.refused:
                raise ToolError(f"The helper could not finish: {error}")
            raise  # The model can't be reached, so the main agent can't go on either.
        finally:
            on_end()
        if helper.denied:
            raise Denied  # Your "no" to a helper also stops the main agent.
        return f"The helper's report:\n{report}"

    return Tool(
        name=TOOL_NAME,
        description=(
            "Give one separate part of a big task to a helper, such as reading a long file and reporting "
            "the important facts. The helper has the same tools but can't see this conversation, and you only "
            "get its report. For a small task, do it yourself."
        ),
        parameters={
            "task": "What the helper must do and report back. Include every file name and detail it needs."
        },
        function=delegate,
        target=lambda arguments: arguments["task"],
        target_name="task",
        target_argument="task",
        safe=True,  # Handing over is harmless. What the helper does still follows your rules.
        max_uses=MAX_HELPERS,
    )
