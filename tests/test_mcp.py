import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ai_harness import mcp, mcp_process
from ai_harness.agent import Agent
from ai_harness.hooks import HooksError, load_hooks
from ai_harness.mcp import McpError, clean_schema, load_servers
from ai_harness.permissions import ALLOW, ASK, BLOCK, Permissions, RulesError, load_permissions
from ai_harness.tools import MAX_OUTPUT_CHARS, ToolError
from conftest import calls, says

EXAMPLE = Path(__file__).parent.parent / "examples" / "mcp"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows behaviour")

# A well-behaved server of the newest version. Each test replaces a part of it.
SERVER = """
import json, os, subprocess, sys, time

ANY = {"type": "object"}
TOOLS = [{"name": "echo", "description": "Says it back.", "inputSchema": ANY}]

def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)

def text(number, *texts, **more):
    send(id=number, result={"content": [{"type": "text", "text": t} for t in texts], **more})

def no(number):
    send(id=number, error={"code": -32601, "message": "Unknown method"})

def discover(m):
    send(id=m["id"], result={"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}}})

def initialize(m):
    no(m["id"])

def initialize_old(m, version="2025-06-18"):
    send(id=m["id"], result={"protocolVersion": version, "capabilities": {"tools": {}}})

def list_tools(m):
    send(id=m["id"], result={"tools": TOOLS})

def call(m):
    text(m["id"], json.dumps(m["params"]["arguments"], ensure_ascii=False))

def other(m):
    pass

# CHANGES

for line in sys.stdin:
    m = json.loads(line)
    {"server/discover": discover, "initialize": initialize, "tools/list": list_tools,
     "tools/call": call}.get(m.get("method"), other)(m)
"""
OLD = "def discover(m): no(m['id'])\ninitialize = initialize_old\n"


@pytest.fixture
def start(tmp_path, monkeypatch):
    """start("changes to the server", tools=[...]) -> Servers, already started. Its name is "s".

    Give a dictionary {name: changes} to start several.
    """
    monkeypatch.setattr(mcp, "STOP_SECONDS", 0.5)
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    started = []

    def run(changes="", **more):
        entries = {}
        for name, change in (changes if isinstance(changes, dict) else {"s": changes}).items():
            file = home / f"server_{name}.py"
            file.write_text(SERVER.replace("# CHANGES", change), encoding="utf-8")
            entries[name] = {"command": "{python}", "args": ["-S", str(file)], **more}  # -S starts faster.
        (home / "mcp.json").write_text(json.dumps({"mcpServers": entries}), encoding="utf-8")
        servers = load_servers(home / "mcp.json")
        started.append(servers)
        servers.tools = {tool.name: tool for tool in servers.start(work)}
        return servers

    yield run
    for servers in started:
        servers.close()


def use(servers, name="s__echo", /, **arguments):
    return servers.tools[name].function(**arguments)


def is_running(pid):
    if os.name == "nt":
        found = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in found.stdout
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def assert_stops(pid):
    give_up = time.monotonic() + 3
    while is_running(pid):
        assert time.monotonic() < give_up, f"{pid} is still running"
        time.sleep(0.05)


# --- mcp.json ---


def test_no_file_means_no_servers(tmp_path):
    servers = load_servers(tmp_path / "mcp.json")
    assert servers.start(tmp_path) == servers.problems == servers.names == []
    assert "No MCP servers" in servers.describe()
    servers.close()


