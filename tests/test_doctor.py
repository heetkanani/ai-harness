"""Tests for the setup check, against a tiny fake model server on this computer."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ai_harness.build import build
from ai_harness.config import Config, ConfigError, project_settings, trust
from ai_harness.doctor import check_setup

GOOD_CALL = {"id": "c1", "type": "function", "function": {"name": "save_word", "arguments": '{"word": "ready"}'}}


@pytest.fixture
def server():
    """An Ollama where everything is fine. Change `answers` to break something: path -> (status, answer)."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.server.seen.append((self.path, self.headers.get("Authorization")))
            status, answer = self.server.answers.get(self.path, (404, "not found"))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(answer.encode() if isinstance(answer, str) else json.dumps(answer).encode())

        do_POST = do_GET

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    httpd.seen = []
    httpd.address = f"http://127.0.0.1:{httpd.server_port}/v1"
    httpd.answers = {
        "/api/tags": (200, {"models": [{"name": "ai-harness:latest"}, {"name": "other:4b"}]}),
        "/api/show": (200, {"parameters": 'num_ctx                        16384\nstop    "x"'}),
        "/v1/chat/completions": (200, {"choices": [{"message": {"content": "", "tool_calls": [GOOD_CALL]}}]}),
    }
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def check(tmp_path, monkeypatch, capsys, server):
    """check("SETTING=value", ...) -> (exit code, what was printed). `typed` is None if there is no keyboard."""
    for name in ("BASE_URL", "MODEL", "API_KEY", "REASONING_EFFORT", "TIMEOUT", "CONTEXT_TOKENS"):
        monkeypatch.delenv(f"HARNESS_{name}", raising=False)
    monkeypatch.setattr("ai_harness.doctor.check_sandbox", lambda report, home: None)  # Slow, and tested elsewhere.
    home, env_file = tmp_path / "home", tmp_path / ".env"
    home.mkdir()

    def run(*settings, typed=""):
        def answer(prompt=""):
            print(prompt, end="")
            if typed is None:
                raise EOFError
            return typed

        monkeypatch.setattr("builtins.input", answer)
        env_file.write_text("\n".join([f"HARNESS_BASE_URL={server.address}", *settings]), encoding="utf-8")
        try:
            trust(project_settings(env_file), env_file, home)
        except ConfigError:
            pass  # That is what the test is about.
        code = check_setup(home, env_file)
        return code, capsys.readouterr().out

    run.home, run.env_file = home, env_file
    return run


@pytest.fixture
def far_away(monkeypatch):
    """Treat the fake server as one on the internet."""
    monkeypatch.setattr("ai_harness.doctor.is_local", lambda config: False)


def test_all_is_well(check):
    code, shown = check()
    assert code == 0 and "FIX" not in shown
    for text in ("Python 3.", "Ollama is running", "ai-harness exists", "16384 tokens", "can use tools", "No problems"):
        assert text in shown
    assert "can take a minute" in shown
    assert [file.name for file in check.home.iterdir()] == ["trusted.json"]  # Made by this test. Nothing else is new.


def test_the_test_request_can_be_skipped(check, server):
    for typed in ("n", None):
        code, shown = check(typed=typed)
        assert code == 0 and "SKIP" in shown
    assert "/v1/chat/completions" not in [path for path, _ in server.seen]


def test_ollama_not_running(check):
    code, shown = check("HARNESS_BASE_URL=http://127.0.0.1:9/v1")
    assert code == 1
    assert "FIX  Ollama is not running" in shown and "ollama serve" in shown
    assert "test request" not in shown


def test_internet_server_not_reachable(check, far_away):
    code, shown = check("HARNESS_BASE_URL=http://127.0.0.1:9/v1", "HARNESS_API_KEY=k-12345")
    assert code == 1 and "Can't reach http://127.0.0.1:9/v1" in shown and "Ollama" not in shown


def test_model_not_created_yet(check, server):
    server.answers["/api/tags"] = (200, {"models": []})
    code, shown = check()
    assert code == 1 and "Run: harness --setup" in shown


def test_unknown_model_shows_which_ones_exist(check):
    code, shown = check("HARNESS_MODEL=othr:4b")
    assert code == 1 and "othr:4b does not exist" in shown and "ai-harness:latest, other:4b" in shown


@pytest.mark.parametrize(
    "parameters, told", [("num_ctx 4096", "num_ctx is 4096"), ("temperature 1", "not set"), (None, "not set")]
)
def test_context_too_small(check, server, parameters, told):
    server.answers["/api/show"] = (200, {"parameters": parameters})
    code, shown = check()
    assert code == 1 and told in shown and "PARAMETER num_ctx 16384" in shown


def test_ollama_address_without_v1(check, server):
    code, shown = check(f"HARNESS_BASE_URL={server.address.removesuffix('/v1')}")
    assert code == 1 and f"must end with /v1, so: {server.address}" in shown


