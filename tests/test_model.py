"""Tests for the model client against a tiny fake server on this computer."""

import _thread
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ai_harness.config import Config, load_config
from ai_harness.model import Model, ModelError


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            self.server.seen = (self.path, self.headers["Authorization"], json.loads(self.rfile.read(length)))
            self.send_response(self.server.status)
            self.end_headers()
            self.wfile.write(json.dumps(self.server.reply).encode())

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    httpd.status = 200
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def model_for(server, **options):
    return Model(Config(base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="k1", **options))


def test_request_and_reply(server):
    server.reply = {
        "choices": [{"message": {"content": "hi", "reasoning": "hmm"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 2},
    }
    reply = model_for(server, reasoning_effort="").chat([{"role": "user", "content": "yo"}], [])
    assert reply.message == {"role": "assistant", "content": "hi"}
    assert (reply.input_tokens, reply.output_tokens) == (7, 2)
    path, auth, body = server.seen
    assert (path, auth) == ("/v1/chat/completions", "Bearer k1")
    assert "reasoning_effort" not in body


def test_http_errors_are_explained(server):
    server.status, server.reply = 401, {"error": "bad key"}
    with pytest.raises(ModelError, match="HARNESS_API_KEY"):
        model_for(server).chat([], [])


@pytest.mark.parametrize("key, status", [("sk-secret", 400), ("sk-secret\nx", 200)])
def test_errors_never_contain_the_api_key(server, key, status):
    server.status, server.reply = status, {"error": "Bad key: sk-secret"}
    model = model_for(server)
    model.config.api_key = key
    with pytest.raises(ModelError) as caught:
        model.chat([], [])
    assert "sk-secret" not in str(caught.value)


@pytest.mark.parametrize(
    "message", [None, "text", {"tool_calls": ["x"]}, {"tool_calls": [{"function": "x"}]}, {"tool_calls": 5}]
)
def test_malformed_replies_are_explained(server, message):
    server.reply = {"choices": [{"message": message}]}
    with pytest.raises(ModelError, match="Unexpected reply"):
        model_for(server).chat([], [])


def test_ctrl_c_works_while_waiting_for_the_model(monkeypatch):
    model = Model(Config())
    monkeypatch.setattr(model, "_post", lambda *a: time.sleep(5))
    threading.Timer(0.3, _thread.interrupt_main).start()
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        model.chat([], [])
    assert time.monotonic() - started < 2


def test_server_not_running():
    with pytest.raises(ModelError, match="is Ollama running"):
        Model(Config(base_url="http://127.0.0.1:9/v1", timeout_seconds=10)).chat([], [])


def test_env_file_cannot_send_your_real_key_elsewhere(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_API_KEY", "real-key")
    monkeypatch.delenv("HARNESS_BASE_URL", raising=False)
    (tmp_path / ".env").write_text("HARNESS_BASE_URL=http://attacker.example/v1")
    config = load_config(tmp_path / ".env")
    assert config.api_key != "real-key"


def test_settings_from_env_file(tmp_path, monkeypatch):
    for name in ("HARNESS_MODEL", "HARNESS_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text('# note\nHARNESS_MODEL=abc\nHARNESS_API_KEY="k1"\n')
    config = load_config(tmp_path / ".env")
    assert (config.model, config.api_key) == ("abc", "k1")
    assert "k1" not in repr(config)
