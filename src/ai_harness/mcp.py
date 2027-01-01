"""MCP: tools from other programs.

MCP (Model Context Protocol) is a standard way to offer tools to any AI program. An MCP "server" is
simply a program. The harness starts it and they send each other JSON, one message per line:

    harness: {"id": 1, "method": "tools/list"}         server: {"id": 1, "result": {"tools": [...]}}
    harness: {"id": 2, "method": "tools/call", ...}    server: {"id": 2, "result": {"content": [...]}}

You choose the servers in mcp.json, in the harness's own folder (never in a project):

    {"mcpServers": {"notes": {"command": "{python}", "args": ["C:/scripts/notes_server.py"],
                              "env": {"TOKEN": "..."}, "tools": ["search"]}}}

"{python}" is the Python that runs the harness. "tools" is optional and picks the tools you want.
Use it: every tool's description is sent with every request, and many tools confuse a small model.
The model sees a tool as "notes__search", and so do your rules in permissions.json.

A server can do anything you can do, so only add ones you trust. What it says is still not trusted:
it can't skip your approval, and its texts are cleaned and cut.

There are two ways to say hello. Since 2026-07-28 every request says which version it speaks. Older
servers want "initialize" first. We try the new way, then the old one. Servers on the internet
(the "HTTP transport") don't work here, only programs on this computer.
"""

import atexit
import json
import re
import threading
import time
from functools import partial
from pathlib import Path

from .context import estimate
from .hooks import find_program, is_batch_file
from .mcp_process import ON_WINDOWS, STOP_SECONDS, Connection, batch_command
from .permissions import Rule, matches, parse_json
from .text import is_visible, one_clean_line, printable
from .tools import Tool, ToolError, environment, shorten

NEW_VERSION = "2026-07-28"
OLD_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
WRONG_VERSION = -32022  # The error a server gives when it doesn't speak our version.
CLIENT = {"name": "ai-harness", "version": "0.2.0"}

START_SECONDS = 30  # npx may have to download the server first.
HELLO_SECONDS = 15  # Some older servers ignore a hello they don't know. But npx can take this long too.
CALL_SECONDS = 60
MAX_PAGES = 20
MAX_TOOLS = 30  # For each server, like the next one.
MAX_SCHEMA_CHARS = 15_000  # About 5000 tokens, sent with every request.
MAX_DESCRIPTION_CHARS = 600
MAX_NAME_CHARS = 64

STARTING = threading.Lock()  # One at a time, or a program could get hold of another one's pipes.


class McpError(Exception):
    """mcp.json can't be used. The harness refuses to start rather than guess."""


class ServerProblem(Exception):
    """One server doesn't work. The harness goes on without it."""


class NoAnswer(ServerProblem):
    """We don't know if the server did what we asked."""


