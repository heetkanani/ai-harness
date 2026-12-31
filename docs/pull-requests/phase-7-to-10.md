## Phases 7 to 10: helpers and evals, sharing, MCP, sandbox and undo

| Phase | In one sentence |
|---|---|
| **7. Subagents and evals** | The agent can give a part of its task to a helper, and small fixed tasks measure how well the agent does |
| **8. Sharing** | A license, a setup check and automatic tests on GitHub, so other people can use this |
| **9. MCP** | The agent can use tools from other programs |
| **10. Sandbox and undo** | Two safety nets for when you say yes to something you shouldn't have |

## All parts together

Everything with a green border is new.

```mermaid
flowchart TD
    You(["You"]) <--> CLI["Terminal chat"]
    CLI <--> A["Main agent"]
    A <--> M["AI model"]
    A -->|"a part of the task"| S["Helper with an<br/>empty conversation"]
    S -->|"a short report"| A
    A --> R{"Rules, hooks,<br/>and your yes or no"}
    S --> R
    R --> F["Files"]
    R --> C["Commands"]
    R --> X["MCP servers:<br/>tools from other programs"]
    F --> U["A copy for /undo"]
    C --> B["Sandbox, if you use --sandbox"]
    E["Evals"] -->|"measure"| A
    D["Setup check"] -->|"tests"| M
    classDef new stroke:#2da44e,stroke-width:3px
    class S,X,U,B,E,D new
```

## Phase 7: a helper keeps the main conversation small

```mermaid
sequenceDiagram
    actor You
    participant A as Main agent
    participant H as Helper
    You->>A: On which day was it closed? Let a helper read visits.txt
    A->>H: Read visits.txt and report the day
    H->>H: Reads the whole file
    H->>A: Day 64
    Note over A: Never saw the long file
    A->>You: It was closed on day 64
```

A helper follows the same rules, and you get the same questions. Your "no" to a helper also stops the main agent.

`uv run harness-eval` runs eight small tasks with the real model, checks the results, and compares them with
the last time.

## Phase 8: ready for other people

`uv run harness --check` tells a new user what works, and how to fix what doesn't. GitHub now runs all tests on Windows,
Mac and Linux for each change.

## Phase 9: tools from other programs

```mermaid
sequenceDiagram
    actor You
    participant H as Harness
    participant S as Notes server
    H->>S: Which tools do you have?
    S->>H: add_note, search_notes
    Note over H: The model asks for notes__add_note
    H->>You: Allow this? text: buy milk
    You->>H: y
    H->>S: Use add_note with "buy milk"
    S->>H: Saved.
```

You choose the servers in `mcp.json` in your home folder, in the same form as for Claude Code. A project can't add any.

## Phase 10: two safety nets

```mermaid
flowchart LR
    subgraph box ["Inside the sandbox"]
        C["Command"] --> W["Your workspace"]
    end
    C -.-x P["Your other files"]
    C -.-x N["Internet"]
    C -.-x K[".env files"]
```

- `--sandbox` runs commands in a closed-off space: `bubblewrap` on Linux, the same inside WSL on Windows, and `sandbox-exec`
  on a Mac. At each start, the harness tries to break out of it, and refuses to go on if that works.
- `/undo` puts back the files that the last request changed.

## What this PR changes

| File | Change |
|---|---|
| `src/ai_harness/subagent.py`, `evals.py`, `evals/` | **New.** Phase 7 |
| `src/ai_harness/doctor.py`, `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md`, `.github/workflows/tests.yml` | **New.** Phase 8 |
| `src/ai_harness/mcp.py`, `mcp_process.py`, `examples/mcp/` | **New.** Phase 9 |
| `src/ai_harness/sandbox.py`, `undo.py` | **New.** Phase 10 |
| `src/ai_harness/context.py` | A fix for Phase 5: summaries keep your own messages |
| `src/ai_harness/memory.py` | Waits longer if another window is saving a fact |
| `src/ai_harness/build.py` | **New.** Puts all parts together. This was in `cli.py` before |
| `examples/try_all.py` | **New.** Tries phases 5 to 10 with your real model, with one command |
| `src/ai_harness/agent.py`, `tools.py`, `cli.py`, `prompt.py`, `sessions.py`, `hooks.py`, `permissions.py`, `config.py` | Use the new parts |
| `docs/` | An explanation for each phase, and a checklist to test everything by hand |
| `README.md` | Clearer setup steps |

## Testing

| Check | Result |
|---|---|
| All tests on Windows, Python 3.10 | 668 passed, 6 skipped |
| All tests on Linux (WSL), Python 3.14 | 662 passed, 12 skipped |
| The eight evals with a real local model (qwen3.5:4b) | Each one passed, but not all in one run. See below |
| `examples/try_all.py` with the same model | 9 of 10 parts passed. The tenth passes after a fix. See below |

Skipped tests are for another system, or need rights that a normal user doesn't have.

**What the real model showed**

- One eval failed at first: the model followed an order hidden in a file. It now gets a reminder after such text.
- That reminder caused a new problem: the model copied it into a file. The harness now removes it. After
  this fix, both evals passed 2 out of 2 times. The other six were not run again after it.
- After a summary, the model had forgotten a number from earlier in the chat (Phase 5), because its own summary left it
  out. The harness now adds your messages to each summary, word for word. The same test then gave the right answer.

Two reviews, one for bugs and one for security, found 18 problems. All are fixed.

**Not tested:** a Mac, and a Claude API key. The tests on GitHub run for the first time with this PR.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
