"""Reading a reply while the model is still writing it, and hanging up when you press Ctrl+C.

The server then sends many small messages instead of one big one. Each is one line of JSON:

    data: {"choices": [{"delta": {"content": "Hel"}}]}
    data: {"choices": [{"delta": {"content": "lo"}}]}
    data: [DONE]

Here they are put together again, so the rest of the harness gets the same as from an ordinary reply.
Servers differ in the details, so this accepts more than the official format.
"""

import http.client
import json
import socket
import urllib.request
from typing import Callable, Iterator


class StreamProblem(Exception):
    """The server said halfway that something went wrong."""

    def __init__(self, message: str, code: object = None):
        super().__init__(message)
        self.code = code


def read_stream(response, on_text: Callable[[str], None]) -> dict:
    """Returns what an ordinary reply would have been. `on_text` gets each piece of text at once."""
    whole = WholeReply()
    for data in messages(response):
        if "error" in data and data["error"]:
            raise problem(data["error"], halfway=not whole.is_empty)
        if whole.is_empty and "message" in first_choice(data):
            return data  # This server doesn't stream, and sent an ordinary reply.
        try:
            text = whole.add(data)
        except (AttributeError, KeyError, TypeError):
            raise StreamProblem(f"Unexpected reply: {str(data)[:300]}")
        if text:
            on_text(text)
    if not whole.finished:  # Never use half a reply as if it were a whole one.
        raise http.client.IncompleteRead(b"")
    return whole.reply()


def messages(response) -> Iterator[dict]:
    """Every JSON object that the server sends, until it says it is done."""
    unfinished = b""
    for line in response:
        line = line.strip().removeprefix(b"\xef\xbb\xbf")
        if line.startswith(b"data:"):
            line = line[5:].strip()
        elif not unfinished and not line.startswith(b"{"):
            continue  # An empty line, a comment such as ": still busy", or "event: ...".
        if line == b"[DONE]":
            yield {"done": True}
            return
        # One object may be spread over more lines.
        unfinished += line + b"\n"
        try:
            data = json.loads(unfinished)
        except ValueError:
            continue
        unfinished = b""
        if not isinstance(data, dict):
            raise StreamProblem(f"Unexpected reply: {str(data)[:300]}")
        yield data
    if unfinished:
        raise http.client.IncompleteRead(b"")


def problem(error: object, halfway: bool) -> StreamProblem:
    if not isinstance(error, dict):
        return StreamProblem(str(error))
    # Halfway, the server had already accepted the request, so then the code doesn't mean "refused".
    return StreamProblem(str(error.get("message") or error), None if halfway else error.get("code"))


def first_choice(data: dict) -> dict:
    """We only ask for one answer. The last message of a stream often has none, only the token counts."""
    choices = data.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else {}
    return choice if isinstance(choice, dict) else {}


class WholeReply:
    """Puts the pieces together."""

    def __init__(self) -> None:
        self.text: list[str] = []
        self.calls: list[tuple[object, dict]] = []  # The number the server gave it, and the tool call.
        self.usage: object = None
        self.finish_reason: object = None
        self.finished = False
        self.is_empty = True

    def add(self, data: dict) -> str:
        """Returns the new text. Other fields, such as the model's "reasoning", are left out."""
        self.is_empty = False
        choice = first_choice(data)
        delta = choice.get("delta") or {}
        for piece in delta.get("tool_calls") or []:
            self._add_call(piece)
        self.usage = data.get("usage") or self.usage
        self.finish_reason = choice.get("finish_reason") or self.finish_reason
        self.finished = bool(self.finished or data.get("done") or self.finish_reason)
        text = str(delta.get("content") or "")
        self.text.append(text)
        return text

    def _add_call(self, piece: dict) -> None:
        """A tool call comes as a name first, and then its arguments in many pieces."""
        function = piece["function"]
        number, name = piece.get("index"), function.get("name")
        call = next((call for known, call in reversed(self.calls) if known == number), None)
        # Some servers send whole calls that all have number 0, or no number at all.
        if call is None or (name and piece.get("id", number) != call.get("id", number)):
            call = {"type": "function", **piece, "function": {"name": name, "arguments": ""}}
            call.pop("index", None)
            self.calls.append((number, call))
        arguments = function.get("arguments", "")
        arguments = "" if arguments is None else arguments
        if isinstance(arguments, str) and isinstance(call["function"]["arguments"], str):
            call["function"]["arguments"] += arguments
        else:  # Not as text, but already as an object.
            call["function"]["arguments"] = arguments

    def reply(self) -> dict:
        message = {"content": "".join(self.text), "tool_calls": [call for _, call in self.calls]}
        return {"choices": [{"message": message, "finish_reason": self.finish_reason}], "usage": self.usage}


class Line:
    """The connection to the server, so that we can hang up like a telephone.

    Otherwise a local model would go on writing after Ctrl+C, and keep your computer busy.
    """

    def __init__(self) -> None:
        self.socket: socket.socket | None = None
        self.hung_up = False

    def open(self, request: urllib.request.Request, timeout: float):
        return urllib.request.build_opener(ConnectionHandler(self), NoRedirects).open(request, timeout=timeout)

    def connected(self, connection: http.client.HTTPConnection) -> None:
        self.socket = connection.sock
        if self.hung_up:
            raise OSError("You stopped this request.")

    def hang_up(self) -> None:
        self.hung_up = True
        try:
            if self.socket:  # shutdown, because close would wait until the other thread stops reading.
                self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # The server was first.


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """Python would follow "ask over there" to any other server, and take your API key along. Now it is an error."""

    def redirect_request(self, *_):
        return None


class ConnectionHandler(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    """Gives the connection to `line` before the server answers. A local model may first read for minutes."""

    def __init__(self, line: Line):
        super().__init__()
        self.line = line

    def http_open(self, request):
        return self.do_open(self._connection(http.client.HTTPConnection), request)

    def https_open(self, request):
        return self.do_open(self._connection(http.client.HTTPSConnection), request)

    def _connection(self, kind: type) -> type:
        line = self.line

        class Connection(kind):
            def connect(self):
                super().connect()
                line.connected(self)

        return Connection
