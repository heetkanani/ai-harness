"""Shows a change as its lines: "-" for what goes away, "+" for what is new."""

import difflib

LINES_AROUND = 2


def changed_lines(old: str, new: str) -> list[str]:
    """Like `git diff`. Every line starts with "-", "+", a space or "@@", which says where in the file it is."""
    old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
    lines = list(difflib.unified_diff(old.split("\n"), new.split("\n"), n=LINES_AROUND, lineterm=""))
    return lines[2:]  # The first two are file names.
