"""Starts an MCP server and passes messages to and from it. What they mean is in mcp.py."""

import itertools
import json
import os
import platform
import queue
import re
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

from .tools import stop_process_tree

ON_WINDOWS = platform.system() == "Windows"
STOP_SECONDS = 2
MAX_LINE_BYTES = 10_000_000  # So one endless line can't fill your memory.
MAX_WAITING_TO_SEND = 20
START_PAUSED = 0x4  # Windows only: the program waits until WindowsJob lets it run.


class Connection:
    """A running server program, and the messages to and from it.

    Three threads do the reading and writing, so a server that hangs can never make us hang.
    """

    def __init__(self, command: str | list[str], folder: Path, env: dict[str, str]):
        self.replies: dict[int, dict | None] = {}  # Our open requests. None until the reply is there.
        self.news = threading.Condition()  # Wakes up whoever waits for a reply.
        self.outbox: queue.Queue = queue.Queue(MAX_WAITING_TO_SEND)
        self.numbers = itertools.count(1)
        self.answers_requests = True  # Older servers may ask us things too.
        self.ended = False
        self.stderr = b""  # The last part of what it wrote there. Usually the reason if it fails.
        self.process = subprocess.Popen(
            command,
            cwd=folder,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            # Away from your terminal, so your Ctrl+C doesn't reach it, and it can't read what you type.
            start_new_session=not ON_WINDOWS,
            creationflags=subprocess.CREATE_NO_WINDOW | START_PAUSED if ON_WINDOWS else 0,
        )
        self.job = WindowsJob(self.process) if ON_WINDOWS else None
        self.threads = [threading.Thread(target=t, daemon=True) for t in (self._write, self._read, self._read_stderr)]
        for thread in self.threads:
            thread.start()

    def alive(self) -> bool:
        return not self.ended and self.process.poll() is None

    def send(self, method: str, params: dict) -> int:
        """Send a request. Returns its number, to wait for the reply."""
        number = next(self.numbers)
        with self.news:
            self.replies[number] = None
        self._put({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        return number

    def tell(self, method: str, params: dict | None = None) -> None:
        """Send a message that gets no reply."""
        self._put({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})})

    def wait(self, number: int, give_up: float) -> dict | None:
        """The reply to a request, or None if it isn't there in time or the server stopped."""
        with self.news:
            while self.replies[number] is None:
                now = time.monotonic()
                if self.process.poll() is not None:
                    give_up = min(give_up, now + 1)  # Its last words may still be on their way.
                if self.ended or now >= give_up:
                    return None
                self.news.wait(min(0.2, give_up - now))  # Short, or Windows would ignore Ctrl+C.
            return self.replies.pop(number)

    def cancel(self, number: int) -> None:
        """Stop waiting for a request. If the reply comes later, nobody will mistake it for another one."""
        with self.news:
            self.replies.pop(number, None)
        self.tell("notifications/cancelled", {"requestId": number})

    def ask_to_stop(self) -> None:
        self._put(None)

    def stop(self) -> None:
        """Stop it and everything it started."""
        self.ask_to_stop()  # Ends our writing thread, even if the program is gone already.
        if self.job:
            self.job.stop()
            with suppress(subprocess.TimeoutExpired):
                self.process.wait(STOP_SECONDS)
        if not ON_WINDOWS or self.process.poll() is None:
            with suppress(OSError):
                stop_process_tree(self.process, ON_WINDOWS)
        self.threads[-1].join(1)  # So the reason it gave is complete.

    def _put(self, message: dict | None) -> None:
        # ASCII only, so odd characters in the arguments can't break anything on the way.
        line = None if message is None else json.dumps(message, allow_nan=False).encode("ascii") + b"\n"
        with suppress(queue.Full):  # It doesn't read its messages, so it won't answer either.
            self.outbox.put_nowait(line)

    def _write(self) -> None:
        with suppress(OSError, ValueError), self.process.stdin as pipe:
            while (line := self.outbox.get()) is not None:
                pipe.write(line)
                pipe.flush()

    def _read(self) -> None:
        try:
            with suppress(OSError, ValueError), self.process.stdout as pipe:
                while line := pipe.readline(MAX_LINE_BYTES):
                    if len(line) == MAX_LINE_BYTES and not line.endswith(b"\n"):
                        self._refuse_reply("The answer was too long.")
                        while line and not line.endswith(b"\n"):
                            line = pipe.readline(MAX_LINE_BYTES)
                        continue
                    try:
                        content = json.loads(line)
                    except (ValueError, RecursionError):
                        continue  # Not a message. Some servers print other things as well.
                    for message in content if isinstance(content, list) else [content]:
                        self._receive(message)
        finally:
            with self.news:
                self.ended = True
                self.news.notify_all()

    def _receive(self, message: object) -> None:
        if not isinstance(message, dict):
            return
        number = message.get("id")
        if "method" in message:  # It wants something from us, or only tells us something.
            if isinstance(number, (int, str)) and self.answers_requests:
                refused = {"error": {"code": -32601, "message": "This client can't do that."}}
                answer = {"result": {}} if message["method"] == "ping" else refused
                self._put({"jsonrpc": "2.0", "id": number, **answer})
            return
        with self.news:
            if type(number) is int and number in self.replies and self.replies[number] is None:
                self.replies[number] = message
                self.news.notify_all()

    def _refuse_reply(self, reason: str) -> None:
        with self.news:
            for number in self.replies:
                self.replies[number] = {"error": {"message": reason}}
            self.news.notify_all()

    def _read_stderr(self) -> None:
        with suppress(OSError, ValueError), self.process.stderr as pipe:
            while part := pipe.read1(4096):
                self.stderr = (self.stderr + part)[-4000:]


class WindowsJob:
    """Windows can put a program and everything it starts in a "job".

    When the job is closed, Windows stops them all. That also happens if the harness itself is killed.
    """

    def __init__(self, process: subprocess.Popen):
        import ctypes
        from ctypes import wintypes

        self.windows = ctypes.WinDLL("kernel32")
        self.windows.CreateJobObjectW.restype = wintypes.HANDLE
        self.job = wintypes.HANDLE(self.windows.CreateJobObjectW(None, None))
        # A JOBOBJECT_EXTENDED_LIMIT_INFORMATION with one setting: stop all when the job is closed.
        limits = ctypes.create_string_buffer(144 if sys.maxsize > 2**32 else 112)
        limits[16:20] = (0x2000).to_bytes(4, "little")
        self.windows.SetInformationJobObject(self.job, 9, limits, len(limits))
        # The program was started paused. Otherwise it could start another one before it is in the job.
        program = wintypes.HANDLE(int(process._handle))
        self.windows.AssignProcessToJobObject(self.job, program)
        ctypes.WinDLL("ntdll").NtResumeProcess(program)

    def stop(self) -> None:
        if self.job:
            self.windows.CloseHandle(self.job)
            self.job = None


def batch_command(program: str, args: list[str]) -> str:
    """How to start a batch file, such as npx.cmd. Windows runs those with cmd.exe, which has its own rules."""

    def quote(text: str) -> str:
        if re.search(r"[\r\n\0]", text):
            raise ValueError("The arguments for a batch file can't have more than one line.")
        text = re.sub(r'(\\*)"', r'\1\1""', text)  # A backslash before a quote counts double.
        text = re.sub(r"(\\+)$", r"\1\1", text)
        return '"' + text.replace("%", "%%cd:~,%") + '"'  # Adds nothing, but keeps %NAME% from being replaced.

    cmd = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe"
    return f'"{cmd}" /d /e:on /v:off /s /c "{" ".join(map(quote, [program, *args]))}"'
