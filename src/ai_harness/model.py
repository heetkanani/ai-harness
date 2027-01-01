"""The only file that talks to an AI model.

It uses the OpenAI-style `/chat/completions` format because Ollama, Claude and
many other providers all accept it. Switching provider is a settings change.
"""

import http.client
import json
import queue
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable

from .config import Config
from .stream import Line, StreamProblem, read_stream

# How to ask for the reply piece by piece. Not every server knows all of this, so each next one asks for less.
WAYS_TO_STREAM = (
    {"stream": True, "stream_options": {"include_usage": True}},
    {"stream": True},
    {},
)
CHAT = "/chat/completions"


class ModelError(Exception):
    """The model could not be reached or refused the request."""

    def __init__(self, message: str, refused: bool = False):
        super().__init__(message)
        self.refused = refused  # True if it answered, but didn't accept the request (HTTP 400, 413 or 422).


@dataclass
class Reply:
    message: dict  # The assistant message: text and/or tool requests.
    input_tokens: int = 0  # How much context the model just read.
    output_tokens: int = 0
    cut_off: bool = False  # True if the reply hit the length limit.


class Model:
    def __init__(self, config: Config):
        self.config = config
        self.way_to_stream = 0  # The first of WAYS_TO_STREAM that this server accepts.

    def chat(
        self, messages: list[dict], tools: list[dict], on_text: Callable[[str], None] | None = None
    ) -> Reply:
        """Send the WHOLE conversation and get one reply. The model keeps no memory.

        With `on_text`, you get the text while the model is still writing it, piece by piece.
        """
        body = {"model": self.config.model, "messages": messages, "tools": tools}
        if self.config.reasoning_effort:
            body["reasoning_effort"] = self.config.reasoning_effort

        data = self._stream(body, on_text) if on_text else self._whole(body)
        try:
            choice = data["choices"][0]
            raw = choice["message"]
            # Keep only the standard fields, so extras like "reasoning" aren't sent back.
            message = {"role": "assistant", "content": str(raw.get("content") or "")}
            if raw.get("tool_calls"):
                message["tool_calls"] = [
                    {**call, "function": {**call["function"]}} for call in raw["tool_calls"]
                ]
            usage = data.get("usage") or {}
            return Reply(
                message=message,
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
                cut_off=choice.get("finish_reason") == "length",
            )
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise ModelError(f"Unexpected reply from the model server: {self._hide_key(str(data))[:300]}")

    def _whole(self, body: dict) -> dict:
        line = Line()
        return in_background(lambda: self._post(CHAT, body, line), stop=line.hang_up)

    def _stream(self, body: dict, on_text: Callable[[str], None]) -> dict:
        """The same data as an ordinary reply, but `on_text` already got the text while it came in."""
        for way in range(self.way_to_stream, len(WAYS_TO_STREAM)):
            request = {**body, **WAYS_TO_STREAM[way]}
            pieces, line = queue.SimpleQueue(), Line()
            read = lambda response: read_stream(response, pieces.put)
            try:
                data = in_background(lambda: self._post(CHAT, request, line, read), pieces, on_text, line.hang_up)
            except ModelError as error:
                if not error.refused or "stream" not in str(error).lower() or way == len(WAYS_TO_STREAM) - 1:
                    raise
            else:
                self.way_to_stream = way
                return data

    def _hide_key(self, text: str) -> str:
        """Error messages are shown and saved, so the API key must not be in them."""
        key = self.config.api_key
        return text if key in ("", Config.api_key) else text.replace(key, "[key]")

    def _post(self, path: str, body: dict, line: Line, read=lambda response: json.loads(response.read())) -> dict:
        request = urllib.request.Request(
            self.config.base_url + path,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.api_key}",
            },
        )
        try:
            with line.open(request, self.config.timeout_seconds) as response:
                return read(response)
        except StreamProblem as error:
            what = self._hide_key(str(error))[:500]
            raise ModelError(f"The model server reported a problem: {what}", refused=error.code in (400, 413, 422))
        except urllib.error.HTTPError as error:
            try:
                detail = self._hide_key(error.read().decode("utf-8", "replace"))[:500]
            except (OSError, http.client.HTTPException):
                detail = "(no details)"
            hint = ""
            if error.code == 401:
                hint = "\nCheck HARNESS_API_KEY. This shows where your settings come from: harness --check"
            elif error.code == 404:
                hint = (
                    f"\nIs the model name '{self.config.model}' right? For the default local "
                    "model, run: harness --setup"
                )
            elif 300 <= error.code < 400:
                hint = (
                    "\nIt wants to send you to another address. Your API key and your chat don't go there by "
                    "themselves. If the address of your provider changed, change HARNESS_BASE_URL."
                )
            raise ModelError(
                f"The model server returned HTTP {error.code}: {detail}{hint}", refused=error.code in (400, 413, 422)
            )
        except TimeoutError:
            raise ModelError(f"No reply after {self.config.timeout_seconds} seconds.")
        except urllib.error.URLError as error:
            raise ModelError(
                f"Could not reach {self.config.base_url} ({error.reason}). "
                "If you are using a local model, is Ollama running?"
            )
        except (OSError, http.client.HTTPException, json.JSONDecodeError, UnicodeDecodeError, RecursionError) as error:
            raise ModelError(f"The reply from the model server was damaged or cut off: {type(error).__name__}")
        except ValueError:
            # Python's own message would contain the key, so don't pass it on.
            raise ModelError("HARNESS_BASE_URL or HARNESS_API_KEY is not valid.") from None


def in_background(work, pieces=None, on_piece=None, stop=lambda: None):
    """Run `work` in a thread and wait for it in short steps.

    Windows ignores Ctrl+C during one long wait. What `work` puts in the queue `pieces` goes to
    `on_piece` in this thread, so that the screen is never used by two threads at once.
    `stop` is called if you press Ctrl+C, because the thread itself doesn't notice that.
    """
    outcome = {}

    def run():
        try:
            outcome["value"] = work()
        except BaseException as error:
            outcome["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        while thread.is_alive():
            if pieces is None:
                thread.join(0.1)
            else:
                pass_on(pieces, on_piece, wait=0.1)
        if pieces is not None:
            pass_on(pieces, on_piece, wait=0)
    except BaseException:
        stop()
        raise
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def pass_on(pieces: queue.SimpleQueue, on_piece: Callable[[str], None], wait: float) -> None:
    """Everything that is in the queue now, as one text."""
    try:
        text = pieces.get(timeout=wait) if wait else ""
        while not pieces.empty():
            text += pieces.get_nowait()
    except queue.Empty:
        return
    if text:
        on_piece(text)
