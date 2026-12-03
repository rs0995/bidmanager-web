"""Calls to the BidManager backend (``/client/screener-service/*``, header x-screener-key)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class ServerError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class Server:
    def __init__(self, base_url: str, key: str, timeout: float = 60):
        self.base = base_url.rstrip("/") + "/client/screener-service"
        self.key = key
        self.timeout = timeout

    def _call(self, method: str, path: str, body: Any = None, params: dict | None = None,
              timeout: float | None = None) -> Any:
        url = self.base + path + (("?" + urllib.parse.urlencode(params)) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"x-screener-key": self.key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace") or "null")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise ServerError(f"{method} {path}: HTTP {e.code} {detail}", e.code) from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ServerError(f"{method} {path}: {e}") from e

    def config(self) -> dict:
        return self._call("GET", "/config")

    def feed(self, mode: str, after_id: int, limit: int = 500) -> dict:
        return self._call("GET", "/feed", params={"mode": mode, "after_id": after_id, "limit": limit})

    def post_results(self, facts: list[dict], results: list[dict]) -> dict:
        return self._call("POST", "/results", {"facts": facts, "results": results})

    def heartbeat(self, info: dict) -> dict:
        return self._call("POST", "/heartbeat", info)

    def training(self, status: str) -> dict:
        return self._call("GET", "/training", params={"status": status})

    def read_criteria(self, training_id: int) -> dict:
        # Reading a tender's criteria can take a few minutes.
        return self._call("POST", "/read-criteria", {"training_id": training_id}, timeout=900)

    def proposals(self, evidence: list[dict], rules: list[dict]) -> dict:
        return self._call("POST", "/proposals", {"evidence": evidence, "rules": rules})