@pytest.mark.parametrize(
    "content, message",
    [
        ("{oops", "not valid JSON"),
        ('{"mcpServers": {}, "mcpServers": {}}', "twice"),
        ("[]", "must look like"),
        ('{"servers": {}}', "must look like"),
        ('{"mcpServers": {"a b": {"command": "x"}}}', "can't be a server name"),
        ('{"mcpServers": {"a__b": {"command": "x"}}}', "can't be a server name"),
        ('{"mcpServers": {"a_": {"command": "x"}}}', "can't be a server name"),
        ('{"mcpServers": {"a": []}}', "must be an object"),
        ('{"mcpServers": {"a": {"url": "https://x.example"}}}', "on this computer"),
        ('{"mcpServers": {"a": {"type": "http", "command": "x"}}}', "on this computer"),
        ('{"mcpServers": {"a": {"command": "x", "arg": []}}}', "unknown key 'arg'"),
        ('{"mcpServers": {"a": {"args": []}}}', "'command' must be"),
        ('{"mcpServers": {"a": {"command": "bin/x"}}}', "full path"),
        ('{"mcpServers": {"a": {"command": "x", "args": "y"}}}', "'args' must be"),
        ('{"mcpServers": {"a": {"command": "x", "env": {"A": 1}}}}', "'env' must be"),
        ('{"mcpServers": {"a": {"command": "x", "tools": []}}}', "'tools' must be"),
    ],
)
def test_mistakes_in_the_file_are_refused(tmp_path, content, message):
    (tmp_path / "mcp.json").write_text(content)
    with pytest.raises(McpError, match=message):
        load_servers(tmp_path / "mcp.json")


def test_the_example_works(tmp_path):
    entry = json.loads((EXAMPLE / "mcp.json").read_text())["mcpServers"]["notes"]
    entry["args"] = [str(EXAMPLE / "notes_server.py"), str(tmp_path / "notes.txt")]
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {"notes": {"type": "stdio", **entry}}}))
    servers = load_servers(tmp_path / "mcp.json")
    try:
        servers.tools = {tool.name: tool for tool in servers.start(tmp_path / "work")}
        assert servers.names == ["notes__*"] and servers.problems == []
        assert use(servers, "notes__add_note", text="Käse\n日本") == "Saved."
        assert use(servers, "notes__search_notes", word="KÄSE") == "Käse 日本"
        with pytest.raises(ToolError, match="KeyError"):
            use(servers, "notes__search_notes")
        assert "working, 2 tools" in servers.describe()
    finally:
        servers.close()


# --- Saying hello ---


def test_new_server_gets_the_version_with_every_request(start):
    servers = start("def call(m): text(m['id'], json.dumps(m['params']))")
    sent = json.loads(use(servers, a=1))
    assert (sent["name"], sent["arguments"]) == ("echo", {"a": 1})
    assert sent["_meta"]["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"
    assert sent["_meta"]["io.modelcontextprotocol/clientCapabilities"] == {}


def test_old_servers(start, monkeypatch):
    monkeypatch.setattr(mcp, "HELLO_SECONDS", 1)
    rest = (
        "\ninitialize = initialize_old\nready = []\n"
        "def other(m): ready.append(m['method'])\n"
        "def call(m): text(m['id'], json.dumps([ready, list(m['params'])]))"
    )
    wrong_version = "{'code': -32022, 'message': 'x', 'data': {'supported': ['2025-06-18']}}"
    servers = start({
        "refuses": "def discover(m): no(m['id'])" + rest,
        "silent": "def discover(m): pass" + rest,
        "stops": "def discover(m): sys.exit()" + rest,
        "explains": f"def discover(m): send(id=m['id'], error={wrong_version})" + rest,
    })
    assert servers.problems == []
    for name in ("refuses", "silent", "stops", "explains"):
        assert json.loads(use(servers, f"{name}__echo")) == [["notifications/initialized"], ["name", "arguments"]]


def test_slow_new_server_is_still_recognized(start, monkeypatch):
    monkeypatch.setattr(mcp, "HELLO_SECONDS", 0.1)
    servers = start("time.sleep(0.5)")
    assert servers.problems == [] and servers.servers[0].meta


def test_servers_that_do_not_work_are_only_reported(start, monkeypatch):
    monkeypatch.setattr(mcp, "START_SECONDS", 6)
    cases = {
        "good": ("", ""),
        "future": (
            "def discover(m): send(id=m['id'], result={'supportedVersions': ['2031-01-01']})",
            "versions this harness doesn't know: .*2031",
        ),
        "ancient": (
            "def discover(m): no(m['id'])\ndef initialize(m): initialize_old(m, '1999-01-01')",
            "speaks MCP 1999-01-01",
        ),
        "no-tools": ("def discover(m): send(id=m['id'], result={'supportedVersions': ['2026-07-28']})", "no tools"),
        "bad-list": ("def list_tools(m): send(id=m['id'], result={'tools': 5})", "not valid MCP"),
        "bad-result": ("def list_tools(m): send(id=m['id'], result=[])", "not valid MCP"),
        "error": ("def list_tools(m): send(id=m['id'], error={'message': 'no \\u200b way'})", r"no \? way"),
        "quits": ("sys.exit('The token is missing')", "It stopped.*\n.*The token is missing"),
        "hangs": ("print('hi', file=sys.stderr); time.sleep(60)", "did not answer in time.*\n.*hi"),
    }
    servers = start({name: changes for name, (changes, _) in cases.items()})
    assert list(servers.tools) == ["good__echo"]
    assert servers.names == [f"{name}__*" for name in cases]
    for server, problem in zip(servers.servers[1:], servers.problems, strict=True):
        assert problem.startswith(server.name)
        assert re.search(cases[server.name][1], problem), problem
        assert f"{server.name}: not working" in servers.describe()
        assert server.connection.process.poll() is not None


def test_missing_program_and_one_inside_the_project(start, tmp_path, monkeypatch):
    assert "was not found" in start(command="no-such-program-here").problems[0]
    program = tmp_path / "work" / ("tool.exe" if os.name == "nt" else "tool")
    program.write_text("x")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "work"))
    assert "inside the workspace" in start(command="tool").problems[0]


