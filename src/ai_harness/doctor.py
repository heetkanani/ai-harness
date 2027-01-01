"""The setup check: `harness --check` tells you what works, and how to fix what doesn't.

It goes from simple to difficult, because one early problem causes many later ones. If
Ollama isn't running, for example, there is no point in asking it about the model.

It never changes your files. It only makes one empty test file, and deletes it at once.
"""

import http.client
import json
import os
import platform
import re
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .config import HOME_SETTINGS, NO_FILE, Config, ConfigError, load_config, settings_places, trusted_file
from .git import TOOL_NAMES as GIT_TOOLS
from .hooks import HooksError, load_hooks
from .mcp import McpError, load_servers
from .memory import Memory, MemoryProblem
from .model import Model, ModelError
from .permissions import RulesError, load_permissions
from .plan import TOOL_NAME as UPDATE_PLAN
from .sandbox import SandboxError, make_sandbox
from .search import TOOL_NAME as SEARCH
from .skills import TOOL_NAME as USE_SKILL
from .skills import load_skills
from .subagent import TOOL_NAME as DELEGATE
from .text import printable
from .tools import Tool, Workspace

NO_ANSWER = (OSError, http.client.HTTPException, ValueError)  # ValueError: a strange address.

# The model is asked to use this tool. It never runs.
TEST_TOOL = Tool(
    name="save_word",
    description="Save one word.",
    parameters={"word": "The word to save."},
    function=lambda word: "",
    target=lambda arguments: "",
)


class Report:
    """Prints each result at once, and counts the problems."""

    problems = 0
    secret = ""

    def ok(self, text: str) -> None:
        self.show("OK  ", text)

    def fix(self, text: str) -> None:
        self.problems += 1
        self.show("FIX ", text)

    def show(self, label: str, text: str) -> None:
        if self.secret:  # The key could be in the wrong setting, such as the address.
            text = text.replace(self.secret, "[key]")
        print(f"{label} {printable(text)}".replace("\n", "\n     "), flush=True)


def check_setup(home: Path, env_file: Path = Path(".env")) -> int:
    """Run every check. The exit code is 0 if all is well, and 1 if something needs fixing."""
    report = Report()
    report.ok(f"Python {platform.python_version()} on {platform.system()}")
    check_home(report, home)
    check_your_files(report, home)
    check_sandbox(report, home)
    config = check_settings(report, env_file, home / HOME_SETTINGS)
    if config and check_server(report, config):
        check_real_request(report, config)
    if report.problems:
        print(f"\n{report.problems} thing(s) to fix. Start with the first FIX, then run this check again.")
        return 1
    print("\nNo problems found.")
    return 0


def check_home(report: Report, home: Path) -> None:
    folder = home
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent  # The harness creates its folder when you first use it.
    test_file = folder / f".harness-check-{os.getpid()}"
    try:
        test_file.touch(exist_ok=False)
        test_file.unlink()
        report.ok(f"The harness can save its files in {home}")
    except OSError as error:
        report.fix(f"Can't save files in {folder}: {error.strerror}.\nIt must be a folder where you may write.")


def check_your_files(report: Report, home: Path) -> None:
    """As at a normal start, but it goes on after the first mistake."""
    rules, hooks, memory = home / "permissions.json", home / "hooks.json", Memory(home / "memory.md")
    tools = Workspace(Path(".")).tools() + memory.tools()
    servers = check_file(report, "MCP servers", lambda: load_servers(home / "mcp.json"))
    tool_names = [tool.name for tool in tools if not tool.counts_as]
    tool_names += [SEARCH, *GIT_TOOLS, DELEGATE, UPDATE_PLAN, USE_SKILL, *(servers.names if servers else [])]
    if rules.exists():  # Loading would create it, and a check must not do that.
        check_file(report, "Permission rules", lambda: load_permissions(rules, tool_names))
    else:
        report.ok("Permission rules: the safe standard ones")
    check_file(report, "Hooks", lambda: load_hooks(hooks, tool_names))
    check_file(report, "Memory", memory.facts)
    skills, problems = load_skills(home / "skills")
    report.ok(f"Skills: {len(skills)}")
    for problem in problems:
        report.fix(problem)


def check_file(report: Report, name: str, load) -> None:
    try:
        loaded = load()
        report.ok(name)
        return loaded
    except (RulesError, HooksError, McpError, MemoryProblem) as error:
        report.fix(f"{name}: {error}")


def check_sandbox(report: Report, home: Path) -> None:
    """You can do without it, so this is never something to fix."""
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            report.ok(f"The sandbox works, with {make_sandbox(home, Path(folder)).name}")
    except SandboxError as error:
        report.show("SKIP", f"The sandbox. You only need it for --sandbox. {error}")


def check_settings(report: Report, env_file: Path, home_file: Path) -> Config | None:
    file = env_file.absolute()
    if not file.exists() and Path(f"{file}.txt").exists():  # Notepad adds .txt, and Windows hides that.
        report.fix(f"Your settings file is called .env.txt, so it is not used. Rename it to .env\n(in {file.parent})")
        return None
    try:
        if trusted_file(file, home_file.parent) == NO_FILE:
            report.show("SKIP", f"The settings in {file}, because you didn't say that you trust them.\n"
                        "To use them, start harness in this folder and answer yes.")
            file = NO_FILE
        config = load_config(file, home_file)
        if config.api_key != Config.api_key:
            report.secret = config.api_key
        address = urlsplit(config.base_url)
        if address.scheme not in ("http", "https") or not address.hostname:
            raise ConfigError("HARNESS_BASE_URL must be an address that starts with http:// or https://.")
    except (ConfigError, ValueError) as error:
        report.fix(f"Settings: {error}\nCorrect it in your environment variables, in {env_file.absolute()} or in {home_file}.")
    else:
        places = settings_places(file, home_file)
        source = f"From {', then '.join(places)}" if places else "These are the standard settings"
        report.ok(f"Settings: {config.model} at {config.base_url}\n({source})")
        return config
    return None


