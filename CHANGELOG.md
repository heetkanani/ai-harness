# Changelog

What changed in each version, newest first. To see your version, run `harness --version`.

## 0.2.0 (not released yet)

**New**

- Setup: `harness --setup` asks a few questions, and gets your model, your settings and a few examples ready. After that, `harness`
  works in every folder.
- Safer file changes: the agent can replace one part of a file instead of writing all of it again, and can read a long
  file in parts.
- A better screen: you see an answer while it is being written, changes in red and green, menus with arrow keys, and a list of
  commands after `/`. `--plain` gives you the old one.
- Planning: with `/plan`, the agent first looks around and shows you a plan, before it changes anything.
- Search and Git: the agent can search in all files, and see Git changes and history. Files it may not read are left out. For
  yourself, there is `/diff`.
- Installing: you can install it from PyPI as `learn-ai-harness`. `harness --version` shows which version you have.

**Changed**

- A `.env` file in the folder where you start only counts after you say that you trust it. Before this, a downloaded project could
  send your chat to another server. Your own settings are now in `settings.env`.
- Ctrl+C really stops a local model. Before, it went on writing in the background.
- The agent can't replace a file any more that is too long for it to see at once, or that isn't UTF-8 text.
- If you save a file yourself while the agent asks to replace it, your version stays.
- Your API key is no longer sent along when a server points to another address.
- It now needs two other packages, `rich` and `prompt_toolkit`, for the better screen. They are installed for you.
  Before this, it only used what comes with Python.

## 0.1.0 (2026-12-31)

The first version. It was only on GitHub, not on PyPI.

- The agent loop, with tools to read, list and write files and to run commands.
- Permissions: it asks before it changes something, and you can set your own rules.
- Saved conversations that you can continue, and a log of every step.
- Memory: facts it remembers in every later conversation.
- Older messages are summarized when the conversation gets too long for the model.
- Skills, which are your own instructions, and hooks, which are your own checks.
- Helpers for a part of a task, and evals that measure how well the agent does.
- Sharing: a setup check with `harness --check`, automatic tests and an open license.
- MCP: tools from other programs.
- A sandbox for commands, and `/undo` for file changes.
