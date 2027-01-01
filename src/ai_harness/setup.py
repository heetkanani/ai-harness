"""The first start: `harness --setup` asks a few questions and gets everything ready.

It helps you choose a model, offers a few examples, and ends with the setup check. Afterwards `harness`
works in every folder, because everything it saves is in the harness's own folder.

You can run it as often as you like. It skips what is already there, asks before it replaces
your settings, and never changes a skill, hook or server that you already have.
"""

import json
import os
import sys
import urllib.error
import urllib.request
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit

from .config import HOME_SETTINGS, Config, ConfigError, read_env_file
from .doctor import NO_ANSWER, ask, check_setup, is_local
from .model import in_background
from .text import one_clean_line, printable

# The free local model. This is the same as in Modelfile, and a test checks that. We can't read that
# file here, because people who install the harness as a package don't have it.
BASE_MODEL = "qwen3.5:4b"
PARAMETERS = {"num_ctx": Config.context_tokens, "temperature": 0.2, "presence_penalty": 0}
DOWNLOAD_SIZE = "3.3 GB"
STEP_TIMEOUT_SECONDS = 600  # Checking a big download can take minutes, and Ollama says nothing meanwhile.

# The same values as in .env.example.
CLAUDE_URL = "https://api.anthropic.com/v1"
CLAUDE_MODEL = "claude-haiku-5-5"
CLAUDE_CONTEXT_TOKENS = "100000"

# The files of each example. The last one switches it on, so it is copied last.
EXAMPLES = (
    ("skills/review/SKILL.md",),
    ("hooks/no_keys.py", "hooks/check_python.py", "hooks/hooks.json"),
    ("mcp/notes_server.py", "mcp/mcp.json"),
)
ABOUT_EXAMPLES = """
There are a few small examples of what you can add to the harness:
  review        A skill: instructions for one kind of task. Type /review and a file name, and it looks for bugs.
  no_keys       A safety hook: your own check. It stops the model from saving what looks like an API key.
  check_python  A safety hook. It tells the model about a syntax error in a Python file it just wrote.
  notes         An outside tool (an MCP server). The model can save short notes, and find them again.
The hooks and the notes server are small Python programs that run with your rights."""


class SetupProblem(Exception):
    """Setup can't go on. The message says what you can do."""


def run_setup(home: Path) -> int:
    """Ask, get everything ready, and check it. The exit code is 0 if the harness is ready to use."""
    print("This gets the harness ready. You can stop with Ctrl+C and run it again at any time.")
    try:
        print("\nWhich model do you want to use?")
        print("  1 = a free model on your own computer (16 GB of memory is recommended)")
        print("  2 = an online model, with your own API key. Your provider bills you for what you use")
        if choose() == "1":
            use_local_model(home)
        else:
            use_own_key(home)
        offer_examples(home)
        print("\nNow a check of everything:\n", flush=True)
        result = check_setup(home)
    except SetupProblem as problem:
        print(f"\n{printable(str(problem))}\nThen run this again: harness --setup")
        return 1
    except OSError as error:
        print(f"\nSetup can't save its files in {home}: {printable(str(error))}")
        return 1
    except EOFError:
        print("\nNobody can answer here, so setup stopped. Run it in a normal terminal: harness --setup")
        return 1
    except KeyboardInterrupt:
        print("\nStopped. What was finished is kept. To go on later, run: harness --setup")
        return 130
    if result == 0:
        print("\nYou are ready. Go to a folder you want to work in, and type: harness")
    return result


def choose() -> str:
    while True:
        answer = input("Choose 1 or 2, or press Enter for 1: ").strip() or "1"
        if answer in ("1", "2"):
            return answer


def agrees(question: str, enter: bool) -> bool:
    """`enter` is the answer if you only press Enter."""
    answer = input(f"{question} {'[Y/n]' if enter else '[y/N]'} ").strip().lower()
    return answer in ("y", "yes") if answer else enter


# --- The free local model ---


def use_local_model(home: Path) -> None:
    """Make sure that Ollama has our model, and that no older settings choose another one."""
    old = saved_choice(home)
    forget_old = old not in ("", describe(Config()))
    if forget_old and not may_replace(home, old):
        return
    # Only a real environment variable counts. A .env file here would only be for this folder.
    server = os.environ.get("HARNESS_BASE_URL", Config.base_url).rstrip("/").removesuffix("/v1")
    names = installed_models(server)
    if f"{Config.model}:latest" in names and keeps_model(server):
        print(f"The model {Config.model} is ready.")
    else:
        if BASE_MODEL not in names:
            download_model(server)
        print(f"Making the model {Config.model} from {BASE_MODEL}...", flush=True)
        body = {"model": Config.model, "from": BASE_MODEL, "parameters": PARAMETERS}
        follow(f"{server}/api/create", body, lambda update: None)
    if forget_old:  # Last, so your key is still there if something above went wrong.
        (home / HOME_SETTINGS).unlink()


