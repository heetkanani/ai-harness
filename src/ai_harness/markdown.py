"""The model's text as headings, lists, tables and code, also while it is still coming in.

What is finished is printed for good, so you can scroll back to it. Only the end can still change: a line
of dashes, for example, turns the text above it into a heading. So the text is cut into blocks, and
a block is finished when the next one has started.

The text is untrusted. Nothing in it may be hidden from you: a link always shows its real address, and HTML
and images are shown as the text they are.
"""

import re
from dataclasses import dataclass, field
from typing import Iterator

from markdown_it import MarkdownIt
from rich.console import Group
from rich.markdown import CodeBlock, Heading, Markdown, TableElement
from rich.padding import Padding
from rich.segment import Segment
from rich.syntax import Syntax
from rich.text import Text

from .text import printable

# "entity" would turn "&#x202e;" into a hidden character, and "reference" would hide a whole line.
PARSER = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
PARSER.disable(["reference", "image", "autolink", "entity"])
MAX_COLUMNS = 8  # A wider table has no room for its text.
LINES_ABOVE = 100  # How far back to look for the colors of code. All of it would be slow.
CODE_COLORS = "ansi_dark"  # The colors of your own terminal, without a background.


@dataclass
class Block:
    content: object  # Something that rich can print.
    gap: bool = True  # Is there an empty line before it?


def highlight(code: str, info: str) -> Text:
    """Code with colors. If anything about that goes wrong, you get it without."""
    language = (info.split() or ["text"])[0]
    try:
        text = Syntax(code, language, theme=CODE_COLORS).highlight(code)
    except Exception:
        text = Text(code)
    if text.plain.rstrip("\n") != code.rstrip("\n"):
        text = Text(code)
    text.no_wrap, text.overflow = False, "fold"
    return text


def about_code(info: str) -> list[Text]:
    """What is behind the ``` is normally only the language. Anything else is shown."""
    return [] if re.fullmatch(r"\s*[\w+#.-]*\s*", info) else [Text(info, style="dim")]


class PlainCode(CodeBlock):
    @classmethod
    def create(cls, markdown, token) -> "PlainCode":
        return cls(token.info, "")

    def __rich_console__(self, console, options) -> Iterator:
        code = highlight(str(self.text).rstrip("\n"), self.lexer_name)
        yield Padding(Group(*about_code(self.lexer_name), code), (0, 0, 0, 2))


class PlainHeading(Heading):
    LEVEL_ALIGN = {}  # Everything on the left.


class WholeTable(TableElement):
    def __rich_console__(self, console, options) -> Iterator:
        for table in super().__rich_console__(console, options):
            for column in table.columns:
                column.overflow = "fold"  # Otherwise a long word would end in "...".
            yield table


class SafeMarkdown(Markdown):
    """Markdown that hides nothing."""

    elements = {
        **Markdown.elements,
        "heading_open": PlainHeading,
        "fence": PlainCode,
        "code_block": PlainCode,
        "table_open": WholeTable,
    }

    def __init__(self, text: str):
        super().__init__("", hyperlinks=False)
        self.parsed = PARSER.parse(text)
        for token in self.parsed:
            for part in token.children or []:
                if part.type == "softbreak":
                    part.type = "hardbreak"  # Keep the lines as the model wrote them.
                elif part.type == "link_open" and part.attrs.get("title"):
                    part.attrs["href"] = f'{part.attrs["href"]} "{part.attrs["title"]}"'


class Safe:
    """Markdown, or the plain text if that fails."""

    def __init__(self, text: str):
        self.text = text

    def __rich_console__(self, console, options) -> Iterator:
        try:
            content = SafeMarkdown(self.text)
            if sum(token.type == "th_open" for token in content.parsed) > MAX_COLUMNS:
                raise ValueError("too many columns")
            lines = console.render_lines(content, options, pad=False)
        except Exception:  # Such as text with a thousand levels of quotes.
            lines = console.render_lines(Text(self.text, overflow="fold"), options, pad=False)
        # rich adds empty lines around some blocks. Here `Block.gap` decides about those.
        full = [number for number, line in enumerate(lines) if "".join(part.text for part in line).strip()]
        for line in lines[full[0] : full[-1] + 1] if full else []:
            yield from (Segment(printable(part.text), part.style) for part in line)
            yield Segment.line()


