"""A small MCP server: a program that offers tools to any AI program that speaks MCP.

It reads one JSON message per line from its input and answers with one line on its output.
So never print anything else. If you want to say something to the user, print it to stderr.

The notes are kept in a text file, one per line:  python notes_server.py C:/my/notes.txt
"""

import json
import sys
from pathlib import Path

VERSION = "2026-07-28"  # Every request says which version of MCP it speaks.
OLD_VERSION = "2025-11-25"  # Older programs say it once, with "initialize". We understand both.

NOTES = Path(sys.argv[1] if len(sys.argv) > 1 else "notes.txt")


def tool(name: str, description: str, argument: str, about: str) -> dict:
    """What the model gets to read about a tool. inputSchema describes its arguments."""
    properties = {argument: {"type": "string", "description": about}}
    schema = {"type": "object", "properties": properties, "required": [argument]}
    return {"name": name, "description": description, "inputSchema": schema}


TOOLS = [
    tool("add_note", "Save a short note for later.", "text", "The note, one line."),
    tool("search_notes", "Find saved notes that contain a word.", "word", "The word. Leave empty for all notes."),
]


def use_tool(name: str, arguments: dict) -> str:
    if name == "add_note":
        note = " ".join(arguments["text"].split())
        if not note:
            raise ValueError("The note is empty.")
        with NOTES.open("a", encoding="utf-8") as file:
            file.write(note + "\n")
        return "Saved."
    notes = NOTES.read_text(encoding="utf-8").splitlines() if NOTES.exists() else []
    found = [note for note in notes if arguments["word"].lower() in note.lower()]
    return "\n".join(found) or "No notes found."


def answer(method: str, params: dict) -> dict:
    """The answer to one request: a "result", or an "error" if the request itself is wrong."""
    version = params.get("_meta", {}).get("io.modelcontextprotocol/protocolVersion")
    if version not in (None, VERSION):
        data = {"supported": [VERSION, OLD_VERSION], "requested": version}
        return {"error": {"code": -32022, "message": "Unsupported protocol version", "data": data}}

    # The last two say how long the answer may be remembered (here: not at all) and by whom.
    about = {"resultType": "complete", "ttlMs": 0, "cacheScope": "private"}
    if method == "server/discover":
        return {"result": {**about, "supportedVersions": [VERSION], "capabilities": {"tools": {}}}}
    if method == "initialize":
        server = {"name": "notes", "version": "1.0"}
        return {"result": {"protocolVersion": OLD_VERSION, "capabilities": {"tools": {}}, "serverInfo": server}}
    if method == "ping":
        return {"result": {}}
    if method == "tools/list":
        return {"result": {**about, "tools": TOOLS}}
    if method == "tools/call" and params.get("name") in [tool["name"] for tool in TOOLS]:
        try:
            text, failed = use_tool(params["name"], params.get("arguments", {})), False
        except Exception as error:  # The model reads this, so it can try again in a better way.
            text, failed = f"{type(error).__name__}: {error}", True
        content = [{"type": "text", "text": text}]
        return {"result": {"resultType": "complete", "content": content, "isError": failed}}
    return {"error": {"code": -32601, "message": f"I don't know {method} {params.get('name', '')}".strip()}}


if __name__ == "__main__":
    for line in sys.stdin.buffer:  # Ends when the other program closes our input. Then we stop too.
        message = json.loads(line)
        if "id" in message:  # A message without an id only tells us something.
            reply = {"jsonrpc": "2.0", "id": message["id"], **answer(message["method"], message.get("params", {}))}
            print(json.dumps(reply), flush=True)