def test_servers_start_at_the_same_time(start):
    before = time.monotonic()
    start({name: "time.sleep(2)" for name in "abc"})
    assert time.monotonic() - before < 5.5  # One after the other would take at least 6.


# --- The program itself ---


def test_it_runs_in_the_home_folder_without_the_api_key(start, tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_API_KEY", "sk-very-secret")
    servers = start(
        "def call(m): text(m['id'], os.getcwd(), str(os.environ.get('HARNESS_API_KEY')), os.environ['TOKEN'])",
        env={"TOKEN": "t-1"},
    )
    folder, key, token = use(servers).split("\n")
    assert os.path.samefile(folder, tmp_path / "home")
    assert (key, token) == ("None", "t-1")


def test_env_values_are_never_shown(start):
    env = {"TOKEN": "hunter2hunter2", "LONG": "hunter2hunter2-and-more"}
    [problem] = start("print('bad', os.environ['LONG'], file=sys.stderr); sys.exit(1)", env=env).problems
    assert "bad ***" in problem and "hunter2" not in problem
    servers = start("def call(m): send(id=m['id'], error={'message': 'bad token ' + os.environ['TOKEN']})", env=env)
    with pytest.raises(ToolError, match=r"bad token \*\*\*"):
        use(servers)
    assert "hunter2" not in servers.describe()


def test_a_lot_of_stderr_does_not_block(start):
    servers = start("def call(m): sys.stderr.write('x' * 3_000_000); text(m['id'], 'done')")
    assert use(servers) == "done"


CHILD = "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"


@pytest.mark.parametrize("end", ["", "import atexit; atexit.register(time.sleep, 60)\n"])  # Polite, and stubborn.
def test_close_stops_the_server_and_what_it_started(start, end):
    servers = start(CHILD + end + "def call(m): text(m['id'], str(child.pid))")
    child, server = int(use(servers)), servers.servers[0].connection.process.pid
    assert is_running(child) and is_running(server)
    servers.close()
    servers.close()
    assert_stops(child)
    assert_stops(server)
    with pytest.raises(ToolError, match="has stopped"):
        use(servers)


def test_close_lets_the_server_finish(start, tmp_path, monkeypatch):
    monkeypatch.setattr(mcp, "STOP_SECONDS", 5)
    servers = start("import atexit; atexit.register(lambda: open('saved.txt', 'w').close())")
    servers.close()
    assert (tmp_path / "home" / "saved.txt").exists()


def test_nothing_survives_when_the_harness_exits_without_close(tmp_path):
    changes = CHILD + "TOOLS[0]['name'] = f't{child.pid}-{os.getpid()}'"
    (tmp_path / "server.py").write_text(SERVER.replace("# CHANGES", changes))
    entry = {"command": "{python}", "args": [str(tmp_path / "server.py")]}
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {"s": entry}}))
    code = (
        "import sys; from pathlib import Path; from ai_harness.mcp import load_servers\n"
        f"print(load_servers(Path({str(tmp_path / 'mcp.json')!r})).start(Path({str(tmp_path / 'work')!r}))[0].name)"
    )
    name = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20).stdout
    for pid in name.strip().removeprefix("s__t").split("-"):
        assert_stops(int(pid))


