"""Language model providers.

MARCO tries them in this order unless MARCO_PROVIDER picks one:
  1. Ollama on this Mac (free, private, no token limits)
  2. Groq (free tier, needs GROQ_API_KEY)
  3. OpenRouter (free models, needs OPENROUTER_API_KEY)
If none of them answers, the planner falls back to simple built-in rules.
Only the standard library is used, so there is nothing to pip install.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Optional

from marco.config import Settings


class LLMError(RuntimeError):
    pass


def _post_json(url: str, payload: dict, headers: Optional[dict] = None, timeout: int = 120) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        raise LLMError(f"HTTP {e.code} from {url}: {body}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LLMError(f"Could not reach {url}: {e}") from e


def parse_json_reply(text: str) -> dict:
    """Pull the first JSON object out of a model reply, even if it added chatter."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
    raise LLMError("The model did not return valid JSON")


class Provider:
    name = "base"

    def available(self) -> bool:
        raise NotImplementedError

    def chat(self, system: str, user: str, json_mode: bool) -> str:
        raise NotImplementedError

    def complete_json(self, system: str, user: str) -> dict:
        return parse_json_reply(self.chat(system, user, json_mode=True))

    def complete_text(self, system: str, user: str) -> str:
        return self.chat(system, user, json_mode=False)


class OllamaProvider(Provider):
    name = "ollama"

    def __init__(self, url: str, model: str):
        self.url, self.model = url, model

    def available(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.url}/api/tags", timeout=2) as resp:
                tags = json.loads(resp.read().decode())
        except Exception:
            return False
        names = {m.get("name", "") for m in tags.get("models", [])}
        base = self.model.split(":")[0]
        return any(n == self.model or n.split(":")[0] == base for n in names)

    def chat(self, system: str, user: str, json_mode: bool) -> str:
        payload = {
            "model": self.model,
            "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0.1, "num_ctx": 4096},
        }
        if json_mode:
            payload["format"] = "json"
        reply = _post_json(f"{self.url}/api/chat", payload, timeout=300)
        return reply.get("message", {}).get("content", "")


class OpenAICompatibleProvider(Provider):
    """Groq, OpenRouter, or anything else that speaks the OpenAI chat API."""

    def __init__(self, name: str, base_url: str, api_key: str, model: str):
        self.name, self.base_url, self.api_key, self.model = name, base_url, api_key, model

    def available(self) -> bool:
        return bool(self.api_key)

    def chat(self, system: str, user: str, json_mode: bool) -> str:
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        reply = _post_json(
            f"{self.base_url}/chat/completions",
            payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        try:
            return reply["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as e:
            raise LLMError(f"Unexpected reply from {self.name}") from e


def all_providers(s: Settings) -> list[Provider]:
    return [
        OllamaProvider(s.ollama_url, s.ollama_model),
        OpenAICompatibleProvider("groq", "https://api.groq.com/openai/v1", s.groq_api_key, s.groq_model),
        OpenAICompatibleProvider("openrouter", "https://openrouter.ai/api/v1", s.openrouter_api_key, s.openrouter_model),
    ]


def pick_provider(s: Settings) -> Optional[Provider]:
    """Return the provider to use, or None to run on the built-in rules only."""
    if s.provider == "offline":
        return None
    providers = all_providers(s)
    if s.provider != "auto":
        chosen = [p for p in providers if p.name == s.provider]
        if not chosen:
            raise LLMError(f"Unknown MARCO_PROVIDER '{s.provider}'")
        return chosen[0] if chosen[0].available() else None
    for p in providers:
        if p.available():
            return p
    return None
