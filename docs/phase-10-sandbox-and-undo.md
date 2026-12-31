# Phase 10: sandbox and undo

This page explains what Phase 10 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. It asks you before anything
dangerous happens. But people make mistakes too. After thirty questions you may say yes without
reading, or a command does more than you thought.

So a good safety plan has more than one layer. Phase 10 adds two that still help after a wrong "yes":

- A **sandbox** is a closed-off space for commands. While a command runs in there, it can't reach your files outside
  the workspace, or the internet.
- **Undo** takes back the last changes to your files.

Think of a kitchen. Asking first is the sign that says "hot". The sandbox is the oven door, and
undo is the first aid kit.

## The sandbox

Start the harness with `--sandbox`:

```shell
uv run harness -w path/to/folder --sandbox
```

A command that the agent runs can then:

| It can | It can't |
|---|---|
| Read and change files in your workspace | See your other files, such as photos and passwords |
| Use the programs of the system, such as `python3` | Use the internet |
| Make temporary files | Read `.env` files, or change your Git history |

Two kinds of new files are moved to a folder named `from-sandbox-...`, and you see a message about it. A new `.git`
could make Git run a program later, and a new `.env` could change the settings of the harness. Look at them
before you put them back.

We don't build the walls ourselves. That is very hard to do right. The operating system already has
tools for it:

| System | What we use |
|---|---|
| Linux | `bubblewrap`, a small, well-known program |
| Windows | The same `bubblewrap`, inside WSL. That is the Linux that Windows offers for free |
| Mac | `sandbox-exec`, which is part of macOS |

To install it on Windows, run `wsl --install -d Ubuntu` in PowerShell and restart. Then open Ubuntu
and run `sudo apt update && sudo apt install bubblewrap`. On Linux, only the last step is needed.

## Undo

Type `/undo` in a chat. It shows which files the last request changed, asks you, and then puts them
back. Type it again to go back one more request.

It works because the harness makes a copy of each file just before `write_file` changes it. The copies are
kept with the conversation, so `/undo` still works after `--continue`.

## Choices worth understanding

**How do we know the sandbox really works?** Each time it starts, the harness tries to break out of it: it tries to
read a hidden file, write outside the workspace and make a connection. If one of these works, the
harness refuses to start. A lock you never tested only feels safe.

**What if the sandbox isn't installed?** Then `--sandbox` stops with an explanation. It never goes on
without one, because you would think you were safe.

**Why isn't it always on?** Many useful commands need more than your workspace, such as installing a
package from the internet. And on Windows, commands in the sandbox are Linux commands.

**Does it still ask me?** Yes. A command in the sandbox can still delete files in your workspace.

**Why does the model get a message after `/undo`?** It thinks that its change is still there. Without the message, its next step
could be based on a file that no longer looks like that.

**What if I changed the file myself after the agent did?** Undo notices that and warns you, because you would also lose
your own changes.

## Good to know

- `/undo` only covers files changed with `write_file`. It can't take back what a command, a hook or an outside
  tool did. For that, use Git and commit often.
- Commands in the sandbox can't make Git commits, and can't install packages from the internet.
- A secret in a file with another name than `.env` can still be read. So can everything else in your workspace.
- The walls are only there while the command runs. Files that it made or changed in your workspace, such as a script or
  `package.json`, are not safe just because they came from the sandbox. Look at them before you open or run them yourself.
- While a command runs on Windows, other programs can't open your `.env` files or change what is in `.git`. So wait with
  your own Git commands until it is done. A Git hook that you add in that time is moved to `from-sandbox-...` too.
- The sandbox was tested on Windows and Linux, but not on a Mac. If it doesn't work there, the test at the start stops it.
- The sandbox is only for commands. Hooks and MCP servers are programs that you chose yourself, and they run outside it.
- The copies of your last 20 conversations with changes are kept in `.ai-harness/undo`.
- No sandbox is perfect. It makes accidents and simple attacks much less harmful, but don't run
  a program in it that you know is dangerous.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/undo.py` | **New.** Makes the copies and puts them back. Start here |
| `src/ai_harness/sandbox.py` | **New.** Builds the closed-off space and tries to break out of it |
| `src/ai_harness/tools.py` | `run_command` uses the sandbox. `write_file` makes a copy first |
| `src/ai_harness/cli.py` | `--sandbox` and `/undo` |

## Try it yourself

1. Ask it to change a file, say yes, and look at the file. Then type `/undo` and look again.
2. Change the file yourself after the agent did, and type `/undo`. What does it say?
3. Start it with `--sandbox` and ask it to run `ls ~`. What is in your home folder now?
4. Ask it to run a command that needs the internet, such as `curl https://example.com`.
