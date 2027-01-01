# Contributing

Ideas, questions and fixes are welcome. For a bigger change, please open an issue first, so
we can agree on the idea before you spend time on it.

## Set up

You need git and [uv](https://docs.astral.sh/uv/). You don't need a model to run the tests.

```shell
git clone https://github.com/heetkanani/ai-harness.git
cd ai-harness
uv sync
uv run pytest
uv run harness    # your own copy of the program
```

The tests use a fake model, so they are free. They take about a minute. GitHub also runs them on
Windows, Mac and Linux for every pull request.

[ARCHITECTURE.md](ARCHITECTURE.md) explains how the parts work together, and where to change what.

## Test with a real model

Tests with a fake model can't show if a real one still understands its instructions. If you
change a prompt, a tool description or the agent loop, also run the evals:

```shell
uv run harness-eval
```

An eval is a small task with a check of the result. This uses the model from your
settings. On a laptop it is slow, and with your own API key it costs money.

## The rules of this project

- **No frameworks**, so you can read every part. Only the screen uses packages: `rich` and `prompt_toolkit`. Everything else is
  Python's standard library.
- **One idea per file.** Each file starts with a short explanation of its idea.
- **Plain English** in messages, comments and docs. Someone new to AI should understand it.
- **Less code is better.** Only add what is needed now.
- An error message says what is wrong and what to do about it.
- It must work on Windows, Mac and Linux, with Python 3.10 and newer.
- A fix or a new feature comes with a test.
- Never put a real API key in code, tests or an issue.

Found a security problem? Please don't open a public issue. See [SECURITY.md](SECURITY.md).
