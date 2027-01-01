"""Making text safe to show and store.

Some characters are invisible or can move the cursor. A model, or a file that
tricks it, could use them to hide something from you.
"""

# Characters Python calls printable even though they look like nothing at all.
INVISIBLE = {
    *range(0xFE00, 0xFE10),
    *range(0xE0100, 0xE01F0),
    *(0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0),
}


def is_visible(character: str) -> bool:
    return character.isprintable() and ord(character) not in INVISIBLE


def printable(text: str) -> str:
    """For the screen: hidden characters become "?", so you can see something is there."""
    shown, previous = [], ""
    for c in text:
        # U+FE0F is normal once after an emoji. It only says "draw this in colour".
        emoji_style = c == "\ufe0f" and previous > "\x7f" and is_visible(previous)
        shown.append(c if is_visible(c) or c in "\n\t" or emoji_style else "?")
        previous = c
    return "".join(shown)


def one_clean_line(text: str) -> str:
    """For storing: a single line with hidden characters removed."""
    return " ".join("".join(c for c in " ".join(text.split()) if is_visible(c)).split())


def plain_name(name: str) -> str:
    """A file name for a list. A name with a line break in it could otherwise look like two files."""
    return name if all(map(is_visible, name)) else ascii(name)
