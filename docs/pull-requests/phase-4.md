## Phase 4: memory

Before this PR, every new conversation started with nothing. Now you can tell the
agent something once, and **every later conversation knows it**.

## How memory works

```mermaid
flowchart TD
    A(["You: remember my exam is on January 14"]) --> B["Model asks to use the remember tool"]
    B --> C{"You see the exact fact.<br/>Save it?"}
    C -->|No| D["Nothing is saved.<br/>The model carries on"]
    C -->|Yes| F[("memory.md<br/>one fact per line")]
    F -->|"read when a conversation starts"| P["Shown to the model first"]
    P --> N(["A new conversation already knows the date"])
    You(["You can also use /remember, /forget<br/>or edit the file"]) --> F
```

The model doesn't learn anything. It is shown its notes at the start of every conversation.

**After merging, run this once** to update your local model's settings:

```shell
ollama create ai-harness -f Modelfile
```

## Context, session and memory

```mermaid
flowchart LR
    M[("Memory<br/>facts, for every conversation")] --> C["Context<br/>what the model sees right now"]
    S[("Session<br/>one saved conversation")] -->|"only with --continue"| C
    U(["Your new message"]) --> C
    C --> AI["AI model"]
```

## Example across two conversations

This is a real run from testing.

```mermaid
sequenceDiagram
    actor You
    participant H as Harness
    participant M as AI model
    participant F as memory.md
    rect rgb(235, 245, 255)
    Note over You,F: First conversation
    You->>H: Remember that my history exam is on January 14, 2027
    H->>M: Your message
    M->>H: Please remember this fact
    H->>You: Allow this?
    You->>H: y
    H->>F: Add one line
    end
    rect rgb(240, 255, 240)
    Note over You,F: A brand new conversation
    H->>F: Read the facts
    You->>H: When is my history exam?
    H->>M: The facts and your question
    M->>H: January 14, 2027
    H->>You: January 14, 2027
    end
```

## Keeping memory safe

A trick saved in memory would affect every later conversation, so:

- You approve the exact text of each fact before it is saved, with invisible characters removed.
- After one "no", the model can't ask to save again during that request.
- The memory tools only exist when your own message mentions remembering or forgetting,
  so text hidden in a file can't trigger them.
- The agent's file tools can't open or change the memory file.
- Each fact is kept to one line, so it can't pretend to be a new rule.

## What this PR changes

| File | Change |
|---|---|
| `src/ai_harness/memory.py` | **New.** Reads, saves and deletes facts |
| `src/ai_harness/prompt.py` | Shows the facts to the model at the start, and clearer rules |
| `Modelfile` | Makes the local model less random, so it makes fewer odd choices |
| `src/ai_harness/cli.py` | `/memory`, `/remember` and `/forget` |
| `src/ai_harness/agent.py` | Carries on after a "no" to saving a fact. A "no" to files and commands still stops |
| `src/ai_harness/tools.py` | Lets each tool say what it acts on, so what you approve is exactly what runs |
| `src/ai_harness/text.py` | **New.** Finds invisible characters that could hide something from you |
| `tests/` | **New** memory tests, and shared test tools moved to `conftest.py` |
| `docs/phase-4-memory.md` | Plain-language explainer |

## Testing

- All automatic tests pass: 188 on Windows with Python 3.12 and 3.10, and 185 on
  Linux (WSL). The few skipped tests don't apply on that system.
- With the real `qwen3.5:4b` model, 8 of 8 tasks passed with the final version, each run once:
  - Four for memory: two questions answered from memory, one fact saved, one forgotten.
  - The four Phase 1 tasks again. They also got faster: fixing a bug took 29 s instead of
    61 s, and adding up a file 55 s instead of 93 s.
- A separate review confirmed 9 problems, all fixed here. The main ones:
  - `/remember` followed by a tab could delete a fact instead of adding one.
  - Invisible characters could be saved without you seeing them.
  - If the file changed while you were deciding, a different fact could be deleted.
  - Two windows saving at the same moment could lose a fact.

**Not tested:** Mac, and using a Claude API key.

## Known limits

- One list of facts is shared by all your folders.
- Facts are sent to whichever AI provider you use, so don't save passwords.
- Memory holds about 6,000 characters. That suits a few dozen facts, not thousands.
- If the model doesn't save something you wanted, `/remember` always works.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
