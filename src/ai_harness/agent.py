"""The agent loop: the heart of the harness.

    ask the model -> it requests a tool -> run it -> add the result -> ask again
    ...until the model answers without requesting a tool.
"""

import json
from typing import Callable

from .model import Model, Reply
from .permissions import ASK, BLOCK, Permissions
from .tools import Tool, ToolError

MAX_STEPS = 15  # A confused model could otherwise loop forever.


class Agent:
    def __init__(
        self,
        model: Model,
        tools: list[Tool],
        system_prompt: str,
        permissions: Permissions,
        approve: Callable[[Tool, dict, str], str],  # Returns "yes", "always" or "no".
        on_thinking: Callable[[], None] = lambda: None,
        on_reply: Callable[[Reply], None] = lambda reply: None,
        on_tool: Callable[[str, str, str], None] = lambda name, arguments, result: None,
    ):
        self.model = model
        self.tools = {tool.name: tool for tool in tools}
        self.system_prompt = system_prompt
        self.permissions = permissions
        self.approve = approve
        self.on_thinking = on_thinking
        self.on_reply = on_reply
        self.on_tool = on_tool
        self.reset()

    def reset(self) -> None:
        """Start a new conversation. `messages` IS the context the model sees."""
        self.messages = [{"role": "system", "content": self.system_prompt}]

    def run(self, user_text: str) -> str:
        """Handle one user request from start to finish."""
        start = len(self.messages)
        self.messages.append({"role": "user", "content": user_text})
        try:
            return self._loop()
        except BaseException:
            # Error or Ctrl+C: drop the half-finished turn so the next one still works.
            del self.messages[start:]
            raise

    def _loop(self) -> str:
        schemas = [tool.schema() for tool in self.tools.values()]

        for _ in range(MAX_STEPS):
            self.on_thinking()
            reply = self.model.chat(self.messages, schemas)
            self.on_reply(reply)
            self.messages.append(reply.message)

            tool_calls = reply.message.get("tool_calls")
            if not tool_calls:
                answer = reply.message["content"] or "(the model returned an empty answer)"
                return answer + ("\n[cut off: reply length limit]" if reply.cut_off else "")

            for call in tool_calls:
                function = call.get("function") or {}
                name = str(function.get("name"))
                arguments = function.get("arguments") or "{}"
                if not isinstance(arguments, str):  # Some servers send an object, not text.
                    arguments = json.dumps(arguments)
                result = self._run_tool(name, arguments)
                self.on_tool(name, arguments, result)
                self.messages.append(
                    {"role": "tool", "tool_call_id": call.get("id", ""), "content": result}
                )

        answer = f"I stopped after {MAX_STEPS} steps without finishing. Try a smaller task."
        self.messages.append({"role": "assistant", "content": answer})
        return answer

    def _run_tool(self, name: str, raw_arguments: str) -> str:
        """Run one tool. Problems become text for the model, so it can correct itself."""
        try:
            tool = self.tools.get(name)
            if tool is None:
                raise ToolError(f"There is no tool '{name}'. Available: {list(self.tools)}.")
            try:
                arguments = json.loads(raw_arguments)
            except json.JSONDecodeError as error:
                raise ToolError(f"The arguments were not valid JSON: {error}")
            if not isinstance(arguments, dict):
                raise ToolError("The arguments must be a JSON object.")
            tool.check_arguments(arguments)

            target = tool.target(arguments)
            decision = self.permissions.decide(name, target)
            if decision.action == BLOCK:
                return (
                    f"Blocked by the user's rule '{decision.reason}'. "
                    "Do not look for another way to do the same thing. Tell the user."
                )
            if decision.action == ASK:
                answer = self.approve(tool, arguments, target)
                if answer == "always":
                    self.permissions.allow_for_session(name, target)
                elif answer != "yes":
                    return "The user denied this action."
            return tool.function(**arguments)
        except (ToolError, OSError, ValueError, TypeError, RecursionError) as error:
            return f"Error: {error}"
