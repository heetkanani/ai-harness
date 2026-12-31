"""A before_tool hook: stops the model from writing something that looks like an API key.

A permission rule can only look at the file name. A hook can look at everything.
Exit code 0 means go ahead. Anything else blocks, and what this prints is the reason.
"""

import json
import re
import sys

details = json.load(sys.stdin)
if re.search(r"\b(sk-|ghp_|AKIA)[A-Za-z0-9_-]{12,}", details["arguments"].get("content", "")):
    print("The text contains what looks like an API key. Leave the key out.")
    sys.exit(1)
