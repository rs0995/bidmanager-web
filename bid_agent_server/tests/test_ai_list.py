"""The one AI model list shared by the Bid Agent and the Tender Screener (bid_agent/ai_list.py)."""

from __future__ import annotations

import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bid_agent import ai_list  # noqa: E402
from bid_agent.llm import LLM, LLMUnavailable  # noqa: E402
from bid_agent.openai_compat import CompatLLM  # noqa: E402

NO_ENV = {"ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": "", "GOOGLE_API_KEY": "", "OPENAI_API_KEY": ""}


class Settings:
    def __init__(self, **kw):
        self.d = dict(kw)

    def get(self, key, default=""):
        return self.d.get(key, default)

    def put(self, key, value):
        self.d[key] = value if isinstance(value, str) else json.dumps(value)


class AiListTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, NO_ENV)
        p.start()
        self.addCleanup(p.stop)

    def test_defaults_have_claude_and_chatgpt(self):
        rows = ai_list.load_rows(Settings().get)
        names = [r["name"] for r in rows]
        self.assertEqual(names[:2], ["anthropic", "openai"])
        self.assertIn("gemini", names)
        by = {r["name"]: r for r in rows}
        self.assertEqual((by["anthropic"]["model"], by["anthropic"]["base_url"]),
                         ("claude-sonnet-5-5", "https://api.anthropic.com/v1"))
        self.assertEqual(by["openai"]["model"], "gpt-5-mini")
        self.assertFalse(any(r["enabled"] for r in rows))

    def test_migration_copies_keys_and_enables_current(self):
        s = Settings(bid_agent_provider="gemini", bid_agent_api_key="sk-ant-1", bid_agent_gemini_api_key="AIza-2",
                     screener_providers=json.dumps([{"name": "gemini", "label": "G", "base_url": "u",
                                                     "model": "gemini-2.5-flash", "enabled": False}]))
        self.assertTrue(ai_list.migrate(s.get, s.put, "gemini"))
        by = {r["name"]: r for r in ai_list.load_rows(s.get)}
        self.assertEqual((by["gemini"]["api_key"], by["gemini"]["enabled"]), ("AIza-2", True))
        self.assertEqual((by["anthropic"]["api_key"], by["anthropic"]["enabled"]), ("sk-ant-1", False))
        self.assertNotIn("api_key", by["openai"])
        self.assertEqual(ai_list.load_rows(s.get)[0]["name"], "gemini")  # saved order kept
        # once only: a key removed later isn't copied back
        by["gemini"]["api_key"] = ""
        s.put(ai_list.S_PROVIDERS, list(by.values()))
        self.assertFalse(ai_list.migrate(s.get, s.put, "gemini"))
        self.assertEqual({r["name"]: r for r in ai_list.load_rows(s.get)}["gemini"]["api_key"], "")

    def test_migration_keeps_row_key_and_skips_keyless_provider(self):
        s = Settings(bid_agent_gemini_api_key="old", screener_providers=json.dumps(
            [{"name": "gemini", "base_url": "u", "model": "m", "api_key": "new"}]))
        ai_list.migrate(s.get, s.put, "anthropic")  # no Claude key: nothing switched on
        rows = ai_list.load_rows(s.get)
        self.assertEqual(rows[0]["api_key"], "new")
        self.assertFalse(any(r.get("enabled") for r in rows))

    def test_usable_and_first(self):
        rows = [
            {"name": "groq", "base_url": "https://api.groq.com/openai/v1", "model": "m", "enabled": True},  # no key
            {"name": "ollama", "base_url": "http://mac-mini:11434/v1", "model": "q", "enabled": True},
            {"name": "anthropic", "base_url": "x", "model": "claude-sonnet-5-5", "enabled": True, "api_key": "k"},
        ]
        self.assertEqual(ai_list.first(rows)["name"], "ollama")
        llm = ai_list.ListLLM(rows)
        self.assertEqual([c.row_name for c in llm.candidates], ["ollama", "anthropic"])
        self.assertIsInstance(llm.candidates[0], CompatLLM)
        self.assertIsInstance(llm.candidates[1], LLM)
        self.assertEqual(llm.candidates[1].model, "claude-sonnet-5-5")
        self.assertIsNone(ai_list.first([]))
        with self.assertRaises(LLMUnavailable):
            ai_list.ListLLM([]).json_call("s", "c", {})

    def test_doc_model_and_env_key(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-env"}):
            row = {"name": "openai", "base_url": "u", "model": "gpt-5-mini", "doc_model": "gpt-5", "enabled": True}
            llm = ai_list.ListLLM([row])
            c = llm.candidates[0]
            self.assertEqual((c.api_key, c.model, c.chat_model), ("sk-env", "gpt-5", "gpt-5-mini"))

    def test_fallback_down_the_list_and_sticky(self):
        rows = [{"name": "custom-a", "base_url": "http://a/v1", "model": "a", "enabled": True},
                {"name": "custom-b", "base_url": "http://b/v1", "model": "b", "enabled": True}]
        llm = ai_list.ListLLM(rows)
        a, b = llm.candidates
        a.json_call = mock.Mock(side_effect=RuntimeError("HTTP 400 Missing or invalid Authorization header"))
        b.json_call = mock.Mock(return_value={"ok": 1})
        self.assertEqual(llm.json_call("s", "c", {}), {"ok": 1})
        self.assertEqual(llm.used_name, "custom-b:b")
        llm.json_call("s", "c", {})
        self.assertEqual(a.json_call.call_count, 1)  # the row that answered is tried first next time
        b.json_call.side_effect = RuntimeError("down")
        with self.assertRaisesRegex(RuntimeError, "No AI model in the list answered"):
            llm.json_call("s", "c", {})

    def test_pdf_pages_skip_text_only_rows(self):
        rows = [{"name": "custom-a", "base_url": "http://a/v1", "model": "a", "enabled": True},
                {"name": "anthropic", "base_url": "x", "model": "m", "enabled": True, "api_key": "k"}]
        llm = ai_list.ListLLM(rows)
        a, claude = llm.candidates
        a.json_call = mock.Mock(return_value={"text": 1})
        claude.json_call = mock.Mock(return_value={"pdf": 1})
        pdf = [{"type": "document", "source": {"type": "base64", "data": "x"}}]
        self.assertEqual(llm.json_call("s", pdf, {}), {"pdf": 1})
        a.json_call.assert_not_called()
        only_text = ai_list.ListLLM(rows[:1])
        with self.assertRaises(LLMUnavailable):
            only_text.json_call("s", pdf, {})

    def test_compat_chat_session_url_and_auth(self):
        c = CompatLLM({"name": "ollama", "base_url": "http://mac-mini:11434/v1/", "model": "q", "api_key": ""})
        grounding = [{"type": "document", "title": "NIT", "source": {"type": "text", "data": "clause 4"}},
                     {"type": "document", "source": {"type": "base64", "data": "pdf"}}]
        s = c.chat_session("sys", [{"name": "t", "input_schema": {"type": "object"}}], grounding,
                           [{"role": "user", "content": "hi"}])
        self.assertEqual(s.url, "http://mac-mini:11434/v1/chat/completions")
        self.assertNotIn("Authorization", s.headers)
        self.assertIn("clause 4", json.dumps(s.messages))
        self.assertNotIn('"pdf"', json.dumps(s.messages))
        keyed = CompatLLM({"name": "groq", "base_url": "https://g/v1", "model": "m", "api_key": "gsk"})
        self.assertEqual(keyed.chat_session("s", [], None, []).headers["Authorization"], "Bearer gsk")


if __name__ == "__main__":
    unittest.main()