def is_local(config: Config) -> bool:
    return urlsplit(config.base_url).hostname in ("localhost", "127.0.0.1", "::1")


def check_server(report: Report, config: Config) -> bool:
    """Is it reachable? For Ollama, also check the model. True if a test request makes sense."""
    server = config.base_url.removesuffix("/v1")
    try:
        models = ask(f"{server}/api/tags").get("models")
    except urllib.error.HTTPError:
        models = None  # Something answered, but it isn't Ollama.
    except NO_ANSWER as error:
        if is_local(config):
            report.fix(
                f"Ollama is not running. Nothing answers at {config.base_url}\n"
                "Start the Ollama app, or run: ollama serve\n"
                "If you don't have it yet, get it from https://ollama.com/download"
            )
        else:
            report.fix(f"Can't reach {config.base_url}: {error}\nCheck your internet connection and HARNESS_BASE_URL.")
        return False

    if not isinstance(models, list):
        report.ok("The model server answers")
        if is_local(config) or config.api_key not in ("", Config.api_key, "your-key-here"):
            return True
        report.fix(
            "There is no API key for this provider. Run: harness --setup\n"
            "Or set HARNESS_API_KEY yourself. It must be in the same place as HARNESS_BASE_URL. If the address is in\n"
            "a .env file, for example, the key must be in that file too. So your key never goes to another server."
        )
        return False
    report.ok("Ollama is running")
    if not config.base_url.endswith("/v1"):
        report.fix(f"For Ollama, HARNESS_BASE_URL must end with /v1, so: {server}/v1")
        return False
    return check_ollama_model(report, config, server, [str(m.get("name")) for m in models if isinstance(m, dict)])


def ask(url: str, body: dict | None = None) -> dict:
    """The server's JSON answer, or {} if it sent something else. Your key is not sent."""
    request = urllib.request.Request(url, json.dumps(body).encode() if body else None)
    with urllib.request.urlopen(request, timeout=10) as response:
        try:
            answer = json.loads(response.read())
        except (ValueError, RecursionError):
            answer = {}
    return answer if isinstance(answer, dict) else {}


def check_ollama_model(report: Report, config: Config, server: str, names: list[str]) -> bool:
    if config.model not in names and f"{config.model}:latest" not in names:
        if config.model == Config.model:
            how = "Run: harness --setup"
        else:
            how = f"Correct HARNESS_MODEL. You have: {', '.join(names) or 'no models yet'}"
        report.fix(f"The model {config.model} does not exist yet.\n{how}")
        return False
    report.ok(f"The model {config.model} exists")

    try:
        settings = str(ask(f"{server}/api/show", {"model": config.model}).get("parameters"))
    except NO_ANSWER:
        settings = ""
    found = re.search(r"^num_ctx\s+(\d+)", settings, re.MULTILINE)
    wanted = config.context_tokens
    if found and int(found[1]) >= wanted:
        report.ok(f"It can read {found[1]} tokens at once, and the harness uses {wanted}")
    else:  # Too small is dangerous: Ollama then drops the oldest messages without saying so.
        report.fix(
            f"The harness expects that the model can read {wanted} tokens at once (HARNESS_CONTEXT_TOKENS),\n"
            f"but its num_ctx is {found[1] if found else 'not set'}. Then it silently forgets the oldest part.\n"
            f"Put this line in its Modelfile and run ollama create again: PARAMETER num_ctx {wanted}\n"
            f"If it has no Modelfile, make one that starts with this line: FROM {config.model}"
        )
    return True


def check_real_request(report: Report, config: Config) -> None:
    """Only this shows that your key is accepted and that the model can use tools."""
    note = "On a laptop it can take a minute." if is_local(config) else "Your provider may bill a few hundred tokens."
    try:
        answer = input(f"\nLast, a small test request to the model. {note}\nDo it? [Y/n] ").strip().lower()
    except EOFError:
        answer = "n"
        print()
    if answer not in ("", "y", "yes"):
        report.show("SKIP", "The test request, so the API key and the use of tools are not checked.")
        return

    print("     Waiting for the model...", flush=True)
    request = {"role": "user", "content": "Use the save_word tool to save the word: ready"}
    try:
        message = Model(config).chat([request], [TEST_TOOL.schema()]).message
    except ModelError as error:
        report.fix(str(error))
        if "support tools" in str(error):  # What Ollama says.
            report.show("    ", "This model can't use tools, and the harness needs them. Choose another one.")
        return
    try:
        used = message["tool_calls"][0]["function"]
        json.loads(used["arguments"])["word"]
        report.ok("The model answers and can use tools")
    except (KeyError, IndexError, TypeError, ValueError, RecursionError):
        report.fix(
            "The model answers, but did not use the test tool in the right way. The harness needs tools.\n"
            "Run this check once more. If it happens again, choose another model."
        )
