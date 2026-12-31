# When something doesn't work

Start with this, in the `ai-harness` folder. It finds most problems and tells you how to fix them:

```shell
uv run harness --check
```

Fix the first `FIX` and run it again, because one problem can cause others.

## Installing

| What you see | What to do |
|---|---|
| `uv` or `ollama` is not recognized, or not found | Close the terminal and open a new one. If you use a terminal inside an editor, restart the editor |
| `git` is not recognized, or not found | Install it. On Windows: `winget install --id Git.Git -e`. Then open a new terminal |
| `Failed to spawn: harness` | You are in another folder. Go to the `ai-harness` folder first |
| `no Modelfile or safetensors files found` | The same: go to the `ai-harness` folder first |

## The model

| What you see | What to do |
|---|---|
| `Could not reach http://localhost:11434` | Ollama is not running. Open the Ollama app, or run `ollama serve` |
| `HTTP 404`, or the model does not exist yet | Run `ollama create ai-harness -f Modelfile` |
| An error that the model needs more system memory | Close other programs, such as a browser with many tabs, and try again |
| It is very slow | 20 to 60 seconds for each step is normal on a laptop without a graphics card. A long file or conversation takes longer. Type `/new` to start with an empty one |
| `No reply after 600 seconds` | Ask for something smaller. Or set `HARNESS_TIMEOUT` to a higher number |
| `Your message is too long for this model` | Put the long text in a file in the workspace, and ask it to read that file |
| It says that it did something, but it didn't | Small models do that. Look for a line with `[tool: ...]`: without it, nothing happened. Ask again in simpler words, or use a stronger model |

## An API key

| What you see | What to do |
|---|---|
| It still uses the local model | The name must be exactly `.env`, in the `ai-harness` folder. Notepad may have made it `.env.txt`. Also remove the `# ` in front of the lines you use |
| `HTTP 401` | The key is wrong, or it is from another provider. If `HARNESS_BASE_URL` is in `.env`, the key must be in there too |
| `HTTP 404` | Check `HARNESS_MODEL`. The provider has to know that exact name |
| `can't be read. Save it as UTF-8 text` | Save the file again in your editor, with the encoding UTF-8 |

## Your own rules, hooks and tools

| What you see | What to do |
|---|---|
| `Problem with your permission rules`, `hooks` or `MCP servers` | The message names the file and the mistake. The harness doesn't start, because guessing would not be safe. If you delete `permissions.json`, you get the standard rules back |
| A skill is `Not usable` | Type `/skills`. It says what is wrong with it |
| An MCP server doesn't work | Type `/mcp` to see the reason. Check that every path in `mcp.json` is a full path |
| Your change has no effect | Restart the harness. It reads these files when it starts |
| `/review` turns into a file path | Git Bash does that on the command line. Use PowerShell, or type it in a chat |

## The sandbox

`--sandbox` stops if it can't protect you. The message says what is missing. [Phase 10](phase-10-sandbox-and-undo.md)
explains how to install it. You can use the harness without it.

## Start again with clean settings

Everything the harness keeps is in the `.ai-harness` folder in your home folder. Rename that folder, and it
starts as if it were new. You can always rename it back.

## Still stuck?

[Open an issue](https://github.com/heetkanani/ai-harness/issues) with what you typed, what you saw, and what
`uv run harness --check` says. Remove private things first, such as your name in a folder path. Never share your API key.
