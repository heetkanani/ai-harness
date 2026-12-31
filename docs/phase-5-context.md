# Phase 5: context management

This page explains what Phase 5 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. The model
has no memory between messages, so the harness sends it the **whole conversation
again** with every request. Everything the model gets to read is called its **context**.

A model can only read a limited amount at once. It is measured in **tokens**, which
are pieces of words. As a rough guide, 1,000 tokens is about 750 English words. Our
local model is set to 16,384 tokens.

A few big files can fill that. And then:

- A local model silently loses the oldest part. It forgets what you asked, without
  telling you.
- An online model refuses the request with an error.

Phase 5 makes sure that this doesn't happen.

## How it works

A good comparison is a desk. When it is nearly full, you don't throw papers off at
random. You write one page of notes, put the old papers away, and keep the page.

1. **Measure.** Before each request, the harness checks how full the context is.
2. **Summarize.** Above 75%, it asks the model to write a summary: what you asked for,
   what was done, important facts, and what is left to do.
3. **Replace.** The summary takes the place of the older messages. The newest ones
   are kept word for word if they fit.
4. **Continue.** If this happens in the middle of a task, your request is repeated
   after the summary, so the model always knows what it is working on.

## How to use it

It works by itself. You see how full the context is after every reply:

```text
[model: read 1278 tokens, wrote 80, 18.1s, context 8% full]
```

| Command | What it does |
|---|---|
| `/context` | Shows what is using the space |
| `/compact` | Summarizes now, for example before you start a new part of a task |
| `/new` | Starts empty. The best choice when you change the subject |

If you use an online model that can read more, set `HARNESS_CONTEXT_TOKENS` in your
`.env` file. For the local model, this number and `num_ctx` in the `Modelfile` must be
the same.

## Choices worth understanding

**Why 75% and not 100%?** The model's reply and the next file also need space. And
to write a summary, the model must still be able to read everything.

**What is always kept?** The instructions, your remembered facts, and the request
being worked on. Only older messages are replaced.

**Is anything lost?** Yes, details. A summary is shorter than what it replaces, so
something small may be missing. If an exact detail matters, put it in a file or
use `/remember`. The full conversation always stays in the session file, and `/log`
shows what the summary said.

**How does it know the number of tokens?** The model reports the exact number with
each reply. Only what was added since then is estimated, a bit too high on purpose.

**What if the model can't write a summary?** Then the harness uses a plain list of what
you asked for. That is less helpful, but the conversation can go on.

**Why is a summary slow on a laptop?** The model has to write a few hundred words. The
request is placed at the end of the conversation, because then a local model
doesn't have to read everything again. That saves a lot of time.

## What testing taught us

| What we saw | What it taught us |
|---|---|
| Summarizing a very short chat made it longer | `/compact` now does nothing if there is too little to gain |
| A fact saved with "remember that..." disappeared from the same chat after a summary | After a summary, the remembered facts are read again |
| After a crash, a later summary was ignored when continuing | A crash leaves a request without an end, so that case needs its own rule |
| Chinese text uses up to one token per character, not one per three | An estimate that is right for English can be far off for other languages |
| In the middle of a task, the model started again from the beginning after a summary, although the summary was right | Repeating your request was not enough. The harness now says: do only what is still left |
| You told it a number, and the summary left it out because it had nothing to do with the task | Don't let the model decide what matters to you. The harness now adds your own messages to each summary itself (added with Phase 10) |
| Asking for six files in one go filled the context before the model had read any of them | Results that don't fit are not fetched. The model is told to ask one at a time |

## Good to know

- A task that needs many big files at the same time can still fail, because
  they can't all fit. Ask for it in smaller parts.
- Your own messages stay in a summary word for word, but only the first 300 characters of each, and the
  oldest go first if there are many. Say "remember that..." for facts that must never get lost.
- One message from you can use at most 40% of the context. Put longer text in a file.
- With an online model you pay for every token, so a shorter context is also cheaper.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/context.py` | **New.** Measures, and decides what is kept. Start here |
| `src/ai_harness/agent.py` | Makes room before each request, and asks for the summary |
| `src/ai_harness/sessions.py` | Saves summaries, so continuing later also works |
| `src/ai_harness/cli.py` | `/context` and `/compact` |
| `src/ai_harness/config.py` | The `HARNESS_CONTEXT_TOKENS` setting |
| `tests/test_context.py` | **New.** |

## Try it yourself

1. Start a chat and type `/context`.
2. Ask it to read a file, then type `/context` again. What grew?
3. Ask a few more questions, type `/compact`, and look at the number again.
4. Ask about something from the beginning. Does it still know?
5. Type `/log` to read the summary.
