"""Tests for replies that come in piece by piece, against a tiny fake server on this computer."""

import _thread
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ai_harness.config import Config
from ai_harness.model import Model, ModelError


@pytest.fixture
def server():
    """Sends what `httpd.answers` has: for every request a status and pieces of bytes."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.seen.append(body)
            status, pieces = self.server.answers[min(len(self.server.seen), len(self.server.answers)) - 1]
            self.send_response(status)
            self.send_header("Transfer-Encoding", "chunked")
            if self.server.location:
                self.send_header("Location", self.server.location)
            self.end_headers()
            try:
                for piece in pieces:
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece))
                    self.wfile.flush()
                if not self.server.hangs_up:
                    self.wfile.write(b"0\r\n\r\n")
            except OSError:
                self.server.lost.set()
            self.close_connection = True

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.location = None
    httpd.seen, httpd.answers, httpd.lost, httpd.hangs_up = [], [], threading.Event(), False
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def event(content=None, finish=None, usage=None, **delta):
    data = {"choices": [{"index": 0, "delta": {"content": content, **delta}, "finish_reason": finish}]}
    return b"data: " + json.dumps(data | ({"usage": usage} if usage else {})).encode() + b"\n\n"


def call(index=None, id=None, name=None, arguments=None):
    function = {k: v for k, v in (("name", name), ("arguments", arguments)) if v is not None}
    return {k: v for k, v in (("index", index), ("id", id)) if v is not None} | {"function": function}


USAGE = b'data: {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 2}}\n\n'
DONE = b"data: [DONE]\n\n"


def ask(server, *pieces, **options):
    if pieces:
        server.answers = [(200, pieces)]
    model = Model(Config(base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="sk-secret", **options))
    shown = []
    return model.chat([{"role": "user", "content": "yo"}], [], shown.append), "".join(shown)


def test_text_arrives_piece_by_piece_however_the_bytes_are_split(server):
    everything = b"".join([
        b": still busy\r\n\r\n", event(role="assistant", reasoning="hmm"), event("Zażółć "), b"event: x\nid: 1\n",
        event("日本\n"), event("", reasoning_content="hm"), event("ok", finish="stop"), USAGE, DONE,
    ])  # fmt: skip
    for seed in range(5):
        cuts = sorted(random.Random(seed).sample(range(1, len(everything)), 40))
        pieces = [everything[a:b] for a, b in zip([0, *cuts], [*cuts, None])]
        reply, shown = ask(server, *pieces)
        assert reply.message == {"role": "assistant", "content": "Zażółć 日本\nok"}
        assert shown == reply.message["content"]
        assert (reply.input_tokens, reply.output_tokens, reply.cut_off) == (7, 2, False)
    assert server.seen[0]["stream"] and server.seen[0]["stream_options"] == {"include_usage": True}


def test_on_text_is_called_in_the_main_thread_while_the_model_writes(server):
    seen = []

    def slowly():
        yield event("one")
        for _ in range(50):  # Waits until the first piece is really on the screen.
            if seen:
                break
            time.sleep(0.1)
        yield event("two", finish="stop") + DONE

    server.answers = [(200, slowly())]
    model = Model(Config(base_url=f"http://127.0.0.1:{server.server_port}/v1"))
    model.chat([], [], lambda text: seen.append((text, threading.current_thread())))
    assert seen == [("one", threading.main_thread()), ("two", threading.main_thread())]


def test_tool_calls_are_put_together(server):
    reply, _ = ask(
        server,
        event("Let me look."),
        event(tool_calls=[call(0, "a", "read_file", "")]),
        event(tool_calls=[call(0, None, None, '{"pa')]),
        event(tool_calls=[call(1, "b", "run", '{"x":'), call(0, None, None, 'th": "a"}')]),
        event(tool_calls=[call(1, None, None, " 1}")]),
        event(finish="tool_calls"),
        DONE,
    )
    assert reply.message["content"] == "Let me look."
    assert [(c["id"], c["type"], c["function"]) for c in reply.message["tool_calls"]] == [
        ("a", "function", {"name": "read_file", "arguments": '{"path": "a"}'}),
        ("b", "function", {"name": "run", "arguments": '{"x": 1}'}),
    ]


@pytest.mark.parametrize(
    "pieces",
    [
        [call(0, "a", "one", "{}"), call(0, "b", "two", "{}")],  # Ollama: every call is number 0.
        [call(None, "a", "one", "{}"), call(None, "b", "two", "{}")],
        [call(0, None, "one", "{}"), call(1, None, "two", "{}")],
        [call(0, "a", "one", {}), call(1, "b", "two", {})],  # An object instead of text.
    ],
)
@pytest.mark.parametrize("together", [True, False])
def test_whole_tool_calls(server, pieces, together):
    events = [event(tool_calls=pieces)] if together else [event(tool_calls=[piece]) for piece in pieces]
    reply, _ = ask(server, *events, event(finish="tool_calls"), DONE)
    assert [c["function"]["name"] for c in reply.message["tool_calls"]] == ["one", "two"]
    assert all(c["function"]["arguments"] in ("{}", {}) for c in reply.message["tool_calls"])


@pytest.mark.parametrize("indent", [None, 2])
def test_a_server_that_does_not_stream(server, indent):
    whole = {"choices": [{"message": {"content": "hi"}, "finish_reason": "length"}], "usage": {"prompt_tokens": 3}}
    reply, shown = ask(server, json.dumps(whole, indent=indent).encode())
    assert (reply.message["content"], reply.input_tokens, reply.cut_off, shown) == ("hi", 3, True, "")


def test_usage_may_be_missing_and_length_is_noticed(server):
    reply, _ = ask(server, event("hi", finish="length"))  # No [DONE] either.
    assert (reply.message["content"], reply.input_tokens, reply.cut_off) == ("hi", 0, True)


def test_a_provider_that_refuses_stream_options(server):
    refused = (400, [b'{"error": "Unknown field: stream_options"}'])
    server.answers = [refused, (200, [event("hi", finish="stop"), DONE])]
    model = Model(Config(base_url=f"http://127.0.0.1:{server.server_port}/v1"))
    for _ in range(2):
        assert model.chat([], [], lambda text: None).message["content"] == "hi"
    assert ["stream_options" in body for body in server.seen] == [True, False, False]  # It remembers that.


def test_an_ordinary_refusal_is_not_tried_again(server):
    server.answers = [(400, [b'{"error": "too long"}'])]
    with pytest.raises(ModelError, match="too long") as caught:
        ask(server)
    assert caught.value.refused and len(server.seen) == 1


@pytest.mark.parametrize("hangs_up", [True, False])
@pytest.mark.parametrize("last", [b"", b"data: {\"choices\": [{\"de"])
def test_half_a_reply_is_never_used(server, hangs_up, last):
    server.hangs_up = hangs_up
    with pytest.raises(ModelError, match="cut off"):
        ask(server, event("Half a"), *([last] if last else []))


@pytest.mark.parametrize("start", [b"data: ", b"event: error\ndata: ", b""])
def test_an_error_halfway(server, start):
    error = start + b'{"error": {"message": "Out of memory, key sk-secret", "code": 400}}\n\n'
    with pytest.raises(ModelError, match="Out of memory") as caught:
        ask(server, event("Half"), error, DONE)
    assert "sk-secret" not in str(caught.value) and not caught.value.refused


@pytest.mark.parametrize(
    "data", [b"data: 5\n\n", b'data: {"choices": [{"delta": {"tool_calls": 5}}]}\n\n', event(tool_calls=["x"])]
)
def test_strange_messages_are_explained(server, data):
    with pytest.raises(ModelError, match="Unexpected reply"):
        ask(server, data, DONE)


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("has_started", [True, False])
def test_ctrl_c_hangs_up(server, streaming, has_started):
    """Otherwise a local model would go on writing, and keep the computer busy."""

    def endless():
        threading.Timer(0.5, _thread.interrupt_main).start()
        stopped_at.append(time.monotonic() + 0.5)
        if not has_started:
            time.sleep(1)  # As if it is still reading the conversation.
        while True:
            yield event("word ")
            time.sleep(0.02)

    stopped_at = []
    server.answers = [(200, endless())]
    model = Model(Config(base_url=f"http://127.0.0.1:{server.server_port}/v1"))
    with pytest.raises(KeyboardInterrupt):
        model.chat([], [], (lambda text: None) if streaming else None)
    assert time.monotonic() - stopped_at[0] < 1
    assert server.lost.wait(5)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_your_key_never_follows_to_another_server(server, status):
    visitors = []

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            visitors.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *args):
            pass

    other = ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    server.answers, server.location = [(status, [b"moved"])], f"http://localhost:{other.server_port}/v1"
    try:
        with pytest.raises(ModelError, match="another address"):
            Model(Config(base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="sk-real")).chat([], [])
    finally:
        other.shutdown()
        other.server_close()
    assert not visitors
