# Phase 12: safe file editing

This page explains what Phase 12 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. Until now the model had one way to change
a file: write the whole file again. That has two problems:

- **Text gets lost.** The model only sees the first 8,000 characters of a file, about 200 lines. If it writes a longer file
  again, everything it never saw is gone.
- **You can't see what changed.** You had to compare the old and the new file yourself before you said yes.

Think of fixing one word in a book. You cross out the word. You don't copy the whole book by hand.

Phase 12 lets the model do the same, and shows you exactly which lines change.

## What is new

**`edit_file`** changes one part of a file. The model gives the old lines and the new lines, and the rest stays as it is:

```text
  The model wants to use edit_file:
    changes:
      | @@ -3,5 +3,5 @@
      |  def total(prices, discount=0):
      |      """The sum of the prices. A discount of 10 means 10 percent off."""
      | -    return sum(prices) - discount
      | +    return sum(prices) * (1 - discount / 100)
    file: cart.py
  Allow this? [y/a/N]
```

A line with `-` goes away, and a line with `+` is new. The `@@` line says where in the file this is.

**`read_file` can go on.** A long file comes in parts. Each part ends with the line to start from for the next one, so
the model can read all of it.

**`write_file` refuses long files.** It still makes new files and replaces short ones. But it can't replace a file that is too long for the
model to see at once. It also refuses a file that isn't UTF-8 text, such as a photo or a very old text file, because you couldn't see what
would be lost.

```mermaid
flowchart TD
    M["The model: in cart.py,<br/>replace these lines by those"] --> B{"Does a block rule<br/>for write_file match?"}
    B -->|"yes"| X["Blocked"]
    B -->|"no"| F{"Are the old lines in the<br/>file exactly once?"}
    F -->|"not at all"| E1["Error, with the part<br/>that looks most like it"]
    F -->|"more than once"| E2["Error: which one?"]
    F -->|"once"| N["The harness works out<br/>the new text of the file"]
    N --> Q["You see only the lines that change"]
    Q -->|"yes"| S{"Is the file still<br/>the same as before?"}
    S -->|"yes"| W["Saved, with a copy for /undo"]
    S -->|"no"| E3["Not saved: you changed it meanwhile"]
```

## Choices worth understanding

**Why must the old lines be in the file exactly once?** Otherwise the harness has to guess which place the model means, and a
wrong guess breaks your file. An error is better. The model reads it, adds a line and tries again.

**What if the model copies the lines wrong?** Small models do that. So the error shows the part of the file that looks most like it.
Then the model can copy it correctly.

**Do my rules for `write_file` still work?** Yes. After the check, the harness treats an edit as a `write_file` with the new text. So every rule,
every hook and every "always" for `write_file` also counts for an edit. You don't have to add anything, and a
rule about `edit_file` is refused, because it would do nothing.

**Why does `edit_file` also look at the rules for `read_file`?** The error above shows a piece of the file. If the model may not read a file, it
must not find out what is in it that way.

**What if I save the file while it asks me?** Then your version stays. The harness looks at the file again after your yes, and
doesn't save if it is different. This counts for `edit_file` and `write_file`.

## Good to know

- `/undo` takes back edits too.
- Windows and Linux end their lines in different ways. An edit keeps what the file had.
- To replace a long file completely, delete it yourself first.
- One edit changes one place. For ten places, the model needs ten edits, and you are asked ten times. To say yes to all of them for
  this file, answer with "always".

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/tools.py` | `prepare_edit` and `save_edit` do the work. `part_of` cuts a long file into parts. Start here |
| `src/ai_harness/diff.py` | **New.** Shows a change as its lines |
| `src/ai_harness/agent.py` | Lets a tool check its arguments before you are asked |
| `tests/test_edit.py` | **New.** A good list of everything that can go wrong |

## Try it yourself

1. Make a practice copy: `cp -r examples/shop playground`. Then ask:
   `uv run harness -w playground/shop "In cart.py, rename the function average to average_price."`
2. Answer with no, and look at the file. Then ask again and answer with yes.
3. Ask for a change in a file of more than 200 lines, and check with `git diff` that nothing else changed.
