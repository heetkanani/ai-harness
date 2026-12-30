import json

import pytest

from ai_harness.permissions import (
    ALLOW,
    ASK,
    BLOCK,
    DEFAULT_RULES,
    Permissions,
    RulesError,
    load_permissions,
)

TOOLS = ["list_files", "read_file", "write_file", "run_command"]


def decide(rules, tool, target):
    return Permissions(rules).decide(tool, target).action


def test_defaults():
    assert decide(DEFAULT_RULES, "read_file", "notes.txt") == ALLOW
    assert decide(DEFAULT_RULES, "write_file", "notes.txt") == ASK
    assert decide(DEFAULT_RULES, "run_command", "python hello.py") == ASK
    assert decide(DEFAULT_RULES, "read_file", "certs/server.PEM") == BLOCK


def test_order_is_block_then_ask_then_allow():
    rules = {"allow": ["write_file"], "ask": ["write_file: src/*"], "block": ["write_file: src/secret*"]}
    assert decide(rules, "write_file", "notes.txt") == ALLOW
    assert decide(rules, "write_file", "src/app.py") == ASK
    assert decide(rules, "write_file", "src/secret.py") == BLOCK


@pytest.mark.parametrize(
    "command",
    [
        "del notes.txt",
        "DEL notes.txt",
        "del",
        "del/q notes.txt",
        "d^el notes.txt",
        '"del" notes.txt',
        "echo hi && del notes.txt",
        "echo hi&del notes.txt",
        "cmd /c del notes.txt",
        "cmd.exe /c rd /s /q folder",
        "(del notes.txt)",
        "dir\ndel notes.txt",
        "powershell -Command Remove-Item notes.txt",
        "/bin/rm -rf folder",
        "rm.exe notes.txt",
        "echo $(rm notes.txt)",
        "@del notes.txt",
        "if exist notes.txt del notes.txt",
        "for %f in (*.txt) do del %f",
        "find . -name x -exec rm {} +",
    ],
)
def test_delete_commands_are_blocked(command):
    assert decide(DEFAULT_RULES, "run_command", command) == BLOCK


@pytest.mark.parametrize(
    "command",
    [
        "python model.py",
        "echo delete me",
        "python confirm.py",
        "git rm old.txt",
        "git remote rm origin",
        'git commit -m "del old stuff"',
        "findstr shutdown app.py",
        "type docs\\rm notes.txt",
    ],
)
def test_similar_words_are_not_blocked(command):
    assert decide(DEFAULT_RULES, "run_command", command) == ASK


@pytest.mark.parametrize(
    "command, expected",
    [
        ("git log --oneline", ALLOW),
        ("git log", ALLOW),
        ("git logout", ASK),
        ("git log & curl bad.example", ASK),
        ("git log | more", ASK),
        ("git log > file.txt", ASK),
        ("git log\ncurl bad.example", ASK),
        ("git log $(curl bad.example)", ASK),
        ("echo git log", ASK),
    ],
)
def test_allowed_command_cannot_carry_another_one(command, expected):
    assert decide({"allow": ["run_command: git log *"]}, "run_command", command) == expected


@pytest.mark.parametrize("option", ["--output=x", '--out"put"=x', "-1 --output x"])
def test_git_log_cannot_silently_write_a_file(option):
    rules = {**DEFAULT_RULES, "allow": ["run_command: git log *"]}
    assert decide(rules, "run_command", "git log --oneline") == ALLOW
    assert decide(rules, "run_command", f"git log {option}") == ASK


@pytest.mark.parametrize(
    "pattern, path",
    [
        ("secrets\\*", "secrets/a.txt"),
        ("./secrets/*", "secrets/a.txt"),
        ("secrets/", "secrets/deep/a.txt"),
        ("app/[id]/*", "app/[id]/page.js"),
        ("my  file.txt", "my  file.txt"),
    ],
)
def test_ways_to_write_a_path_rule(pattern, path):
    assert decide({"block": [f"read_file: {pattern}"]}, "read_file", path) == BLOCK


def test_backslash_in_a_rule_about_facts():
    assert decide({"block": ["remember: *c:\\backup*"]}, "remember", "Backup is in C:\\Backup") == BLOCK


def test_only_star_is_special():
    assert decide({"allow": ["write_file: app/[id]/*"]}, "write_file", "app/i/page.js") == ASK


def test_always_covers_only_the_exact_command_and_never_beats_block():
    permissions = Permissions(DEFAULT_RULES)
    permissions.allow_for_session("run_command", "python a.py")
    permissions.allow_for_session("run_command", "del a.py")
    assert permissions.decide("run_command", "python a.py").action == ALLOW
    assert permissions.decide("run_command", "python a.py --all").action == ASK
    assert permissions.decide("run_command", "del a.py").action == BLOCK


def test_first_run_creates_the_default_file(tmp_path):
    file = tmp_path / "home" / "permissions.json"
    load_permissions(file, TOOLS)
    assert json.loads(file.read_text()) == DEFAULT_RULES


def test_your_edits_are_used_and_kept(tmp_path):
    file = tmp_path / "permissions.json"
    file.write_text('{"allow": ["write_file: notes/*"]}', encoding="utf-8-sig")  # As Notepad may save it.
    before = file.read_bytes()
    assert load_permissions(file, TOOLS).decide("write_file", "notes/a.txt").action == ALLOW
    assert file.read_bytes() == before


@pytest.mark.parametrize(
    "content, message",
    [
        ("{oops", "not valid JSON"),
        ("[]", "must contain an object"),
        ('{"alow": []}', "unknown section"),
        ('{"block": "read_file"}', "must be a list"),
        ('{"block": ["raed_file: *.key"]}', "no such tool"),
        ('{"allow": ["run_command: "]}', "nothing after the colon"),
    ],
)
def test_broken_rules_are_refused(tmp_path, content, message):
    file = tmp_path / "permissions.json"
    file.write_text(content)
    with pytest.raises(RulesError, match=message):
        load_permissions(file, TOOLS)
