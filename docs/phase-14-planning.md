# Phase 14: planning

This page explains what Phase 14 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. For a small task, the model can just start. In a
bigger task, a small model often loses track: it forgets the last step, or does one step twice.

People solve this with a list. You write down the steps, and tick them off. Phase 14 gives the model the same: a **plan**.

It also helps you. You see the steps **before** anything happens. That is the best moment to say "no, not like that".

## How you use it

Type `/plan` and your task:

```text
You: /plan add a discount code to cart.py, with a test
  [plan]
  [ ] 1. Add apply_code to cart.py
  [ ] 2. Add a test to test_cart.py
  [ ] 3. Run python -m unittest
Agent: I will add one function and one test, and then run all tests.
Do this plan now? [y/N]
```

If you say yes, it starts, and ticks off each step: `[x]`. If you say no, nothing was changed. You can say what should be
different, or just go on with something else.

Without `/plan`, the model can also make a plan by itself for a task with many changes. Then it starts right away.

```mermaid
flowchart TD
    Y["You: /plan and your task"] --> L["The model looks around<br/>and saves a plan"]
    L -->|"tries to change something"| R["Refused by the harness"]
    R --> L
    L --> Q{"Do this plan now?"}
    Q -->|"no"| N["Nothing was changed"]
    Q -->|"yes"| D["The model does one step"]
    D -->|"changes a file or<br/>runs a command"| A["You are asked, as always"]
    A --> T["It ticks off the step and<br/>sees which one is next"]
    T -->|"steps are left"| D
    T -->|"all done"| E["The answer"]
```

## Choices worth understanding

**How do we know it changes nothing while it plans?** The harness refuses it. While planning, only tools that just look are allowed, such as
`read_file`. Telling the model "don't change anything" is only a request. A check in the code is a rule.

**Does a yes to the plan mean yes to everything?** No. You are still asked before each change and each command. A plan is a few words,
and you can't see from those what exactly will be in the file.

**Why does writing it down help a model?** A model pays the most attention to what it read last. Every time it reports a step, the harness answers
with the next one. So that step is at the end of the conversation again.

**Why does the harness keep the list, and not the model?** In our first version, the model wrote the whole list again after each step.
That took almost a minute each time, and once it ticked off the wrong step. Now it only says "step 1 is done".

**What if the conversation gets too long?** Then older messages are replaced by a summary. The harness adds the plan to that itself, so it can't get lost.

**Can it go on for longer?** Yes. Normally the harness stops after 15 model calls for one request, in case the model goes in circles. With a
plan, that is 40.

## Good to know

- A plan from a small model can be wrong or miss a step. Read it. That is what it is for.
- Ticking off a step is done by the model. It can be wrong, so look at the result too.
- For a small task, `/plan` only costs extra time. Just ask.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/plan.py` | **New.** The tool `update_plan`, and what the model is told. Start here |
| `src/ai_harness/agent.py` | Refuses changes while planning, and allows more steps with a plan |
| `src/ai_harness/cli.py` | `/plan`, and the question before it starts |

## Try it yourself

1. Make a practice copy: `cp -r examples/shop playground`. Start a chat: `uv run harness -w playground/shop`
2. Type `/plan add a function cheapest(prices) to cart.py, with a test`. Look at the plan and say no. Did any file change?
3. Do it again and say yes. Watch how the steps are ticked off.
