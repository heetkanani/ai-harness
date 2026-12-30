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


def read_env_file(path: Path) -> dict[str, str]:
    values = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
    return values


def load_config(env_file: Path = Path(".env")) -> Config:
    settings = {**read_env_file(env_file), **os.environ}
    default = Config()
    return Config(
        base_url=settings.get("HARNESS_BASE_URL", default.base_url).rstrip("/"),
        model=settings.get("HARNESS_MODEL", default.model),
        api_key=settings.get("HARNESS_API_KEY", default.api_key),
        reasoning_effort=settings.get("HARNESS_REASONING_EFFORT", default.reasoning_effort),
        timeout_seconds=int(settings.get("HARNESS_TIMEOUT", default.timeout_seconds)),
    )
