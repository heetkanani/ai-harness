# Try everything, step by step

This guide shows you every part of the harness, one small step at a time. You don't need to know anything about AI agents or about
this project. You only type `harness`, and then normal sentences.

Good to know before you start:

- **The free local model needs 10 to 70 seconds for each step** on a laptop, and up to three minutes for the very first answer. You see a
  timer while it works.
- **It is safe to try.** You work in a practice folder, and it asks you before it changes a file or runs a command.
- When it asks, press `y` for yes or `n` for no. Or use the arrow keys and Enter.
- The model chooses its own words, so your answers will look different. A small model also makes mistakes. If a step goes wrong, type
  `/new` and try it once more.
- The steps work in PowerShell, and in a terminal on Mac and Linux.

## 1. Install it

You need [uv](https://docs.astral.sh/uv/), [git](https://git-scm.com/downloads), and [Ollama](https://ollama.com/download) for the free
model. Start Ollama, and open a new terminal:

```shell
uv tool install git+https://github.com/heetkanani/ai-harness
harness --setup
```

Press Enter for the free model. Answer `y` if it asks about the download or the examples, because the steps below use them. It ends with
`No problems found.`

If `harness` is not found, run `uv tool update-shell` and open a new terminal.

## 2. Get the practice folder

```shell
git clone --depth 1 https://github.com/heetkanani/ai-harness.git harness-practice
cd harness-practice/examples/shop
harness
```

You are in a chat now. This folder has a tiny web shop with a bug.

## 3. Ask, and say no

| Type this | What you should see | What it shows |
|---|---|---|
| `What does cart.py do?` | It reads the file and explains it | The [agent loop](phase-1-loop-and-tools.md) |
| `Create hello.txt with the text hello` | It asks you. Press `n`. No file is made | [Permissions](phase-2-permissions.md) |
| `/rules` | What is allowed, asked and blocked | |
| `/` | A list of all commands. Delete the `/` again | [The screen](phase-13-better-screen.md) |
| `Write a story of 300 words about a shop.` | Press Ctrl+C while it writes, and it stops | |

## 4. Let it fix the bug

| Type this | What you should see | What it shows |
|---|---|---|
| `Which files mention the word discount?` | It searches, and names the files | [Search](phase-15-search-and-git.md) |
| `The discount in cart.py must be a percentage. Fix it.` | The old line in red and the new one in green. Press `y` | [Safe editing](phase-12-file-editing.md), [the screen](phase-13-better-screen.md) |
| `/diff` | The same change, as Git sees it | [Git](phase-15-search-and-git.md) |

## 5. Plan something bigger

| Type this | What you should see | What it shows |
|---|---|---|
| `/plan add a function most_expensive(prices) to cart.py, with a test in test_cart.py` | A list of steps. Nothing is changed yet | [Planning](phase-14-planning.md) |
| Press `y` | It does the steps, asks before each change, and ticks them off | |
| `/undo` | It asks. Press `y`. The new function and its test are gone, and your bug fix is still there | [Undo](phase-10-sandbox-and-undo.md) |

This is the longest step. It can take 5 to 10 minutes. Ctrl+C stops it at any time.

## 6. What it remembers

| Type this | What you should see | What it shows |
|---|---|---|
| `/remember My exam is on January 14` | It is saved | [Memory](phase-4-memory.md) |
| `/new` and then `When is my exam?` | January 14, in a new conversation | |
| `/context` | How full the model's memory is | [Context](phase-5-context.md) |
| `/forget exam` | The fact is deleted | |
| `/exit` and then `harness --continue` | You are back in the same conversation | [Sessions](phase-3-sessions-and-logs.md) |
| `/log` | Every step of this conversation, with the time | |

## 7. Skills, hooks and outside tools

These use the examples from `harness --setup`.

| Type this | What you should see | What it shows |
|---|---|---|
| `/review cart.py` | It looks for bugs, with instructions from a file. You fixed the bug, so "No bugs found" is a good answer | [Skills](phase-6-skills-and-hooks.md) |
| `Create key.txt with exactly this text: sk-abcdef1234567890abcd` | It is blocked, and you are not even asked | [Hooks](phase-6-skills-and-hooks.md) |
| `Use the notes tool to save this note: buy milk` | It asks. Press `y` | [Outside tools, MCP](phase-9-mcp.md) |
| `/new` and then `Search my notes for milk` | It asks again. Press `y`, and it finds the note | |
| `Let a helper read app.log and report which error happened.` | A second agent does the reading. The answer names a `TypeError` in `checkout.py` | [Helpers](phase-7-subagents-and-evals.md) |

Type `/exit` when you are done.

## 8. The sandbox

```shell
harness --sandbox "Run this command: uname"
```

On Windows it says `Linux`, because the command ran in a closed-off space. If the sandbox isn't installed, it stops and tells you how to get
it. You can skip this. See [the sandbox](phase-10-sandbox-and-undo.md).

## 9. Check and clean up

```shell
harness --check      # does everything still work?
harness --version
harness --sessions   # all your conversations
```

You can also give the model a small exam. An [eval](phase-7-subagents-and-evals.md) is a task where the harness checks the result itself:

```shell
cd ../..
harness-eval find-a-fact
```

After about a minute it says `pass`.

Delete the folder `harness-practice` if you don't need it any more. To remove the harness itself, see the
[README](../README.md#update-or-remove-it).

**What now?** Go to one of your own folders and type `harness`. If something in this guide was not clear or didn't work, please
[tell us](https://github.com/heetkanani/ai-harness/issues).
