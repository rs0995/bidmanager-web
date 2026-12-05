"""OpenAI-compatible chat providers (Groq, Google Gemini, OpenRouter, Ollama …).

The rows of the one AI model list (ai_list.py) that aren't anthropic / gemini /
openai run here, for the Bid Agent and the Tender Screener, plus the console's
provider test. ``CompatLLM`` offers the same
``json_call`` interface as ``llm.LLM`` so the Bid Agent's criteria reader can run
on any of these providers (text pages only: ``supports_pdf = False``).

Standard library only (urllib), so the server needs no new dependency.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

# Pre-filled in the console; the operator can change models and URLs.
DEFAULT_PROVIDERS = [
    {"name": "anthropic", "label": "Claude (Anthropic)", "base_url": "https://api.anthropic.com/v1",
     "model": "claude-sonnet-5-5", "enabled": False},
    {"name": "openai", "label": "ChatGPT (OpenAI)", "base_url": "https://api.openai.com/v1",
     "model": "gpt-5-mini", "enabled": False},
    {"name": "groq", "label": "Groq (free tier)", "base_url": "https://api.groq.com/openai/v1",
     "model": "openai/gpt-oss-120b", "enabled": False},
    {"name": "gemini", "label": "Google Gemini (free tier)",
     "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash",
     "enabled": False},
    {"name": "openrouter", "label": "OpenRouter (:free models)", "base_url": "https://openrouter.ai/api/v1",
     "model": "openai/gpt-oss-120b:free", "enabled": False},
    {"name": "ollama", "label": "Ollama (Mac mini)", "base_url": "http://mac-mini:11434/v1",
     "model": "qwen3.5:9b", "enabled": False},
]


class ProviderError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def chat(provider: dict, messages: list[dict], *, json_mode: bool = True, max_tokens: int = 4000,
         timeout: float = 60.0) -> str:
    """One chat completion; returns the assistant text. Raises ProviderError."""
    url = provider["base_url"].rstrip("/") + "/chat/completions"
    body: dict[str, Any] = {"model": provider["model"], "messages": messages, "max_tokens": max_tokens,
                            "temperature": 0}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if provider.get("api_key"):
        headers["Authorization"] = f"Bearer {provider['api_key']}"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise ProviderError(f"{provider.get('name')}: HTTP {e.code} {detail}", e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ProviderError(f"{provider.get('name')}: {e}") from e
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as e:
        raise ProviderError(f"{provider.get('name')}: unexpected answer {str(data)[:200]}") from e


def parse_json(text: str) -> Any:
    """JSON from a model answer (tolerates ```json fences and text around it)."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except ValueError:
        m = re.search(r"[\[{].*[\]}]", t, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


class CompatLLM:
    """``llm.LLM``-like adapter for one OpenAI-compatible provider."""

    supports_pdf = False

    def __init__(self, provider: dict, log: Callable[[str], None] = lambda _m: None):
        self.provider = provider
        self.model = f"{provider.get('name')}:{provider.get('model')}"
        self.log = log
        self.usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return bool(self.provider.get("base_url") and self.provider.get("model"))

    def count(self, msg=None) -> None:
        with self._lock:
            self.usage["calls"] += 1

    def json_call(self, system: str, content, schema: dict, *, effort: str = "medium", max_tokens: int = 32000) -> Any:
        if not isinstance(content, str):
            content = "\n\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
        prompt = (f"{system}\n\nAnswer with JSON only, matching this JSON schema:\n"
                  f"{json.dumps(schema, separators=(',', ':'))}")
        last: Exception | None = None
        for attempt in range(3):
            try:
                text = chat(self.provider, [{"role": "system", "content": prompt},
                                            {"role": "user", "content": content}],
                            max_tokens=min(max_tokens, 16000), timeout=180)
                self.count()
                return parse_json(text)
            except ProviderError as e:
                last = e
                if e.status == 429:
                    time.sleep(20 * (attempt + 1))
                    continue
                raise
            except ValueError as e:
                last = e
                continue
        raise RuntimeError(f"{self.model}: no usable answer ({last})")


    def chat_session(self, system: str, tools: list[dict], grounding: list | None, messages: list[dict],
                     usage: dict | None = None):
        """A tool-calling chat over this provider's /chat/completions (the Bid Agent chat).
        PDF pages can't be sent here: only text grounding is kept."""
        text_only = []
        for b in grounding or []:
            src = b.get("source") or {}
            if b.get("type") == "text":
                text_only.append(b)
            elif b.get("type") == "document" and src.get("type") == "text":
                text_only.append({"type": "text", "text": f"===== {b.get('title') or 'Document'} =====\n"
                                                          f"{src.get('data', '')}"})
        return CompatChat(self.provider, system, tools, text_only or None, messages, usage=usage)


def _compat_chat_class():
    from . import providers

    class _CompatChat(providers.OpenAIChat):
        """providers.OpenAIChat pointed at any OpenAI-compatible base URL (key optional)."""

        def __init__(self, provider: dict, system, tools, grounding, messages, usage=None):
            super().__init__(provider.get("api_key") or "", provider["model"], system, tools, grounding, messages,
                             usage=usage)
            self.url = provider["base_url"].rstrip("/") + "/chat/completions"
            if not provider.get("api_key"):
                self.headers.pop("Authorization", None)

    return _CompatChat


def CompatChat(provider: dict, system, tools, grounding, messages, usage=None):
    return _compat_chat_class()(provider, system, tools, grounding, messages, usage=usage)


class NotedLLM:
    """Wraps an LLM so every call carries the operator's note for this training item
    (e.g. "criteria are in NIT clause 4; ignore the JV clause")."""

    def __init__(self, inner, note: str):
        self._inner = inner
        self._note = (note or "").strip()

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def json_call(self, system: str, content, schema: dict, **kw):
        if self._note:
            system = f"{system}\n\nNote from the person who chose this tender: {self._note}"
        return self._inner.json_call(system, content, schema, **kw)


LIBRARY_GOLD_CHARS = 6000


def library_text(entry, with_gold: bool) -> str:
    """The department library entry as prompt text (profile, and the gold example if asked)."""
    if not entry:
        return ""
    import json

    out = []
    profile = (entry.get("profile") or "").strip()
    if profile:
        out.append("How this department's tenders are laid out:\n" + profile[:4000])
    gold = entry.get("gold")
    if with_gold and gold:
        raw = json.dumps(gold, ensure_ascii=False, indent=1)
        if len(raw) > LIBRARY_GOLD_CHARS:
            raw = raw[:LIBRARY_GOLD_CHARS] + "\n... (example trimmed)"
        out.append("A checked example of criteria read from an earlier tender of this department:\n" + raw)
    if not out:
        return ""
    name = entry.get("dept_name") or entry.get("dept_key") or "this department"
    return (f"Reference from earlier tenders of {name}. Use it to find and structure the criteria: "
            "follow the layout hints, but take every value only from this tender's documents and "
            "never copy figures from the example.\n\n" + "\n\n".join(out))


class LibraryLLM:
    """Wraps an LLM so its calls carry the approved department library entry: the profile on
    every call, the gold example on the criteria read. Plain text, so any model can use it."""

    def __init__(self, inner, entry):
        self._inner = inner
        self._entry = entry

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def json_call(self, system: str, content, schema: dict, **kw):
        if self._entry:
            from .criteria import CRITERIA_SCHEMA

            extra = library_text(self._entry, with_gold=schema is CRITERIA_SCHEMA)
            if extra:
                system = f"{system}\n\n{extra}"
        return self._inner.json_call(system, content, schema, **kw)
