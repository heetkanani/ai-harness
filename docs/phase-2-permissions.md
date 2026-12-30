# Phase 2: permissions

This page explains what Phase 2 built and why. You don't need any other background.

## The idea

The harness is the program that runs things for the AI model. The model asks,
for example "run `del old.txt`", and the harness decides if that happens.

In Phase 1 it asked you about every write and every command. That is safe but
tiring, and people who are asked too often start pressing `y` without reading.
Phase 2 lets you write **rules**, so it only asks when it matters.

## The three kinds of rules

| List | What happens |
|---|---|
| `block` | It never runs, and you aren't asked |
| `ask` | You are asked, even if an allow rule also matches |
| `allow` | It runs without asking |

They are checked in that order: **block beats ask, and ask beats allow**. If no
rule matches, it asks you. So forgetting a rule costs you a question, not a file.

## Your rules file

The file is created the first time you run the harness:

- Windows: `C:\Users\<you>\.ai-harness\permissions.json`
- Mac and Linux: `~/.ai-harness/permissions.json`

Example:

```json
{
  "block": ["run_command: del *", "read_file: *.key"],
  "ask": ["write_file: src/*"],
  "allow": ["list_files", "read_file", "write_file: notes/*", "run_command: git status"]
}
```

A rule is a tool name, or a tool name and a pattern. `*` means "anything".

| Rule | Meaning |
|---|---|
| `read_file` | Every use of `read_file` |
| `write_file: notes/*` | Only files in the `notes` folder |
| `run_command: git status` | Only that exact command |

**Prefer exact commands in `allow`.** A rule ending in `*` also allows every
option. For example, `git log` has an `--output` option that can overwrite any
file, so the default rules ask you about that one.

Restart the harness after editing the file. Type `/rules` in a chat to see what
is active. If the file has a mistake, the harness tells you and refuses to start.

## The new approval question

- `y`: yes, this once
- `a`: always for this exact file or command, until you exit
- Enter: no

`a` is never saved to disk. To allow something permanently, edit the rules file.

## Choices worth understanding

**Why isn't this just an instruction to the model?** We tried asking the model
to delete a file. The rule blocked it. The model then wrote that it would "see
if we can work around this restriction", even though it had been told not to.
It failed, because the harness was in charge. A prompt is a request. Only code
can enforce a rule.

**Why is the file in your home folder?** The agent works inside the workspace.
If the rules were there, it could change its own rules. A project you download
could also bring rules that allow everything. The file tools can't open the
rules folder either.

**Why are block and allow matched differently?** Look at
`git status & del notes.txt`. It starts with `git status`, but it also deletes a file.

- Allow rules are strict. If a command has symbols that can join commands, such
  as `&` or `|`, an allow pattern doesn't match and you are asked.
- Block rules are wide. They check every command in the line, including ones
  started through another program, such as `cmd /c del notes.txt`.

## What rules can't do

**Block rules catch common commands, not every possible way to do something.**
A Python script can delete files without using `del`. So:

- Treat `block` as a safety net. The real protection is reading what you approve.
- Be careful with rules like `run_command: python *`. Python can do anything on
  your computer, so that rule allows everything.
- Blocking `read_file: *.key` doesn't stop an approved command from reading that
  file, and the file's name still shows up in `list_files`.

## Problems a security review found

A separate reviewer tried to break the rules before this was finished. The
default rules held, but narrower ones had gaps. All of these are now fixed and
have tests:

| Trick | Fix |
|---|---|
| `git log --output=...` could overwrite any file, even the rules | Now asks you |
| A fake `git.bat` in the workspace ran instead of the real git | The workspace is no longer searched for programs. To run your own script there, use `.\name.bat` |
| Names like `evil.py.` got past a rule for `*.py`, because Windows drops the last dot | Such names are refused |
| Reading `\\server\file` made your computer contact that server | Refused before any lookup |
| The approval question showed the path the model typed, not the real one | Shows the real path |
| A downloaded project's `.env` could send your API key to another server | That key is no longer used with an address from `.env` |

The review also found that `git rm` was wrongly blocked as if it were `rm`.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/permissions.py` | **New.** The rules and how they are checked. Start here. |
| `src/ai_harness/agent.py` | Checks the rules before running any tool |
| `src/ai_harness/tools.py` | Tells the rules which file or command is involved. Protects the settings folder |
| `src/ai_harness/cli.py` | The `a` answer and the `/rules` command |
| `tests/test_permissions.py` | **New.** Includes many attempts to sneak past the rules |

## Try it yourself

1. Run `uv run harness -w playground` and type `/rules`.
2. Ask it to delete a file. It should be blocked without asking you.
3. Ask it to create a file and answer `a`. Ask it to change the same file: no question this time.
4. Add `"write_file: notes/*"` to `allow` in your rules file, restart, and ask
   for a file in `notes`.
