"""Undo: keep a copy of every file before the agent changes it, so you can take the change back.

One folder per conversation, and in it one numbered folder per request:

    undo/20261231-101500-ab12/3/changes.jsonl   what request 3 changed, one JSON line per file
    undo/20261231-101500-ab12/3/1               the old content of the first file

The copy is made before the file is changed. If that fails, the file isn't changed at all.

This covers write_file and edit_file. Changes made by commands, hooks or outside tools can't be undone.
"""

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from .tools import ToolError

MAX_CONVERSATIONS = 20  # The copies of older ones are deleted, so they don't fill your disk.


@dataclass
class Change:
    file: str  # Relative to the workspace.
    copy: Path | None  # The old content. None if the file is new.
    new_folders: list[str]
    after: str | None  # A fingerprint of what the agent wrote. None if it never got that far.


def fingerprint(file: Path) -> str | None:
    try:
        return hashlib.sha256(file.read_bytes()).hexdigest()
    except OSError:
        return None  # It doesn't exist.


class Changes:
    """The file changes of one conversation."""

    def __init__(self, folder: Path, root: Path):
        self.folder, self.root = folder, root.resolve()
        self.request: Path | None = None  # Made when the first file of a request changes.
        self.seen: set[Path] = set()

    def start_request(self) -> None:
        self.request = None
        self.seen = set()

    def _requests(self) -> list[Path]:
        """Every request that can still be undone, oldest first."""
        found = [path for path in self.folder.glob("*") if path.name.isdigit()]
        # Without a change in it, the copy failed and so the file was never written.
        return sorted((path for path in found if self._read(path)), key=lambda path: int(path.name))

    def before_write(self, file: Path) -> None:
        """Keep the old content. Only the first time for each request, because that is what you had."""
        if file in self.seen:
            return
        try:
            if self.request is None:
                self._delete_oldest()
                used = [int(path.name.partition("-")[0]) for path in self.folder.glob("[0-9]*")]
                request = self.folder / str(max(used, default=0) + 1)
                request.mkdir(parents=True, mode=0o700)
                self.request = request
            copy = None
            if file.exists():
                copy = str(len(self.seen) + 1)
                shutil.copyfile(file, self.request / copy)
            missing = [folder for folder in file.parents if not folder.exists()]
            self._note(file, copy=copy, new_folders=[self._name(folder) for folder in missing])
        except OSError as error:
            raise ToolError(f"The file was not changed, because no copy for undo could be saved: {error}")
        self.seen.add(file)

    def after_write(self, file: Path) -> None:
        """Remember what the agent wrote, to notice later if someone else changed it again."""
        if self.request:
            try:
                self._note(file, after=fingerprint(file))
            except OSError:
                pass  # Then undo asks you first, because it can't be sure.

    def _name(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _note(self, file: Path, **details) -> None:
        with open(self.request / "changes.jsonl", "a", encoding="utf-8") as notes:
            notes.write(json.dumps({"file": self._name(file), **details}) + "\n")

    def _delete_oldest(self) -> None:
        others = [path for path in self.folder.parent.glob("*") if path.is_dir() and path != self.folder]
        others.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        for path in others[MAX_CONVERSATIONS - 1 :]:
            shutil.rmtree(path, ignore_errors=True)

    def last(self) -> list[Change]:
        """What the newest request changed that is not undone yet."""
        requests = self._requests()
        return self._read(requests[-1]) if requests else []

    def _read(self, request: Path) -> list[Change]:
        found: dict[str, Change] = {}
        try:
            lines = (request / "changes.jsonl").read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            lines = []
        for line in lines:
            try:
                note = json.loads(line)
            except ValueError:
                continue  # A crash cut it short, and then the file was not changed yet.
            if "after" in note:
                if note["file"] in found:
                    found[note["file"]].after = note["after"]
            else:
                copy = request / note["copy"] if note["copy"] else None
                found[note["file"]] = Change(note["file"], copy, note["new_folders"], None)
        return list(found.values())

    def changed_since(self, change: Change) -> bool:
        """Did you, a command or a hook change the file after the agent wrote it?"""
        now = fingerprint(self.root / change.file)
        if change.copy is not None and now == fingerprint(change.copy):
            return False  # It already is what it was.
        return now != change.after and not (now is None and change.copy is None)

    def undo(self) -> list[str]:
        """Put the files of the newest request back. Returns what happened to each."""
        requests = self._requests()
        if not requests:
            return []
        said, problem = [], False
        for change in reversed(self._read(requests[-1])):
            try:
                said.append(self._put_back(change))
            except OSError as error:
                problem = True
                said.append(f"NOT undone: {change.file} ({error})")
        if not problem:  # Otherwise you can fix it and try again, or skip() it.
            shutil.rmtree(requests[-1], ignore_errors=True)
        self.start_request()
        return said

    def skip(self) -> Path:
        """Leave the newest request as it is, so undo can go on to earlier ones. Returns where the copies are."""
        request = self._requests()[-1]
        return request.rename(request.with_name(f"{request.name}-skipped"))

    def _put_back(self, change: Change) -> str:
        file = self.root / change.file
        if file.is_symlink() or file.resolve() != file:
            raise OSError("it is a link now, so it could lead somewhere else")
        if file.is_dir():
            raise OSError("it is a folder now")
        if change.copy is not None:
            if fingerprint(file) != fingerprint(change.copy):  # The same if the agent's write failed.
                file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(change.copy, file)
            return f"Put back: {change.file}"
        if file.exists():
            file.unlink()
        for folder in change.new_folders:  # The deepest one comes first.
            try:
                os.rmdir(self.root / folder)
            except OSError:
                break  # There is something else in it.
        return f"Deleted: {change.file} (it was new)"
