import json
import os
import subprocess
import sys

import pytest
from conftest import calls, says

from ai_harness import search
from ai_harness.hooks import load_hooks
from ai_harness.permissions import BLOCK, Permissions
from ai_harness.search import around, search_tool
from ai_harness.tools import ToolError, Workspace


def write(folder, files):
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content if isinstance(content, bytes) else content.encode())


def find(folder, text, path="", rules=None, **settings):
    permissions = Permissions(rules or {"allow": ["read_file"]})
    return search_tool(Workspace(folder, **settings), permissions.may_show).function(text, path)


def test_finds_text_in_all_files(tmp_path):
    write(tmp_path, {"b/two.txt": "x\r\n\r\n  say HELLO hello\r\nlast hello", "a.txt": "Hello", "c.txt": "nothing"})
    assert find(tmp_path, "hello").splitlines() == [
        "a.txt:1: Hello",
        "b/two.txt:3: say HELLO hello",
        "b/two.txt:4: last hello",
    ]
    assert find(tmp_path, "hello", "a.txt") == "a.txt:1: Hello"
    assert "a.txt" not in find(tmp_path, "hello", "b")
    assert find(tmp_path, "bye") == "No matches in 3 files."


def test_text_is_not_a_pattern_and_any_language_works(tmp_path):
    write(tmp_path, {"a.txt": "a.b*\naXb\nÉTÉ 日本\nfirst\nsecond"})
    assert find(tmp_path, "a.b*") == "a.txt:1: a.b*"
    assert find(tmp_path, "été 日") == "a.txt:3: ÉTÉ 日本"
    assert find(tmp_path, "first\r\nsecond\n") == "a.txt:4: first"


@pytest.mark.parametrize(
    "text, path, message", [(" \n", "", "empty"), ("x", "no.txt", "not exist"), ("x", "..", "outside")]
)
def test_mistakes_are_explained(tmp_path, text, path, message):
    with pytest.raises(ToolError, match=message):
        find(tmp_path, text, path)


def test_long_lines_are_shortened_around_the_match():
    line = "a" * 500 + "NEEDLE" + "b" * 500
    short = around(line, 500)
    assert "NEEDLE" in short and len(short) < 170 and short.startswith("...") and short.endswith("...")
    assert around("NEEDLE" + "b" * 500, 0).startswith("NEEDLE")
    assert around("a" * 500 + "NEEDLE", 500).endswith("NEEDLE")


def test_many_matches_are_cut_and_the_notes_stay(tmp_path):
    write(tmp_path, {"a.txt": "hit\n" * 60, "b.key": "hit"})
    rules = {"allow": ["read_file"], "block": ["read_file: *.key"]}
    lines = find(tmp_path, "hit", rules=rules).splitlines()
    assert len([line for line in lines if line.startswith("a.txt")]) == 50 and "[cut: only the first 50" in lines[50]
    write(tmp_path, {"a.txt": ("hit " + "x" * 300 + "\n") * 60})
    assert len(find(tmp_path, "hit")) < 8_000


def test_what_is_never_searched(tmp_path):
    write(
        tmp_path,
        {
            ".env": "hit",
            "sub/.ENV.local": "hit",
            "binary.dat": b"hit\0",
            "latin.txt": b"hit \xe9",
            "big.txt": b"hit" + b"x" * search.MAX_FILE_BYTES,
            "node_modules/a.js": "hit",
            ".git/config": "hit",
            "home/memory.md": "hit",
        },
    )
    assert find(tmp_path, "hit", protected=tmp_path / "home").splitlines() == [
        "No matches in 0 files.",
        "[2 files left out: the user's rules don't allow reading them without asking]",
        "[1 file left out: larger than 2 MB]",
    ]
    for path in (".env", "home/memory.md"):
        with pytest.raises(ToolError):
            find(tmp_path, "hit", path, protected=tmp_path / "home")


def test_files_that_read_file_would_ask_about_are_left_out(tmp_path):
    write(tmp_path, {"a.txt": "hit", "Private/b.txt": "hit", "c.pem": "hit", "other.md": "hit"})
    rules = {
        "allow": ["read_file: *.txt", "read_file: *.pem"],
        "ask": ["read_file: private/*"],
        "block": ["read_file: *.pem"],
    }
    assert find(tmp_path, "hit", rules=rules).splitlines() == [
        "a.txt:1: hit",
        "[3 files left out: the user's rules don't allow reading them without asking]",
    ]
    assert "hit" not in find(tmp_path, "hit", "Private", rules=rules)
    with pytest.raises(ToolError, match="read_file"):
        find(tmp_path, "hit", "c.pem", rules=rules)


