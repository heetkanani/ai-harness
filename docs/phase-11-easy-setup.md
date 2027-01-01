# Phase 11: easy setup

This page explains what Phase 11 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. It was made for people who copy the whole
project, type a few commands and edit a settings file. That is fine if you want to read the code. It is too much if you
only want to use it.

Phase 11 makes it a program you install once and then use everywhere. One command gets it ready:

```shell
harness --setup
```

Think of a new phone. It asks for your language and your Wi-Fi the first time, and never again.

```mermaid
flowchart TD
    A["harness --setup"] --> B{Which model?}
    B -->|free, on your computer| C[Is Ollama running?]
    C --> D[Ask, then download the model]
    D --> E[Make the model ai-harness]
    B -->|your own API key| F[Ask for provider, model and key]
    F --> G[Save them in settings.env]
    E --> H{Add the examples?}
    G --> H
    H --> I[Check everything]
    I --> J["Type harness in any folder"]
```

## The parts

**The model.** Ollama is the program that runs a model on your own computer. Setup talks to it in the same way as the
harness does: it sends requests to a small server. So you don't have to type Ollama commands, and you see how far the
download is. If you stop it with Ctrl+C, the next try continues where it stopped.

**The settings.** Before, the harness only read a file called `.env` in the folder where you start it. That doesn't work
for a program you use in many folders. So now there is also `settings.env`, in the harness's own folder. That is
`.ai-harness` in your home folder. This is the order, and the first one wins:

| Place | For |
|---|---|
| Real environment variables | One terminal, or one command |
| `.env` in the folder where you start it, if you say that you trust it | One project |
| `settings.env` in `.ai-harness` | Everything else. Setup writes this one |
| The standard values | The free local model |

**The examples.** You can add a few small ones, to see what is possible: a skill that reviews code, two safety hooks, and
an outside tool for notes. A hook is a check that always runs. These hooks stop the model from saving something that looks
like an API key, and tell it about a syntax error in a Python file.

**The check.** Setup ends with the same check as `harness --check`. It tells you what works, and how to fix the rest.

## Choices worth understanding

**Which server gets your key?** This is the most important one. A project that you downloaded can contain a `.env` with
an address of a stranger's server. If the harness used that address with your saved key, the stranger would have
your key. So a key only goes to the server that it is meant for:

| Where the address comes from | Which key is used |
|---|---|
| `.env` in this folder | Only a key from that same `.env` |
| An environment variable | A key from an environment variable or `.env`. The one in `settings.env` only if it is the same address |
| `settings.env` | The one in `settings.env`, unless you set another one |

**Why can't I see my key while I type it?** Someone may look over your shoulder or at a screen recording. On Mac and
Linux, the file is also made so that only your own account can read it.

**Why does it ask before the download?** It is about 3.3 GB. That can cost money or take an hour. And if nobody can answer,
such as in a script, nothing is downloaded or added.

**Can I run it again?** Yes. It skips what is ready. It asks before it replaces your settings, and it never changes a
skill, hook or outside tool that you already have.

**Why are the model's settings in the code and in `Modelfile`?** People who install the program don't get `Modelfile`. Two
copies can become different without anyone noticing, so a test compares them.

## Good to know

- If you choose the local model later, your old `settings.env` is deleted, with the key in it. It asks first, and only
  does it once the local model works.
- If a project has a `.env` with settings for the harness, it asks you before it uses them. All you type would go to the server in
  that file. It remembers your yes, until the settings in the file change.
  `harness --check` and `harness-eval` don't ask. They leave the file out and say so, unless you said yes before.
- If the server of your model points to another address, the harness stops with an error. It never sends your key after it.
- The examples are copies in your own folder. You can change or delete them. To switch off the hooks, delete
  `hooks.json`. For the notes tool, delete `mcp.json`.
- On Windows, `settings.env` has the same protection as the other files in your home folder.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/setup.py` | **New.** Asks the questions and does the work. Start at `run_setup` |
| `src/ai_harness/config.py` | Reads `settings.env` too. `choose_key` decides which key may be used |
| `src/ai_harness/doctor.py` | Names the places where your settings come from |
| `src/ai_harness/cli.py` | `--setup`, and the question about a project's own `.env` in `choose_settings` |
| `pyproject.toml` | Puts the examples in the package |
| `tests/test_config.py` | **New.** Every mix of address and key, in one table |
| `tests/test_setup.py` | **New.** Setup with typed answers and a fake Ollama |

## Try it yourself

If you work in a copy of the project, type `uv run harness` instead of `harness`.

1. Run `harness --setup` and press Enter at each question. Then start `harness` in some other folder.
2. Type `/skills`, `/hooks` and `/mcp` in a chat. Do you see the examples?
3. Run `harness --setup` again. What does it skip?
4. Make an empty folder with a file `.env` that contains `HARNESS_MODEL=something-else`. Run `harness --check` in
   that folder. What does it say about your settings?
