# Phase 13: a better screen

This page explains what Phase 13 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you, in a terminal. Until now it printed plain
lines. You saw nothing while the model was writing, which can take minutes on a laptop, and you
answered questions by typing `y`.

Phase 13 makes it nicer to use, and easier to see what you say yes to:

```text
╭─ ai-harness ───────────────────────────────────────────────────╮
│ Model: ai-harness (local)   Folder: ~/shop                     │
╰────────────────────────────────────────────────────────────────╯

> fix the bug in cart.py

● Read cart.py
    12 lines

━━━ Your permission is needed ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
● Edit cart.py
    - return sum(prices) - discount
    + return sum(prices) * (1 - discount)

  Allow this change?
  ❯ Yes
    Yes, and always for this exact file until you exit
    No
```

- Answers appear word by word, with a timer, so you can see that something is happening.
- Removed lines are red and new lines are green.
- You answer with the arrow keys.
- Type `/` to see all commands.
- The last line shows how full the model's context is (how much it can still read), and if the sandbox is on.

It starts by itself. Nothing changes if you use the harness in a script, because then you get the plain text.

## Keys

| Key | In the box you type in | In a question |
|---|---|---|
| Enter | Send | Choose |
| Up and Down | Earlier messages, or another command in the list | Another answer |
| Tab | Fill in the command | The next answer |
| Ctrl+J or Alt+Enter | A new line | |
| `y`, `a`, `n` | | Yes, yes and always, no |
| Esc | | No |
| Ctrl+C | Clear the text. In an empty box: quit | Stop the whole request |
| Ctrl+D | In an empty box: quit | No |

While the model works, Ctrl+C stops it. You can paste text with many lines. It is only sent when you press Enter.

In Windows Terminal, Alt+Enter makes the window full screen, so use Ctrl+J there.

## How it works

```mermaid
flowchart LR
    M[Model server] -->|small pieces of text| S[stream.py<br>puts them together]
    S -->|each piece| W[markdown.py<br>which blocks are finished?]
    W -->|finished| P[Printed for good]
    W -->|the end| L[live.py<br>printed again and again]
    S -->|the whole reply| A[Agent]
    A -->|a question| Q[prompts.py<br>menu]
```

**Streaming.** The harness asks the server to send the reply in small pieces instead of all at once. It also puts
the pieces together, because the agent needs the whole reply. If the connection breaks halfway, that is an
error. Half a reply is never used as if it were a whole one.

**Finished and not finished.** Think of writing on paper. What you wrote above stays there, and you only change the
last lines. The harness does the same. When the next paragraph starts, the one before it is finished and
is printed for good. Only the end is erased and printed again, about twelve times a second. So you can
scroll up and copy text as always.

**Two libraries.** Reading single keys works in another way on every system. That is a lot of work to do well, so
Phase 13 uses `prompt_toolkit` for keys and `rich` for colors. They are the first libraries in this project. They are only
loaded if you see the new screen.

## Choices worth understanding

**Why isn't it a full-screen program?** Then you couldn't scroll back or copy in the normal way, and everything would be
gone after you close it.

**Can the model fake a question?** It can write text that looks like one. But the text of the model always
starts a bit to the right. Only the harness writes in the first column, such as the yellow line above
a real question. And a fake menu does nothing when you press a key.

**Why does a menu ignore my key?** You may still be typing when a question appears. Your `y` or Enter would then be
a yes to something you never read. So keys from before the question are thrown away, and the
menu only listens after you pressed nothing for 0.3 seconds.

**Is anything left out of a question?** No. You see every changed line and the whole command, however long it is. If
one of your rules allowed a change without asking, you still see it, but at most the first 40 lines.

**Why do I see the address behind a link?** A link can say "your bank" and go somewhere else. So the real address is
always next to it. HTML and images are shown as plain text.

**Does Ctrl+C really stop the model?** Yes. The harness hangs up, and the server notices that. Before, a local model
went on writing, and kept your computer busy.

## Good to know

- To get the plain text back, start with `--plain`, or set `HARNESS_PLAIN=1`.
- Set `NO_COLOR=1` if you don't want colors.
- You also get plain text if the terminal can't do more, such as Git Bash in its own window on Windows.
- If you type a message and press Enter while the model works, it is sent when the model is done. Only a question
  throws away what you typed.
- What you typed is kept in `history.jsonl`, in the folder `.ai-harness`. It has your last 500 to 1,000 messages, and
  on Mac and Linux only you can read it. Delete the file to forget them.
- A few old terminals, such as `xterm`, don't break long lines again when you make the window narrower. If you do that
  while the model is writing, you can lose a few lines on the screen. `/log` has everything.
- A table with more than 8 columns is shown as plain text.
- It was tested on Windows and Linux, but not on a Mac.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/fancy.py` | **New.** The new screen: what is shown, and when. Start here |
| `src/ai_harness/live.py` | **New.** The lines that change. See `Live.draw` |
| `src/ai_harness/markdown.py` | **New.** Cuts the text into blocks. See `Writer` |
| `src/ai_harness/prompts.py` | **New.** The menu is `choose`, and the box you type in is `InputBox` |
| `src/ai_harness/stream.py` | **New.** Puts the pieces of a reply together, and hangs up after Ctrl+C |
| `src/ai_harness/screen.py` | The plain screen. `make_screen` decides which one you get |
| `src/ai_harness/model.py` | `chat` can now give you the text while it comes in |

## Try it yourself

1. Start the harness, and type `/`. Press Down a few times, and then Tab.
2. Ask for a long answer, and make the window narrower while it is being written.
3. Ask it to change a file. Before the question appears, press `y` a few times. Does that count as a yes?
4. Ask for something long, and press Ctrl+C. Then press Up to get your message back.
5. Start it with `--plain` and compare.