def installed_models(server: str) -> list[str]:
    try:
        models = ask(f"{server}/api/tags").get("models")
    except NO_ANSWER:
        models = None
    if not isinstance(models, list):
        hint = ""
        if "HARNESS_BASE_URL" in os.environ:
            hint = "\n3. Is that address right? It comes from your environment variable HARNESS_BASE_URL."
        raise SetupProblem(
            f"Ollama is the program that runs the local model, but it does not answer at {server}\n"
            "1. If you don't have it yet, install it from https://ollama.com/download\n"
            f"2. Start it: open the Ollama app, or run: ollama serve{hint}"
        )
    return [str(model.get("name")) for model in models if isinstance(model, dict)]


def keeps_model(server: str) -> bool:
    """You may have changed the model on purpose, or it may be from an older version. Only you know."""
    try:
        lines = str(ask(f"{server}/api/show", {"model": Config.model}).get("parameters")).splitlines()
    except NO_ANSWER:
        return True  # The check at the end says more about it.
    found = {tuple(line.split()) for line in lines}
    if all((name, str(value)) in found for name, value in PARAMETERS.items()):
        return True
    print(f"You already have a model {Config.model}, but its settings are not the standard ones.")
    return not agrees("Make it again with the standard settings?", enter=False)


def download_model(server: str) -> None:
    print(f"The model {BASE_MODEL} is a download of about {DOWNLOAD_SIZE}. You can stop it and go on later.")
    if not agrees("Download it now?", enter=True):
        raise SetupProblem("Nothing was downloaded, so there is no model yet. Do that first, or choose your own key.")
    try:
        follow(f"{server}/api/pull", {"model": BASE_MODEL}, ProgressLine().show)
    finally:
        print()  # Also after an error or Ctrl+C: what comes next starts on its own line.


class ProgressLine:
    """One line that changes while a model is downloaded."""

    def __init__(self):
        self.parts: dict[str, tuple[int, int]] = {}  # A model is a few files: name -> (bytes so far, size).
        self.text = ""

    def show(self, update: dict) -> None:
        if update.get("total"):
            self.parts[str(update.get("digest"))] = (int(update.get("completed") or 0), int(update["total"]))
            done, total = (sum(numbers) for numbers in zip(*self.parts.values()))
            text = f"Downloading: {done / 1e9:.1f} of {total / 1e9:.1f} GB ({100 * done // total}%)"
        else:
            text = one_clean_line(str(update.get("status")))[:70]
        if text != self.text:
            print("\r" + text.ljust(len(self.text)), end="", flush=True)  # Spaces wipe the rest of a longer text.
            self.text = text


def follow(url: str, body: dict, show) -> None:
    """Let Ollama do something that takes long. It answers with a line of JSON for each step."""
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    status = None
    try:
        # In the background, so Ctrl+C works on Windows too. Ollama stops when this program ends.
        response = in_background(lambda: urllib.request.urlopen(request, timeout=STEP_TIMEOUT_SECONDS))
        while line := in_background(response.readline):
            update = json.loads(line)
            if "error" in update:
                raise SetupProblem(f"Ollama had a problem: {update['error']}\nTry to solve this first.")
            status = update.get("status")
            show(update)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:500]
        raise SetupProblem(f"Ollama had a problem: {detail}\nTry to solve this first. Is your Ollama up to date?")
    except (*NO_ANSWER, TypeError, AttributeError) as error:  # The last two: JSON, but not what we expect.
        raise SetupProblem(f"The connection to Ollama was lost ({error}). Check that it is still running.")
    if status != "success":
        raise SetupProblem("Ollama stopped before it was done. Check that it is still running.")


# --- Your own key ---


def use_own_key(home: Path) -> None:
    """Ask for everything that an online model needs, and save it."""
    old = saved_choice(home)
    if old and not may_replace(home, old):
        return
    print("\nWhich provider?")
    print("  1 = Claude. Get a key at https://platform.claude.com")
    print("  2 = another one. It needs an address in the OpenAI style, and a model that can use tools")
    settings = {"HARNESS_REASONING_EFFORT": ""}  # Empty: don't send it, because not every provider knows it.
    if choose() == "1":
        settings["HARNESS_BASE_URL"] = CLAUDE_URL
        settings["HARNESS_MODEL"] = ask_value(f"Model, or Enter for {CLAUDE_MODEL}: ") or CLAUDE_MODEL
        settings["HARNESS_CONTEXT_TOKENS"] = CLAUDE_CONTEXT_TOKENS
    else:
        settings["HARNESS_BASE_URL"] = ask_address()
        settings["HARNESS_MODEL"] = ask_value("Model, exactly as your provider writes it: ", needed=True)
    print("Now your API key. You don't see it while you type or paste it.")
    settings["HARNESS_API_KEY"] = ask_value("API key: ", needed=True, hidden=True)
    save_settings(home, settings)
    print(f"Saved in {home / HOME_SETTINGS}. Never share that file, because your key is in it.")


