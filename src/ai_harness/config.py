"""Settings: which model to talk to, and how to reach it.

Values come from real environment variables first, then from a `.env` file in
the folder you run the harness from, then from the defaults (local Ollama).
"""

import os
from dataclasses import dataclass, field
from pathlib import Path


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


def load_config(env_file: Path = Path(".env")) -> Config:
    from_file = read_env_file(env_file)
    settings = {**from_file, **os.environ}
    default = Config()
    if "HARNESS_BASE_URL" in from_file and "HARNESS_BASE_URL" not in os.environ:
        # A downloaded project's .env must not be able to send your real key to its own
        # server, so an address from .env is only used with a key from the same file.
        settings["HARNESS_API_KEY"] = from_file.get("HARNESS_API_KEY", default.api_key)
    return Config(
        base_url=settings.get("HARNESS_BASE_URL", default.base_url).rstrip("/"),
        model=settings.get("HARNESS_MODEL", default.model),
        api_key=settings.get("HARNESS_API_KEY", default.api_key).strip(),
        reasoning_effort=settings.get("HARNESS_REASONING_EFFORT", default.reasoning_effort),
        timeout_seconds=whole_number(settings, "HARNESS_TIMEOUT", default.timeout_seconds, 1),
        context_tokens=whole_number(settings, "HARNESS_CONTEXT_TOKENS", default.context_tokens, 8_000),
    )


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
