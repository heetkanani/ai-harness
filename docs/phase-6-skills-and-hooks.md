# Phase 6: skills and hooks

This page explains what Phase 6 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. Until now,
changing how it works meant changing its code. Phase 6 adds two ways to
adapt it with your own files:

- A **skill** is a page of instructions for a kind of task you do often, such as "how I
  want my code reviewed". The **model** reads it and follows it.
- A **hook** is a small program of yours that runs at a set moment, such as "after
  every file change, check it for mistakes". The **harness** runs it.

| | Skill | Hook |
|---|---|---|
| What is it? | Text with instructions | A program |
| Who acts on it? | The model | The harness |
| Does it always happen? | Usually. A model can forget or misunderstand | Always |
| Good for | How to do something | What must or must never happen |

Think of a new colleague. A skill is the page in the handbook that explains a task. A
hook is the door that only opens with a badge.

## Skills

A skill is a folder with a file called `SKILL.md`:

```text
---
name: review
description: Checks code for bugs. Use when the user asks to review or check a code file.
---
1. Read the whole file with read_file.
2. Look for real bugs only...
```

1. When a chat starts, the model only sees the name and the description.
2. If your request fits, the model calls the `use_skill` tool to get the instructions.
3. It follows them.

So twenty skills cost very little space, because the long texts are only read when
needed. You can also start one yourself: `/review stats.py`.

This is the same file format that Claude Code uses, so simple skills can be shared
between the two.

## Hooks

Hooks are listed in a file called `hooks.json`. There are three moments:

| Moment | When | What your program can do |
|---|---|---|
| `before_tool` | Before a tool runs, and before you are asked | Exit code 0 lets it go on. Anything else blocks it, and what the program prints is the reason |
| `after_tool` | After a tool has run | What it prints is added to what the model reads |
| `after_reply` | After the final answer | What it prints is shown to you |

```json
{
  "after_tool": [
    {"when": "write_file: *.py", "run": ["{python}", "C:/hooks/check_python.py"]}
  ]
}
```

`when` is a rule, written as in `permissions.json`. In `run`, `{python}` is the Python
that runs the harness, and `{target}` becomes the file or command. Your program can also
read all the details, as JSON, from its input.

The order for each tool is now:

**your block rules → before_tool hooks → asking you → the tool runs → after_tool hooks**

A hook can say no, but it can never say yes for you.

## How to use it

Everything lives in the `.ai-harness` folder in your home folder. To try the examples, run
this in PowerShell from the `ai-harness` folder:

```powershell
New-Item -ItemType Directory -Force "$HOME\.ai-harness\skills" | Out-Null
Copy-Item -Recurse examples\skills\review "$HOME\.ai-harness\skills\"
```

For the example hooks, copy `examples/hooks/hooks.json` to `.ai-harness/hooks.json`, and
replace `FULL-PATH-TO` with the folder that contains `ai-harness`. Use `/` in the path, also on Windows.

| Command | What it does |
|---|---|
| `/skills` | Lists your skills, and what is wrong with any that can't be used |
| `/review stats.py` | Uses the skill `review` on what you type after it |
| `/hooks` | Shows your hooks |

Skills and hooks are read when the harness starts, so restart it after a change.

## Choices worth understanding

**Why not from the project folder?** If you download a project, its files could then give
your model instructions, or run programs on your computer. So skills and
hooks only come from your own folder.

**Why does a hook need the full path of a script?** Hooks start in the project
folder. If you only write `check.py`, a downloaded project could bring its own `check.py`.

**Why can't I use `{target}` with `cmd /c` or `sh -c`?** The model chooses the target. A
file could be called `a & delete-everything`, and a shell would run the second part. The
harness refuses such hooks. Read the target from the JSON input instead.

**What if a hook is broken or too slow?** A `before_tool` hook that can't run, or takes
more than 30 seconds, blocks the tool. A broken guard shouldn't leave the door open. If
`hooks.json` has a mistake, the harness doesn't start and tells you what is wrong.

**Does the model need permission to use a skill?** No, because it only reads your own
text. What the skill then asks it to do still follows all your permission rules.

## What testing with a real model taught us

| What we did | What happened |
|---|---|
| Asked to review a file with two bugs | The model chose the skill itself, found both, and used the format from the skill |
| Asked how many functions a file has | It ignored the skill, as it should |
| Asked to save an API key in a file | The hook blocked it, and the model offered a placeholder instead |

## Good to know

- Hooks are real programs with all your rights. Only use hooks you have read.
- A hook sees everything the tool sees, including file contents. The API key of the harness
  is not passed on.
- A small model may not always choose a skill. Typing `/review` always works.
- In Git Bash, `/review` as a task on the command line is changed into a file path. In a chat
  it works, and so does PowerShell.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/skills.py` | **New.** Reads skills and offers them to the model. Start here |
| `src/ai_harness/hooks.py` | **New.** Reads and runs hooks |
| `src/ai_harness/agent.py` | Runs hooks around each tool. Keeps a skill's text after a summary |
| `src/ai_harness/cli.py` | `/skills`, `/hooks` and `/name` |
| `examples/` | **New.** One skill and two hooks to copy |
| `tests/` | **New** tests for skills, for hooks, and for both in the real program |

## Try it yourself

1. Copy the `review` example with the two commands above, start a chat and type `/skills`.
2. Ask "please review" and the name of a Python file. Does it use the skill?
3. Change a line in your copy of `SKILL.md`, restart, and see how the answer changes.
4. Set up the example hooks, and ask it to write a file with `sk-abcdef1234567890abcd` in it.
5. Type `/log` to see the hook in the list of steps.