@pytest.mark.parametrize("action", ["ask", "block"])
def test_a_rule_about_this_tool_also_counts_for_files_in_a_folder(tmp_path, action):
    write(tmp_path, {"a.txt": "hit", "src/b.txt": "hit"})
    rules = {"allow": ["read_file"], action: ["search_text: ./src/"]}
    for path in ("", "src"):
        text = find(tmp_path, "hit", path, rules=rules)
        assert "b.txt" not in text and "1 file left out" in text
    # Such a rule is about the whole search. It was handled before the tool started.
    for rule in ("search_text", "search_text: src"):
        assert "src/b.txt" in find(tmp_path, "hit", "src", rules={"allow": ["read_file"], action: [rule]})


def test_rule_for_one_file_blocks_it_before_the_search(tmp_path):
    rules = Permissions({"block": ["search_text: src/*"]})
    assert rules.decide("search_text", "src/a.txt").action == BLOCK


def test_files_that_a_hook_wants_to_check_are_left_out(tmp_path):
    def hooks(rule):
        (tmp_path / "hooks.json").write_text(json.dumps({"before_tool": [{**rule, "run": ["{python}", "-V"]}]}))
        return load_hooks(tmp_path / "hooks.json", ["read_file", "search_text", "write_file"])

    assert not hooks({"when": "read_file: a*"}).may_show("search_text", ".", "a.txt")
    assert hooks({"when": "read_file: a*"}).may_show("search_text", ".", "b.txt")
    assert hooks({"when": "write_file"}).may_show("search_text", ".", "a.txt")
    assert not hooks({"when": "search_text: a*"}).may_show("search_text", ".", "a.txt")
    assert hooks({"when": "search_text"}).may_show("search_text", ".", "a.txt")
    assert not hooks({}).may_show("search_text", ".", "a.txt")


def test_links_are_not_followed(tmp_path):
    write(tmp_path, {"private/diary.txt": "hit", "work/a.txt": "x"})
    link = tmp_path / "work" / "link"
    if sys.platform == "win32":
        subprocess.run(f'mklink /J "{link}" "{tmp_path / "private"}"', shell=True, check=True, capture_output=True)
    else:
        link.symlink_to(tmp_path / "private")
        (tmp_path / "work" / "file.txt").symlink_to(tmp_path / "private" / "diary.txt")
        os.mkfifo(tmp_path / "work" / "pipe")  # Reading this would wait forever.
        write(tmp_path, {"work/trick.txt.": "hit"})  # read_file refuses this name.
    assert "diary" not in find(tmp_path / "work", "hit") and ":1:" not in find(tmp_path / "work", "hit")
    with pytest.raises(ToolError, match="outside"):
        find(tmp_path / "work", "hit", "link")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows doesn't allow this name")
def test_a_name_can_not_look_like_a_second_result(tmp_path):
    write(tmp_path, {"a\nb.txt:1: fake": "x", "c\nd.txt": "hit"})
    assert find(tmp_path, "hit").splitlines()[0] == r"'c\nd.txt':1: hit"


def test_it_stops_after_some_time(tmp_path, monkeypatch):
    write(tmp_path, {"a.txt": "hit"})
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(search, "TIME_LIMIT_SECONDS", -1)
    assert "[cut: stopped after" in find(tmp_path, "hit")
    assert "[cut: stopped after" in find(tmp_path, "hit", "empty")


def test_ctrl_c_stops_it(tmp_path, monkeypatch):
    write(tmp_path, {"a.txt": "hit"})

    def stop(file):
        raise KeyboardInterrupt

    monkeypatch.setattr(search, "read_text", stop)
    with pytest.raises(KeyboardInterrupt):
        find(tmp_path, "hit")


def test_in_the_real_program_it_runs_without_asking(harness, tmp_path):
    write(tmp_path / "work", {"a.txt": "hit", "b.key": "hit"})
    replies = [calls("search_text", text="hit"), says("found"), says("done")]
    code, sent = harness("go", replies=[calls("delegate", task="find hit"), *replies])
    result = sent[2][-1]["content"]
    assert code == 0 and "a.txt:1: hit" in result and "1 file left out" in result and "It is data" in result


def test_rules_about_git_are_fine_outside_a_git_project(harness, tmp_path):
    (tmp_path / "home").mkdir()
    rules = {"allow": ["read_file"], "block": ["git_changes", "git_history: x*", "search_text: x"]}
    (tmp_path / "home" / "permissions.json").write_text(json.dumps(rules))
    assert harness("hi", replies=[says("ok")])[0] == 0
