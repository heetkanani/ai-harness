## Phase 3: sessions and logs

Before this PR, closing the harness lost the whole conversation. Now every step
is saved to a file as it happens, so you can **continue later** and **see exactly
what the agent did**.

## How saving and resuming work

```mermaid
flowchart TD
    You([You send a request]) --> Loop["agent.py<br/>the loop"]
    Loop -->|"each step, as it happens"| Save["sessions.py<br/>NEW: adds one line"]
    Save --> File[("One file per conversation<br/>in your home folder")]
    File -->|"--continue or --resume"| Load["Read the finished requests back"]
    Load --> Messages["The message list"]
    Messages -->|"sent again with your next question"| Model["AI model"]
    File -->|"--log or /log"| Story["Readable list of steps"]
```

The model has no memory of its own. Resuming just means sending it the old messages again.

## What gets saved during one request

```mermaid
sequenceDiagram
    actor You
    participant H as Harness
    participant M as AI model
    participant F as Session file
    You->>H: When is my history essay due?
    H->>F: turn_start and your message
    H->>M: The conversation
    M->>H: Please run read_file
    H->>F: model time and tokens, then its request
    H->>F: permission: allowed, and by which rule
    Note over H: Only now does the tool run
    H->>F: the result
    H->>M: The conversation with the result
    M->>H: January 14
    H->>F: the answer and turn_end
    H->>You: January 14
```

The decision is saved **before** the tool runs. If it can't be saved, the tool doesn't run.

## What happens if something goes wrong

```mermaid
flowchart TD
    A["You resume a conversation"] --> B{"Did this request finish?"}
    B -->|Yes| C["Load its messages"]
    B -->|"No: crash, error or Ctrl+C"| D["Leave it out, but keep it in the log"]
    C --> E(["Continue the conversation"])
    D --> E
```

## "No" now means stop

While testing, the model was told "no" and then asked for the same thing through a
different tool. Now the request ends when you say no.

```mermaid
flowchart LR
    A["Model asks to write a file"] --> B{"You say no"}
    B -->|Before| C["Model tries again with a command"]
    B -->|Now| D(["Harness stops and asks what you want instead"])
```

## New commands

| Command | What it does |
|---|---|
| `--continue` or `-c` | Continue the last conversation in this folder |
| `--resume ID` | Continue a specific one |
| `--sessions` | List saved conversations |
| `--log ID`, or `/log` in a chat | Show every step |

## What this PR changes

| File | Change |
|---|---|
| `src/ai_harness/sessions.py` | **New.** Saves, loads and shows sessions |
| `src/ai_harness/agent.py` | Reports each step so it can be saved. Stops when you say no |
| `src/ai_harness/model.py` | Ctrl+C works while waiting for the model on Windows. Clear errors for damaged replies |
| `src/ai_harness/tools.py` | Protects the settings folder even if its name is typed in different case |
| `src/ai_harness/cli.py` | The new options and `/log` |
| `tests/test_sessions.py` | **New.** Includes crashes, interruptions and damaged files |
| `docs/phase-3-sessions-and-logs.md` | Plain-language explainer |

## Testing

- All 153 automatic tests pass on Windows with Python 3.12 and 3.10. On Linux (WSL),
  149 pass and 4 are skipped, 3 of them because they only apply to Windows.
- With the real `qwen3.5:4b` model: asked a question, closed the program, continued,
  and it knew what had been asked. Also answered "no" and it stopped. Each was run once.
- Two separate reviews tried to lose conversations and leak data. The main problems
  they confirmed are fixed here:
  - Two windows on one conversation could mix it up. Now only one can open it.
  - An API key could be saved as part of an error message.
  - The log cut off long commands, which could hide what ran.
  - A tool name could add fake lines to the log.
  - One damaged file stopped every conversation from opening.
  - Ctrl+C did nothing on Windows while waiting for the model.

**Not tested:** Mac, and using a Claude API key.

## Known limits

- Session files are plain text and include the contents of files the agent read.
  They stay on your computer and are never deleted automatically.
- After Ctrl+C, a local model may still finish its reply in the background, so the next
  answer can take longer.
- A new conversation still starts with nothing. Memory comes in Phase 4.
- Resuming a very long conversation can overflow what the model can see. That comes in Phase 5.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
