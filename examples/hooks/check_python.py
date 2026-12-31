"""An after_tool hook: checks each Python file the model writes for syntax errors.

What this prints is added to the result the model sees, so the model can fix its own
mistake at once. It only reads the file. It never runs it.
"""

import ast
import json
import sys
from pathlib import Path

details = json.load(sys.stdin)
try:
    ast.parse(Path(details["target"]).read_text(encoding="utf-8-sig"))
except SyntaxError as error:
    print(f"This file has a syntax error on line {error.lineno}: {error.msg}. Fix it.")