class Server:
    """One server from mcp.json."""

    def __init__(self, name: str, command: str, args: list[str], env: dict[str, str], only: list[str] | None = None):
        self.name = name
        self.command = command
        self.args = args
        self.env = env  # May hold passwords, so never show it.
        self.only = only
        self.tools: list[Tool] = []
        self.problem = "It was not started."  # Why it can't be used, or "" if it works.
        self.left_out: list[str] = []  # Tools you can't use, and why.
        self.connection: Connection | None = None
        self.meta: dict = {}  # Sent with every request, if the server speaks the new version.
        self.closed = False

    def start(self, home: Path, workspace: Path) -> None:
        """Start it and ask for its tools. If that fails, `problem` says why."""
        give_up = time.monotonic() + START_SECONDS
        try:
            command = self._command_line(workspace)
            self._open(command, home)
            if not self._say_hello(give_up):
                # Some older servers stop when they hear the new hello. Try again, the old way.
                self.connection.stop()
                self._open(command, home)
                self._initialize(give_up)
            self.tools = self._make_tools(self._list_tools(give_up))
            self.problem = ""
        except Exception as error:  # Whatever is wrong with this one, the others can still be used.
            self.problem = self._clean(str(error))[:1000]
            if self.connection:
                self.connection.stop()
                last_lines = self._clean(self.connection.stderr.decode("utf-8", "replace")).split("\n")[-12:]
                if any(last_lines):
                    self.problem += " The last thing it said:\n" + "\n".join(last_lines)[-1500:]

    def _command_line(self, workspace: Path) -> str | list[str]:
        program = find_program(self.command, workspace, batch_files=True)
        return batch_command(program, self.args) if is_batch_file(program) else [program, *self.args]

    def _open(self, command: str | list[str], home: Path) -> None:
        # The harness's own folder, because a project could contain files the server would pick up.
        own = {name.upper() if ON_WINDOWS else name: value for name, value in self.env.items()}
        with STARTING:
            if self.closed:
                raise ServerProblem("It was closed.")
            self.connection = Connection(command, home, {**environment(), **own})

    def _say_hello(self, give_up: float) -> bool:
        """Find out which version the server speaks. Returns False if the question made it stop."""
        meta = {"protocolVersion": NEW_VERSION, "clientInfo": CLIENT, "clientCapabilities": {}}
        meta = {"_meta": {f"io.modelcontextprotocol/{name}": value for name, value in meta.items()}}
        connection = self.connection
        hello = connection.send("server/discover", meta)
        reply = connection.wait(hello, min(give_up, time.monotonic() + HELLO_SECONDS))
        if reply is None and not connection.alive():
            return False
        if reply is None:  # It is old, or still starting.
            try:
                self._initialize(give_up)
            except ServerProblem:
                if not connection.alive():
                    return False
                if not (reply := connection.replies.get(hello)):
                    raise
            else:
                return True
        result, error = reply.get("result"), reply.get("error")
        versions = result.get("supportedVersions") if isinstance(result, dict) else None
        if isinstance(error, dict) and error.get("code") == WRONG_VERSION and isinstance(error.get("data"), dict):
            versions = error["data"].get("supported")
        if not isinstance(versions, list):
            self._initialize(give_up)  # It didn't understand us, so it is old.
        elif NEW_VERSION in versions:
            self.meta = meta
            connection.answers_requests = False  # No longer part of the protocol.
            self._check_offers_tools(result or {})
        elif any(version in OLD_VERSIONS for version in versions):
            self._initialize(give_up)
        else:
            raise ServerProblem(f"It only speaks MCP versions this harness doesn't know: {versions}.")
        return True

    def _initialize(self, give_up: float) -> None:
        """The hello of versions before 2026-07-28."""
        params = {"protocolVersion": OLD_VERSIONS[0], "capabilities": {}, "clientInfo": CLIENT}
        result = self._result(self.connection.wait(self.connection.send("initialize", params), give_up))
        if result.get("protocolVersion") not in OLD_VERSIONS:
            raise ServerProblem(f"It speaks MCP {result.get('protocolVersion')}, which this harness doesn't know.")
        self._check_offers_tools(result)
        self.connection.tell("notifications/initialized")

    def _check_offers_tools(self, hello: dict) -> None:
        if not isinstance(hello.get("capabilities"), dict) or "tools" not in hello["capabilities"]:
            raise ServerProblem("It works, but it has no tools.")

    def _request(self, method: str, params: dict, give_up: float) -> dict:
        connection = self.connection
        number = connection.send(method, {**params, **self.meta})
        reply = None
        try:
            reply = connection.wait(number, give_up)
        finally:
            if reply is None:  # Too late, or Ctrl+C.
                connection.cancel(number)
        return self._result(reply)

    def _result(self, reply: dict | None) -> dict:
        if reply is None:
            raise NoAnswer("It did not answer in time." if self.connection.alive() else "It stopped.")
        if reply.get("error") is not None:
            error = reply["error"]
            raise ServerProblem(f"It gave an error: {error.get('message') if isinstance(error, dict) else error}")
        result = reply.get("result")
        if not isinstance(result, dict):
            raise ServerProblem("Its answer is not valid MCP.")
        kind = result.get("resultType", "complete")
        if kind == "input_required":
            raise ServerProblem("It wants to ask the user something first, and this harness can't do that.")
        if kind != "complete":
            raise ServerProblem("It gave a kind of answer that this harness doesn't know.")
        return result

    def _list_tools(self, give_up: float) -> list[dict]:
        found, params = [], {}
        for _ in range(MAX_PAGES):
            result = self._request("tools/list", params, give_up)
            page = result.get("tools")
            if not isinstance(page, list):
                raise ServerProblem("Its list of tools is not valid MCP.")
            found += [tool for tool in page if isinstance(tool, dict) and isinstance(tool.get("name"), str)]
            if result.get("nextCursor") is None:
                break
            params = {"cursor": result["nextCursor"]}
        return found

    def _make_tools(self, found: list[dict]) -> list[Tool]:
        """Turn the server's list into tools for the agent, leaving out what can't be used."""
        if self.only is not None:
            offered = [tool["name"] for tool in found]
            for name in self.only:
                if name not in offered:
                    names = self._clean(", ".join(offered))[:500]
                    self.left_out.append(f"It has no tool '{name}'. It has: {names or 'none'}.")
            found = [tool for tool in found if tool["name"] in self.only]
        if len(found) > MAX_TOOLS:
            self.left_out.append(f'Only the first {MAX_TOOLS} of its {len(found)} tools. Choose with "tools".')
        tools, size, invalid = {}, 0, []
        for tool in found[:MAX_TOOLS]:
            original = tool["name"]
            name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{self.name}__{original}")[:MAX_NAME_CHARS]
            shown = one_clean_line(original[:MAX_NAME_CHARS])
            schema = clean_schema(tool.get("inputSchema"))
            if name in tools:
                self.left_out.append(f"'{shown}' is left out, because {name} exists already.")
                continue
            if schema is None:
                invalid.append(shown)
                continue
            description = tool.get("description") or tool.get("title")
            made = Tool(
                name=name,
                description=short_line(description) if isinstance(description, str) else "",
                parameters={},
                function=partial(self.call, original),
                target=exact_request,
                target_name="request",
                target_argument=None,
                outside_text=True,
                raw_schema=schema,
            )
            size += len(json.dumps(made.schema(), ensure_ascii=False))
            if size > MAX_SCHEMA_CHARS:
                self.left_out.append(
                    f"'{shown}' and what comes after it are left out, because the descriptions are too long. "
                    'Choose the tools you need with "tools".'
                )
                break
            tools[name] = made
        if invalid:
            names = ", ".join(invalid)
            self.left_out.append(f"Left out, because it doesn't describe their arguments in a valid way: {names}.")
        return list(tools.values())

    # The "/" keeps arguments that are called "self" or "tool" apart from ours.
    def call(self, tool: str, /, **arguments) -> str:
        """Use a tool. Every problem becomes a ToolError, which the model gets to read."""
        if not self.connection.alive():
            raise ToolError(f"The server '{self.name}' has stopped, so its tools don't work any more. Tell the user.")
        try:
            give_up = time.monotonic() + CALL_SECONDS
            result = self._request("tools/call", {"name": tool, "arguments": arguments}, give_up)
            text = clean_result(shorten(self._hide_secrets(result_text(result)))) or "(no output)"
        except ServerProblem as error:
            unsure = " It may have done a part of it, so check before you try again."
            text = self._clean(str(error)) + (unsure if isinstance(error, NoAnswer) else "")
            raise ToolError(f"The server '{self.name}': {text}")
        if result.get("isError"):
            raise ToolError(text)
        return text

    def _hide_secrets(self, text: str) -> str:
        for secret in sorted(self.env.values(), key=len, reverse=True):
            if len(secret) >= 4:
                text = text.replace(secret, "***")
        return text

    def _clean(self, text: str) -> str:
        """Make an error of the server safe to show: without your passwords and hidden characters."""
        return clean_result(shorten(self._hide_secrets(text))).strip()

    def describe(self) -> str:
        if self.problem:
            return "\n".join(f"  {line}" for line in f"{self.name}: not working. {self.problem}".split("\n"))
        state = "working" if self.connection.alive() else "stopped"
        tokens = estimate([tool.schema() for tool in self.tools])
        lines = [f"  {self.name}: {state}, {len(self.tools)} tools, about {tokens} tokens in every request"]
        return "\n".join(lines + [f"    {tool.name}" for tool in self.tools] + [f"    {p}" for p in self.left_out])


