# ai-harness

A small AI agent harness in plain Python. You give it a task in the terminal,
and it uses an AI model and a few tools to do it.

It is a learning project: it uses only Python's standard library, has no agent
framework, and is built one phase at a time so you can see how each part works.

It runs on a free local model by default. You can also use your own API key.

## Setup

You need [Python 3.10+](https://www.python.org/), [uv](https://docs.astral.sh/uv/),
git and, for the free model, [Ollama](https://ollama.com/download).

```shell
git clone https://github.com/heetkanani/ai-harness.git
cd ai-harness
uv sync
```

### Option A: free local model

This downloads about 3.3 GB. A computer with 16 GB of memory is recommended.

```shell
ollama pull qwen3.5:4b
ollama create ai-harness -f Modelfile
```

### Option B: your own API key

Copy `.env.example` to `.env` and fill in the provider section you want. Your
provider bills you for what you use. Never share or commit `.env`.

Any provider with an OpenAI-style `/chat/completions` API that supports tools
should work.

## Use it

Run these from the `ai-harness` folder:

```shell
uv run harness -w path/to/folder                      # chat about that folder
uv run harness -w path/to/folder "Summarize notes.txt"  # do one task and exit
```

In a chat, `/new` starts a fresh conversation, `/rules` shows your permission
rules and `/exit` quits. Ctrl+C stops the current task.

## Safety

- By default it asks before writing a file or running a command. Enter means no.
- You can allow, ask about or block actions in `.ai-harness/permissions.json` in your
  home folder. See [permissions](docs/phase-2-permissions.md).
- Block rules catch common commands, not every possible way to do something.
- Its file tools can't leave the folder you chose, and can't open `.env` files.
- **A command you approve can do anything you can do on your computer.** Read it first.
- With a local model, your data stays on your computer. With an API key, your
  messages and any files the agent reads are sent to that provider.

## Progress

- [x] Phase 1: [agent loop and basic tools](docs/phase-1-loop-and-tools.md)
- [x] Phase 2: [permissions](docs/phase-2-permissions.md)
- [ ] Phase 3: sessions and logs
- [ ] Phase 4: memory
- [ ] Phase 5: context management
- [ ] Phase 6: skills and hooks
- [ ] Phase 7: subagents and evals
- [ ] Phase 8: sharing

## Run the tests

```shell
uv run pytest
```
