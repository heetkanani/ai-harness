## Phase 6: skills and hooks

Before this PR, changing how the harness works meant changing its code. Now you can adapt
it with your own files:

- A **skill** is a page of instructions for a kind of task. The **model** follows it.
- A **hook** is a small program of yours that the **harness** always runs at a set moment.

## How a skill is used

This is a real run from testing.

```mermaid
sequenceDiagram
    actor You
    participant H as Harness
    participant M as AI model
    You->>H: Please review stats.py
    H->>M: Your request, and a list of skill names with descriptions
    M->>H: Please give me the skill "review"
    H->>M: The full instructions
    M->>H: Please read stats.py
    H->>M: The file
    M->>H: Two bugs, in the format the skill asks for
    H->>You: The answer
```

Only names and descriptions are always sent. The long instructions are read when they are
needed. You can also start a skill yourself with `/review stats.py`.

## Where hooks run

```mermaid
flowchart TD
    A(["The model asks for a tool"]) --> B{"Your block rules"}
    B -->|blocked| X["It does not run.<br/>The model is told why"]
    B -->|OK| C{"before_tool hooks"}
    C -->|"block, or can't run"| X
    C -->|OK| D{"Allowed by a rule,<br/>or do you say yes?"}
    D -->|No| X
    D -->|Yes| E["The tool runs"]
    E --> F["after_tool hooks<br/>can add text for the model"]
    F --> G(["The model reads the result"])
```

A hook can say no, but it can never say yes for you. A third moment, `after_reply`, runs
after the final answer.

## Keeping it safe

- Skills and hooks only come from `.ai-harness` in your home folder, never from the
  project you work on. A downloaded project can't add any.
- A hook that can't run or takes too long blocks the tool.
- A file name or command from the model can't become code: hooks that would pass it to a shell
  are refused.
- Hooks don't get your API key, and every run is in the log.

## What this PR changes

| File | Change |
|---|---|
| `src/ai_harness/skills.py` | **New.** Reads `SKILL.md` files and offers them to the model |
| `src/ai_harness/hooks.py` | **New.** Reads `hooks.json` and runs your programs |
| `src/ai_harness/agent.py` | Runs hooks around each tool. Keeps a skill's text after a summary |
| `src/ai_harness/tools.py` | One shared way to run programs. Python programs can now also print text such as 日本 on Windows |
| `src/ai_harness/permissions.py` | `use_skill` runs without asking unless a rule says otherwise. A list that appears twice in `permissions.json` is refused |
| `src/ai_harness/prompt.py` | Shows the list of skills to the model |
| `src/ai_harness/sessions.py` | Shows hooks in the log |
| `src/ai_harness/cli.py` | `/skills`, `/hooks` and `/name` |
| `examples/` | **New.** One skill and two hooks to copy |
| `tests/` | **New** tests for skills and hooks |
| `docs/phase-6-skills-and-hooks.md` | Plain-language explainer, with setup steps |

## Testing

- All automatic tests pass: 361 on Windows with Python 3.12 and 3.10, and
  355 on Linux (WSL). The few skipped tests don't apply on that system.
- With the real `qwen3.5:4b` model, each tried once:
  - It chose the `review` skill by itself, found both bugs in a test file and used the skill's format.
  - For an unrelated question it did not use the skill.
  - A hook stopped it from writing an API key, and it offered a placeholder instead.
  - `/review stats.py` worked too.
- A separate review tried to break this. The main problems it found, all fixed here:
  - A hook that used a shell could run a command hidden in a file name, even if you said no.
  - On Windows, a hook could crash on text such as Chinese.
  - A hook stopped with Ctrl+C was missing from the log.
  - With an unusual setting, a project's own `json.py` could run inside your hook.

**Not tested:** Mac, and using a Claude API key.

## Known limits

- A small model may not always choose the right skill. Typing `/name` always works.
- Skills and hooks are read at the start, so restart after a change.
- On Windows, if a hook starts another program in the background, that program can keep running
  after the hook is stopped.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