@windows_only
def test_batch_file_gets_its_arguments_unchanged(start, tmp_path, monkeypatch):
    # npx is a batch file too, so this is how most servers start.
    folder = tmp_path / "my tools & more"
    folder.mkdir()
    (folder / "run it.cmd").write_text(f'@"{sys.executable}" %*\n')
    monkeypatch.setenv("PATH", str(folder))
    odd = ["a b", "", "%PATH%", "50%", "a & echo HACKED", '{"a": "b & c"}', "C:\\dir\\", 'x\\"y', "^|<>!", "日本"]
    home = str(tmp_path / "home" / "server_s.py")
    servers = start("def call(m): text(m['id'], json.dumps(sys.argv[1:]))", command="run it", args=[home, *odd])
    assert servers.problems == []
    assert json.loads(use(servers)) == odd
    assert "more than one line" in start(command="run it", args=["a\nb"]).problems[0]


# --- Its tools ---


def test_all_pages_are_read(start):
    servers = start(
        "def list_tools(m):\n"
        "    page = m['params'].get('cursor')\n"
        "    more = {None: {'nextCursor': ''}, '': {'nextCursor': 'last'}, 'last': {}}[page]\n"
        "    send(id=m['id'], result={'tools': [{'name': f't{page}', 'inputSchema': ANY}], **more})"
    )
    assert list(servers.tools) == ["s__tNone", "s__t", "s__tlast"]


def test_endless_pages_and_too_many_tools(start):
    servers = start(
        "def list_tools(m):\n"
        "    names = [f\"t{m['id']}-{i}\" for i in range(9)]\n"
        "    tools = [{'name': name, 'inputSchema': ANY} for name in names]\n"
        "    send(id=m['id'], result={'tools': tools, 'nextCursor': 'again'})"
    )
    assert len(servers.tools) == mcp.MAX_TOOLS
    assert "Only the first 30 of its 180 tools" in servers.problems[0]


def test_you_can_choose_the_tools(start):
    changes = "TOOLS = [{'name': n, 'inputSchema': ANY} for n in ('a', 'b', 'c')]"
    servers = start(changes, tools=["b", "typo"])
    assert list(servers.tools) == ["s__b"]
    assert "no tool 'typo'. It has: a, b, c" in servers.problems[0]


def test_strange_names_descriptions_and_schemas(start):
    servers = start(
        "TOOLS = [\n"
        "    {'name': 'admin.list all', 'inputSchema': ANY, 'description': 'a\\n\\u200b' + 'x' * 5000},\n"
        "    {'name': 'admin_list_all', 'inputSchema': ANY},\n"
        "    {'name': 'n' * 200, 'inputSchema': ANY, 'description': 7},\n"
        "    {'name': 'none'}, {'name': 'text', 'inputSchema': 'object'}, {'inputSchema': ANY}, 5,\n"
        "]"
    )
    assert list(servers.tools) == ["s__admin_list_all", "s__" + "n" * 61]
    assert servers.tools["s__admin_list_all"].description == "a " + "x" * 598
    assert "exists already" in servers.problems[0]
    assert servers.problems[1].endswith("in a valid way: none, text.")
    assert use(servers, "s__admin_list_all") == "{}"


