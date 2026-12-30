"""The agent loop: the heart of the harness.

    ask the model -> it requests a tool -> run it -> add the result -> ask again
    ...until the model answers without requesting a tool.
"""

import json
import time
from typing import Callable

from .model import Model, Reply
from .permissions import ASK, BLOCK, Permissions
from .sessions import SessionError
from .tools import Tool, ToolError

MAX_STEPS = 15  # A confused model could otherwise loop forever.


class Denied(Exception):
    """You said no to an action."""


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
        log: Callable[..., None] = lambda event, **details: None,
    ):
        self.model = model
        self.tools = {tool.name: tool for tool in tools}
        self.system_prompt = system_prompt
        self.permissions = permissions
        self.approve = approve
        self.on_thinking = on_thinking
        self.on_reply = on_reply
        self.on_tool = on_tool
        self.log = log  # Saves each step. If saving fails, the turn stops: no unlogged actions.
        self.reset()

    def reset(self, earlier: list[dict] | None = None) -> None:
        """Start a new conversation, or continue from earlier messages.

        `messages` IS the context the model sees. Resuming just means filling it again.
        """
        self.messages = [{"role": "system", "content": self.system_prompt}, *(earlier or [])]

    def _add(self, message: dict) -> None:
        self.messages.append(message)
        self.log("message", message=message)

    def run(self, user_text: str) -> str:
        """Handle one user request from start to finish."""
        start = len(self.messages)
        try:
            self.log("turn_start")
            self._add({"role": "user", "content": user_text})
            answer = self._loop()
            self.log("turn_end", messages=len(self.messages) - start)
            return answer
        except BaseException as error:
            # Error or Ctrl+C: drop the half-finished turn so the next one still works.
            del self.messages[start:]
            try:
                self.log("turn_failed", reason=str(error) or type(error).__name__)
            except SessionError:
                pass  # The original error matters more.
            raise

    def _loop(self) -> str:
        schemas = [tool.schema() for tool in self.tools.values()]

        for _ in range(MAX_STEPS):
            self.on_thinking()
            started = time.monotonic()
            reply = self.model.chat(self.messages, schemas)
            self.on_reply(reply)
            self.log(
                "model",
                input_tokens=reply.input_tokens,
                output_tokens=reply.output_tokens,
                seconds=round(time.monotonic() - started, 1),
            )
            tool_calls = reply.message.get("tool_calls")
            if not tool_calls and not reply.message["content"]:
                reply.message["content"] = "(the model returned an empty answer)"
            self._add(reply.message)

            if not tool_calls:
                answer = reply.message["content"]
                return answer + ("\n[cut off: reply length limit]" if reply.cut_off else "")

            denied = False
            for call in tool_calls:
                function = call.get("function") or {}
                name = str(function.get("name"))
                arguments = function.get("arguments") or "{}"
                if not isinstance(arguments, str):  # Some servers send an object, not text.
                    arguments = json.dumps(arguments)
                try:
                    result = "Not run." if denied else self._run_tool(name, arguments)
                except Denied:
                    denied = True
                    result = "The user denied this action."
                self.on_tool(name, arguments, result)
                self._add({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})

            if denied:
                # Stop here. Left to continue, models try to get the same thing another way.
                answer = "OK, I didn't do that. What would you like me to do instead?"
                self._add({"role": "assistant", "content": answer})
                return answer

        answer = f"I stopped after {MAX_STEPS} steps without finishing. Try a smaller task."
        self._add({"role": "assistant", "content": answer})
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
            answer = self.approve(tool, arguments, target) if decision.action == ASK else None
            self.log(  # Before running, so even an action that crashes everything is on record.
                "permission",
                tool=name,
                target=target,
                action=decision.action,
                reason=decision.reason,
                answer=answer,
            )
            if decision.action == BLOCK:
                return (
                    f"Blocked by the user's rule '{decision.reason}'. "
                    "Do not look for another way to do the same thing. Tell the user."
                )
            if answer == "always":
                self.permissions.allow_for_session(name, target)
            elif decision.action == ASK and answer != "yes":
                raise Denied
            return tool.function(**arguments)
        except (ToolError, OSError, ValueError, TypeError, RecursionError) as error:
            return f"Error: {error}"