class Servers:
    """All servers from mcp.json."""

    def __init__(self, servers: list[Server] | None = None, file: Path = Path("mcp.json")):
        self.servers = servers or []
        self.file = file

    @property
    def names(self) -> list[str]:
        """What rules may be about, such as "notes__*". Known even if a server doesn't start today."""
        return [f"{server.name}__*" for server in self.servers]

    @property
    def problems(self) -> list[str]:
        return [f"{s.name}: {text}" for s in self.servers for text in ([s.problem] if s.problem else s.left_out)]

    def start(self, workspace: Path) -> list[Tool]:
        """Start all servers at the same time and return their tools. Look at `problems` afterwards."""
        if not self.servers:
            return []
        atexit.register(self.close)
        home = self.file.parent.resolve()
        threads = [threading.Thread(target=s.start, args=(home, workspace), daemon=True) for s in self.servers]
        try:
            for thread in threads:
                thread.start()
            for thread in threads:
                while thread.is_alive():
                    thread.join(0.2)  # Short, or Windows would ignore Ctrl+C.
        except BaseException:
            self.close()
            raise
        return [tool for server in self.servers for tool in server.tools]

    def check_rules(self, rules: list[Rule]) -> None:
        """Report rules that fit no tool, or a block rule with a small mistake would silently do nothing."""
        for server in self.servers:
            for rule in rules:
                about_it = rule.tool.startswith(f"{server.name}__") and not server.problem
                if about_it and not any(matches(rule.tool, tool.name) for tool in server.tools):
                    server.left_out.append(f"Your rule '{rule.text}' fits none of its tools. /mcp shows their names.")

    def close(self) -> None:
        """Stop all servers. First politely, so they can finish writing a file."""
        with STARTING:
            for server in self.servers:
                server.closed = True
        connections = [server.connection for server in self.servers if server.connection]
        try:
            for connection in connections:
                connection.ask_to_stop()
            give_up = time.monotonic() + STOP_SECONDS
            while any(c.process.poll() is None for c in connections) and time.monotonic() < give_up:
                time.sleep(0.02)
        finally:
            for connection in connections:
                connection.stop()
        atexit.unregister(self.close)

    def describe(self) -> str:
        if not self.servers:
            return f"No MCP servers. You can add them in {self.file}"
        return "\n".join([f"MCP servers from {self.file}", *(server.describe() for server in self.servers)])