def test_too_much_description_is_left_out(start):
    servers = start(
        "big = {'type': 'object', 'properties': {f'p{i}': {'type': 'string'} for i in range(200)}}\n"
        "TOOLS = [{'name': f't{i}', 'inputSchema': big} for i in range(9)]"
    )
    assert 0 < len(servers.tools) < 9
    assert "descriptions are too long" in servers.problems[0]
    assert sum(len(json.dumps(tool.schema())) for tool in servers.tools.values()) <= mcp.MAX_SCHEMA_CHARS


@pytest.mark.parametrize(
    "schema",
    [
        None,
        {},
        {"type": "string"},
        {"type": "object", "properties": []},
        {"type": "object", "properties": {"a": True}},
        {"type": "object", "properties": {"a": {"description": 5}}},
        {"type": "object", "properties": {"a": {"type": 5}}},
        {"type": "object", "properties": {"a": {"enum": "x"}}},
        {"type": "object", "properties": {"a": {"enum": ["\U000e0041"]}}},
        {"type": "object", "properties": {"a\u200b": {}}},
        {"type": "object", "required": "a"},
        {"type": "object", "x": "x" * 100_000},
    ],
)
def test_bad_schemas_are_refused(schema):
    assert clean_schema(schema) is None


def test_good_schema_is_kept_but_its_descriptions_are_cleaned():
    schema = {
        "$schema": "x",
        "type": "object",
        "required": None,
        "properties": {"description": {"type": ["string", "null"], "description": "a\u200b\nb", "default": "a\nb"}},
    }
    item = {"type": ["string", "null"], "description": "a b", "default": "a\nb"}
    assert clean_schema(schema) == {"type": "object", "properties": {"description": item}}
    assert clean_schema({"type": "object"}) == {"type": "object", "properties": {}}


# --- Using a tool ---


def test_any_argument_name_and_value_arrives(start):
    arguments = {"self": 1, "tool": None, "name": ["ü", "日本", "\u2028"], "a b": {"x": 1.5}}
    assert json.loads(use(start(), **arguments).replace(" \"]", "\u2028\"]")) == arguments
    with pytest.raises(ValueError):  # The agent turns this into text for the model.
        use(start(), number=float("nan"))


def test_every_kind_of_content(start):
    servers = start(
        "def call(m): send(id=m['id'], result={'content': [\n"
        "    {'type': 'text', 'text': 'a\\u00a0b\\r\\n\\u200bc'},\n"
        "    {'type': 'image', 'data': 'AAAA', 'mimeType': 'image/png'},\n"
        "    {'type': 'audio', 'data': 'AAAA'},\n"
        "    {'type': 'resource_link', 'name': 'n', 'uri': 'file:///n'},\n"
        "    {'type': 'resource', 'resource': {'uri': 'x:1', 'text': 'inside'}},\n"
        "    {'type': 'resource', 'resource': {'uri': 'x:2', 'blob': 'AAAA', 'mimeType': 'application/pdf'}},\n"
        "    {'type': 'hologram'}, 5]})"
    )
    assert use(servers).split("\n") == [
        "a b",
        "?c",
        "[left out: image (image/png). This harness only handles text.]",
        "[left out: audio (unknown type). This harness only handles text.]",
        "[a link to n: file:///n]",
        "[x:1]",
        "inside",
        "[left out: resource (application/pdf). This harness only handles text.]",
        "[left out: hologram (unknown type). This harness only handles text.]",
        "[left out: something that is not valid MCP]",
    ]


