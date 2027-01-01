"""Changing a part of a file, and reading long files in parts."""

import json

import pytest

from ai_harness.agent import OUTSIDE_TEXT
from conftest import calls, says

LONG = "\n".join(f"line {number} {'x' * 40}" for number in range(1, 1001))


def results(sent):
    return [m["content"] for m in sent[-1] if m["role"] == "tool"]


def rules(harness, **rules):
    home = harness.sessions.parent
    home.mkdir(exist_ok=True)
    (home / "permissions.json").write_text(json.dumps(rules))


def edit(old, new, path="a.py"):
    return calls("edit_file", path=path, old_text=old, new_text=new)


def test_only_the_asked_part_of_a_long_file_changes(harness, capsys):
    (harness.work / "a.py").write_bytes(LONG.encode())
    harness("go", typed=["y"], replies=[edit("line 900 x", "line nine hundred x"), says("ok")])
    assert (harness.work / "a.py").read_bytes() == LONG.replace("line 900 ", "line nine hundred ").encode()
    shown = capsys.readouterr().out
    assert "-line 900 x" in shown and "+line nine hundred x" in shown and "line 500 " not in shown


@pytest.mark.parametrize("typed", [["n"], []])
def test_nothing_changes_without_a_yes(harness, typed):
    (harness.work / "a.py").write_text("one")
    harness("go", typed=typed, replies=[edit("one", "two")])
    assert (harness.work / "a.py").read_text() == "one"


@pytest.mark.parametrize(
    "old, new, expected",
    [
        ("b = 2", "c", "2 times"),
        ("a = 1\n  b = 2", "c", "closest part of the file is:\na = 1\nb = 2"),
        ("nothing like it", "c", "Read the file again"),
        ("", "c", "empty"),
        ("a = 1", "a = 1", "nothing would change"),
    ],
)
def test_an_unclear_edit_is_refused_before_you_are_asked(harness, capsys, old, new, expected):
    (harness.work / "a.py").write_text("a = 1\nb = 2\nb = 2\n")
    _, sent = harness("go", replies=[edit(old, new), says("ok")])
    assert expected in results(sent)[0]
    assert "Allow this" not in capsys.readouterr().out
    assert (harness.work / "a.py").read_text() == "a = 1\nb = 2\nb = 2\n"


@pytest.mark.parametrize(
    "path, content, told", [("new.txt", None, "does not exist"), ("a.bin", b"\xff\xfe\x00", "not UTF-8 text")]
)
def test_only_existing_text_files_can_be_edited(harness, path, content, told):
    if content:
        (harness.work / path).write_bytes(content)
    _, sent = harness("go", replies=[edit("a", "b", path), says("ok")])
    assert told in results(sent)[0]


def test_line_endings_of_every_line_are_kept(harness):
    (harness.work / "a.py").write_bytes(b"one\r\ntwo\r\nthree\nfour\r\n")
    harness("go", typed=["y"], replies=[edit("one\ntwo", "1\n2\n2b"), says("ok")])
    assert (harness.work / "a.py").read_bytes() == b"1\r\n2\r\n2b\r\nthree\nfour\r\n"


def test_rules_and_always_for_write_file_count_for_edits(harness, capsys):
    (harness.work / "a.py").write_text("one")
    rules(harness, block=["write_file: a.py"], allow=["read_file"])
    _, sent = harness("go", typed=["y"], replies=[edit("one", "two"), says("ok")])
    assert "Blocked" in results(sent)[0] and (harness.work / "a.py").read_text() == "one"

    rules(harness, allow=["read_file"])
    write = calls("write_file", path="a.py", content="two")
    harness("go", typed=["a"], replies=[write, edit("two", "three"), says("ok")])
    assert (harness.work / "a.py").read_text() == "three"
    assert capsys.readouterr().out.count("Allow this") == 1


def test_a_rule_about_edit_file_is_refused_because_it_would_do_nothing(harness, capsys):
    rules(harness, block=["edit_file: a.py"])
    assert harness("go")[0] == 2
    assert "no such tool" in capsys.readouterr().err


