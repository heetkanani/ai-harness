"""Context management: keep the conversation small enough for the model to see all of it.

A model can only read a limited number of tokens at once. Past that limit, a local model
silently loses the oldest text, and an online one refuses the request. So before each
request the harness checks how full the context is. When it is nearly full, the model
writes a summary, and the summary takes the place of the older messages.
"""

import json
from dataclasses import dataclass

from .text import one_clean_line

SUMMARIZE_AT = 0.75  # How full the context may get. The rest is room for replies and results.
KEEP_RECENT = 0.15  # How much of the newest conversation is kept word for word.
MAX_SUMMARY = 0.12  # The most of the context a summary may use.
CHARS_PER_TOKEN = 3  # Usually about 4 for English, less for code. Guessing low is the safe side.
OLD_RESULT_CHARS = 300  # What is left of an old tool result when space is very short.

SUMMARY_REQUEST = """\
Write a summary of our conversation so far, because the older messages will be removed.
Do not use any tools. Use at most 250 words. Include:
- what I asked for, and what I want in general
- what was done, with exact file names
- facts, numbers and decisions that may be needed later
- what is still left to do
If I said no to something, say so."""

ASKED = "Summarize our conversation so far."
# The model decides what is in its summary, and a small one can leave out a fact you told it.
# So the harness adds your own messages itself.
YOUR_WORDS = "Your earlier messages, word for word. They are already handled:"
YOUR_MESSAGE_CHARS = 300  # How much of each one is kept.
CONTINUE_WITH = "Continue with my request:\n\n"
# Without this, a small model reads the request as new and starts all over again.
CONTINUE = "You already did a part of it. Do not start again. Do only the next step that your summary says is still left."


def estimate(value: object) -> int:
    """A rough token count, for text the model hasn't counted for us yet."""
    text = json.dumps(value, ensure_ascii=False)
    plain = len(text.encode("ascii", "ignore"))
    return plain // CHARS_PER_TOKEN + len(text) - plain  # Such as Chinese: up to one token each.


@dataclass
class Meter:
    """Tracks how full the context is.

    The model reports exact numbers with each reply. Only what was added since is estimated.
    """

    limit: int
    exact: int = 0  # Tokens at the last reply.
    counted: int = 0  # How many messages that number covers.

    def record(self, input_tokens: int, output_tokens: int, messages: int) -> None:
        if input_tokens:  # Some servers don't report it.
            self.exact, self.counted = input_tokens + output_tokens, messages

    def forget(self) -> None:
        """Call this when earlier messages have changed, so the exact number is out of date."""
        self.exact = self.counted = 0

    def used(self, messages: list[dict], schemas: list[dict]) -> int:
        if self.counted and self.counted <= len(messages):
            return self.exact + sum(map(estimate, messages[self.counted :]))
        return sum(map(estimate, messages)) + estimate(schemas)

    def percent(self, tokens: int) -> int:
        return round(100 * tokens / self.limit)


def recent_requests(messages: list[dict], room: int) -> list[dict]:
    """The newest complete requests that fit in `room` tokens, to keep word for word.

    Only cuts right before a user message, so a tool request never loses its result.
    """
    kept: list[dict] = []
    end = len(messages)
    for start in range(len(messages) - 1, -1, -1):
        if messages[start].get("role") == "user":
            group = messages[start:end]
            if sum(map(estimate, group + kept)) > room:
                break
            kept, end = group + kept, start
    return kept


def shorten_old_results(messages: list[dict], room: int) -> list[dict]:
    """Cut tool results, oldest first, until everything fits. For when even a summary won't fit."""
    messages = list(messages)
    total = sum(map(estimate, messages))
    for index, message in enumerate(messages):
        if total <= room:
            break
        text = str(message.get("content", ""))
        if message.get("role") == "tool" and len(text) > OLD_RESULT_CHARS:
            shorter = {**message, "content": text[:OLD_RESULT_CHARS] + "\n[cut to save space. Run the tool again if needed]"}
            total += estimate(shorter) - estimate(message)
            messages[index] = shorter
    return messages


def summary_messages(summary: str, max_chars: int) -> list[dict]:
    """The summary as the model's own words. It may repeat text from files, so it must not
    look as if you wrote it."""
    if len(summary) > max_chars:
        summary = summary[:max_chars] + "..."
    return [{"role": "user", "content": ASKED}, {"role": "assistant", "content": summary}]


def continue_request(request: str) -> dict:
    """What the model reads after a summary in the middle of a request."""
    return {"role": "user", "content": f"{CONTINUE_WITH}{request}\n\n{CONTINUE}"}


def add_your_words(summary: str, messages: list[dict], max_chars: int, request: str | None = None) -> str:
    """The summary, followed by what you typed in the messages that go away.

    `request` is what the model is working on right now. It is repeated somewhere else.
    """
    said: list[str] = []
    for message, before in zip(messages, [{}, *messages]):
        text = str(message.get("content") or "")
        if message.get("role") == "assistant" and before.get("content") == ASKED:  # An earlier summary.
            said += [line[2:] for line in text.partition(f"\n{YOUR_WORDS}\n")[2].splitlines() if line.startswith("- ")]
        elif message.get("role") == "user" and text != ASKED:
            text = text.removeprefix(CONTINUE_WITH).removesuffix(f"\n\n{CONTINUE}")
            if text != request and not text.startswith(f"{request}\n\n"):  # A skill can follow it.
                said.append(one_clean_line(text)[:YOUR_MESSAGE_CHARS])
    kept: list[str] = []
    room = max_chars // 3
    for text in reversed([*dict.fromkeys(said)]):  # If not everything fits, the newest matter most.
        room -= len(text) + 3
        if room < 0:
            break
        kept.insert(0, f"- {text}")
    if not kept:
        return summary
    words = "\n".join(["", "", YOUR_WORDS, *kept])
    summary = summary.partition(f"\n{YOUR_WORDS}\n")[0].rstrip()  # The model may have copied the old list.
    if len(summary) + len(words) > max_chars:
        summary = summary[: max(0, max_chars - len(words) - 3)] + "..."
    return summary + words


def plain_summary(messages: list[dict], max_chars: int) -> str:
    """Used if the model can't write a summary: simply what you asked for, newest last."""
    asked = [str(m.get("content"))[:200] for m in messages if m.get("role") == "user" and m.get("content") != ASKED]
    listed: list[str] = []
    for text in reversed(asked):  # If not everything fits, the newest matter most.
        if sum(map(len, listed)) + len(text) > max_chars // 2:
            break
        listed.insert(0, f"- {text}")
    asked_list = "\n".join(["Older messages were removed to save space. The user asked for:", *listed])
    earlier = [str(m.get("content")) for m, before in zip(messages[1:], messages) if before.get("content") == ASKED]
    room = max_chars - len(asked_list) - 10
    return f"{earlier[-1][:room]}\n\n{asked_list}" if earlier else asked_list
