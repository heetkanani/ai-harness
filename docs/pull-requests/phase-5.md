## Phase 5: context management

A model can only read a limited amount of text at once. Before this PR, a long
conversation could grow past that limit, and a local model would then **silently forget
the beginning**. Now older messages are replaced by a summary in time.

## How it works

```mermaid
flowchart TD
    A(["Before every request to the model"]) --> B{"Is the context<br/>more than 75% full?"}
    B -->|No| G["Send the request"]
    B -->|Yes| C["The model writes a summary:<br/>what you asked, what was done,<br/>facts, what is left"]
    C --> D{"Did that work?"}
    D -->|Yes| E["The summary replaces the older messages"]
    D -->|No| F["A plain list of your requests<br/>replaces them"]
    E --> G
    F --> G
```

## What is kept

```mermaid
flowchart LR
    subgraph before ["Before: nearly full"]
        direction TB
        a1["Instructions and remembered facts"]
        a2["Older messages and file contents"]
        a3["Newest messages"]
        a4["Your request"]
    end
    subgraph after ["After: lots of space"]
        direction TB
        b1["Instructions and remembered facts"]
        b2["Summary"]
        b3["Newest messages, word for word if they fit"]
        b4["Your request"]
    end
    a1 --> b1
    a2 --> b2
    a3 --> b3
    a4 --> b4
```

The full conversation always stays in the session file. `/log` shows it, and the summary too.

## New commands

| Command | What it does |
|---|---|
| `/context` | Shows how full the context is, and what is using the space |
| `/compact` | Summarizes older messages now |

After each reply you also see a line such as `context 8% full`. If your model can read
more or less than 16,384 tokens, set `HARNESS_CONTEXT_TOKENS`.

## What this PR changes

| File | Change |
|---|---|
| `src/ai_harness/context.py` | **New.** Measures the context and decides what is kept |
| `src/ai_harness/agent.py` | Makes room before each request and asks for the summary |
| `src/ai_harness/sessions.py` | Saves summaries, so `--continue` brings back the shorter conversation |
| `src/ai_harness/cli.py` | `/context`, `/compact` and "context N% full" |
| `src/ai_harness/config.py`, `.env.example` | The `HARNESS_CONTEXT_TOKENS` setting |
| `src/ai_harness/model.py` | Recognizes when a server refuses a request, for example because it is too long |
| `tests/` | **New** context tests |
| `docs/phase-5-context.md` | Plain-language explainer |

## Testing

- All automatic tests pass: 214 on Windows with Python 3.12 and 3.10, and 211 on
  Linux (WSL). The few skipped tests don't apply on that system.
- With the real `qwen3.5:4b` model, each tried once:
  - It read four files with a small limit. A summary was made after the third one, and it then went
    on with the fourth and gave all four totals correctly.
  - After `/compact`, it still knew a room number and a budget, although the file was gone. This run
    was before the review fixes.
- A stress test ran 266 random chats with a fake model that refuses anything too long.
  None of the requests was over the limit.
- A separate review confirmed 9 problems, all fixed or made much less likely here. The main ones:
  - After a crash, later summaries were ignored when continuing.
  - Chinese and similar text was counted too low, so requests could be too long.
  - A fact saved in a chat could disappear from that same chat after a summary.
  - Asking for many files at once could go round in circles.
- Testing with the real model also showed that it started a task again from the beginning after a
  summary. The harness now tells it to do only what is still left.

**Not tested:** Mac, and using a Claude API key.

## Known limits

- A summary loses details. Put details that matter in a file, or use `/remember`.
- A task that needs many big files at the same time can still stop without finishing.
- Writing a summary takes about a minute on a laptop.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