@pytest.mark.parametrize("answer", [(404, "no"), (200, "<html>"), (200, [1]), (200, {"models": "x"})])
def test_a_server_that_is_not_ollama(check, server, answer):
    server.answers["/api/tags"] = answer
    code, shown = check()
    assert code == 0 and "The model server answers" in shown and "Ollama" not in shown


@pytest.mark.parametrize("settings", [[], ["HARNESS_API_KEY="], ["HARNESS_API_KEY=your-key-here"]])
def test_missing_key(check, server, far_away, settings):
    del server.answers["/api/tags"]
    code, shown = check(*settings)
    assert code == 1 and "no API key" in shown


def test_wrong_key_is_explained_and_never_shown(check, server, far_away):
    del server.answers["/api/tags"]
    server.answers["/v1/chat/completions"] = (401, "Bad key: sk-secret")
    code, shown = check("HARNESS_API_KEY=sk-secret", "HARNESS_MODEL=sk-secret")
    assert code == 1 and "Check HARNESS_API_KEY" in shown and "may bill" in shown
    assert "sk-secret" not in shown
    # Only the real request needs the key.
    assert [bool(key) for _, key in server.seen] == [False, True]


def test_key_in_the_address_is_never_shown(check):
    code, shown = check("HARNESS_BASE_URL=http://sk-secret℀/v1", "HARNESS_API_KEY=sk-secret")
    assert code == 1 and "sk-secret" not in shown


def test_model_without_tools(check, server):
    server.answers["/v1/chat/completions"] = (400, "ai-harness does not support tools")
    code, shown = check()
    assert code == 1 and "can't use tools" in shown


@pytest.mark.parametrize(
    "message",
    [
        {"content": "I saved it!"},
        {"tool_calls": [{"function": {"name": "save_word", "arguments": "ready"}}]},
        {"tool_calls": [{"function": {"name": "save_word", "arguments": "{}"}}]},
    ],
)
def test_model_that_does_not_use_the_tool(check, server, message):
    server.answers["/v1/chat/completions"] = (200, {"choices": [{"message": message}]})
    code, shown = check()
    assert code == 1 and "did not use the test tool" in shown


@pytest.mark.parametrize(
    "setting, told",
    [
        ("HARNESS_CONTEXT_TOKENS=many", "whole number"),
        ("HARNESS_BASE_URL=localhost:11434/v1", "http://"),
        ("HARNESS_BASE_URL=http://[oops/v1", "Settings"),
    ],
)
def test_bad_settings(check, setting, told):
    code, shown = check(setting)
    assert code == 1 and told in shown and "Traceback" not in shown


def test_settings_file_in_the_wrong_encoding_or_with_the_wrong_name(check, capsys):
    check.env_file.write_text("HARNESS_MODEL=x", encoding="utf-16")  # What ">" does in Windows PowerShell.
    assert check_setup(check.home, check.env_file) == 1
    assert "Save it as UTF-8" in capsys.readouterr().out
    check.env_file.rename(f"{check.env_file}.txt")
    assert check_setup(check.home, check.env_file) == 1
    assert "Rename it to .env" in capsys.readouterr().out


def test_every_broken_file_is_reported(check):
    (check.home / "permissions.json").write_text("{oops")
    (check.home / "hooks.json").write_text('{"before_tol": []}')
    (check.home / "memory.md").write_bytes(b"\xff\xfe\xff")
    (check.home / "skills" / "empty").mkdir(parents=True)
    code, shown = check()
    assert code == 1 and "4 thing(s) to fix" in shown
    for text in ("permissions.json", "before_tol", "memory.md", "no SKILL.md"):
        assert text in shown


def test_accepts_every_tool_name_that_the_harness_accepts(check, tmp_path):
    harness = build(Config(), tmp_path, tmp_path / "other", model=None, approve=None)
    names = [*(tool.name for tool in harness.agent.tools.values() if not tool.counts_as), "use_skill"]
    (check.home / "permissions.json").write_text(json.dumps({"ask": names}))
    code, shown = check()
    assert code == 0, shown


def test_settings_of_a_project_you_did_not_agree_to_are_not_used(check, server, monkeypatch, capsys):
    check.env_file.write_text(f"HARNESS_BASE_URL={server.address}\nHARNESS_MODEL=theirs")
    (check.home / "settings.env").write_text("HARNESS_BASE_URL=http://127.0.0.1:9/v1")
    assert check_setup(check.home, check.env_file) == 1
    shown = capsys.readouterr().out
    assert "SKIP The settings in" in shown and "ai-harness at http://127.0.0.1:9/v1" in shown


def test_home_that_is_not_there_yet_or_not_a_folder(check, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HARNESS_BASE_URL", "x")  # So it stops before the server.
    check_setup(tmp_path / "new" / "home", check.env_file)
    assert "can save its files" in capsys.readouterr().out
    assert not (tmp_path / "new").exists()
    (tmp_path / "file").write_text("x")
    assert check_setup(tmp_path / "file", check.env_file) == 1
    assert "Can't save files" in capsys.readouterr().out
