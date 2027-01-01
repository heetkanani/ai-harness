# Phase 15: search and Git

This page explains what Phase 15 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. So far the model could list files and read
them one by one. To answer "where do we use the word *deadline*?", it had to read every file. That is slow, and a
small model forgets what it was doing after a few long files.

Think of a book. You don't read all of it to find one name. You look in the index at the back. Phase 15 gives the model
such an index, and a way to see what changed:

| Tool | What the model gets |
|---|---|
| `search_text` | Every line with a certain text in it, with the file name and line number |
| `git_changes` | Which files changed since the last commit, and what changed in them |
| `git_history` | The last 15 commits: a short number, the date and the title |

**Git** is a program that keeps the history of a project. A **commit** is one saved step in it. The two
Git tools are only there if your folder is part of a Git project and Git is installed.

## Why this needs care

All three tools only read. `search_text` runs **without asking you**, or you would say yes twenty times a day. The Git tools
do ask, because they start Git. But in that question you can't see which files will be shown. So none of them may show something that
`read_file` may not open without asking. Your `.env` file holds passwords, for example. A search for "password" must not print it.

So for every single file, the harness first asks: could the model read this one right now, without a question?

```mermaid
flowchart TD
    A["The model wants to search,<br/>or to see what changed"] --> B["Make a list of the files"]
    B --> C{"For each file:<br/>is it a secret, or a link<br/>that leads outside?"}
    C -->|"yes"| X["Leave it out,<br/>and say that something is missing"]
    C -->|"no"| D{"May read_file open it<br/>without asking you?"}
    D -->|"no, a rule blocks it or wants to ask"| X
    D -->|"no, a hook wants to check it"| X
    D -->|"yes"| E["Show what is in it"]
    X --> F["The result for the model"]
    E --> F
```

The model is told how many files were left out. So it can say "I could not look everywhere" instead of "it isn't there".

## The danger in a downloaded project

Git has a surprise for most people. A project can have its own Git settings, in a hidden folder named `.git`. Some
of these settings are **names of programs that Git must start**. If you download a ZIP file with such a folder, a simple
"what changed?" can run a program that a stranger chose.

| Trick in the `.git` folder | What the harness does |
|---|---|
| A program that looks for changes, makes a diff, or checks a signature | Switched off |
| Hooks, which are programs that Git starts at certain moments | Switched off |
| Filters, which are programs that Git starts for each file | The harness refuses to use Git there, and says why |
| Settings that come from another file | Refused too, because they could hide any of the others |
| A missing file that Git wants to download | Nothing is downloaded |
| "My history is in that other folder", such as a private project of yours | Refused, unless the other folder knows this one |
| "My files are in that other folder", such as your home folder | Ignored |

We tested this with real attacks. Each test makes a bad project, checks that plain Git falls for the trick, and
then checks that the harness doesn't.

## Your own rules

Rules in `permissions.json` also work for the new tools:

```json
{
  "allow": ["list_files", "read_file", "git_changes", "git_history"],
  "block": ["read_file: *.pem", "search_text: drafts/*"]
}
```

- The allow rules let the Git tools run without asking. Only do that if you trust the projects you work on.
- The first block rule is about `read_file`. It also keeps `.pem` files out of searches and changes.
- The second one is only about searching. The model can still open a draft if you ask for it, but never finds one by searching.

You don't have to change anything in a file you already have. Without a rule, the search may run and the Git tools ask.

For yourself, there is `/diff` in the chat. It shows all changes since the last commit. Nothing is left out there, because your
rules are for the model.

## Choices worth understanding

**Why does `search_text` only find plain text?** Programmers often search with patterns, such as `user_\d+`. A small model
makes mistakes in those, and one bad pattern can keep a computer busy for hours. Plain text always works.

**Why is a file left out instead of asking me?** One search can touch a thousand files. Nobody wants a thousand questions. If the
model needs a certain file, it can use `read_file`, and then you are asked.

**Why does the list of changed files come first?** A long result is cut. This way, the model always knows *which* files
changed, and it can ask for one of them.

**Why refuse filters, and not switch them off?** With a filter, the files in the history look different from those in
your folder. Without it, Git would say that everything changed. A wrong answer is worse than none.

**Why does the model get the name of a secret file, but not its content?** "`.env` changed" is useful, and
`list_files` shows the name as well.

## Good to know

- A search gives at most 50 lines and stops after 20 seconds. Files over 2 MB, and files that are not text, are skipped.
- Folders such as `node_modules` and `.venv` are skipped, just as in `list_files`.
- If you have a `before_tool` hook for all tools, both tools leave out every file. Your hook can't check them one by one.
  Add a `when` to the hook to change that.
- The titles of commits are always shown. So don't put passwords in there.
- If you move text from a blocked file to an allowed one, the model can read it there. Rules are about file names.
- Your own Git filters are off in these tools. If you use Git LFS for big files, some may be shown as changed.
- The Git tools don't run in the sandbox, also with `--sandbox`.
- We switched off every trick we could find. But Git's own makers say that a `.git` folder from a stranger is never
  completely safe. That is why the Git tools ask first. If you don't trust a project, say no, or delete that folder before you start.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/search.py` | **New.** The search. Start here |
| `src/ai_harness/git.py` | **New.** The top half decides what may be shown. `Repository` runs Git safely |
| `src/ai_harness/permissions.py`, `hooks.py` | `may_show` decides about one file inside a folder |
| `src/ai_harness/tools.py` | `walk` goes through the folders. `list_files` and the search share it |
| `src/ai_harness/build.py` | Gives the tools to the agent and its helpers |
| `src/ai_harness/cli.py` | `/diff` |
| `tests/test_git.py` | The attacks. Look at `check_attack` |

## Try it yourself

1. Ask "in which files is the word *todo*?" and look at which tool it uses.
2. Make a file `.env` with the word `todo` in it, and ask again. What does the result say?
3. Change a file in a Git project, and ask "what did I change since the last commit?".
4. Add `"read_file: *.md"` to `ask` in `permissions.json`, restart, and ask the same. What is missing now?
5. Type `/diff`, and compare it with what the model got.
6. In a test project, run `git config filter.x.clean cat`, and ask what changed. Then undo it with
   `git config --remove-section filter.x`.