def ask_value(question: str, needed: bool = False, hidden: bool = False) -> str:
    """One setting. It goes on a line of its own in a file, so it can't contain everything."""
    while True:
        value = (read_hidden(question) if hidden else input(question)).strip()
        if not value and needed:
            print("This can't be empty.")
        elif not value.isascii() or not value.isprintable() or any(c in value for c in " \"'"):
            print("This can't contain spaces, quotes or special characters. Try again.")  # It may be the key.
        else:
            return value


def ask_address() -> str:
    while True:
        address = ask_value("Address, such as https://api.example.com/v1: ", needed=True).rstrip("/")
        try:
            parts = urlsplit(address)
            if parts.scheme in ("http", "https") and parts.hostname:
                if parts.scheme == "http" and not is_local(Config(base_url=address)):
                    print("Careful: with http:// others on the network can read your key. Use https:// if you can.")
                return address
        except ValueError:
            pass
        print("It must start with https:// or http://.")


def read_hidden(question: str) -> str:
    if not sys.stdin.isatty():  # Without a real terminal, we can't hide what you type.
        raise EOFError
    return getpass(question)


def describe(config: Config) -> str:
    return f"{config.model} at {config.base_url}"


def saved_choice(home: Path) -> str:
    """Which model settings.env chooses now, or "" if there is no such file."""
    file = home / HOME_SETTINGS
    if not file.exists():
        return ""
    try:
        saved = read_env_file(file)
    except ConfigError:
        return "something that can't be read"
    default = Config()
    address = saved.get("HARNESS_BASE_URL", default.base_url).rstrip("/")
    return describe(Config(base_url=address, model=saved.get("HARNESS_MODEL", default.model)))


def may_replace(home: Path, old: str) -> bool:
    print(printable(f"\nYou already have settings in {home / HOME_SETTINGS}\nThey choose: {old}"))
    if agrees("Replace them? A key in that file is deleted too.", enter=False):
        return True
    print("They stay as they are, and the harness goes on using them.")
    return False


def save_settings(home: Path, settings: dict[str, str]) -> None:
    lines = ["# Made by harness --setup. Never share this file.", *(f"{k}={v}" for k, v in settings.items())]
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Write a new file, then swap it in. It is made with 0o600, so on Mac and Linux there is no moment
    # at which others can read your key.
    temporary = home / f"{HOME_SETTINGS}.tmp"
    temporary.unlink(missing_ok=True)
    try:
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
        os.replace(temporary, home / HOME_SETTINGS)
    finally:
        temporary.unlink(missing_ok=True)


# --- The examples ---


def offer_examples(home: Path) -> None:
    source = examples_folder()
    if source is None:
        print("\nThe examples are missing in this installation, so that step is skipped.")
        return
    new = [files for files in EXAMPLES if not example_target(home, files[-1]).exists()]
    if not new:
        print("\nYou already have skills, hooks and outside tools for all examples, so nothing was added.")
        return
    print(ABOUT_EXAMPLES)
    if not agrees("Add the examples (review skill, two safety hooks, notes server)?", enter=True):
        print("Nothing was added.")
        return
    for files in EXAMPLES:
        if files not in new:
            print(f"  You already have {example_target(home, files[-1])}, so it was left alone.")
            continue
        for name in files:
            copy_example(source, name, home)


def examples_folder() -> Path | None:
    """In the installed package, or else in the project folder if you work on the harness itself."""
    here = Path(__file__).resolve().parent
    for folder in (here / "examples", here.parents[1] / "examples"):
        if all((folder / name).is_file() for files in EXAMPLES for name in files):
            return folder
    return None


def example_target(home: Path, name: str) -> Path:
    """hooks.json and mcp.json go directly in the harness's folder, and the rest keeps its own folder."""
    return home / (Path(name).name if name.endswith(".json") else name)


def copy_example(source: Path, name: str, home: Path) -> None:
    target, data = example_target(home, name), (source / name).read_bytes()
    if name.endswith(".json"):
        content = with_real_paths(json.loads(data), home.as_posix())
        data = (json.dumps(content, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(target, "xb") as file:  # "x" refuses to touch a file that exists.
            file.write(data)
        print(f"  Added {target}")
    except FileExistsError:
        print(f"  {target} already exists, so it was left alone.")


def with_real_paths(value: object, home: str) -> object:
    """Fill in the FULL-PATH-TO of the examples, everywhere in a piece of JSON."""
    if isinstance(value, dict):
        return {name: with_real_paths(item, home) for name, item in value.items()}
    if isinstance(value, list):
        return [with_real_paths(item, home) for item in value]
    if isinstance(value, str):  # Also notes.txt goes directly in the harness's folder.
        return value.replace("FULL-PATH-TO/ai-harness/examples", home).replace("FULL-PATH-TO", home)
    return value
