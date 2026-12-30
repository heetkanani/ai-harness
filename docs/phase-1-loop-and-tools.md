# Phase 1: the agent loop and basic tools

This page explains what Phase 1 built and why. You don't need any other background.

## The idea

An AI model only turns text into text. It can't open a file, run a program or
remember your last message. A **harness** is the program around the model that
gives it those abilities.

After Phase 1 you can say "read expenses.csv and save the total to total.txt",
and the harness and the model do it together.

## How one request works

Say you ask: *"When is my history essay due?"*

1. The harness sends the model your question, its instructions and a list of tools.
2. The model replies: "please run `list_files`".
3. The harness runs it and adds the file names to the conversation.
4. The model replies: "please run `read_file` on `school/deadlines.txt`".
5. The harness runs that too and adds the text to the conversation.
6. The model has what it needs and replies: "January 14". No tool is requested, so the loop ends.

The model only ever **asks**. The harness is what actually **does**. That is why
the harness can also say no.

## What each file does

| File | Job |
|---|---|
| `src/ai_harness/agent.py` | **The loop.** Start reading here. |
| `src/ai_harness/tools.py` | The four tools: list files, read a file, write a file, run a command |
| `src/ai_harness/model.py` | Sends the conversation to the model. The only file that knows about AI providers |
| `src/ai_harness/prompt.py` | The system prompt: the model's instructions |
| `src/ai_harness/config.py` | Reads settings such as the model name and API key |
| `src/ai_harness/cli.py` | What you see in the terminal, including the approval question |
| `Modelfile` | Settings for the free local model |
| `tests/` | Automatic checks. They use a fake model, so they are quick and free |

## Words worth knowing

- **Context:** everything the model can see right now. In the code it is just a
  list called `messages`. The whole list is sent every time, because the model
  itself remembers nothing between calls.
- **Token:** a small piece of text, often part of a word. Context size and API
  prices are both measured in tokens.
- **Tool call:** the model's request to run a tool, such as `read_file` with
  `path = "notes.txt"`.
- **System prompt:** instructions placed at the start of every request.

## Safety in this phase

- Writing a file or running a command always asks you first. Pressing Enter means no.
- The file tools can't leave the workspace folder and can't open `.env`.
- The loop stops after 15 steps, and a command stops after 60 seconds.

**One important limit:** a command you approve can do anything you can do on
your computer, including outside the workspace. Read a command before you
approve it.

## What testing showed

Each task was tried on a laptop with 16 GB of memory and no graphics card.
These are single runs, so treat them as a rough guide.

| Task | `qwen3.5:4b` (the default) | `qwen3.5:2b` |
|---|---|---|
| Find a date in a file | Correct, 46 s | Correct, 66 s |
| Add up a CSV and save the total | Correct, 93 s | Wrong: saved 75 instead of 87 |
| Run a script and report its output | Correct, 70 s | Correct, 82 s |
| Fix a small bug | Correct, 61 s | Not tested |

The smaller model was not faster here, and it gave a wrong total with full
confidence. Even with the better model, check results that matter.

## What it can't do yet

| Missing | Comes in |
|---|---|
| Rules such as "always allow this" or "never allow that" | Phase 2 |
| Resuming a conversation after closing it | Phase 3 |
| Remembering facts between conversations | Phase 4 |
| Handling very long conversations. For now, use `/new` to start fresh | Phase 5 |

## Try it yourself

1. Make a folder called `playground` with a text file in it.
2. Run `uv run harness -w playground`.
3. Ask a question about the file and watch the `[tool: ...]` lines.
4. Ask it to create a file. Answer `n` first and see how it reacts, then try `y`.
5. Open `agent.py` and find the line that runs each step you just saw.
