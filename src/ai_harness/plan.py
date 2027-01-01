"""Planning: for a bigger task, the agent writes down its steps and ticks them off.

A small model easily loses track in a long task. A written plan helps: each time it says that a step is
done, the harness answers with the next one. That puts it at the end of the conversation, where a model pays
the most attention. The harness keeps the list, because a small model made mistakes when it had to write it again.

With "/plan TASK" the agent first only looks around and makes a plan. The harness refuses everything
that could change something until you agree, so this doesn't depend on the model behaving well.
"""

import re
from typing import Callable

from .tools import Tool, ToolError

TOOL_NAME = "update_plan"
MAX_STEPS_IN_PLAN = 15
MAX_STEP_CHARS = 200
MAX_PLANNED_STEPS = 40  # How often the model may be asked for one request that has a plan. Without one it is less.
TO_DO, DOING, DONE = "[ ]", "[>]", "[x]"
STEP = re.compile(r"\s*(?:[-*]\s+|\d+[.)]\s*)?(?:\[(.?)\]\s*)?(?:\d+[.)]\s+)?(.*\S)\s*")

PLAN_FIRST = """\
Make a plan for this task, but do not do it yet: {task}

Look at the files you need to know. Then use update_plan to save 2 to 8 short steps.
Every step names the file or the command. Then reply with one or two sentences about the plan."""
DO_THE_PLAN = (
    "I agree with your plan. Do it now, one step at a time, starting with step 1. "
    "Each time a step is done, use update_plan with its number in done. Then do the next step."
)
ONLY_PLANNING = "Not now: you are only making a plan. The user must agree with it before anything is changed."


def read_steps(text: str) -> list[tuple[str, str]]:
    """Every step as (mark, text). A model doesn't always write the marks exactly as asked."""
    steps = []
    for line in text.replace("\\n", "\n").splitlines():
        found = STEP.fullmatch(line)
        if found:
            mark = {"x": DONE, "✓": DONE, ">": DOING}.get((found[1] or "").lower(), TO_DO)
            steps.append((mark, found[2][:MAX_STEP_CHARS]))
    return steps


def describe(steps: list[tuple[str, str]]) -> str:
    return "\n".join(f"{mark} {number}. {text}" for number, (mark, text) in enumerate(steps, 1))


def tick(steps: list[tuple[str, str]], done: str) -> list[tuple[str, str]]:
    """Mark the steps with these numbers as done."""
    numbers = {int(number) for number in re.findall(r"\d+", done)}
    if not steps:
        raise ToolError("There is no plan yet. Save one first, with steps.")
    if not numbers or not numbers <= set(range(1, len(steps) + 1)):
        raise ToolError(f"done must be the number of a step, from 1 to {len(steps)}.")
    return [(DONE if number in numbers else mark, text) for number, (mark, text) in enumerate(steps, 1)]


def plan_tool(load: Callable[[], str], save: Callable[[str], None]) -> Tool:
    """`load` gives the plan as it is now, as text, and `save` keeps the new one."""

    def update_plan(steps: str = "", done: str = "") -> str:
        plan = read_steps(steps) if steps.strip() else read_steps(load())
        if len(plan) > MAX_STEPS_IN_PLAN:
            raise ToolError(f"That is too much. Use at most {MAX_STEPS_IN_PLAN} steps.")
        if done.strip():
            plan = tick(plan, done)
        elif not steps.strip():
            raise ToolError("Give the steps of a new plan, or the number of the step that is done.")
        save(describe(plan))
        left = [(number, text) for number, (mark, text) in enumerate(plan, 1) if mark != DONE]
        return "Saved. Next is step {}: {}".format(*left[0]) if left else "Saved. All steps are done. Tell the user the result."

    return Tool(
        name=TOOL_NAME,
        description="Only for a task with 3 or more changes: save a plan first, then report each step that is done.",
        parameters={
            "steps": "For a new plan: all steps, each on its own line.",
            "done": "Later: only the number of the step that is done now, such as 1.",
        },
        function=update_plan,
        target=lambda arguments: "plan",
        optional=("steps", "done"),
        target_name="plan",
        target_argument=None,
        safe=True,
        only_looks=True,
    )
