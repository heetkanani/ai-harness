# Phases 11 to 16: easy to install, safer to use, nicer to look at

Install it once, run `harness --setup`, and type `harness` in any folder. It changes only the lines that need it, shows a real screen with
colors and menus, makes a plan for bigger tasks, and can search a whole project.

| Phase | What it adds | Read more |
|---|---|---|
| 11 Easy setup | `harness --setup` gets the model and your settings ready | [page](https://github.com/heetkanani/ai-harness/blob/main/docs/phase-11-easy-setup.md) |
| 12 Safe file editing | Changes one part of a file, and reads long files in parts | [page](https://github.com/heetkanani/ai-harness/blob/main/docs/phase-12-file-editing.md) |
| 13 A better screen | Live text, colors, menus, and a list of commands | [page](https://github.com/heetkanani/ai-harness/blob/main/docs/phase-13-better-screen.md) |
| 14 Planning | `/plan` shows the steps before anything happens | [page](https://github.com/heetkanani/ai-harness/blob/main/docs/phase-14-planning.md) |
| 15 Search and Git | Finds text in all files, and shows what changed | [page](https://github.com/heetkanani/ai-harness/blob/main/docs/phase-15-search-and-git.md) |
| 16 Publishing | Everything to put it on PyPI. Nothing is published yet | [page](https://github.com/heetkanani/ai-harness/blob/main/docs/phase-16-publishing.md) |

## How the new parts fit in

```mermaid
flowchart TD
    SETUP["harness --setup<br/>(11)"] -->|"model and settings"| H["harness"]
    YOU(["You"]) <--> SCREEN["The new screen<br/>(13)"]
    SCREEN <--> H
    H --> LOOP["The agent loop"]
    LOOP --> PLAN["A plan with steps<br/>(14)"]
    LOOP --> SEARCH["Search and Git<br/>(15)"]
    LOOP --> EDIT["Change only some lines<br/>(12)"]
    SEARCH --> RULES{"Your rules and hooks"}
    EDIT --> RULES
    RULES --> FILES[("Your files")]
```

## Phase 12: what happens when it changes a file

```mermaid
flowchart LR
    A["The model gives the<br/>old and the new lines"] --> B{"Exactly once<br/>in the file?"}
    B -->|"no"| C["Error, with a hint.<br/>It tries again"]
    B -->|"yes"| D["You see only<br/>what changes"]
    D -->|"yes"| E["Saved. /undo can<br/>take it back"]
    D -->|"no"| F["Nothing happens"]
```

Before this, the model wrote the whole file again. In a file of more than about 200 lines it never saw the end, so that part could get lost.
Now it refuses to do that.

## Phase 14: a plan before the work

```mermaid
flowchart LR
    A["/plan and your task"] --> B["It looks around.<br/>Changes are refused"]
    B --> C["You see the steps"]
    C -->|"no"| D["Nothing was changed"]
    C -->|"yes"| E["One step at a time,<br/>and you are still asked"]
```

## Safety

- All your rules and hooks for `write_file` also count for the new edits.
- The search leaves out every file that the model may not read, such as `.env`.
- A downloaded project can contain Git settings that start a stranger's program. Those are switched off or refused, and Git asks first.
- Your saved API key only goes to the server you saved it for. A project's own `.env` is only used after you agree.

## Good to know

- It now needs two packages, `rich` and `prompt_toolkit`, only for the screen. They are installed for you.
- On PyPI it will be called `learn-ai-harness`, because `ai-harness` was taken. The command is still `harness`.
- After merging, run `uv sync` once in your own copy.
- New users start with `docs/try-everything.md`. The README links to it.

## How it was tested

- All automatic tests pass on Windows (956) and Linux (951). Mac is tested by GitHub on this pull request.
- All 9 evals pass with the free local model, one try each.
- The new screen was used with the real model in a real terminal window: search, edit, `/diff`, `/undo`, and stopping with Ctrl+C.
- The steps of [the guide for new users](https://github.com/heetkanani/ai-harness/blob/main/docs/try-everything.md) were done with the real model, except the installation from GitHub, which needs this merged first.
- The package was built, installed in a separate place, and set up with `harness --setup`.
- A separate review found six problems. All are fixed, and each has a test. One example: your API key could follow a server to
  another address.

**Not tested:** using it by hand on a Mac, an online model with a real key, the download of the model in `--setup`, and publishing on PyPI.
