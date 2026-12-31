"""Sessions: save every step to disk, so you can resume a conversation or inspect it.

Each session is one file with one JSON event per line. Events are only ever
added at the end, as they happen, so a crash can't damage what was saved before.

    session      where and when it started
    turn_start   you sent a request
    message      anything added to the conversation (yours, the model's, tool results)
    model        how much the model read and wrote, and how long it took
    permission   what was decided about a tool request, and why
    hook         one of your own programs ran
    helper       a step of a helper, which has its own conversation
    turn_end     the request finished
    turn_failed  it was stopped or hit an error, so its messages are not resumed
    resumed      you continued it later
    summarized   older messages were replaced by a summary, to save space
"""

import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


LOCK_POSITION = 2**30  # Far past the end of any real session, so reading still works.


class SessionError(Exception):
    """A session can't be saved or opened."""


class Session:
    def __init__(self, file: Path, workspace: Path, model: str, server: str):
        self.path = file
        self.about = {"workspace": str(workspace), "model": model, "server": server}
        self._file = None  # Opened by the first write, so an unused session leaves no file.
        self._line_is_open = False  # True if the last line may be unfinished.

    @classmethod
    def new(cls, folder: Path, workspace: Path, model: str, server: str) -> "Session":
        name = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        return cls(folder / f"{name}.jsonl", workspace, model, server)

    @property
    def id(self) -> str:
        return self.path.stem

    def write(self, event: str, **details) -> None:
        """Add one event to the end of the file."""
        try:
            if self._file is None:
                self._open()
            self._append(event, details)
        except OSError as error:
            raise SessionError(f"Can't save to {self.path}: {error}")

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def _open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
        # On Mac and Linux, 0o600 means only you can read the file.
        self._file = os.fdopen(os.open(self.path, flags, 0o600), "rb+", buffering=0)
        try:
            lock(self._file)
            self._line_is_open = True  # A crash may have cut the last line short.
            if not any(event["event"] == "session" for event in read_events(self.path)):
                self._append("session", self.about)
        except BaseException:
            self.close()
            raise

    def _append(self, event: str, details: dict) -> None:
        now = datetime.now().astimezone().isoformat(timespec="milliseconds")
        line = json.dumps({"time": now, "event": event, **details}) + "\n"
        data = (("\n" if self._line_is_open else "") + line).encode("utf-8")
        self._line_is_open = True
        if self._file.write(data) != len(data):
            raise OSError("the disk may be full")
        self._line_is_open = False


def lock(file) -> None:
    """Make sure only one window uses a session. The lock ends when the file is closed."""
    try:
        if os.name == "nt":
            import msvcrt

            file.seek(LOCK_POSITION)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SessionError("That conversation is open in another window. Close it there first.")


def read_events(file: Path) -> list[dict]:
    """Read a session file, skipping lines that a crash left unfinished."""
    try:
        lines = file.read_text(encoding="utf-8-sig", errors="replace").split("\n")
    except OSError as error:
        raise SessionError(f"Can't read {file}: {error}")
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict) and isinstance(event.get("event"), str):
            events.append(event)
    return events


def conversation(events: list[dict]) -> list[dict]:
    """Rebuild the messages of every finished request.

    Unfinished ones are left out: a tool request without its result would
    confuse the model, and some providers reject it.
    """
    messages: list[dict] = []
    start, turn, added, in_turn = messages, [], 0, False
    for event in events:
        kind = event["event"]
        if kind == "turn_start":
            start, turn, added, in_turn = messages, [], 0, True
        elif kind == "message" and isinstance(event.get("message"), dict):
            turn.append(event["message"])
            added += 1
        elif kind == "summarized" and isinstance(event.get("messages"), list):
            replacement = [m for m in event["messages"] if isinstance(m, dict)]
            if in_turn:  # Only counts if this request finishes.
                start, turn = replacement, []
            else:
                messages = replacement
        elif kind == "turn_end":
            if in_turn and event.get("messages") == added:  # Otherwise a line is missing.
                messages = [*start, *turn]
            in_turn = False
        elif kind in ("turn_failed", "resumed"):  # Resumed: a crash left no "turn_failed".
            in_turn = False
    return messages


@dataclass
class Summary:
    id: str
    path: Path
    workspace: Path
    servers: set[str]  # Where this conversation has already been sent.
    last_used: str
    requests: list[str]
    messages: list[dict]  # What resuming would bring back.


