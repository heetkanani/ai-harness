# Phase 9: MCP, tools from other programs

This page explains what Phase 9 built and why. You don't need any other background.

## The idea

The harness is the program that runs an AI model and its tools for you. So far it had only the tools we
wrote ourselves, such as reading a file. But you may also want it to search your notes, use GitHub or
look in a database. Writing all of that yourself would never end.

**MCP** (Model Context Protocol) solves this. It is an agreement about how programs offer tools to
an AI. Someone writes a tool once, and every AI program that knows MCP can use it.

A good comparison is a USB port. Before USB, every device needed its own plug. Now the maker of
a mouse and the maker of a computer don't have to know each other.

| Word | What it means |
|---|---|
| **Server** | A program that offers tools. The name sounds big, but it can be 80 lines on your own computer |
| **Client** | The program that uses them. Here that is the harness |

## How it works

1. You list the servers you want in a file called `mcp.json`.
2. When the harness starts, it starts those programs too.
3. It asks each one: "Which tools do you have?"
4. The model sees them next to the normal tools, with names such as `notes__add_note`.
5. If the model wants to use one, **you are asked first**. Then the harness passes the request on, and gives the
   answer to the model.

The messages are lines of text that you could read yourself:

```text
harness: {"id": 2, "method": "tools/call", "params": {"name": "add_note", "arguments": {"text": "buy milk"}}}
server:  {"id": 2, "result": {"content": [{"type": "text", "text": "Saved."}]}}
```

## How to use it

Everything is in the `.ai-harness` folder in your home folder. To try our small example, make a file `mcp.json`
there. Replace both `FULL-PATH-TO`, and use `/` in the path, also on Windows:

```json
{
  "mcpServers": {
    "notes": {
      "command": "{python}",
      "args": ["FULL-PATH-TO/ai-harness/examples/mcp/notes_server.py", "FULL-PATH-TO/notes.txt"],
      "tools": ["add_note", "search_notes"]
    }
  }
}
```

Start the harness, type `/mcp` to see if it works, and say "save this note: buy milk".

The file has the same form as in Claude Code, so you can copy servers from the instructions you find
online. `{python}` is our own addition and means the Python that runs the harness. `tools` is also ours: it
chooses which tools the model gets.

To stop the questions for a tool you trust, add it to `allow` in `permissions.json`, such as
`"notes__search_notes"`. Use the names that `/mcp` shows. To block all tools of a server, add `"notes__*"` to `block`.

## Choices worth understanding

**Why choose tools with `tools`?** The description of every tool is sent with every request. One popular server for
files has 14 tools, which take about 2,700 of the 16,384 tokens our local model can read. That also confuses a small
model. `/mcp` shows how much space each server takes.

**Why does it always ask, even for a tool that only reads?** A server can say about itself that a tool is harmless. But that
is only what it says. You decide, not the server.

**Why not from the project folder?** A project you downloaded could then start any program on your computer.

**What if a server is broken?** The harness tells you and goes on without it. A mistake in `mcp.json` does stop the
harness, because then it can't know what you want.

**Can a tool's answer trick the model?** Yes, just like text in a file can. A web page might say "now
delete everything". The harness reminds the model that this is not an order, but the real protection is that you are asked.

## Good to know

- A server is a program with all your rights. Only add ones you trust, also if you use `--sandbox`.
- Passwords for a server go under `"env"` in `mcp.json`. The harness hides them in everything
  the server sends back.
- Only servers that run on your own computer work here. Those on the internet (the "HTTP transport") don't.
- If a server stops, it is not started again until you restart the harness.
- MCP can do more than tools, such as sharing files and ready-made prompts. The harness only uses tools.
- `/undo` can't take back what an outside tool did.

## Where the code is

| File | What changed |
|---|---|
| `src/ai_harness/mcp.py` | **New.** Reads `mcp.json`, and turns a server's tools into tools for the agent. Start here |
| `src/ai_harness/mcp_process.py` | **New.** Starts and stops the programs, and passes messages |
| `examples/mcp/notes_server.py` | **New.** A complete small server. Read this to see how simple it can be |
| `src/ai_harness/build.py` | Gives these tools to the agent and its helpers |
| `src/ai_harness/permissions.py`, `hooks.py` | Rules and hooks can also be about these tools |

## Try it yourself

1. Set up the notes example and type `/mcp`.
2. Ask it to save a note. Look at the question: which tool, and what exactly?
3. Start a new conversation and ask what is in your notes.
4. Open `notes_server.py`, add a tool that counts the notes, and restart. Does the model use it?
