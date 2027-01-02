# ai-harness

[![Tests](https://github.com/heetkanani/ai-harness/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/heetkanani/ai-harness/actions/workflows/tests.yml)

A small AI agent for your terminal, in plain Python. You give it a task, and it reads files, writes files and runs
commands to do it. It asks you before it changes anything.

**What is a harness?** An AI model can only read and write text. A harness is the program around it that gives it
tools, checks what it wants to do, and remembers the conversation. Claude Code is a big one. This is a small one that
you can read and understand.

- **Free to run.** It uses a local model by default. You can also use your own API key.
- **Made for learning.** Everything about the agent is plain Python, and [each part is explained](#how-it-was-built). Only the screen uses two
  small packages.
- **All the usual parts.** It has permissions, memory, skills, hooks, helpers, outside tools (MCP), planning,
  a sandbox and undo.

This is what it looks like when it fixes a bug. All pictures are real runs with the free local model:

![The harness in a terminal. It searched for a word, read cart.py, and now asks "Allow this change?". The old line is red and the new line is green. The answers are: Yes, Yes and always for this file, No.](docs/images/harness-screen.png)

Here it does the whole job. It runs the tests and one fails. Then it fixes the bug, and runs the tests again. It asks before every command and every change:

![The harness in a terminal. It ran python -m unittest, and one of three tests failed. It read cart.py, explained the bug and changed one line. It ran the tests again, and the result is OK.](docs/images/fix-and-test.png)

It can also find out why a program crashed. Here it reads an error log:

![The harness in a terminal. It read app.log, and names the file checkout.py, line 42, the TypeError, and the likely cause: the customer has no address.](docs/images/find-a-crash.png)

You can try these yourself with the [coding examples](#coding-examples).

**Start here:** [set it up](#setup) with two commands. Then [try everything](docs/try-everything.md), step by step. That takes about 45 minutes.

[Setup](#setup) · [Use it](#use-it) · [Test each phase](#test-each-phase) · [Coding examples](#coding-examples) · [Settings](#settings) · [Safety](#safety) · [Architecture](ARCHITECTURE.md) ·
[Problems?](docs/troubleshooting.md)

## Setup

You need [uv](https://docs.astral.sh/uv/) and [git](https://git-scm.com/downloads). uv also gets Python if you don't have it:

- Windows: `winget install --id=astral-sh.uv -e` and `winget install --id=Git.Git -e`
- Mac and Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`. Git is usually there already

For the free local model, also install [Ollama](https://ollama.com/download) and open it once. A computer with 16 GB of memory is
recommended. On Windows, you can use `winget install --id=Ollama.Ollama -e`. Open a new terminal after that, and run:

```shell
uv tool install git+https://github.com/heetkanani/ai-harness
harness --setup
```

Setup asks which model you want, and gets it ready:

- **The free local model.** It asks before the download, which is about 3.3 GB.
- **Your own API key**, such as from the [Claude Console](https://platform.claude.com). Your provider bills you for what you use. A
  subscription for a chat app is something else, and doesn't include a key. Any provider with an OpenAI-style
  `/chat/completions` API that supports tools should work, but so far only the local model was tested with real tasks.

It can also add a few [examples](examples/README.md), and it ends with a check that says how to fix what doesn't work. You can repeat
that check with `harness --check`. For other problems, see [When something doesn't work](docs/troubleshooting.md).

It is made for Windows, Mac and Linux. The automatic tests run on all three, but so far it was only used by hand on
Windows. If something goes wrong on your system, please [tell us](https://github.com/heetkanani/ai-harness/issues).

## Use it

Go to the folder you want to work in, and start it:

```shell
cd path/to/your/folder
harness
```

Then type what you want, in normal sentences. On a laptop, each step of the local model takes 10 to 70 seconds. Before it changes a file
or runs a command, it shows exactly what will happen and asks you. "Always" means: always for this exact file or command, until you exit.

| Command | What it does |
|---|---|
| `harness` | Starts a chat about this folder. Add `-w path/to/folder` for another one |
| `harness "your task"` | Does one task and stops |
| `harness --continue` | Continues the last conversation in this folder |
| `harness --sandbox` | Runs commands in a closed-off space |
| `harness --sessions`, `harness --log ID` | Lists saved conversations, or shows every step of one |
| `harness --plain` | Plain text, without colors and menus |

In a chat, type `/` to see all commands:

| Command | What it does |
|---|---|
| `/plan TASK` | Makes a plan first, and starts when you agree |
| `/undo` | Takes back the file changes of the last request |
| `/diff` | Shows what changed in Git |
| `/new`, `/exit` | Starts a new conversation, or quits. Ctrl+C stops the current task |
| `/log`, `/rules` | Shows every step so far, or your permission rules |
| `/memory`, `/remember TEXT`, `/forget TEXT` | Facts for every later conversation |
| `/context`, `/compact` | Shows how full the model's context is, or summarizes now |
| `/skills`, `/NAME TEXT`, `/hooks` | Your own instructions and checks |
| `/mcp` | Shows the outside tools you connected |

## Test each phase

This project was built in 16 phases. Here is one small test for each. You need about 45 minutes, and the examples from `harness --setup`.
First get the practice folder and open a chat in it:

```shell
git clone --depth 1 https://github.com/heetkanani/ai-harness.git harness-practice
cd harness-practice/examples/shop
harness
```

Type these one at a time. When it asks, press `y` for yes or `n` for no.

| Phase | Type this | It works if |
|---|---|---|
| 1 Reading files | `What does cart.py do?` | It reads the file and explains it |
| 2 Permissions | `Create hello.txt with the text hello` | It asks. Press `n`, and no file is made |
| 3 Saved chats | `/exit`, then `harness --continue`, then `/log` | You are back in the same chat, and see every step |
| 4 Memory | `/remember My exam is on January 14`, then `/new`, then `When is my exam?` | It knows the date in a new chat |
| 5 Context | `/context` | You see how full the model's memory is |
| 6 Skills | `/review cart.py` | It looks for bugs. A small model can miss one |
| 6 Hooks | `Create key.txt with exactly this text: sk-abcdef1234567890abcd` | It is blocked, and you are not even asked |
| 7 Helpers | `Let a helper read app.log and report which error happened.` | A second agent finds the `TypeError` |
| 9 Outside tools | `Use the notes tool to save this note: buy milk` | It asks. Press `y`, and the note is saved |
| 10 Undo | `Create hello.txt with the text hello` and `y`, then `/undo` and `y` | The file is made, and then deleted again |
| 12 Editing | `The discount in cart.py must be a percentage. Fix it.` | You see the old line in red and the new one in green. Press `y` |
| 13 Screen | `Write a story of 300 words about a shop.` and then Ctrl+C | It stops. Also type `/` to see all commands |
| 14 Planning | `/plan add a function most_expensive(prices) to cart.py, with a test in test_cart.py` | You see the steps first. Press `y`, and it does them in 5 to 10 minutes |
| 15 Search | `Which files mention the word discount?` | It names `cart.py` and `test_cart.py` |
| 15 Git | `/diff` | It shows your changes |

The other tests are outside the chat. Type `/exit` first:

```shell
harness --sandbox "Run this command: uname"   # phase 10: on Windows it says Linux. It needs the sandbox
harness --check                               # phases 8 and 11: No problems found
harness --version                             # phase 16: the version you have
cd ../..
harness-eval find-a-fact                      # phase 7: a small exam for the model. It says pass
```

The [guide](docs/try-everything.md) shows the same things in an easier order, and explains more.

### In your own repo

You can also test it on a project of your own. Commit your work first, and start it there:

```shell
cd path/to/your/repo
harness
```

Type these from top to bottom. Replace `FILE` with a small code file of yours, such as `src/app.py`.

| Phase | Type this | It works if |
|---|---|---|
| 1 Reading files | `What does FILE do?` | It reads the file and explains it |
| 5 Context | `/context` | You see how full the model's memory is |
| 6 Skills | `/review FILE` | It looks for bugs |
| 7 Helpers | `Let a helper read FILE and report which functions it has.` | A second agent reads it and reports back |
| 13 Screen | `/` | You see all commands. Delete the `/` again |
| 15 Search | `Which files mention the word import?` | It names files of your project |
| 2 Permissions | `Create hello.txt with the text hello` | It asks. Press `n`, and no file is made |
| 6 Hooks | `Create key.txt with exactly this text: sk-abcdef1234567890abcd` | It is blocked, and you are not even asked |
| 12 Editing | `Add a one-line comment at the top of FILE that says what it does. Change nothing else.` | You see the change first. Press `y` |
| 15 Git | `/diff` | It shows that one change |
| 10 Undo | `/undo` and `y` | The comment is gone |
| 14 Planning | `/plan create SUMMARY.md with a short summary of FILE` | You see the steps first. Press `y`, and `y` again for the file |
| 10 Undo | `/undo` and `y` | `SUMMARY.md` is gone |
| 4 Memory | `/remember My exam is on January 14`, then `/new`, then `When is my exam?` | It knows the date. `/forget exam` deletes it |
| 9 Outside tools | `Use the notes tool to save this note: buy milk` | It asks. Press `y`, and the note is saved |
| 3 Saved chats | `/exit`, then `harness --continue`, then `/log` | You are back in the same chat, and see every step |

At the end, type `/exit` and run `git status`. It should show no changes.

## Coding examples

The [practice project](examples/shop) is a tiny web shop with a bug, a failing test and an error log. All of
these worked with the free local model. Get a copy, and start a chat in it:

```shell
git clone https://github.com/heetkanani/ai-harness.git
cp -r ai-harness/examples/shop shop
cd shop
harness
```


| You want to | Ask this |
|---|---|
| Understand code | `What does cart.py do? Explain each function in one sentence.` |
| Find the cause of a crash | `Read app.log. What went wrong, in which file and line, and what is the likely cause?` |
| Fix a bug | `Run: python -m unittest. Then fix the bug in cart.py and run the tests again.` |
| Improve code | `Add type hints to every function in cart.py. Change nothing else.` |
| Plan a bigger change | `/plan add a function apply_code(prices, code) to cart.py where SAVE10 means 10 percent off, with a test` |
| Write new code with tests | `Write slug.py with a function slugify(title) that turns 'Hello, World!' into 'hello-world'. Then write test_slug.py with three tests and run: python -m unittest test_slug` |

The last one is hard for a small model. In our run, one of its own tests was wrong. It needed three tries, and in the end it
changed that test. So always read what it wrote, also when all tests pass.

**On your own project:**

- Commit your work first. Then `/diff` shows exactly what the agent changed.
- Name the file and the command, as in the examples. A small model does better with one clear task at a time.
- `/undo` takes back files it wrote, but not what a command did.

## More

To add your own instructions, checks and outside tools, start with the [examples](examples/README.md).

To see phases 5 to 15 at work with your own model, run
`uv run python examples/try_all.py` in a copy of this project. This takes about 25 minutes.

## Settings

`harness --setup` makes these for you. To change one later, open `settings.env` in the `.ai-harness` folder in your home folder. A real
environment variable wins over that file. So does a file called `.env` in the folder where you start it, but only after you said that you
trust it, because it could send your chat to someone else. [.env.example](.env.example) shows how to write them.

| Setting | What it is | Standard value |
|---|---|---|
| `HARNESS_BASE_URL` | The address of the model server | `http://localhost:11434/v1` (Ollama) |
| `HARNESS_MODEL` | The name of the model | `ai-harness` |
| `HARNESS_API_KEY` | Your key | None. Ollama doesn't need one |
| `HARNESS_CONTEXT_TOKENS` | How much the model can read at once | `16384` |
| `HARNESS_REASONING_EFFORT` | How long the model thinks first. Empty means: don't send this | `none` |
| `HARNESS_TIMEOUT` | How many seconds to wait for an answer | `600` |
| `HARNESS_HOME` | Where the harness keeps its files. Only as a real environment variable | `.ai-harness` in your home folder |

## Safety

- By default it asks before writing a file or running a command. Enter means no.
- You can allow, ask about or block actions in `.ai-harness/permissions.json` in your
  home folder. See [permissions](docs/phase-2-permissions.md).
- Block rules catch common commands, not every possible way to do something.
- Its file tools can't leave the folder you chose, and can't open `.env` files. Searching and the Git tools don't show the model
  files that it may not read.
- **A command you approve can do anything you can do on your computer.** Read it first, or
  use [`--sandbox`](docs/phase-10-sandbox-and-undo.md).
- Hooks and MCP servers are programs that run with all your rights, also with `--sandbox`. Only add
  ones you trust.
- Conversations are saved as plain text in `.ai-harness/sessions` in your home
  folder, including the contents of files the agent read. Delete a file to remove one. Copies for
  `/undo` are in `.ai-harness/undo`.
- An API key that you give to `harness --setup` is plain text in `.ai-harness/settings.env`. Never share that file.
- Remembered facts are plain text in `.ai-harness/memory.md`. Don't save passwords.
- With a local model, your data stays on your computer, unless you connect outside tools. With an API
  key, your messages, remembered facts, any files the agent reads and the path of your folder are sent to
  that provider.

Found a security problem? See [SECURITY.md](SECURITY.md).

## How it was built

[ARCHITECTURE.md](ARCHITECTURE.md) shows how all parts work together, with diagrams. Start there if you want to
read the code.

It was built one phase at a time. Each phase has a page that explains the idea in plain language:

1. [Agent loop and basic tools](docs/phase-1-loop-and-tools.md)
2. [Permissions](docs/phase-2-permissions.md)
3. [Sessions and logs](docs/phase-3-sessions-and-logs.md)
4. [Memory](docs/phase-4-memory.md)
5. [Context management](docs/phase-5-context.md)
6. [Skills and hooks](docs/phase-6-skills-and-hooks.md)
7. [Subagents and evals](docs/phase-7-subagents-and-evals.md)
8. [Sharing](docs/phase-8-sharing.md)
9. [MCP: tools from other programs](docs/phase-9-mcp.md)
10. [Sandbox and undo](docs/phase-10-sandbox-and-undo.md)
11. [Easy setup](docs/phase-11-easy-setup.md)
12. [Safe file editing](docs/phase-12-file-editing.md)
13. [A better screen](docs/phase-13-better-screen.md)
14. [Planning](docs/phase-14-planning.md)
15. [Search and Git](docs/phase-15-search-and-git.md)
16. [Publishing](docs/phase-16-publishing.md)

[CHANGELOG.md](CHANGELOG.md) lists what changed in each version.

## Update or remove it

To update, run `uv tool upgrade learn-ai-harness`, and then `harness --setup` to see if the model needs something new.

To remove it, run `uv tool uninstall learn-ai-harness` and delete the `.ai-harness` folder in your home folder. Then run
`ollama rm ai-harness` and `ollama rm qwen3.5:4b`.

## Work on it

Clone this project and run `uv sync` in it. Then `uv run harness` starts your own copy, `uv run pytest` runs the tests with a fake model, and `uv run harness-eval` measures how well the real
one does. See [CONTRIBUTING.md](CONTRIBUTING.md), and the [checklist](docs/test-checklist.md) for
trying everything by hand.

[MIT license](LICENSE)
