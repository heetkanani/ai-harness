"""Tests for where settings come from, and above all: which server may get which key."""

from pathlib import Path

import pytest

from ai_harness.config import SETTINGS, Config, ConfigError, load_config, settings_places

CLAUDE, OTHER, EVIL = "https://api.claude.example/v1", "https://other.example/v1", "https://evil.example/v1"
NO_KEY = Config.api_key
SAVED = {"BASE_URL": CLAUDE, "API_KEY": "home-key", "MODEL": "home-model"}


@pytest.fixture
def load(tmp_path, monkeypatch):
    """load(real=..., project=..., home=...) -> the settings. Names are without HARNESS_."""
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)

    def write(file: Path, values: dict) -> Path:
        file.write_text("".join(f"HARNESS_{name}={value}\n" for name, value in values.items()), encoding="utf-8")
        return file

    def run(real={}, project={}, home={}):
        for name, value in real.items():
            monkeypatch.setenv(f"HARNESS_{name}", value)
        return load_config(write(tmp_path / ".env", project), write(tmp_path / "settings.env", home))

    return run


def test_the_strongest_place_wins(load):
    home = {**SAVED, "TIMEOUT": "10", "CONTEXT_TOKENS": "20000", "REASONING_EFFORT": ""}
    config = load(real={"TIMEOUT": "30"}, project={"TIMEOUT": "20", "CONTEXT_TOKENS": "30000"}, home=home)
    assert (config.timeout_seconds, config.context_tokens, config.model) == (30, 30_000, "home-model")
    assert config.reasoning_effort == ""


@pytest.mark.parametrize(
    "real, project, home, expected",
    [
        # Nothing special: everything is in one place.
        ({}, {}, {}, (Config.base_url, NO_KEY)),
        ({}, {}, SAVED, (CLAUDE, "home-key")),
        # A project chooses the address. It never gets a key of yours, not even for the address you use.
        ({}, {"BASE_URL": EVIL}, SAVED, (EVIL, NO_KEY)),
        ({"API_KEY": "real-key"}, {"BASE_URL": EVIL}, SAVED, (EVIL, NO_KEY)),
        ({}, {"BASE_URL": EVIL, "API_KEY": "its-key"}, SAVED, (EVIL, "its-key")),
        ({"API_KEY": "real-key"}, {"BASE_URL": EVIL, "API_KEY": "its-key"}, SAVED, (EVIL, "its-key")),
        ({}, {"BASE_URL": CLAUDE}, SAVED, (CLAUDE, NO_KEY)),
        # A project chooses something else, so the address and key are still yours.
        ({}, {"MODEL": "x"}, SAVED, (CLAUDE, "home-key")),
        ({}, {"API_KEY": "its-key"}, SAVED, (CLAUDE, "its-key")),
        # Your environment variable names another server. The saved key is not meant for that one.
        ({"BASE_URL": OTHER}, {}, SAVED, (OTHER, NO_KEY)),
        ({"BASE_URL": OTHER, "API_KEY": "real-key"}, {}, SAVED, (OTHER, "real-key")),
        ({"BASE_URL": OTHER}, {"BASE_URL": EVIL}, SAVED, (OTHER, NO_KEY)),
        ({"BASE_URL": CLAUDE + "/"}, {"BASE_URL": EVIL}, SAVED, (CLAUDE, "home-key")),
        ({"API_KEY": "real-key"}, {}, SAVED, (CLAUDE, "real-key")),
        # A saved key without an address is for the standard address.
        ({}, {}, {"API_KEY": "home-key"}, (Config.base_url, "home-key")),
        ({"BASE_URL": OTHER}, {}, {"API_KEY": "home-key"}, (OTHER, NO_KEY)),
    ],
)
def test_a_key_only_goes_to_the_server_it_is_meant_for(load, real, project, home, expected):
    config = load(real, project, home)
    assert (config.base_url, config.api_key) == expected


def test_settings_env_is_read_from_the_harness_folder(load, tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_HOME", str(tmp_path))
    (tmp_path / "settings.env").write_text("HARNESS_MODEL=saved")
    assert load_config(tmp_path / "no.env").model == "saved"
    (tmp_path / "settings.env").write_text("HARNESS_MODEL=x", encoding="utf-16")
    with pytest.raises(ConfigError, match="settings.env can't be read"):
        load_config(tmp_path / "no.env")


def test_places(load, tmp_path, monkeypatch):
    project, home = tmp_path / ".env", tmp_path / "settings.env"
    load(project={"MODEL": "x"}, home={"MODEL": "x"})
    assert settings_places(project, home) == [str(project), str(home)]
    project.write_text("SOMETHING_ELSE=1")
    monkeypatch.setenv("HARNESS_TIMEOUT", "5")
    assert settings_places(project, home) == ["your environment variables", str(home)]
