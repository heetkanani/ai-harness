"""Settings: which model to talk to, and how to reach it.

Values come from real environment variables first, then from a `.env` file in
the folder you run the harness from, then from `settings.env` in the harness's own
folder (`harness --setup` makes it), then from the defaults (local Ollama).

The API key is special, because it must never reach a server it isn't meant for. See choose_key.
"""

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

HOME_SETTINGS = "settings.env"  # In the harness's own folder, so it counts in every project.
NO_FILE = Path(__file__).parent / "no.env"  # Doesn't exist, so there is nothing to read.
TRUSTED = "trusted.json"  # The .env files of projects that you said yes to.
SETTINGS = tuple(
    f"HARNESS_{name}" for name in ("BASE_URL", "MODEL", "API_KEY", "REASONING_EFFORT", "TIMEOUT", "CONTEXT_TOKENS")
)


@dataclass
class Config:
    base_url: str = "http://localhost:11434/v1"
    model: str = "ai-harness"
    api_key: str = field(default="ollama", repr=False)  # Ollama ignores the key.
    reasoning_effort: str = "none"  # "none" turns slow "thinking" off. Empty = don't send it.
    timeout_seconds: int = 600  # Local models on a CPU can be slow.
    context_tokens: int = 16_384  # How much the model can read at once. Same as num_ctx in Modelfile.


def home_folder() -> Path:
    """Where the harness keeps its own files, such as your permission rules.

    Read only from a real environment variable, never from `.env`: a downloaded
    project could contain a `.env` that points to weaker rules.
    """
    return Path(os.environ.get("HARNESS_HOME") or Path.home() / ".ai-harness").resolve()


def read_env_file(path: Path) -> dict[str, str]:
    values = {}
    if path.is_file():
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:  # PowerShell's ">" doesn't save UTF-8.
            raise ConfigError(f"{path.absolute()} can't be read. Save it as UTF-8 text. ({error})")
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
    return values


def load_config(env_file: Path = Path(".env"), home_file: Path | None = None) -> Config:
    """`env_file` may belong to a project you don't trust. `home_file` is your own, and normally settings.env."""
    project, own = read_env_file(env_file), read_env_file(home_file or home_folder() / HOME_SETTINGS)
    settings = {**own, **project, **os.environ}
    default = Config()
    return Config(
        base_url=settings.get("HARNESS_BASE_URL", default.base_url).rstrip("/"),
        model=settings.get("HARNESS_MODEL", default.model),
        api_key=choose_key(project, own).strip(),
        reasoning_effort=settings.get("HARNESS_REASONING_EFFORT", default.reasoning_effort),
        timeout_seconds=whole_number(settings, "HARNESS_TIMEOUT", default.timeout_seconds, 1),
        context_tokens=whole_number(settings, "HARNESS_CONTEXT_TOKENS", default.context_tokens, 8_000),
    )


def choose_key(project: dict[str, str], own: dict[str, str]) -> str:
    """The API key that may be used with the address that is used."""
    address, key, default = "HARNESS_BASE_URL", "HARNESS_API_KEY", Config()
    if address in project and address not in os.environ:
        # A downloaded project's .env must not be able to send your real key to its own
        # server, so an address from .env is only used with a key from the same file.
        return project.get(key, default.api_key)
    for place in (os.environ, project):
        if key in place:
            return place[key]
    # The key in settings.env was saved for the address in that file. If an environment variable
    # names another server, such as a different provider, that server must not get it.
    meant_for = own.get(address, default.base_url).rstrip("/")
    used = os.environ.get(address, meant_for).rstrip("/")
    return own.get(key, default.api_key) if used == meant_for else default.api_key


def project_settings(env_file: Path = Path(".env")) -> dict[str, str]:
    """What the folder you are in wants to change. In a downloaded project, someone else may have written that."""
    return {name: value for name, value in read_env_file(env_file).items() if name in SETTINGS}


def settings_places(env_file: Path, home_file: Path) -> list[str]:
    """Where you have settings, for the setup check. The first one wins."""
    places = {
        "your environment variables": os.environ,
        str(env_file): read_env_file(env_file),
        str(home_file): read_env_file(home_file),
    }
    return [name for name, values in places.items() if any(setting in values for setting in SETTINGS)]


def is_trusted(settings: dict[str, str], env_file: Path, home: Path) -> bool:
    """Did you say yes before to exactly these settings in this folder?"""
    return trusted(home).get(str(env_file.resolve())) == fingerprint(settings)


def trusted_file(env_file: Path, home: Path) -> Path:
    """For a check or an eval, where nobody is asked: a project's .env only counts if you said yes to it before."""
    wanted = project_settings(env_file)
    return env_file if not wanted or is_trusted(wanted, env_file, home) else NO_FILE


def trust(settings: dict[str, str], env_file: Path, home: Path) -> None:
    known = {**trusted(home), str(env_file.resolve()): fingerprint(settings)}
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    (home / TRUSTED).write_text(json.dumps(known, indent=2), encoding="utf-8")


def trusted(home: Path) -> dict[str, str]:
    try:
        known = json.loads((home / TRUSTED).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}  # Then you are simply asked again.
    return known if isinstance(known, dict) else {}


def fingerprint(settings: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


class ConfigError(Exception):
    """A setting has a value that can't be used."""


def whole_number(settings: dict[str, str], name: str, default: int, smallest: int) -> int:
    value = settings.get(name, default)
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < smallest:
        raise ConfigError(f"{name} must be a whole number of at least {smallest}, not '{value}'.")
    return number