@dataclass
class Code:
    """A block of code that is still being written. Every line is printed as soon as it is finished."""

    fence: str  # What it started with, such as "```".
    info: str  # What came after that, such as "python".
    lines: list[str] = field(default_factory=list)
    printed: int = 0

    def is_end(self, line: str) -> bool:
        found = re.fullmatch(r" {0,3}(`{3,}|~{3,})\s*", line)
        return bool(found) and found[1].startswith(self.fence)

    def new_lines(self, unfinished: str = "") -> list[Block]:
        """Colored together with the lines above it, because those may have started a long text or comment."""
        first = max(0, self.printed - LINES_ABOVE)
        text = highlight("\n".join([*self.lines[first:], unfinished]), self.info)
        new = text.split("\n", allow_blank=True)[self.printed - first : len(self.lines) - first + bool(unfinished)]
        if new and not self.printed:
            new[:0] = about_code(self.info)
        return [Block(Padding(Group(*new), (0, 0, 0, 2)), gap=self.printed == 0)] if new else []

    def end(self) -> list[Block]:
        """What is left. In a block without any lines, there may still be text behind the fence."""
        about = [] if self.lines else about_code(self.info)
        return self.new_lines() or ([Block(Padding(Group(*about), (0, 0, 0, 2)), gap=True)] if about else [])


class Writer:
    """Gets text in pieces, and gives back the blocks that are finished."""

    def __init__(self) -> None:
        self.text = ""  # What isn't printed for good yet.
        self.code: Code | None = None
        self.in_list = False  # Does `text` start with the next item of a list?

    def add(self, piece: str) -> list[Block]:
        self.text = printable((self.text + piece).replace("\r", ""))
        done = []
        while True:  # More than one block may have been finished at once.
            before = self.text
            done += self._code_lines() if self.code else self._blocks()
            if self.text == before:
                return done

    def end(self) -> list[Block]:
        """Everything that is left."""
        done = self.add("" if self.text.endswith("\n") or not self.text else "\n")
        if self.code:
            done += self.code.end()
        elif self.text.strip():
            done.append(self._block(self.text))
        self.__init__()
        return done

    def tail(self) -> list[Block]:
        """What may still change."""
        if self.code:
            return self.code.new_lines(self.text)
        return [self._block(self.text)] if self.text.strip() else []

    def _block(self, text: str) -> Block:
        return Block(Safe(text), gap=not self.in_list)

    def _code_lines(self) -> list[Block]:
        *lines, self.text = self.text.split("\n")
        for number, line in enumerate(lines):
            if self.code.is_end(line):
                self.text = "\n".join([*lines[number + 1 :], self.text])
                done, self.code = self.code.end(), None
                return done
            self.code.lines.append(line)
        done = self.code.new_lines()
        self.code.printed = len(self.code.lines)
        return done

    def _blocks(self) -> list[Block]:
        lines = self.text.split("\n")[:-1]  # The last line isn't finished.
        tokens = PARSER.parse("\n".join(lines))
        starts = {0: self.in_list}  # Line number -> is it the next item of the same list?
        for number, token in enumerate(tokens):
            if token.map and token.nesting >= 0:
                if token.level == 0:
                    starts.setdefault(token.map[0], False)
                elif token.level == 1 and token.type == "list_item_open" and tokens[number - 1].level:
                    starts.setdefault(token.map[0], True)
        places = sorted(starts)
        done = []
        for start, stop in zip(places, places[1:]):
            self.in_list = starts[start]
            block = "\n".join(lines[start:stop])
            if block.strip():
                done.append(self._block(block))
        self.in_list = starts[places[-1]]
        self.text = "\n".join(self.text.split("\n")[places[-1] :])
        last = tokens[-1] if tokens else None
        if last and last.type == "fence" and last.level == 0:
            self.code = Code(last.markup, last.info)
            self.text = self.text.partition("\n")[2]
        return done