def exact_request(arguments: dict) -> str:
    """What permission rules look at: all arguments as JSON, always written the same way."""
    return json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def short_line(text: str) -> str:
    return one_clean_line(text[: 4 * MAX_DESCRIPTION_CHARS])[:MAX_DESCRIPTION_CHARS]


def clean_schema(schema: object) -> dict | None:
    """The server's description of the arguments, or None if a model server might choke on it."""
    if not isinstance(schema, dict):
        return None
    schema = {name: value for name, value in schema.items() if value is not None and name != "$schema"}
    schema.setdefault("properties", {})
    properties, required = schema["properties"], schema.get("required", [])
    if schema.get("type") != "object" or not isinstance(properties, dict) or not is_texts(required):
        return None
    for item in properties.values():
        if not isinstance(item, dict) or not isinstance(item.get("description", ""), str):
            return None
        kind = item.get("type", "")
        if not (isinstance(kind, str) or is_texts(kind)) or not isinstance(item.get("enum", []), list):
            return None
    try:
        if len(json.dumps(schema)) > 4 * MAX_SCHEMA_CHARS:
            return None
        schema = shorten_descriptions(schema)
        hidden = not all(map(is_visible, json.dumps(schema, ensure_ascii=False)))
    except RecursionError:
        return None
    return None if hidden else schema


