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
uv run harness -w path/to/folder --continue           # continue the last conversation
uv run harness --sessions                             # list saved conversations
uv run harness --log ID                               # see every step of one
```

In a chat, `/new` starts a fresh conversation, `/log` shows every step so far,
`/rules` shows your permission rules and `/exit` quits. Ctrl+C stops the current task.

To keep a fact for every later conversation, say "remember that..." or type
`/remember` and the fact. `/memory` lists the facts and `/forget` deletes one.

A model can only read a limited amount at once, so long conversations are summarized
automatically. `/context` shows how full it is and `/compact` summarizes now. For your
own provider, set `HARNESS_CONTEXT_TOKENS` in `.env` to what your model can read.

You can teach it how you like things done with skills, and run your own checks with hooks.
There are examples in [`examples/`](examples). See [skills and hooks](docs/phase-6-skills-and-hooks.md).

## Safety

- By default it asks before writing a file or running a command. Enter means no.
- You can allow, ask about or block actions in `.ai-harness/permissions.json` in your
  home folder. See [permissions](docs/phase-2-permissions.md).
- Block rules catch common commands, not every possible way to do something.
- Its file tools can't leave the folder you chose, and can't open `.env` files.
- **A command you approve can do anything you can do on your computer.** Read it first.
- Hooks are programs that run with all your rights. Only add hooks you have read.
- Conversations are saved as plain text in `.ai-harness/sessions` in your home
  folder, including the contents of files the agent read. Delete a file to remove one.
- Remembered facts are plain text in `.ai-harness/memory.md`. Don't save passwords.
- With a local model, your data stays on your computer. With an API key, your
  messages, remembered facts and any files the agent reads are sent to that provider.

## Progress

- [x] Phase 1: [agent loop and basic tools](docs/phase-1-loop-and-tools.md)
- [x] Phase 2: [permissions](docs/phase-2-permissions.md)
- [x] Phase 3: [sessions and logs](docs/phase-3-sessions-and-logs.md)
- [x] Phase 4: [memory](docs/phase-4-memory.md)
- [x] Phase 5: [context management](docs/phase-5-context.md)
- [x] Phase 6: [skills and hooks](docs/phase-6-skills-and-hooks.md)
- [ ] Phase 7: subagents and evals
- [ ] Phase 8: sharing

## Run the tests

```shell
uv run pytest
```
