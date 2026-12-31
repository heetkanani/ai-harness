"""Tests for taking back file changes."""

import os
from pathlib import Path

import pytest
from conftest import calls, says

from ai_harness import undo
from ai_harness.tools import ToolError, Workspace
from ai_harness.undo import Changes


@pytest.fixture
def work(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    changes = Changes(tmp_path / "undo" / "s1", root)
    workspace = Workspace(root, before_write=changes.before_write, after_write=changes.after_write)
    workspace.changes = changes
    return workspace


def test_puts_back_the_exact_bytes(work):
    (work.root / "a.txt").write_bytes(b"old\r\n\xff")
    work.changes.start_request()
    work.write_file("a.txt", "one")
    work.write_file("a.txt", "two")  # Only what you had before the request counts.
    assert [work.changes.changed_since(c) for c in work.changes.last()] == [False]
    assert work.changes.undo() == ["Put back: a.txt"]
    assert (work.root / "a.txt").read_bytes() == b"old\r\n\xff"
    assert work.changes.undo() == []


def test_deletes_new_files_and_only_empty_new_folders(work):
    work.write_file("x/y/new.txt", "hi")
    work.write_file("x/other.txt", "hi")
    (work.root / "x" / "mine.txt").write_text("keep")
    assert len(work.changes.undo()) == 2
    assert [p.name for p in (work.root / "x").iterdir()] == ["mine.txt"]


def test_goes_further_back_each_time_and_after_a_restart(work):
    for text in ("one", "two", "three"):
        work.changes.start_request()
        work.write_file("a.txt", text)
    again = Changes(work.changes.folder, work.root)
    seen = []
    while again.last():
        again.undo()
        seen.append((work.root / "a.txt").read_text() if (work.root / "a.txt").exists() else None)
    assert seen == ["two", "one", None]


def test_notices_a_later_change(work):
    work.write_file("a.txt", "agent")
    (work.root / "a.txt").write_text("you")
    assert work.changes.changed_since(work.changes.last()[0])
    (work.root / "a.txt").unlink()  # New file, already gone: undoing changes nothing.
    assert not work.changes.changed_since(work.changes.last()[0])


def test_no_copy_means_no_change(work, monkeypatch):
    (work.root / "a.txt").write_text("old")

    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr(undo.shutil, "copyfile", full)
    with pytest.raises(ToolError, match="not changed"):
        work.write_file("a.txt", "new")
    assert (work.root / "a.txt").read_text() == "old"


def test_a_line_cut_by_a_crash_is_skipped(work):
    work.write_file("a.txt", "x")
    with open(work.changes.folder / "1" / "changes.jsonl", "a") as notes:
        notes.write('{"file": "b.t')
    assert [change.file for change in work.changes.last()] == ["a.txt"]


def test_a_link_is_not_followed(work, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.txt").write_text("precious")
    work.write_file("d/a.txt", "x")
    os.rename(work.root / "d", work.root / "old")
    try:
        os.symlink(outside, work.root / "d", target_is_directory=True)
    except OSError:
        pytest.skip("Windows only allows links in developer mode")
    assert "NOT undone" in work.changes.undo()[0]
    assert (outside / "a.txt").read_text() == "precious"
    assert work.changes.last()  # You can try again.


def test_old_conversations_are_cleaned_up(tmp_path, monkeypatch):
    monkeypatch.setattr(undo, "MAX_CONVERSATIONS", 2)
    for number in range(4):
        changes = Changes(tmp_path / "undo" / f"s{number}", tmp_path)
        changes.before_write(tmp_path / "a.txt")
        os.utime(changes.folder, (number, number))
    assert sorted(p.name for p in (tmp_path / "undo").iterdir()) == ["s2", "s3"]


def write(text, path="a.txt"):
    return calls("write_file", path=path, content=text)


def test_undo_in_the_chat_and_the_model_is_told(harness, capsys):
    (harness.work / "a.txt").write_text("old")
    typed = ["go", "y", "/undo", "y", "what now?", "/undo", "/exit"]
    _, sent = harness(typed=typed, replies=[write("new"), says("done"), says("ok")])
    shown = capsys.readouterr().out
    assert (harness.work / "a.txt").read_text() == "old"
    assert "a.txt" in shown and "Put back: a.txt" in shown and "Nothing to undo" in shown
    assert any("undid" in str(m) and "a.txt" in str(m) for m in sent[-1])


def test_undo_works_after_continue_and_warns_about_later_changes(harness, capsys):
    harness("go", typed=["y"], replies=[write("new"), says("done")])
    (harness.work / "a.txt").write_text("mine")
    harness("--continue", typed=["/undo", "", "/exit"])
    assert "CHANGED AFTER" in capsys.readouterr().out
    assert (harness.work / "a.txt").read_text() == "mine"  # Enter means no.


def test_undo_covers_helpers_and_new_starts_clean(harness, capsys):
    replies = [calls("delegate", task="t"), write("x"), says("report"), says("ok")]
    harness(typed=["go", "y", "/undo", "y", "/new", "/undo", "/exit"], replies=replies)
    assert not (harness.work / "a.txt").exists()
    assert "Nothing to undo" in capsys.readouterr().out


def test_a_failed_write_does_not_hide_earlier_changes(work):
    work.write_file("a.txt", "agent")
    (work.root / "src").mkdir()
    work.changes.start_request()
    with pytest.raises(ToolError, match="is a folder"):
        work.write_file("src", "x")
    work.changes.start_request()
    with pytest.raises(ToolError, match="no copy"):
        work.changes.before_write(work.root / "src")  # Such as a full disk: the copy fails.
    assert work.changes.undo() == ["Deleted: a.txt (it was new)"]


def test_a_read_only_file_does_not_block_undo(work):
    (work.root / "a.txt").write_text("old")
    work.write_file("b.txt", "agent")
    work.changes.start_request()
    os.chmod(work.root / "a.txt", 0o444)
    try:
        with pytest.raises(OSError):
            work.write_file("a.txt", "new")
        assert work.changes.undo() == ["Put back: a.txt"]  # It never changed.
        assert work.changes.undo() == ["Deleted: b.txt (it was new)"]
    finally:
        os.chmod(work.root / "a.txt", 0o644)


def test_a_file_that_became_a_folder_can_be_skipped(harness, capsys):
    (harness.work / "a.txt").write_text("old")
    harness("go", typed=["y"], replies=[write("new", "b.txt"), says("done")])
    harness("--continue", "go", typed=["y"], replies=[write("new"), says("done")])
    (harness.work / "a.txt").unlink()
    (harness.work / "a.txt").mkdir()
    (harness.work / "a.txt" / "1").write_text("yours")
    harness("--continue", typed=["/undo", "y", "y", "/undo", "y", "/exit"])
    shown = capsys.readouterr().out
    assert "NOT undone: a.txt (it is a folder now)" in shown and "Deleted: b.txt" in shown
    assert (harness.work / "a.txt" / "1").read_text() == "yours"
    skipped = shown.split("The old files are in ")[1].split("\n")[0]
    assert (Path(skipped) / "1").read_text() == "old"


def test_ctrl_c_halfway_is_said_and_can_be_finished(harness, monkeypatch, capsys):
    replies = [write("x", "a.txt"), write("x", "b.txt"), says("done")]
    harness("go", typed=["y", "y"], replies=replies)
    real, stops = Changes._put_back, [KeyboardInterrupt()]

    def put_back(self, change):
        if change.file == "a.txt" and stops:
            raise stops.pop()
        return real(self, change)

    monkeypatch.setattr(Changes, "_put_back", put_back)
    harness("--continue", typed=["/undo", "y", "/undo", "y", "/exit"])
    shown = capsys.readouterr().out
    assert "maybe halfway" in shown and "Nothing was changed" not in shown
    assert list(harness.work.iterdir()) == []
