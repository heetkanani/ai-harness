"""Tests for what others install. A mistake here breaks nothing on our own computer, so nobody would notice."""

import re
import sys
from importlib import metadata
from pathlib import Path

import pytest

from ai_harness import cli, mcp

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib  # The same code. Comes with pytest on Python 3.10.

ROOT = Path(__file__).parent.parent
SETTINGS = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
NAME, VERSION = SETTINGS["project"]["name"], SETTINGS["project"]["version"]


def links(text):
    """Every address in a Markdown text: [a](here), [a]: here, and src="here" or href="here"."""
    return re.findall(r'(?:\]\(|^\[[^\]]+\]: *|\b(?:src|href)=["\'])([^)\s"\']+)', text, re.MULTILINE)


def pypi_page():
    """README.md after the changes that pyproject.toml asks for, as on PyPI."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for change in SETTINGS["tool"]["hatch"]["metadata"]["hooks"]["fancy-pypi-readme"]["substitutions"]:
        text = re.sub(change["pattern"], change["replacement"], text)
    return text.replace("$HFPR_VERSION", VERSION)


def test_the_version_is_the_same_everywhere():
    newest = re.search(r"^## (\S+) \((.+)\)$", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.MULTILINE)
    assert newest and newest[1] == VERSION, "CHANGELOG.md must start with this version"
    assert newest[2] == "not released yet" or re.fullmatch(r"\d{4}-\d\d-\d\d", newest[2])
    locked = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    assert [p["version"] for p in locked if p["name"] == NAME] == [VERSION], "Run: uv lock"
    assert mcp.CLIENT["version"] == VERSION


def test_harness_version(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["harness", "--version", "-w", "no-such-folder"])
    assert cli.main() == 0
    assert capsys.readouterr().out == f"{NAME} {VERSION}\n"


def test_every_command_exists():
    """Also `learn-ai-harness`, because `uvx learn-ai-harness` starts the command with that name."""
    ours = {c.name: c for c in metadata.entry_points(group="console_scripts") if c.value.startswith("ai_harness.")}
    assert set(ours) == {"harness", "harness-eval", NAME}
    assert all(callable(command.load()) for command in ours.values())


def test_links_work_on_the_pypi_page():
    found = links(pypi_page())
    assert len(found) > 20
    assert [link for link in found if not link.startswith("https://")] == []


def test_links_in_the_readme_lead_to_a_file():
    files = [link.split("#")[0] for link in links((ROOT / "README.md").read_text(encoding="utf-8"))]
    assert [file for file in files if file and "://" not in file and not (ROOT / file).exists()] == []


@pytest.mark.parametrize("text, wanted", [
    ("[a](docs/x.md#b)", f"[a](https://github.com/heetkanani/ai-harness/blob/v{VERSION}/docs/x.md#b)"),
    ("[a](#b)", f"[a](https://github.com/heetkanani/ai-harness/blob/v{VERSION}/README.md#b)"),
    ("![a](docs/x.png)", f"![a](https://raw.githubusercontent.com/heetkanani/ai-harness/v{VERSION}/docs/x.png)"),
    ("[![a](https://a.b/c.svg)](https://a.b)", "[![a](https://a.b/c.svg)](https://a.b)"),
])  # fmt: skip
def test_how_a_link_changes(text, wanted, monkeypatch):
    monkeypatch.setattr(Path, "read_text", lambda *_, **__: text)
    assert pypi_page() == wanted
