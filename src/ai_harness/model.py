"""The only file that talks to an AI model.

It uses the OpenAI-style `/chat/completions` format because Ollama, Claude and
many other providers all accept it. Switching provider is a settings change.
"""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from .config import Config


class ModelError(Exception):
    """The model could not be reached or refused the request."""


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

        data = self._post("/chat/completions", body)
        try:
            choice = data["choices"][0]
            raw = choice["message"]
        except (KeyError, IndexError, TypeError):
            raise ModelError(f"Unexpected reply from the model server: {str(data)[:300]}")

        # Keep only the standard fields, so extras like "reasoning" aren't sent back.
        message = {"role": "assistant", "content": raw.get("content") or ""}
        if raw.get("tool_calls"):
            message["tool_calls"] = raw["tool_calls"]

        usage = data.get("usage") or {}
        return Reply(
            message=message,
            input_tokens=usage.get("prompt_tokens") or 0,
            output_tokens=usage.get("completion_tokens") or 0,
            cut_off=choice.get("finish_reason") == "length",
        )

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
            detail = error.read().decode("utf-8", "replace")[:500]
            hint = ""
            if error.code == 401:
                hint = "\nCheck HARNESS_API_KEY in your .env file."
            elif error.code == 404:
                hint = (
                    f"\nIs the model name '{self.config.model}' right? For the default local "
                    "model, run: ollama create ai-harness -f Modelfile"
                )
            raise ModelError(f"The model server returned HTTP {error.code}: {detail}{hint}")
        except TimeoutError:
            raise ModelError(f"No reply after {self.config.timeout_seconds} seconds.")
        except urllib.error.URLError as error:
            raise ModelError(
                f"Could not reach {self.config.base_url} ({error.reason}). "
                "If you are using a local model, is Ollama running?"
            )
        except (ConnectionError, json.JSONDecodeError) as error:
            raise ModelError(f"The connection to the model server failed: {error}")
