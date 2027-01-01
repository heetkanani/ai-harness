"""Tests for `harness --setup`, with typed answers and a tiny fake Ollama on this computer."""

import json
import os
import re
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from ai_harness import setup
from ai_harness.build import build
from ai_harness.config import SETTINGS, Config, load_config
from ai_harness.hooks import load_hooks
from ai_harness.mcp import load_servers
from ai_harness.setup import EXAMPLES, run_setup

REPO = Path(__file__).parents[1]
GIGABYTE = 1_000_000_000
STANDARD = "num_ctx    16384\npresence_penalty    0\ntemperature    0.2\ntop_k    20"
DOWNLOAD = [
    {"status": "pulling manifest"},
    {"status": "pulling a1", "digest": "a1", "total": 3 * GIGABYTE},
    {"status": "pulling a1", "digest": "a1", "total": 3 * GIGABYTE, "completed": 1.5 * GIGABYTE},
    {"status": "pulling a1", "digest": "a1", "total": 3 * GIGABYTE, "completed": 3 * GIGABYTE},
    {"status": "verifying sha256 digest"},
    {"status": "success"},
]


@pytest.fixture
def ollama():
    """An Ollama without models. `models` and `parameters` can be changed, and `seen` has all requests."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")
            self.server.seen.append((self.path, body))
            fake, status = self.server, 200
            if self.path == "/api/tags":
                lines = [{"models": [{"name": name} for name in fake.models]}]
            elif self.path == "/api/show":
                lines = [{"parameters": fake.parameters}]
            elif self.path == "/api/pull":
                lines = fake.download
                fake.models.append(body["model"])
            elif self.path == "/api/create":
                status, lines = fake.create
                fake.models.append(body["model"] + ":latest")
            else:
                status, lines = 404, [{"error": "not found"}]
            self.send_response(status)
            self.end_headers()
            for line in lines:
                self.wfile.write(json.dumps(line).encode() + b"\n")

        do_POST = do_GET

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    httpd.models, httpd.parameters, httpd.seen = [], STANDARD, []
    httpd.download, httpd.create = DOWNLOAD, (200, [{"status": "writing manifest"}, {"status": "success"}])
    httpd.url = f"http://127.0.0.1:{httpd.server_port}/v1"
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def run(tmp_path, monkeypatch, capsys, ollama):
    """run(typed answers) -> (exit code, what was shown). An answer can also be an exception, such as Ctrl+C."""
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(Config, "base_url", ollama.url)  # As if the fake one is at the standard address.
    monkeypatch.setattr(Config.__init__, "__defaults__", (ollama.url, *Config.__init__.__defaults__[1:]))
    monkeypatch.setattr("ai_harness.doctor.check_sandbox", lambda report, home: None)  # Slow, and tested elsewhere.
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.chdir(tmp_path)
    check = setup.check_setup  # Not for an online model, because tests must work without internet.
    monkeypatch.setattr(setup, "check_setup", lambda home: check(home) if load_config().base_url == ollama.url else 0)

    def start(*typed):
        typed = list(typed)

        def answer(prompt=""):
            print(prompt, end="")
            if not typed:
                raise EOFError
            value = typed.pop(0)
            if isinstance(value, BaseException):
                raise value
            return value

        monkeypatch.setattr("builtins.input", answer)
        monkeypatch.setattr(setup, "getpass", answer)
        code = run_setup(start.home)
        return code, capsys.readouterr().out

    start.home = tmp_path / "home"
    return start


def work_requests(ollama):
    return [(path, body) for path, body in ollama.seen if path in ("/api/pull", "/api/create")]


# --- The local model ---


def test_the_modelfile_says_the_same_as_setup():
    lines = [line.split() for line in (REPO / "Modelfile").read_text(encoding="utf-8").splitlines()]
    assert [line[1] for line in lines if line[:1] == ["FROM"]] == [setup.BASE_MODEL]
    parameters = {line[1]: json.loads(line[2]) for line in lines if line[:1] == ["PARAMETER"]}
    assert parameters == setup.PARAMETERS


def test_everything_from_nothing_with_only_enter(run, ollama):
    code, shown = run("", "", "", "n")
    assert code == 0, shown
    assert work_requests(ollama) == [
        ("/api/pull", {"model": "qwen3.5:4b"}),
        ("/api/create", {"model": "ai-harness", "from": "qwen3.5:4b", "parameters": setup.PARAMETERS}),
    ]
    assert "about 3.3 GB" in shown and "1.5 of 3.0 GB (50%)" in shown and "type: harness" in shown
    assert not (run.home / "settings.env").exists()  # The standard settings are enough.
    assert (run.home / "hooks.json").exists()


def test_what_is_ready_is_skipped(run, ollama):
    ollama.models = ["ai-harness:latest"]
    code, shown = run("1", "n", "n")
    assert code == 0 and "is ready" in shown and not work_requests(ollama)
    ollama.models = ["qwen3.5:4b"]
    assert run("1", "n", "n")[0] == 0
    assert [path for path, _ in work_requests(ollama)] == ["/api/create"]


@pytest.mark.parametrize("answer, made", [("", False), ("y", True)])
def test_a_changed_model_is_only_replaced_if_you_agree(run, ollama, answer, made):
    ollama.models, ollama.parameters = ["ai-harness:latest", "qwen3.5:4b"], "num_ctx 32768"
    code, shown = run("1", answer, "n", "n")
    assert code == 0 and "not the standard ones" in shown and bool(work_requests(ollama)) == made


def test_no_download_without_a_yes(run, ollama):
    code, shown = run("1", "n")
    assert code == 1 and "Nothing was downloaded" in shown and "harness --setup" in shown
    assert not work_requests(ollama) and not run.home.exists()


def test_ollama_is_not_running(run, monkeypatch):
    monkeypatch.setenv("HARNESS_BASE_URL", "http://127.0.0.1:9/v1")
    code, shown = run("1")
    assert code == 1
    for text in ("does not answer at http://127.0.0.1:9", "ollama.com/download", "HARNESS_BASE_URL", "harness --setup"):
        assert text in shown


@pytest.mark.parametrize(
    "download, told",
    [
        ([{"status": "pulling manifest"}, {"error": "no space left"}], "no space left"),
        ([{"status": "pulling manifest"}], "stopped before it was done"),
        (["?"], "connection to Ollama was lost"),
        ([{"status": "x", "total": "many"}], "connection to Ollama was lost"),
    ],
)
def test_a_download_that_fails(run, ollama, download, told):
    ollama.download = download
    code, shown = run("1", "y")
    assert code == 1 and told in shown and "harness --setup" in shown
    assert "/api/create" not in [path for path, _ in ollama.seen]


def test_a_model_that_cannot_be_made(run, ollama):
    ollama.models, ollama.create = ["qwen3.5:4b"], (400, [{"error": "needs a newer version"}])
    code, shown = run("1")
    assert code == 1 and "needs a newer version" in shown


def test_ctrl_c_during_the_download(run, monkeypatch):
    def stop(self, update):
        raise KeyboardInterrupt

    monkeypatch.setattr(setup.ProgressLine, "show", stop)
    code, shown = run("1", "y")
    assert code == 130 and "Stopped" in shown and "harness --setup" in shown


@pytest.mark.parametrize("typed", [(), ("1",), ("2", "1", "")])
def test_nobody_to_answer(run, ollama, typed):
    code, shown = run(*typed)
    assert code == 1 and "normal terminal" in shown
    assert not work_requests(ollama) and not run.home.exists()


# --- Your own key ---


def test_claude_with_only_a_key(run):
    code, shown = run("2", "", "", "sk-secret-1", "n")
    assert "sk-secret-1" not in shown and "settings.env" in shown
    config = load_config(Path("no.env"), run.home / "settings.env")
    assert (config.base_url, config.model, config.api_key) == (setup.CLAUDE_URL, setup.CLAUDE_MODEL, "sk-secret-1")
    assert (config.reasoning_effort, config.context_tokens) == ("", 100_000)
    assert [file.name for file in run.home.iterdir()] == ["settings.env"]
    example = (REPO / ".env.example").read_text(encoding="utf-8")
    for value in (setup.CLAUDE_URL, setup.CLAUDE_MODEL, setup.CLAUDE_CONTEXT_TOKENS):
        assert f"={value}\n" in example


def test_another_provider_and_wrong_answers(run):
    typed = ["3", "2", "2", "api.example.com/v1", "http://[x/v1", "http://api.example.com/v1/", "", "my model", "m:1"]
    keys = ["", "sk-bad key", "sk-bad\nHARNESS_BASE_URL=x", "'sk-bad'", "sk-b\u00e4d", " sk-good\n"]
    code, shown = run(*typed, *keys, "n")
    assert "sk-" not in shown and "Careful" in shown
    lines = (run.home / "settings.env").read_text().splitlines()
    assert sorted(lines[1:]) == [
        "HARNESS_API_KEY=sk-good",
        "HARNESS_BASE_URL=http://api.example.com/v1",
        "HARNESS_MODEL=m:1",
        "HARNESS_REASONING_EFFORT=",
    ]


def test_a_key_is_never_typed_where_it_would_be_visible(run, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    code, shown = run("2", "", "", "sk-secret")
    assert code == 1 and "normal terminal" in shown and not run.home.exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such permissions")
def test_only_you_can_read_the_key(run):
    old = os.umask(0)
    try:
        run("2", "", "", "sk-secret", "n")
    finally:
        os.umask(old)
    assert stat.S_IMODE(run.home.stat().st_mode) == 0o700
    assert stat.S_IMODE((run.home / "settings.env").stat().st_mode) == 0o600


def test_old_settings_are_only_replaced_if_you_agree(run, ollama):
    file, old = run.home / "settings.env", "HARNESS_BASE_URL=https://old.example/v1\nHARNESS_API_KEY=sk-old\n"
    run.home.mkdir()
    file.write_text(old)
    shown = run("2", "", "n")[1]
    assert file.read_text() == old and "ai-harness at https://old.example/v1" in shown and "sk-old" not in shown
    assert not work_requests(ollama)
    run("2", "y", "", "", "sk-new", "n")
    assert "sk-new" in file.read_text() and "sk-old" not in file.read_text()


def test_back_to_the_local_model(run, ollama):
    file = run.home / "settings.env"
    run.home.mkdir()
    file.write_text("HARNESS_BASE_URL=https://old.example/v1\nHARNESS_API_KEY=sk-old\n")
    run("1", "n", "n")
    assert file.exists() and not ollama.seen
    assert run("1", "y", "n")[0] == 1  # No download, so there is no model yet, and the old settings must stay.
    assert file.exists()
    assert run("1", "y", "y", "n", "n")[0] == 0
    assert not file.exists()


def test_settings_that_already_mean_the_local_model_stay(run, ollama):
    ollama.models = ["ai-harness:latest"]
    run.home.mkdir()
    (run.home / "settings.env").write_text("HARNESS_TIMEOUT=900")
    assert run("1", "n", "n")[0] == 0
    assert (run.home / "settings.env").read_text() == "HARNESS_TIMEOUT=900"


# --- The examples ---


@pytest.fixture
def ready(run, ollama):
    ollama.models = ["ai-harness:latest"]
    return run


def test_the_examples_work_in_the_harness(ready, tmp_path):
    ready.home = tmp_path / "my höme"
    code, shown = ready("1", "y", "n")
    assert code == 0, shown
    hooks, servers = load_hooks(ready.home / "hooks.json", ["write_file"]), load_servers(ready.home / "mcp.json")
    hooks.workspace = tmp_path
    assert "API key" in hooks.before_tool("write_file", "a.txt", {"content": "sk-abcdef1234567890"})
    assert hooks.before_tool("write_file", "a.txt", {"content": "hello"}) is None
    (tmp_path / "bad.py").write_text("def")
    assert "syntax error" in hooks.after_tool("write_file", "bad.py", {"content": "def"}, "")
    home = ready.home.as_posix()
    assert servers.servers[0].args == [f"{home}/mcp/notes_server.py", f"{home}/notes.txt"]

    harness = build(Config(), tmp_path, ready.home, model=None, approve=None)
    try:
        assert [skill.name for skill in harness.skills] == ["review"]
        assert harness.agent.tools["notes__add_note"].function(text="milk") == "Saved."
        assert (ready.home / "notes.txt").read_text() == "milk\n"
    finally:
        harness.servers.close()


def test_nothing_of_yours_is_changed(ready):
    mine = {"hooks.json": "{}", "skills/review/SKILL.md": "---\ndescription: Mine.\n---\nHi", "mcp/notes_server.py": "#"}
    for name, text in mine.items():
        (ready.home / name).parent.mkdir(parents=True, exist_ok=True)
        (ready.home / name).write_text(text)
    shown = ready("1", "y", "n")[1]
    assert {name: (ready.home / name).read_text() for name in mine} == mine
    assert shown.count("left alone") == 3 and not (ready.home / "hooks").exists()
    assert (ready.home / "mcp.json").exists()
    assert "nothing was added" in ready("1", "n")[1]  # The second time there is nothing to ask.


def test_examples_are_found_in_the_package_first(tmp_path, monkeypatch):
    assert setup.examples_folder() == REPO / "examples"
    monkeypatch.setattr(setup, "__file__", str(tmp_path / "ai_harness" / "setup.py"))
    assert setup.examples_folder() is None
    for name in [name for files in EXAMPLES for name in files]:
        (tmp_path / "ai_harness" / "examples" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "ai_harness" / "examples" / name).touch()
    assert setup.examples_folder() == (tmp_path / "ai_harness" / "examples").resolve()


def test_every_example_file_is_copied_and_packaged():
    listed = {name for files in EXAMPLES for name in files}
    folders = ("skills", "hooks", "mcp")
    found = {
        file.relative_to(REPO / "examples").as_posix()
        for folder in folders
        for file in (REPO / "examples" / folder).rglob("*")
        if file.is_file() and "__pycache__" not in file.parts
    }
    assert found == listed
    packaged = re.findall(r'"examples/(\w+)" = "ai_harness/examples/\1"', (REPO / "pyproject.toml").read_text())
    assert sorted(packaged) == sorted(folders)


def test_setup_is_an_option_of_the_program(harness, capsys):
    assert harness("--setup")[0] == 1  # Nobody answers.
    assert "Which model" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        harness("--setup", "a task")
    assert "can't be used with a task" in capsys.readouterr().err
