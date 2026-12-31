# ai-harness

[![Tests](https://github.com/heetkanani/ai-harness/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/heetkanani/ai-harness/actions/workflows/tests.yml)

A small AI agent for your terminal, in plain Python. You give it a task, and it reads files, writes files and runs
commands to do it. It asks you before it changes anything.

**What is a harness?** An AI model can only read and write text. A harness is the program around it that gives it
tools, checks what it wants to do, and remembers the conversation. Claude Code is a big one. This is a small one that
you can read and understand.

- **Free to run.** It uses a local model by default. You can also use your own API key.
- **Made for learning.** It uses only Python's standard library, and [each part is explained](#how-it-was-built).
- **All the usual parts.** It has permissions, memory, skills, hooks, helpers, outside tools (MCP), a sandbox and undo.

This is what it looks like when it fixes a bug. It is a real run with the free local model, shortened:

```text
> uv run harness -w playground/shop "Run: python -m unittest. Then fix the bug in cart.py and run the tests again."

  The model wants to use run_command:
    command: python -m unittest
  Allow this? [y/a/N] y
      -> Exit code: 1 .F. ... FAIL: test_discount_is_a_percentage
  [tool: read_file {"path":"cart.py"}]

  The bug is in the `total` function. The discount parameter is being treated as an
  absolute amount rather than a percentage. Let me fix it:

  The model wants to use write_file:
    content:
      | ...
      |     return sum(prices) - sum(prices) * discount / 100
      | ...
    file: cart.py
  Allow this? [y/a/N] y

  The model wants to use run_command:
    command: python -m unittest
  Allow this? [y/a/N] y
      -> Exit code: 0 ... Ran 3 tests ...

Agent: Done. The bug was that the discount was being subtracted as an absolute amount
instead of as a percentage. All tests now pass.
```

[Setup](#setup) · [Use it](#use-it) · [Coding examples](#coding-examples) · [Settings](#settings) · [Safety](#safety) · [Architecture](ARCHITECTURE.md) ·
[Problems?](docs/troubleshooting.md)

## Setup

It is made for Windows, Mac and Linux. The automatic tests pass on all three, but so far it was only used by hand on
Windows. If something goes wrong on your system, please [tell us](https://github.com/heetkanani/ai-harness/issues).

You need [git](https://git-scm.com/downloads) and [uv](https://docs.astral.sh/uv/). uv also gets Python if you
don't have it. To install uv:

- Windows: `winget install --id=astral-sh.uv -e`
- Mac and Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`

Open a new terminal after that, and run:

```shell
git clone https://github.com/heetkanani/ai-harness.git
cd ai-harness
uv sync
```

Now choose a model.

### Option A: free local model

Install [Ollama](https://ollama.com/download) and open it once. The model is a download of about
3.3 GB. A computer with 16 GB of memory is recommended.

```shell
ollama pull qwen3.5:4b
ollama create ai-harness -f Modelfile
```

### Option B: your own API key

1. Get a key from your provider, such as the [Claude Console](https://platform.claude.com).
   A subscription for a chat app is something else, and doesn't include a key.
2. Copy the example: `cp .env.example .env`. The name must be exactly `.env`.
3. Open `.env`. Remove the `# ` in front of each `HARNESS_` line of your provider, and fill in your key.

Your provider bills you for what you use. Never share or commit `.env`. Any provider with an
OpenAI-style `/chat/completions` API that supports tools should work. So far, only the local model was tested
with real tasks.

### Check your setup

```shell
uv run harness --check
```

This tells you what works, and how to fix what doesn't. For other problems, see
[When something doesn't work](docs/troubleshooting.md).

## Use it

Run these from the `ai-harness` folder. First copy the small practice project to `playground`, a folder that Git
ignores. So nothing can go wrong:

```shell
mkdir playground
cp -r examples/shop playground
uv run harness -w playground/shop "What does cart.py do? Explain each function in one sentence."
```

On a laptop, each step of the model takes 10 to 70 seconds. Before it changes a file or runs a command, it asks you:
`y` is yes, `a` is always for this exact file or command until you exit, and Enter is no.

```shell
uv run harness -w path/to/folder             # chat about that folder
uv run harness -w path/to/folder --continue  # continue the last conversation
uv run harness -w path/to/folder --sandbox   # run commands in a closed-off space
uv run harness --sessions                    # list saved conversations
uv run harness --log ID                      # see every step of one
```

In a chat you can type:

| Command | What it does |
|---|---|
| `/new`, `/exit` | Starts a new conversation, or quits. Ctrl+C stops the current task |
| `/undo` | Takes back the file changes of the last request |
| `/log`, `/rules` | Shows every step so far, or your permission rules |
| `/memory`, `/remember TEXT`, `/forget TEXT` | Facts for every later conversation |
| `/context`, `/compact` | Shows how full the model's context is, or summarizes now |
| `/skills`, `/NAME TEXT`, `/hooks` | Your own instructions and checks |
| `/mcp` | Shows the outside tools you connected |

## Coding examples

The [practice project](examples/shop) is a tiny web shop with a bug, a failing test and an error log. All of
these worked with the free local model. Put each one between quotes after `uv run harness -w playground/shop`, or type it
in a chat:

| You want to | Ask this |
|---|---|
| Understand code | `What does cart.py do? Explain each function in one sentence.` |
| Find the cause of a crash | `Read app.log. What went wrong, in which file and line, and what is the likely cause?` |
| Fix a bug | `Run: python -m unittest. Then fix the bug in cart.py and run the tests again.` |
| Improve code | `Add type hints to every function in cart.py. Change nothing else.` |
| Write new code with tests | `Write slug.py with a function slugify(title) that turns 'Hello, World!' into 'hello-world'. Then write test_slug.py with three tests and run: python -m unittest test_slug` |

The last one is hard for a small model. In our run, one of its own tests was wrong. It needed three tries, and in the end it
changed that test. So always read what it wrote, also when all tests pass.

**Use it on your own project:**

```shell
uv run harness -w path/to/your/project
```

- Commit your work first. Then `git diff` shows exactly what the agent changed.
- Name the file and the command, as in the examples. A small model does better with one clear task at a time.
- `/undo` takes back files it wrote, but not what a command did.
- **Don't let it change a file of more than 8,000 characters**, which is about 200 lines. It only reads the first part, but it
  writes the whole file again, so the rest can get lost. Asking questions about a long file is safe.

## More

To add your own instructions, checks and outside tools, start with the [examples](examples/README.md).

To see phases 5 to 10 at work with your own model, run `uv run python examples/try_all.py`. This takes about 10 minutes.

## Settings

You don't need any for the local model. To change one, put it in a file called `.env` in the `ai-harness` folder, or in a
real environment variable, which wins.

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
- Its file tools can't leave the folder you chose, and can't open `.env` files.
- **A command you approve can do anything you can do on your computer.** Read it first, or
  use [`--sandbox`](docs/phase-10-sandbox-and-undo.md).
- Hooks and MCP servers are programs that run with all your rights, also with `--sandbox`. Only add
  ones you trust.
- Conversations are saved as plain text in `.ai-harness/sessions` in your home
  folder, including the contents of files the agent read. Delete a file to remove one. Copies for
  `/undo` are in `.ai-harness/undo`.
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

## Update or remove it

To update, run `git pull`, `uv sync` and, for the local model, `ollama create ai-harness -f Modelfile`.

To remove it, delete this folder and the `.ai-harness` folder in your home folder. Then run
`ollama rm ai-harness` and `ollama rm qwen3.5:4b`.

## Work on it

`uv run pytest` runs the tests with a fake model, and `uv run harness-eval` measures how well the real
one does. See [CONTRIBUTING.md](CONTRIBUTING.md), and the [checklist](docs/test-checklist.md) for
trying everything by hand.

[MIT license](LICENSE)
