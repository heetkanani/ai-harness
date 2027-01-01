# Examples

Small examples to copy and change. The harness only reads your own files from `.ai-harness` in your home folder, so
nothing here does anything until you put it there. `harness --setup` can do that for you. The steps below are for doing it by hand.

| Example | What it shows |
|---|---|
| [`shop`](shop) | A tiny project with a bug, a failing test and an error log, for the [coding examples](../README.md#coding-examples) |
| [`skills/review`](skills/review/SKILL.md) | A **skill**: instructions that make the model check code for bugs |
| [`hooks/no_keys.py`](hooks/no_keys.py) | A **hook** that stops the model from saving something that looks like an API key |
| [`hooks/check_python.py`](hooks/check_python.py) | A **hook** that tells the model about a syntax error in the Python file it just wrote |
| [`mcp/notes_server.py`](mcp/notes_server.py) | An **MCP server**: a small program that gives the model two new tools for notes |
| [`try_all.py`](try_all.py) | Shows phases 5 to 15 with your real model, in a temporary folder. It changes none of your files |

## Try the skill

Run this in the `ai-harness` folder. On Windows, in PowerShell:

```powershell
New-Item -ItemType Directory -Force "$HOME\.ai-harness\skills" | Out-Null
Copy-Item -Recurse examples\skills\review "$HOME\.ai-harness\skills\"
```

On Mac and Linux:

```shell
mkdir -p ~/.ai-harness/skills
cp -r examples/skills/review ~/.ai-harness/skills/
```

Start a chat in a folder with code, and type `/review` and the name of a file.

## Try the hooks and the MCP server

1. Copy [`hooks/hooks.json`](hooks/hooks.json) or [`mcp/mcp.json`](mcp/mcp.json) to the `.ai-harness` folder in your home
   folder. If you already have a file with that name, add the new part to it instead.
2. Open your copy, and replace each `FULL-PATH-TO` with the real folder. Use `/` in the path, also on Windows.
3. Restart the harness, and type `/hooks` or `/mcp` to see if it works.

These are programs that run with all your rights. Read a hook or server before you use it, also when it comes from someone else.

More about them: [skills and hooks](../docs/phase-6-skills-and-hooks.md), and [MCP](../docs/phase-9-mcp.md).

## See everything at once

```shell
uv run python examples/try_all.py        # about 25 minutes on a laptop
uv run python examples/try_all.py 6 9    # only phases 6 and 9 (there is nothing for 11, 13 and 16)
```