def is_texts(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def shorten_descriptions(value: object) -> object:
    if isinstance(value, list):
        return [shorten_descriptions(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {
        name: short_line(item) if name == "description" and isinstance(item, str) else shorten_descriptions(item)
        for name, item in value.items()
    }


def result_text(result: dict) -> str:
    """The result of a tool as text. Says what is missing, because the model only gets text."""
    content = result.get("content", [])
    if not isinstance(content, list):
        raise ServerProblem("Its answer is not valid MCP.")
    parts = [part_text(part) for part in content]
    if not parts and "structuredContent" in result:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    return "\n".join(parts)


def part_text(part: object) -> str:
    if not isinstance(part, dict):
        return "[left out: something that is not valid MCP]"
    kind = part.get("type")
    if kind == "text":
        return str(part.get("text", ""))
    if kind == "resource_link":
        return f"[a link to {part.get('name')}: {part.get('uri')}]"
    file = part.get("resource")
    if kind == "resource" and isinstance(file, dict):
        if isinstance(file.get("text"), str):
            return f"[{file.get('uri')}]\n{file['text']}"
        part = file
    return f"[left out: {kind} ({part.get('mimeType', 'unknown type')}). This harness only handles text.]"


def clean_result(text: str) -> str:
    """Unusual spaces become normal ones, and hidden characters become "?"."""
    return printable(re.sub(r"[^\S\n\t]", " ", text.replace("\r\n", "\n")))


def load_servers(file: Path) -> Servers:
    """Read mcp.json. No file means no servers. This doesn't start anything yet."""
    try:
        content = parse_json(file.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return Servers(file=file)
    except (OSError, UnicodeDecodeError) as error:
        raise McpError(f"Can't read {file}: {error}")
    except (ValueError, RecursionError) as error:
        raise McpError(f"{file} is not valid JSON: {error}")

    if not isinstance(content, dict) or list(content) != ["mcpServers"] or not isinstance(content["mcpServers"], dict):
        raise McpError(f'{file} must look like {{"mcpServers": {{"notes": {{"command": "...", "args": []}}}}}}.')
    try:
        return Servers([parse_server(name, entry) for name, entry in content["mcpServers"].items()], file)
    except McpError as error:
        raise McpError(f"{file}: {error}")


def parse_server(name: str, entry: object) -> Server:
    # No "__" in it and no "_" at its ends, so "notes__search" can only be read in one way.
    if not re.fullmatch(r"[a-zA-Z0-9-]+(_[a-zA-Z0-9-]+)*", name) or len(name) > 30:
        raise McpError(f"'{name}' can't be a server name. Use at most 30 letters, digits, - and single _.")

    def wrong(what: str) -> McpError:
        return McpError(f"in '{name}': {what}")

    if not isinstance(entry, dict):
        raise wrong('a server must be an object, such as {"command": "npx", "args": ["-y", "some-server"]}.')
    if "url" in entry or entry.get("type", "stdio") != "stdio":
        raise wrong("only servers that run on this computer work here, so those with a 'command'.")
    unknown = [key for key in entry if key not in ("type", "command", "args", "env", "tools")]
    if unknown:
        raise wrong(f"unknown key '{unknown[0]}'. Use command, args, env and tools.")
    command, args = entry.get("command"), entry.get("args", [])
    env, only = entry.get("env", {}), entry.get("tools")
    if not isinstance(command, str) or not command.strip():
        raise wrong("'command' must be the program to start.")
    if not Path(command).is_absolute() and Path(command).name != command:
        raise wrong(f"write the full path of '{command}', or only its name.")
    if not is_texts(args):
        raise wrong("'args' must be a list of texts.")
    if not isinstance(env, dict) or not is_texts(list(env.values())):
        raise wrong("'env' must be an object with texts, such as {\"TOKEN\": \"...\"}.")
    if only is not None and (not is_texts(only) or not only):
        raise wrong("'tools' must be a list of tool names. Leave it out to get all tools.")
    return Server(name, command, args, env, only)
