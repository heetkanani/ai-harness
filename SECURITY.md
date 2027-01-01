# Security

This is a learning project, made by one person in their free time. Use it with care, and
don't rely on it to protect something important.

## Report a problem in private

Please don't open a public issue for a security problem. Instead:

1. Open [this form](https://github.com/heetkanani/ai-harness/security/advisories/new). You need a GitHub account.
2. Describe what happens and how to repeat it. Leave out real keys and private files.

Only you and the maintainer can read it.

Only the newest version gets fixes.

## What it protects against

An AI model can make mistakes, and a text it reads can trick it. So the harness, not the
model, decides what happens:

- It asks you before it changes a file or runs a command, unless your rules allow it.
- Searching and the Git tools never show the model a file that it may not read, and they don't run programs that a project added to its Git settings.
- The file tools can't leave the folder you chose, and can't open `.env` files.
- A project you downloaded can't change your rules, or add skills, hooks or MCP servers. Its `.env` can't choose another model or server
  unless you agree.
- Your saved API key only goes to the server you saved it for, also if that server points to another one. It is not given to commands, hooks and MCP servers, and is not in logs or error messages.
- With `--sandbox`, commands can't change files outside your workspace, see your private files or use the internet.

A way around one of these is a security problem. Please report it.

## What it does not protect against

- **Without `--sandbox`, a command you approve can do anything you can do**, such as deleting files or using the internet.
- With `--sandbox`, a command can still change or delete everything in your workspace.
- Block rules catch common commands, not every way to do the same thing.
- Hooks and MCP servers run with all your rights, also with `--sandbox`. Only use ones you trust.
- With an online model, the provider gets your messages and every file the agent reads.
- Saved conversations, remembered facts and the copies for `/undo` are normal files on your computer.
- The model can be wrong. Check results that matter.
