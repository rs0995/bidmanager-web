"""One AI model list for the Bid Agent and the Tender Screener.

The list is the screener's provider rows (setting ``screener_providers``), tried in
order. Every enabled row that can be called is a candidate:

  * rows named ``anthropic`` / ``gemini`` / ``openai`` run on the native paths
    (llm.py / providers.py), so PDF pages and tool chat keep working; their
    ``base_url`` is informational there (the Tender Screener service still uses it);
  * any other row (Groq, OpenRouter, Ollama, ``custom-<slug>`` …) runs on
    ``CompatLLM``: text pages only, OpenAI-compatible tool chat.

``ListLLM`` looks like ``llm.LLM`` to the agent: ``json_call`` falls back down the
list on errors and remembers the row that answered.
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any, Callable

from . import providers
from .llm import LLM, LLMUnavailable
from .openai_compat import DEFAULT_PROVIDERS, CompatLLM

S_PROVIDERS = "screener_providers"
MIGRATED_SETTING = "ai_list_migrated"
NATIVE = providers.PROVIDERS  # ("anthropic", "gemini", "openai")
LEGACY_KEY_SETTINGS = {"anthropic": "bid_agent_api_key", "gemini": "bid_agent_gemini_api_key",
                       "openai": "bid_agent_openai_api_key"}


def _saved(setting: Callable[..., str]) -> list[dict]:
    try:
        raw = json.loads(setting(S_PROVIDERS, "") or "[]")
    except (TypeError, ValueError):
        raw = []
    return [dict(p) for p in raw if isinstance(p, dict) and p.get("name")] if isinstance(raw, list) else []


def load_rows(setting: Callable[..., str]) -> list[dict]:
    """Saved rows first (their order is the fallback order), then defaults not yet configured."""
    saved = _saved(setting)
    names = {p["name"] for p in saved}
    return saved + [dict(d) for d in DEFAULT_PROVIDERS if d["name"] not in names]


def save_rows(put: Callable[[str, Any], None], rows: list[dict]) -> None:
    put(S_PROVIDERS, rows)


def row_key(row: dict) -> str:
    """The row's key; native rows fall back to the container env (ANTHROPIC_API_KEY …)."""
    key = str(row.get("api_key") or "").strip()
    if key or row.get("name") not in NATIVE:
        return key
    return next((os.getenv(k, "").strip() for k in providers.ENV_KEYS[row["name"]] if os.getenv(k, "").strip()), "")


def needs_key(row: dict) -> bool:
    """Native and public (https) endpoints need a key; local ones (Ollama over http) don't."""
    return row.get("name") in NATIVE or str(row.get("base_url") or "").lower().startswith("https://")


def usable(row: dict) -> bool:
    return bool(row.get("enabled")) and bool(row.get("model")) and (bool(row_key(row)) or not needs_key(row))


def runnable(row: dict) -> bool:
    return row.get("name") not in NATIVE or row["name"] in providers.runnable()


def first(rows: list[dict]) -> dict | None:
    """{name, label, model} of the first row the agent would use, or None."""
    r = next((r for r in rows if usable(r) and runnable(r)), None)
    return {"name": r["name"], "label": r.get("label") or r["name"], "model": r.get("model", "")} if r else None


def candidate(row: dict, log: Callable[[str], None]):
    """An LLM-like object for one row. ``chat_model``: the row's model; documents use
    ``doc_model`` when the row sets one."""
    if row["name"] in NATIVE:
        llm = LLM(api_key=row_key(row), model=(row.get("doc_model") or row["model"]), log=log, provider=row["name"])
    else:
        llm = CompatLLM(dict(row, api_key=row_key(row)), log)
    llm.chat_model = row["model"]
    llm.row_name = row["name"]
    llm.row_label = row.get("label") or row["name"]
    return llm


def _has_pdf(content) -> bool:
    return not isinstance(content, str) and any(
        isinstance(b, dict) and b.get("type") == "document" and (b.get("source") or {}).get("type") != "text"
        for b in content or [])


class ListLLM:
    """``llm.LLM``-compatible front for the whole list (fallback on errors)."""

    def __init__(self, rows: list[dict], log: Callable[[str], None] | None = None):
        self.log = log or (lambda _m: None)
        self.candidates = [candidate(r, self.log) for r in rows if usable(r) and runnable(r)]
        self.usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
        for c in self.candidates:
            c.usage = self.usage  # one usage total for the run
        self._i = 0
        self._lock = threading.Lock()

    @property
    def current(self):
        if not self.candidates:
            raise LLMUnavailable("No AI model is set up. Add a model with its key in the AI model list.")
        return self.candidates[self._i]

    @property
    def available(self) -> bool:
        return bool(self.candidates)

    @property
    def supports_pdf(self) -> bool:
        return bool(self.candidates) and getattr(self.current, "supports_pdf", True)

    @property
    def provider(self):
        return getattr(self.current, "provider", "") if self.candidates else ""

    @property
    def model(self) -> str:
        return self.current.model if self.candidates else ""

    @property
    def used_name(self) -> str:
        """``row:model`` of the row in use (the one that answered last)."""
        if not self.candidates:
            return ""
        c = self.current
        return f"{c.row_name}:{c.chat_model if c.row_name not in NATIVE else c.model}"

    def __getattr__(self, name):  # api_key, label, _get_client, count …
        if name.startswith("__") or name in ("candidates", "_i", "_lock", "usage", "log"):
            raise AttributeError(name)
        return getattr(self.current, name)

    def json_call(self, system: str, content, schema: dict, **kw) -> Any:
        if not self.candidates:
            raise LLMUnavailable("No AI model is set up. Add a model with its key in the AI model list.")
        pdf = _has_pdf(content)
        with self._lock:
            start = self._i
        order = list(range(start, len(self.candidates))) + list(range(0, start))
        errors: list[str] = []
        for i in order:
            c = self.candidates[i]
            if pdf and not getattr(c, "supports_pdf", True):
                continue  # PDF pages need a model that reads them
            try:
                out = c.json_call(system, content, schema, **kw)
            except Exception as e:  # fall back down the list
                errors.append(f"{c.row_label}: {str(e)[:200]}")
                self.log(f"{c.row_label} failed ({str(e)[:120]}); trying the next model…")
                continue
            with self._lock:
                self._i = i
            return out
        if not errors:
            raise LLMUnavailable("No model in the AI list can read PDF pages.")
        raise RuntimeError("No AI model in the list answered: " + "; ".join(errors))


def migrate(setting: Callable[..., str], put: Callable[[str, Any], None], legacy_provider: str) -> bool:
    """One-time: copy the Bid Agent's saved keys into the matching rows and switch on the
    row of the agent's current provider (when it has a key), so nothing stops working."""
    if setting(MIGRATED_SETTING, "") == "1":
        return False
    rows = load_rows(setting)
    by_name = {r["name"]: r for r in rows}
    for name, key_setting in LEGACY_KEY_SETTINGS.items():
        key = (setting(key_setting, "") or "").strip()
        row = by_name.get(name)
        if row is not None and key and not str(row.get("api_key") or "").strip():
            row["api_key"] = key
    cur = by_name.get(legacy_provider if legacy_provider in NATIVE else "anthropic")
    if cur is not None and row_key(cur):
        cur["enabled"] = True
    save_rows(put, rows)
    put(MIGRATED_SETTING, "1")
    return True