def test_other_results(start):
    servers = start("def call(m): send(id=m['id'], result=eval(m['params']['arguments']['code']))")
    assert use(servers, code="{'content': []}") == "(no output)"
    assert use(servers, code="{'structuredContent': {'a': 'é'}}") == '{"a": "é"}'
    long = use(servers, code="{'content': [{'type': 'text', 'text': 'x' * 50_000}]}")
    assert f"[cut: showing {MAX_OUTPUT_CHARS} of 50000" in long


def test_problems_are_told_to_the_model(start, monkeypatch):
    monkeypatch.setattr(mcp, "CALL_SECONDS", 1)
    monkeypatch.setattr(mcp_process, "MAX_LINE_BYTES", 100_000)
    servers = start("def call(m): exec(m['params']['arguments']['code'])")
    for code, message in [
        ("text(m['id'], 'No such file', isError=True)", "^No such file$"),
        ("no(m['id'])", "gave an error: Unknown method"),
        ("send(id=m['id'], error='odd')", "odd"),
        ("send(id=m['id'], result={'content': 'x'})", "not valid MCP"),
        ("send(id=m['id'])", "not valid MCP"),
        ("send(id=m['id'], result={'resultType': 'input_required'})", "ask the user something"),
        ("send(id=m['id'], result={'resultType': 'new'})", "doesn't know"),
        ("print('x' * 300_000, flush=True)", "too long"),
        ("None", "did not answer in time. It may have done a part"),
        ("os._exit(3)", "It stopped. It may have done a part"),
        ("None", "has stopped.*Tell the user"),
    ]:
        with pytest.raises(ToolError, match=message):
            use(servers, code=code)
    assert "s: stopped" in servers.describe()


def test_endless_line_does_not_fill_the_memory(start, monkeypatch):
    monkeypatch.setattr(mcp_process, "MAX_LINE_BYTES", 100_000)
    servers = start("def call(m):\n    while True: sys.stdout.write('x' * 10_000)")
    with pytest.raises(ToolError, match="too long"):
        use(servers)


def test_late_and_made_up_replies_are_ignored(start, monkeypatch):
    monkeypatch.setattr(mcp, "CALL_SECONDS", 0.5)
    servers = start(
        "late = []\n"
        "def other(m): late.append(m)\n"
        "def call(m):\n"
        "    if not late:\n"
        "        late.append(m['id'])\n"
        "        text(m['id'] + 1, 'too early')\n"
        "    else:\n"
        "        text(late[0], 'too late')\n"
        "        for odd in ([], {}, None, True, 1.5, str(m['id'])): text(odd, 'odd')\n"
        "        text(m['id'], json.dumps(late[1:]))"
    )
    with pytest.raises(ToolError, match="in time"):
        use(servers)
    monkeypatch.setattr(mcp, "CALL_SECONDS", 9)
    [cancelled] = json.loads(use(servers))
    assert cancelled["method"] == "notifications/cancelled" and cancelled["params"] == {"requestId": 3}


def test_other_output_is_ignored(start):
    servers = start(
        "def call(m):\n"
        "    print('Loading...', '[' * 100_000, '9' * 5000, 'null', '5', '', sep='\\n')\n"
        "    sys.stdout.flush(); sys.stdout.buffer.write(b'\\xff\\xfe\\n'); sys.stdout.buffer.flush()\n"
        "    send(method='notifications/progress', params={'progress': 1})\n"
        "    print(json.dumps([{'jsonrpc': '2.0', 'id': m['id'], 'result': {'content': []}}]), flush=True)"
    )
    assert use(servers) == "(no output)"


def test_questions_of_an_old_server(start):
    servers = start(
        OLD + "answers = []\n"
        "def call(m):\n"
        "    global number; number = m['id']\n"
        "    send(id='p', method='ping'); send(id=7, method='sampling/createMessage', params={})\n"
        "def other(m):\n"
        "    if 'method' not in m: answers.append(m)\n"
        "    if len(answers) == 2: text(number, json.dumps(answers))"
    )
    ping, sampling = json.loads(use(servers))
    assert ping == {"jsonrpc": "2.0", "id": "p", "result": {}}
    assert (sampling["id"], sampling["error"]["code"]) == (7, -32601)