def summarize(file: Path) -> Summary:
    events = read_events(file)
    first = next((event for event in events if event["event"] == "session"), None)
    if first is None:
        raise SessionError(f"{file} is not a session file.")
    messages = [message_of(event) for event in events if not event.get("note")]  # A note is no request.
    return Summary(
        id=file.stem,
        path=file,
        workspace=Path(str(first.get("workspace", ""))),
        servers={str(event["server"]) for event in events if event.get("server")},
        last_used=str(events[-1].get("time", "")),
        requests=[str(m.get("content")) for m in messages if m.get("role") == "user"],
        messages=conversation(events),
    )


def list_sessions(folder: Path) -> list[Summary]:
    """All saved sessions, most recently used first."""
    found = []
    for file in folder.glob("*.jsonl"):
        try:
            found.append(summarize(file))
        except SessionError:
            continue  # One damaged file must not hide the others.
    return sorted(found, key=lambda summary: summary.last_used, reverse=True)


def find_session(folder: Path, session_id: str) -> Summary:
    file = folder / f"{session_id}.jsonl"
    if not re.fullmatch(r"[\w-]+", session_id) or not file.is_file():  # An id, never a path.
        raise SessionError(f"There is no session '{session_id}'. See them all with --sessions.")
    return summarize(file)


def message_of(event: dict) -> dict:
    message = event.get("message")
    return message if isinstance(message, dict) else {}


def describe_log(file: Path) -> str:
    """The session as a readable, step-by-step story."""
    lines = []
    for event in read_events(file):
        # One line per event, so text from the model can't pretend to be another step.
        text = one_line(describe_event(event))
        if text:
            lines.append(f"{one_line(str(event.get('time', '')))[11:19]}  {text}")
    return "\n".join([*lines, "", f"Full details: {file}"])


def describe_event(event: dict) -> str:
    kind, message = event["event"], message_of(event)
    if kind == "session":
        date = str(event.get("time", ""))[:10]
        return f"Session started on {date} in {event.get('workspace')} with {model_name(event)}"
    if kind == "resumed":
        return f"Resumed with {model_name(event)}"
    if kind == "model":
        return (
            f"  Model read {event.get('input_tokens')} tokens, wrote {event.get('output_tokens')}, "
            f"took {event.get('seconds')}s"
        )
    if kind == "permission":
        answer = f", you said {event['answer']}" if event.get("answer") else ""
        # Never shortened: this is the real file or command, whatever the model called it.
        action = f"{event.get('action')} {event.get('tool')}: {event.get('target')}"
        return f"  Permission: {action} ({event.get('reason')}){answer}"
    if kind == "hook":
        about = f" for {event.get('tool')}: {event.get('target')}" if event.get("tool") else ""
        said = " ".join(str(event.get(key)) for key in ("problem", "output") if event.get(key))
        return f"  Hook {event.get('moment')} ran {event.get('program')}{about}. {brief(said) or 'OK'}"
    if kind == "helper" and isinstance(event.get("inner"), dict):
        inner = event["inner"]
        text = describe_event(inner) if isinstance(inner.get("event"), str) and inner["event"] != "helper" else ""
        return f"    Helper | {text.replace('You: ', 'Task: ', 1).strip()}" if text else ""
    if kind == "summarized":
        summary = next((m.get("content") for m in event.get("messages", [])[1:2] if isinstance(m, dict)), "")
        return f"  Context was {event.get('percent')}% full, so older messages became a summary: {brief(summary, 600)}"
    if kind == "turn_failed":
        return f"  Not finished: {brief(event.get('reason'))}"
    if kind == "message":
        if message.get("role") == "user":
            return f"You: {brief(message.get('content'))}"
        if message.get("role") == "tool":
            return f"  Result: {brief(message.get('content'))}"
        calls = message.get("tool_calls")
        if isinstance(calls, list) and calls:
            wanted = [call.get("function") for call in calls if isinstance(call, dict)]
            said = f"  Model said: {brief(message['content'])}, and" if message.get("content") else "  Model"
            return f"{said} asked for " + "; ".join(
                f"{f.get('name')} {brief(f.get('arguments'))}" for f in wanted if isinstance(f, dict)
            )
        return f"Agent: {brief(message.get('content'))}"
    return ""


def model_name(event: dict) -> str:
    return f"{event.get('model')} at {event.get('server', 'unknown server')}"


def one_line(text: str) -> str:
    return text.replace("\r", "\\r").replace("\n", "\\n")


def brief(value: object, limit: int = 200) -> str:
    text = " ".join(str(value).split())
    return text[:limit] + ("..." if len(text) > limit else "")
