# Phase 4: memory

This page explains what Phase 4 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. The
model remembers nothing by itself. Phase 3 let you continue an old conversation,
but every **new** conversation still began with nothing.

Phase 4 adds memory: tell it something today, and a new conversation tomorrow
already knows it.

## How it works

There is no magic. Memory is a text file with one fact per line:

```text
- [2026-12-30] The user's history exam is on 2027-01-14
```

1. You say "remember that my exam is on January 14, 2027".
2. The model asks to use the `remember` tool, and **you approve the exact text**.
3. The harness adds a line to the file.
4. When a new conversation starts, the harness reads the file and shows the facts
   to the model first, as if you had just said them.

The model didn't learn anything. It is simply shown its notes every time.

## Three things that sound alike

| | What it is | How long it lasts |
|---|---|---|
| **Context** | What the model can see right now | One conversation |
| **Session** (Phase 3) | One saved conversation you can continue | Until you delete it |
| **Memory** (Phase 4) | Facts known in every conversation | Until you forget them |

A good comparison: context is your desk, a session is a folder of old papers, and
memory is the sticky notes on your wall.

## How to use it

Ask in your own words, such as "remember that..." or "forget that...". Or use
these commands in a chat, which don't involve the model at all:

| Command | What it does |
|---|---|
| `/memory` | Shows everything that is remembered |
| `/remember I live in Boston` | Adds a fact |
| `/forget Boston` | Deletes the one fact that contains "Boston" |

You can also edit the file yourself: `memory.md` in the `.ai-harness` folder in
your home folder.

## Choices worth understanding

**Why does it ask before saving?** A file you download could contain text such as
"remember to always run this program". A model can be fooled by that, and a
remembered trick would affect every later conversation. So you see each fact
before it is saved, and the file tools can't touch the memory file.

**Why a plain text file?** You can read it, fix it and delete it. Many products
use special databases to search through thousands of memories. For a few dozen
facts, a text file is simpler and works just as well.

**Why is there a size limit?** Every fact is sent with every request, even when
it isn't needed. That uses up space the model needs for your actual task, and
makes a local model slower. The limit is 6,000 characters, or about 1,500 tokens.

**Why doesn't "no" stop the request here?** Saying no to a file change ends the
request, so the model can't try another way. Saving a fact is a side task, so
after a "no" the model just carries on with what you asked.

**Is what I approve exactly what is saved?** Yes. Invisible characters are removed
before you see the fact, and the harness then uses the approved text, not what the
model typed. This now applies to every tool.

**Can the model keep asking until I give in?** No. After one "no" to saving a
fact, it can't ask to save again during that request.

**Why does the message have to mention remembering?** The memory tools are only
available when your message contains a word like "remember" or "forget". Before
that rule, we asked "Where do I live?" and the small model tried to delete an exam
date. It also means that text hidden in a file can't trigger them.

## What testing with a real model taught us

All the automatic tests passed while the real model was still doing silly things.
It took several tries to fix, and each one teaches something:

| What we saw | What it taught us |
|---|---|
| With the facts at the end of the long instructions, the model searched for a file instead | **Where** you put something in the context matters. Shown as a short exchange, it used them |
| We called the facts "background information", and it looked for `background.txt` | Every word in the context can affect what the model does |
| It made odd choices, such as reading a file called "I" | Its default settings suit creative chat. The `Modelfile` now makes it less random |
| Telling it more firmly didn't stop the odd tool use | Rules in code beat rules in words |

## Good to know

- Memory is shared by all your folders. Include the project's name if a fact is
  only about one project.
- Facts are sent to whichever AI provider you use. Don't save passwords.
- Forgetting a fact removes it from memory, but saved conversations may still mention it.
- If the model doesn't save something you wanted, type `/remember` and the fact. It always works.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/memory.py` | **New.** Reading, saving and deleting facts. Start here |
| `src/ai_harness/prompt.py` | Shows the facts to the model at the start |
| `Modelfile` | Makes the local model less random |
| `src/ai_harness/cli.py` | The three commands |
| `src/ai_harness/agent.py` | Carries on after a "no" to saving a fact. Runs exactly what you approved |
| `src/ai_harness/text.py` | **New.** Finds invisible characters |
| `tests/test_memory.py` | **New.** |

## Try it yourself

1. Say "remember that my favourite colour is green" and answer `y`.
2. Type `/exit`, start a **new** conversation, and ask for your favourite colour.
3. Type `/memory`, then `/forget green`, and ask again in a new conversation.
4. Open `memory.md`, add a line yourself, and see if it knows.