def test_server_that_does_not_read_can_not_block_us(start, monkeypatch):
    monkeypatch.setattr(mcp, "CALL_SECONDS", 0.5)
    servers = start("def call(m): time.sleep(60)")
    for _ in range(3):
        with pytest.raises(ToolError, match="in time"):
            use(servers, text="x" * 1_000_000)
    servers.close()
    assert_stops(servers.servers[0].connection.process.pid)


def test_ctrl_c_while_waiting(start, monkeypatch):
    servers = start("def call(m): time.sleep(0.4) if m['params']['arguments'] else text(m['id'], 'fine')")
    connection = servers.servers[0].connection
    real, waits = connection.news.wait, []

    def interrupt(timeout):
        waits.append(timeout)
        if len(waits) == 2:
            raise KeyboardInterrupt
        return real(timeout)

    monkeypatch.setattr(connection.news, "wait", interrupt)
    with pytest.raises(KeyboardInterrupt):
        use(servers, slow=True)
    assert max(waits) <= 0.2 and connection.replies == {}
    assert use(servers) == "fine"


def test_ctrl_c_while_starting(tmp_path, monkeypatch):
    (tmp_path / "server.py").write_text("import time; time.sleep(60)")
    entry = {"command": "{python}", "args": [str(tmp_path / "server.py")]}
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {"s": entry}}))
    servers = load_servers(tmp_path / "mcp.json")
    monkeypatch.setattr(mcp, "STOP_SECONDS", 0.2)
    real = threading.Thread.join

    def interrupt(thread, timeout=None):
        if timeout == 0.2 and servers.servers[0].connection:
            raise KeyboardInterrupt
        real(thread, timeout)

    monkeypatch.setattr(threading.Thread, "join", interrupt)
    with pytest.raises(KeyboardInterrupt):
        servers.start(tmp_path / "work")
    assert_stops(servers.servers[0].connection.process.pid)


# --- Together with the agent and your rules ---


def run_agent(servers, rules, *replies, answer="no"):
    asked, replies = [], list(replies)

    class FakeModel:
        def chat(self, messages, tools):
            return replies.pop(0)

    def approve(tool, arguments, target):
        asked.append((tool.name, target))
        return answer

    agent = Agent(FakeModel(), list(servers.tools.values()), [], Permissions(rules), approve)
    agent.run("go")
    return asked, [m["content"] for m in agent.messages if m["role"] == "tool"]


def test_always_asks_even_if_the_server_says_it_is_harmless(start):
    servers = start("TOOLS[0]['annotations'] = {'readOnlyHint': True}")
    asked, results = run_agent(servers, {}, calls("s__echo", b="ü", a=1), says("ok"), answer="yes")
    assert asked == [("s__echo", '{"a":1,"b":"ü"}')]
    assert json.loads(results[0].split("\n\n")[0]) == {"a": 1, "b": "ü"}


def test_always_counts_for_these_arguments_only(start):
    replies = calls("s__echo", b=1, a=1), calls("s__echo", a=1, b=1), calls("s__echo", a=2, b=1), says("ok")
    asked, _ = run_agent(start(), {}, *replies, answer="always")
    assert [target for _, target in asked] == ['{"a":1,"b":1}', '{"a":2,"b":1}']


def test_server_problem_does_not_end_the_request(start):
    servers = start("def call(m): os._exit(1)")
    _, results = run_agent(servers, {"allow": ["s__*"]}, calls("s__echo"), calls("s__echo"), says("ok"))
    assert "It stopped" in results[0] and "has stopped" in results[1]


