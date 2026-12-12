"""Free AI providers (OpenAI-compatible chat APIs) with fallbacks.

Providers, their order, models and keys come from the server console
(``GET /client/screener-service/config``). Each call tries them in order; on a rate
limit or error it moves to the next. Callers fall back to keywords when all fail.

What the AI sees: public tender listing text (title, department, description) and a
user's interest text. Never company figures (that maths is in engine.py).
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Optional

from .engine import WORK_TYPES


class AIError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def _chat(provider: dict, system: str, user: str, max_tokens: int, timeout: float) -> str:
    body = {"model": provider["model"], "messages": [{"role": "system", "content": system},
                                                     {"role": "user", "content": user}],
            "max_tokens": max_tokens, "temperature": 0, "response_format": {"type": "json_object"}}
    headers = {"Content-Type": "application/json"}
    if provider.get("api_key"):
        headers["Authorization"] = f"Bearer {provider['api_key']}"
    req = urllib.request.Request(provider["base_url"].rstrip("/") + "/chat/completions",
                                 data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise AIError(f"HTTP {e.code} {e.read().decode('utf-8', 'replace')[:200]}", e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AIError(str(e)) from e
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as e:
        raise AIError(f"unexpected answer {str(data)[:200]}") from e


def _json(text: str) -> Any:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    try:
        return json.loads(t)
    except ValueError:
        m = re.search(r"[\[{].*[\]}]", t, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


class AI:
    def __init__(self, providers: list[dict], rpm: int = 20, log: Callable[[str], None] = print,
                 chat: Callable[..., str] = _chat, sleep: Callable[[float], None] = time.sleep):
        self.providers = [p for p in providers if p.get("base_url") and p.get("model")]
        self.min_gap = 60.0 / max(1, int(rpm or 20))
        self.log = log
        self._chat = chat
        self._sleep = sleep
        self._last = 0.0
        self._cool: dict[str, float] = {}  # provider -> time it may be used again
        self.answered: dict[str, int] = {}
        self.errors: list[str] = []

    @property
    def available(self) -> bool:
        return bool(self.providers)

    def ask_json(self, system: str, user: str, max_tokens: int = 4000) -> tuple[Any, str]:
        """-> (parsed JSON, provider name). Raises AIError when every provider failed."""
        last = "no AI provider enabled"
        for p in self.providers:
            name = p.get("name", "?")
            if self._cool.get(name, 0) > time.time():
                continue
            wait = self._last + self.min_gap - time.time()
            if wait > 0:
                self._sleep(wait)
            self._last = time.time()
            try:
                out = _json(self._chat(p, system, user, max_tokens, 90))
                self.answered[name] = self.answered.get(name, 0) + 1
                return out, name
            except AIError as e:
                last = f"{name}: {e}"
                if e.status == 429:
                    self._cool[name] = time.time() + 120
            except ValueError as e:
                last = f"{name}: not JSON ({e})"
            self.errors.append(f"{time.strftime('%H:%M')} {last}"[:200])
            self.errors = self.errors[-20:]
            self.log(f"AI: {last}")
        raise AIError(last)

    # ------------------------------------------------------------ tasks
    def work_types(self, tenders: list[dict], allowed: Optional[list] = None,
                   labels: Optional[dict] = None) -> tuple[dict[int, str], str]:
        """{tender id: work type} for a batch of listings. ``allowed`` / ``labels`` come from the
        server and include the work types added in the console ({"tunnels": "Tunnels"})."""
        types = list(allowed or WORK_TYPES)
        labels = labels or {}
        named = ", ".join(f"{w} ({labels[w]})" if labels.get(w) and labels[w].lower() != w.replace("_", " ")
                          else w for w in types)
        lines = [f'{t["id"]}: {t.get("title") or ""} | {(t.get("work_description") or "")[:200]} | '
                 f'{t.get("dept_name") or ""}' for t in tenders]
        system = ("You label Indian government civil/infrastructure tenders by the main type of work. "
                  f"Allowed types: {named}. Answer with the type key before any brackets. Use 'other' for supplies, services, consultancy "
                  'and anything unclear. Answer JSON: {"items": [{"id": <id>, "type": "<type>"}]}.')
        data, name = self.ask_json(system, "\n".join(lines), max_tokens=60 * len(tenders) + 200)
        out = {}
        for it in (data.get("items") if isinstance(data, dict) else data) or []:
            try:
                tid, wt = int(it.get("id")), str(it.get("type") or "").strip().lower()
            except (TypeError, ValueError, AttributeError):
                continue
            out[tid] = wt if wt in types else "other"
        return out, name

    def interests(self, instructions: str, tenders: list[dict]) -> dict[int, tuple[bool, str]]:
        """{tender id: (matches the user's instructions, one-line reason)}."""
        lines = [f'{t["id"]}: {t.get("title") or ""} | {t.get("dept_name") or ""} | {t.get("location") or ""} | '
                 f'value {t.get("value_text") or "?"}' for t in tenders]
        system = ("A contractor described which tenders interest them. For each tender decide whether it "
                  "matches. Be literal: only what the description asks. Answer JSON: "
                  '{"items": [{"id": <id>, "match": true|false, "reason": "<max 12 words>"}]}.')
        data, _name = self.ask_json(system, f"Interests: {instructions}\n\nTenders:\n" + "\n".join(lines),
                                    max_tokens=60 * len(tenders) + 200)
        out = {}
        for it in (data.get("items") if isinstance(data, dict) else data) or []:
            try:
                out[int(it.get("id"))] = (bool(it.get("match")), str(it.get("reason") or "")[:160])
            except (TypeError, ValueError, AttributeError):
                continue
        return out

    def criteria(self, lines: list[str], tenders: list[dict]) -> dict[int, tuple[Optional[bool], str]]:
        """{tender id: (contractor meets what the listing asks: True / False / None = can't tell, reason)}."""
        rows = [f'{t["id"]}: {t.get("title") or ""} | {t.get("dept_name") or ""} | {t.get("location") or ""} | '
                f'value {t.get("value_text") or "?"}' for t in tenders]
        system = ("You check Indian government tender listings against a contractor's qualifications. For each "
                  "tender answer meets=false only when the listing clearly requires something the contractor "
                  "does not have (a registration class, licence, certificate, region, experience...). Answer "
                  "meets=true when it clearly fits, and null when the listing doesn't say. Be literal; don't guess. "
                  'Answer JSON: {"items": [{"id": <id>, "meets": true|false|null, "reason": "<max 12 words>"}]}.')
        quals = "\n".join(f"- {line}" for line in lines)
        data, _name = self.ask_json(system, f"Contractor's qualifications:\n{quals}\n\nTenders:\n" + "\n".join(rows),
                                    max_tokens=60 * len(tenders) + 200)
        out: dict[int, tuple[Optional[bool], str]] = {}
        for it in (data.get("items") if isinstance(data, dict) else data) or []:
            try:
                meets = it.get("meets")
                out[int(it.get("id"))] = (None if meets is None else bool(meets), str(it.get("reason") or "")[:160])
            except (TypeError, ValueError, AttributeError):
                continue
        return out


def batches(items: list, size: int) -> list[list]:
    size = max(1, int(size or 50))
    return [items[i:i + size] for i in range(0, len(items), size)]


def first_or_none(d: dict, key: Any) -> Optional[Any]:
    return d.get(key)
