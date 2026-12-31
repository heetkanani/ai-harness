"""The only file that talks to an AI model.

It uses the OpenAI-style `/chat/completions` format because Ollama, Claude and
many other providers all accept it. Switching provider is a settings change.
"""

import http.client
import json
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass

from .config import Config


class ModelError(Exception):
    """The model could not be reached or refused the request."""

    def __init__(self, message: str, refused: bool = False):
        super().__init__(message)
        self.refused = refused  # True if it answered, but didn't accept the request (HTTP 400 or 413).


@dataclass
class Reply:
    message: dict  # The assistant message: text and/or tool requests.
    input_tokens: int = 0  # How much context the model just read.
    output_tokens: int = 0
    cut_off: bool = False  # True if the reply hit the length limit.


class Model:
    def __init__(self, config: Config):
        self.config = config

    def chat(self, messages: list[dict], tools: list[dict]) -> Reply:
        """Send the WHOLE conversation and get one reply. The model keeps no memory."""
        body = {"model": self.config.model, "messages": messages, "tools": tools}
        if self.config.reasoning_effort:
            body["reasoning_effort"] = self.config.reasoning_effort

        data = in_background(lambda: self._post("/chat/completions", body))
        try:
            choice = data["choices"][0]
            raw = choice["message"]
            # Keep only the standard fields, so extras like "reasoning" aren't sent back.
            message = {"role": "assistant", "content": str(raw.get("content") or "")}
            if raw.get("tool_calls"):
                message["tool_calls"] = [
                    {**call, "function": {**call["function"]}} for call in raw["tool_calls"]
                ]
            usage = data.get("usage") or {}
            return Reply(
                message=message,
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
                cut_off=choice.get("finish_reason") == "length",
            )
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise ModelError(f"Unexpected reply from the model server: {self._hide_key(str(data))[:300]}")

    def _hide_key(self, text: str) -> str:
        """Error messages are shown and saved, so the API key must not be in them."""
        key = self.config.api_key
        return text if key in ("", Config.api_key) else text.replace(key, "[key]")

    def _post(self, path: str, body: dict) -> dict:
        request = urllib.request.Request(
            self.config.base_url + path,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.api_key}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            try:
                detail = self._hide_key(error.read().decode("utf-8", "replace"))[:500]
            except (OSError, http.client.HTTPException):
                detail = "(no details)"
            hint = ""
            if error.code == 401:
                hint = "\nCheck HARNESS_API_KEY in your .env file."
            elif error.code == 404:
                hint = (
                    f"\nIs the model name '{self.config.model}' right? For the default local "
                    "model, run: ollama create ai-harness -f Modelfile"
                )
            raise ModelError(
                f"The model server returned HTTP {error.code}: {detail}{hint}", refused=error.code in (400, 413)
            )
        except TimeoutError:
            raise ModelError(f"No reply after {self.config.timeout_seconds} seconds.")
        except urllib.error.URLError as error:
            raise ModelError(
                f"Could not reach {self.config.base_url} ({error.reason}). "
                "If you are using a local model, is Ollama running?"
            )
        except (OSError, http.client.HTTPException, json.JSONDecodeError, UnicodeDecodeError, RecursionError) as error:
            raise ModelError(f"The reply from the model server was damaged or cut off: {type(error).__name__}")
        except ValueError:
            # Python's own message would contain the key, so don't pass it on.
            raise ModelError("HARNESS_BASE_URL or HARNESS_API_KEY is not valid.") from None


def in_background(work):
    """Run `work` in a thread and wait for it in short steps.

    Windows ignores Ctrl+C during one long wait. After Ctrl+C, the model may still
    finish the reply it was writing, but the harness no longer waits for it.
    """
    outcome = {}

    def run():
        try:
            outcome["value"] = work()
        except BaseException as error:
            outcome["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    while thread.is_alive():
        thread.join(0.1)
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]