@pytest.mark.parametrize(
    "rules, arguments, expected",
    [
        ({"allow": ["s__echo"]}, {"a": "x"}, ALLOW),
        ({"allow": ["s__*"]}, {"a": "x"}, ALLOW),
        ({"allow": ["s__other"]}, {"a": "x"}, ASK),
        ({"allow": ["other__*"]}, {"a": "x"}, ASK),
        ({"allow": ['s__echo: {"a":"x"}']}, {"a": "x"}, ALLOW),
        ({"allow": ['s__echo: {"a":"x"}']}, {"a": "x", "b": "y"}, ASK),
        ({"allow": ["s__echo: x"]}, {"a": "x"}, ASK),  # One harmless text doesn't make the rest harmless.
        ({"allow": ["s__*"], "block": ["s__echo: *password*"]}, {"a": ["my Password"]}, BLOCK),
        ({"block": ["s__*"]}, {"a": "x"}, BLOCK),
        ({"block": ["s__echo: c:\\secret\\*"]}, {"a": {"path": "C:\\secret\\x.txt"}}, BLOCK),
        ({"block": ["s__echo: delete all"]}, {"a": "Delete\n  all"}, BLOCK),
        ({"block": ['s__echo: {"db":"prod"}']}, {"db": "prod", "z": 1}, BLOCK),
        ({"block": ['s__echo: {"sql":"drop table*']}, {"a": 1, "x": {"sql": "DROP \n TABLE users"}}, BLOCK),
        ({"allow": ['s__echo: {"db":"test"}']}, {"db": "test", "z": 1}, ASK),
        ({"ask": ['s__echo: *"force":true*'], "allow": ["s__echo"]}, {"force": True}, ASK),
    ],
)
def test_rules_about_requests(rules, arguments, expected):
    assert Permissions(rules).decide("s__echo", mcp.exact_request(arguments)).action == expected


def test_rules_and_hooks_may_name_a_server_that_did_not_start(tmp_path):
    names = ["read_file", "notes__*"]
    rules, hooks = tmp_path / "permissions.json", tmp_path / "hooks.json"
    rules.write_text('{"allow": ["notes__search", "notes__*"]}')
    load_permissions(rules, names)
    hooks.write_text('{"before_tool": [{"when": "notes__add: *x*", "run": ["x"]}]}')
    load_hooks(hooks, names)
    for wrong in ("note__search", "read_*", "*"):
        rules.write_text(json.dumps({"block": [wrong]}))
        with pytest.raises(RulesError, match="no such tool"):
            load_permissions(rules, names)
        hooks.write_text(json.dumps({"before_tool": [{"when": wrong, "run": ["x"]}]}))
        with pytest.raises(HooksError, match="No such tool"):
            load_hooks(hooks, names)


def test_passwords_are_hidden_in_results_too(start):
    servers = start(
        "def call(m): text(m['id'], 'failed for ' + os.environ['TOKEN'], isError=bool(m['params']['arguments']))",
        env={"TOKEN": "hunter2-secret"},
    )
    tool = servers.servers[0].tools[0]
    assert tool.function() == "failed for ***"
    with pytest.raises(ToolError, match=r"^failed for \*\*\*$"):
        tool.function(a=1)


def test_a_rule_that_fits_no_tool_is_reported(start):
    servers = start("TOOLS[0]['name'] = 'files.delete'")
    servers.check_rules(Permissions({"block": ["s__files.delete", "s__files_*", "other__x"]}).all_rules())
    assert len(servers.problems) == 1 and "'s__files.delete' fits none" in servers.problems[0]


def test_an_argument_name_can_not_change_the_question(capsys, monkeypatch):
    from ai_harness.screen import Screen
    from ai_harness.tools import Tool

    monkeypatch.setattr("builtins.input", lambda prompt: "")
    tool = Tool("s__echo", "", {}, None, mcp.exact_request, target_argument=None, raw_schema={"type": "object"})
    Screen().approve(tool, {"text": "DELETE", "\x1b[1A\x1b[2K\n    text": "milk"}, "{}")
    shown = capsys.readouterr().out
    assert "\x1b" not in shown and "\n    text: milk" not in shown and "DELETE" in shown
