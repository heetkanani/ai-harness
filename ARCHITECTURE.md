# Architecture

This page explains how the harness is built: which parts there are, what happens when you ask something,
and why it was done this way. You don't need to know anything about AI agents.

To use the harness, start with the [README](README.md). For the full story of one part, see the
[page about its phase](README.md#how-it-was-built).

## The idea

An AI model can only read text and write text. It can't open a file or run a command. A **harness** is the
program around it that can. The model asks for an action, and the harness decides whether it happens, does it,
and tells the model the result.

One rule explains most of this code: **the model asks, the harness decides.** A model can make mistakes or be
tricked, so nothing that matters depends on the model behaving well.

## The parts

```mermaid
flowchart TD
    You(["You"]) <--> CLI["cli.py<br/>the terminal chat"]
    CLI --- SCREEN["screen.py and fancy.py<br/>what you see"]
    CLI -->|"at the start"| BUILD["build.py<br/>puts all parts together"]
    EVALS["evals.py<br/>measures the agent"] --> BUILD
    BUILD -->|"creates"| AGENT
    CLI <--> AGENT["agent.py<br/>the loop"]
    AGENT <-->|"messages"| MODEL["model.py<br/>talks to the AI model"]
    AGENT --> CONTEXT["context.py<br/>keeps the conversation small enough"]
    AGENT --> GUARD["permissions.py and hooks.py<br/>may this happen?"]
    GUARD --> TOOLS["tools.py<br/>files and commands"]
    GUARD --> LOOK["search.py and git.py<br/>find text, see changes"]
    GUARD --> MCP["mcp.py<br/>tools from other programs"]
    GUARD --> HELPER["subagent.py<br/>a helper with its own loop"]
    GUARD --> MORE["memory.py, skills.py and plan.py<br/>facts, instructions and steps"]
    TOOLS --> SANDBOX["sandbox.py<br/>closed-off space for commands"]
    TOOLS --> UNDO["undo.py<br/>a copy before each change"]
    AGENT -->|"every step"| SESSIONS["sessions.py<br/>saves the conversation"]
```

If you want to read the code, this is a good order. All files are in [`src/ai_harness`](src/ai_harness), and
each one starts with a short explanation.

| Read | File | What it does |
|---|---|---|
| First | `agent.py` | The loop. Everything else exists to help it or to keep it safe |
| | `tools.py` | What the model can ask for: `list_files`, `read_file`, `write_file`, `edit_file` and `run_command` |
| | `permissions.py` | Rules that allow, ask about or block an action |
| | `model.py` | The only file that talks to a model. `stream.py` helps it to read an answer while it is being written |
| Then | `prompt.py` | What the model is told at the start |
| | `context.py` | Measures how full the model's context is, and replaces old messages with a summary |
| | `sessions.py` | Saves every step, and reads it back to continue later |
| | `memory.py` | Facts for later conversations, with the tools `remember` and `forget` |
| | `build.py` | Creates one agent from all these parts. The chat and the evals both use it |
| Extras | `search.py`, `git.py` | The tools `search_text`, `git_changes` and `git_history`. They only look |
| | `plan.py` | The steps of a bigger task, with the tool `update_plan` |
| | `skills.py` | Your own instructions, with the tool `use_skill` |
| | `hooks.py` | Your own programs, which run before or after a tool |
| | `subagent.py` | The tool `delegate`: a second agent with an empty conversation |
| | `mcp.py`, `mcp_process.py` | Tools from other programs. The second file starts them and passes messages |
| | `sandbox.py` | Runs commands in a closed-off space |
| | `undo.py` | Copies files before they change, and puts them back |
| Around it | `cli.py` | The program itself: the options, the chat and its commands |
| | `screen.py` | Shows what happens and asks for your approval, in plain text |
| | `fancy.py` | The same with colors, menus and live text. `live.py`, `markdown.py` and `prompts.py` help it |
| | `diff.py` | Shows a change to a file as its lines |
| | `config.py` | Settings, and which API key may go to which server |
| | `setup.py` | The first start: `harness --setup` |
| | `doctor.py` | The setup check: `harness --check` |
| | `evals.py` | Small tasks with an automatic check: `harness-eval` |
| | `text.py` | Removes hidden characters, so nothing can be hidden from you on the screen |

## What happens when you ask something

You type: "When is my essay due? Look in deadlines.txt".

```mermaid
sequenceDiagram
    actor You
    participant C as cli.py
    participant A as agent.py
    participant M as AI model
    participant T as tools.py
    You->>C: When is my essay due?
    C->>A: run(request)
    A->>A: Is there enough room? If not, summarize first
    loop Until the model answers without asking for a tool (15 steps at most, or 40 with a plan)
        A->>M: The conversation and the list of tools
        M->>A: Please use read_file on deadlines.txt
        A->>A: Is this allowed?
        A->>T: read_file("deadlines.txt")
        T->>A: The text of the file
        A->>A: Add the text to the conversation
    end
    M->>A: Your essay is due on January 14
    A->>C: The answer
    C->>You: Shows it
```

A model remembers nothing between two calls. So the harness sends the **whole conversation** each
time, and adds each result to it. That is why a long conversation gets slower, and why `context.py` exists.

If something goes wrong in a tool, the model gets the error as text and can try something else. If the model can't be
reached, or you press Ctrl+C, the half-finished request is dropped, so your next one starts clean.

## How an action is checked

Every tool request takes this path in `agent.py`, without exceptions:

```mermaid
flowchart TD
    R["The model asks for a tool"] --> V{"Does it exist, and are<br/>the arguments valid?"}
    V -->|"no"| E["The model gets an error"]
    V -->|"yes"| B{"Does a block<br/>rule match?"}
    B -->|"yes"| X["Blocked. The model is told why"]
    B -->|"no"| H{"Does your<br/>before_tool hook object?"}
    H -->|"yes"| X
    H -->|"no"| Q{"What do the<br/>other rules say?"}
    Q -->|"allow"| RUN["The tool runs"]
    Q -->|"ask, or no rule matches"| ASK{"You decide"}
    ASK -->|"yes"| RUN
    ASK -->|"no"| N["Not done. Usually the request stops here"]
    RUN --> AFTER["after_tool hooks, then<br/>the result goes to the model"]
```

- **A block always wins**, also over your own "always" from earlier.
- **Block rules match widely and allow rules match strictly.** In case of doubt, it asks or blocks.
- **What you approve is what runs.** The path or command is worked out first, and that exact value is used from then on.
- The standard rules allow `list_files` and `read_file`. Writing files and running commands ask first.
- An `edit_file` is turned into a `write_file` with the whole new text before the rules look at it. So one rule covers both.
- A few other tools don't ask either, because they are harmless themselves: `use_skill` reads your own instructions, `update_plan`
  keeps a list, and `delegate` starts a helper. What the helper wants to do is checked in the same way. `search_text` and the
  Git tools only show files that `read_file` may read without asking. The Git tools do ask first, because they start a program.
- While the agent is making a plan for `/plan`, every tool that could change something is refused.

## What the model gets to see

| Part | Where it comes from |
|---|---|
| Instructions | `prompt.py`, plus the names of your skills |
| Remembered facts | `memory.md` |
| A summary of older messages, if there was no room for them | `context.py` |
| The recent conversation, with the results of tools | `agent.py` |
| The list of tools | All parts that offer tools |

When the context is 75% full, the model writes a summary that takes the place of the older messages. The harness adds
your own messages to it itself, because a small model can leave out something you told it.

After text that comes from a file, a command or an outside program, the harness adds a short reminder that it
is data and not an order. That helps against tricks hidden in files, but it is no guarantee. The checks above are.

## What is saved, and where

Everything is in `.ai-harness` in your home folder, never in the project you work on:

| File or folder | What is in it |
|---|---|
| `permissions.json` | Your rules. Made with safe rules the first time |
| `settings.env` | The model you chose, and your API key if you use one |
| `history.jsonl` | What you typed, for the Up key |
| `trusted.json` | Projects whose own `.env` you said yes to |
| `hooks.json`, `mcp.json`, `skills/` | Your own programs, outside tools and instructions. You make these |
| `memory.md` | Remembered facts, one per line |
| `sessions/` | One file per conversation, with one step per line |
| `undo/` | Copies of files from before they were changed |
| `evals/` | Results of `harness-eval` |

These are normal text files. You can read, change and delete them.

**Why not in the project?** You may open a project that someone else made. If its files could change the
rules or add hooks, opening it would be enough to run their programs on your computer. For the same reason, the model's file tools can't
open the `.ai-harness` folder.

## Who is trusted

| Who | Trusted? | So |
|---|---|---|
| You, and the files in `.ai-harness` | Yes | Your rules, hooks and MCP servers are followed |
| The model | No | Every action is checked. The file tools can't leave the workspace or open `.env` |
| Files in the workspace, and what commands print | No | They are data. They can't change settings, but they can still try to trick the model |
| MCP servers | You chose them, but their answers are not trusted | Their tools ask first. The programs themselves run with all your rights |
| A command you approved | As much as you trust it | It can do anything you can do, unless you use `--sandbox` |

[SECURITY.md](SECURITY.md) says exactly what is and isn't protected.

## Choices worth understanding

- **No framework.** It would hide the parts this project wants to show. Only the screen uses two small packages, `rich` and
  `prompt_toolkit`, and everything else is Python's standard library.
- **One format for all models.** Ollama, Claude and many others accept the same `/chat/completions` requests. So
  another provider is a change of settings, not of code.
- **One tool at a time, and one model call at a time.** That is easy to follow, and a laptop can't do more anyway.
- **Rules in code, not in the prompt.** In our tests a small model regularly ignored or misread instructions. A
  prompt is a request. Code is a rule.
- **Two kinds of tests.** Unit tests with a fake model check the code, for free and in about a minute. Evals
  use the real model and check if the agent does its job.

## How to change something

| You want to | Do this |
|---|---|
| Use another model or provider | Run `harness --setup`. No code is needed |
| Add instructions for a task you do often | Write a [skill](docs/phase-6-skills-and-hooks.md). No code is needed |
| Connect an existing outside tool | Add it to [`mcp.json`](docs/phase-9-mcp.md). No code is needed |
| Always check or block something | Write a [hook](docs/phase-6-skills-and-hooks.md) |
| Add a built-in tool | Add a `Tool` in `Workspace.tools()` in `tools.py`, and a test. It then asks first by default |
| Change what the model is told | Edit `prompt.py`, and run `uv run harness-eval` before and after |
| Test a new kind of task | Add a file to [`evals`](evals) |

[CONTRIBUTING.md](CONTRIBUTING.md) explains how to run the tests.

## What it doesn't do

- It works in one folder at a time, and only in a terminal.
- It has no built-in web search. An MCP server can add that.
- It only connects to MCP servers on your own computer.