def test_edit_does_not_show_a_file_that_may_not_be_read(harness):
    (harness.work / "a.pem").write_text("SECRET key 1")
    _, sent = harness("go", replies=[edit("SECRET key 2", "x", "a.pem"), says("ok")])
    assert "key 1" not in results(sent)[0]


def test_hooks_for_write_file_see_the_whole_new_text(harness, tmp_path):
    (harness.work / "a.py").write_bytes(b"start\none\nend")
    hook = tmp_path / "hook.py"
    hook.write_text("import json, sys\nd = json.load(sys.stdin)\nprint(d['tool'], repr(d['arguments']['content']))\nsys.exit(1)")
    home = harness.sessions.parent
    home.mkdir()
    run = ["{python}", str(hook)]
    (home / "hooks.json").write_text(json.dumps({"before_tool": [{"when": "write_file: *.py", "run": run}]}))
    _, sent = harness("go", replies=[edit("one", "two"), says("ok")])
    assert r"write_file 'start\ntwo\nend'" in results(sent)[0]
    assert "one" in (harness.work / "a.py").read_text()


def test_your_own_change_while_you_are_asked_is_not_lost(harness, monkeypatch):
    file = harness.work / "a.py"
    file.write_text("one\nrest")

    def save_in_the_editor(*_):
        file.write_text("one\nmy own work")
        return "yes"

    monkeypatch.setattr("ai_harness.screen.Screen.approve", save_in_the_editor)
    _, sent = harness("go", replies=[edit("one", "two"), says("ok")])
    assert "in the meantime" in results(sent)[0] and file.read_text() == "one\nmy own work"


def test_an_edit_can_be_undone(harness):
    (harness.work / "a.py").write_text("one")
    harness(typed=["go", "y", "/undo", "y"], replies=[edit("one", "two"), says("ok")])
    assert (harness.work / "a.py").read_text() == "one"


def test_a_long_file_is_never_written_again_as_a_whole(harness):
    (harness.work / "a.py").write_text(LONG)
    _, sent = harness("go", replies=[calls("write_file", path="a.py", content="short"), says("ok")])
    assert "Use edit_file" in results(sent)[0] and (harness.work / "a.py").read_text() == LONG


def test_a_long_file_can_be_read_part_by_part(harness):
    (harness.work / "a.py").write_text(LONG)
    seen, start = [], 1
    while start:
        arguments = {"start_line": start} if start > 1 else {}  # A number, as a model may write it.
        _, sent = harness("go", replies=[calls("read_file", path="a.py", **arguments), says("ok")])
        text, _, note = results(sent)[0].partition(f"\n\n{OUTSIDE_TEXT}")
        seen += text.split("\n")
        start = int(note.split('start_line "')[1].split('"')[0]) if "start_line" in note else None
    assert "\n".join(seen) == LONG


@pytest.mark.parametrize("line", ["0", "99", "x", "-1"])
def test_a_wrong_start_line_is_explained(harness, line):
    (harness.work / "a.py").write_text("one")
    _, sent = harness("go", replies=[calls("read_file", path="a.py", start_line=line), says("ok")])
    assert "from 1 to 1" in results(sent)[0]


@pytest.mark.parametrize("before", ["old", None])
def test_write_file_does_not_replace_what_you_saved_while_you_are_asked(harness, monkeypatch, before):
    file = harness.work / "a.txt"
    if before:
        file.write_text(before)

    def save_in_the_editor(*_):
        file.write_text("my own work")
        return "yes"

    monkeypatch.setattr("ai_harness.screen.Screen.approve", save_in_the_editor)
    _, sent = harness("go", replies=[calls("write_file", path="a.txt", content="new"), says("ok")])
    assert "in the meantime" in results(sent)[0] and file.read_text() == "my own work"


def test_a_file_in_another_encoding_is_never_replaced(harness, capsys):
    data = "caf\u00e9\n".encode("cp1252") * 3000
    (harness.work / "a.txt").write_bytes(data)
    replies = [calls("write_file", path="a.txt", content="new"), edit("caf", "x", path="a.txt"), says("ok")]
    _, sent = harness("go", typed=["y", "y"], replies=replies)
    assert all("not UTF-8 text" in result for result in results(sent))
    assert (harness.work / "a.txt").read_bytes() == data and "Allow this" not in capsys.readouterr().out
