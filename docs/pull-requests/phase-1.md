## Phase 1: the agent loop and basic tools

An AI model can only read and write text. This phase adds the program around it
(the **harness**) that lets it list files, read them, write them and run
commands, with your approval for anything risky.

The first draft of the code is already on `main`. This PR completes the phase.

## How the parts fit together

```mermaid
flowchart TD
    You([You]) -->|type a task| CLI["cli.py<br/>terminal screen"]
    CLI --> Agent["agent.py<br/>the loop"]
    Prompt["prompt.py<br/>instructions for the model"] --> Agent
    Agent <-->|conversation and replies| Model["model.py<br/>talks to the AI"]
    Config["config.py<br/>settings and API key"] --> Model
    Model <--> AI[("Ollama on your laptop<br/>or a provider with an API key")]
    Agent <-->|tool requests and results| Tools["tools.py<br/>list, read, write, run"]
    Tools <--> Files[("Your workspace folder")]
```

## How the loop works

```mermaid
flowchart TD
    A([You give a task]) --> B["Send the whole conversation to the model"]
    B --> C{"Did it ask for a tool?"}
    C -->|No| Z([Show you the answer])
    C -->|Yes| D{"Does it write a file or run a command?"}
    D -->|No| F["Run the tool"]
    D -->|Yes| E{"Do you approve?"}
    E -->|Yes| F
    E -->|No| G["Tell the model you said no"]
    F --> H["Add the result to the conversation"]
    G --> H
    H --> I{"15 steps used?"}
    I -->|No| B
    I -->|Yes| S([Stop and tell you])
```

If a tool fails, the error goes back to the model as the result, so it can try
something else.

## Example: "When is my history essay due?"

This is a real run from testing.

```mermaid
sequenceDiagram
    actor You
    participant H as Harness
    participant M as AI model
    You->>H: When is my history essay due?
    H->>M: Question, instructions and list of tools
    M->>H: Please run list_files
    H->>M: school/deadlines.txt
    M->>H: Please run read_file on school/deadlines.txt
    H->>M: History essay: Jan 14
    M->>H: It is due on January 14
    H->>You: Your history essay is due on January 14
```

The model only **asks**. The harness **does** the work, which is why it can also refuse.

## What this PR adds

| File | Why |
|---|---|
| `README.md` | How to install and use the project |
| `Modelfile` | Sets up the free local model with room for 16,384 tokens instead of Ollama's 4,096 default |
| `.env.example` | Shows how to use your own API key instead |
| `docs/` | A plain-language explainer for this phase, and this description |
| `src/ai_harness/prompt.py` | Clearer rules, after the models used Linux commands on Windows |
| `src/ai_harness/cli.py` | Shows code with its real indentation when asking for approval |

## Testing

- All 26 automatic tests pass. They use a fake model, so they are free and quick.
- `qwen3.5:4b` completed 4 of 4 real tasks, taking 46 to 93 seconds each. Each was run once.
- `qwen3.5:2b` was not chosen: it saved a total of 75 when the answer was 87.

**Not tested:** using a Claude API key, and running on Mac or Linux.

## Known limits

- A command you approve can do anything you can do on your computer. Phase 2 adds rules for this.
- It forgets the conversation when closed. That comes in Phases 3 and 4.
- Very long conversations can overflow what the model can see. That comes in Phase 5.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
