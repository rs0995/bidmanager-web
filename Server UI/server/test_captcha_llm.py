"""Local vision-LLM captcha step (captcha_llm.py) and its place in the solver. No network:
every HTTP call is mocked."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests
from PIL import Image

import app_core as core
import captcha_llm

FIXTURE = Path(__file__).resolve().parent / "test_fixtures" / "captcha" / "nic_YTAXEP.png"


class Reply:
    def __init__(self, text, status=200):
        self.status_code = status
        self._text = text

    def json(self):
        return {"response": self._text}


class CleanAndRequestTests(unittest.TestCase):
    def setUp(self):
        captcha_llm._down_until = 0.0

    def test_clean_answer(self):
        c = captcha_llm.clean_answer
        self.assertEqual(c("1E.Rr3.K"), "1ERr3K")
        self.assertEqual(c("g h : 2 : P . Y : s"), "gh2PYs")
        self.assertIsNone(c("textLF6TE"))          # stray word: wrong length
        self.assertIsNone(c("kkss"))
        self.assertEqual(c("abcd", expected_length=0), "abcd")
        self.assertIsNone(c("ab", expected_length=0))

    def test_request_matches_the_tested_setup(self):
        with mock.patch.object(captcha_llm.requests, "post", return_value=Reply(" Y.T:A X E P ")) as post:
            text, note = captcha_llm.read(FIXTURE.read_bytes(), "http://mac:11434/", "gemma4:12b")
        self.assertEqual((text, note), ("YTAXEP", ""))
        url, body = post.call_args.args[0], post.call_args.kwargs["json"]
        self.assertEqual(url, "http://mac:11434/api/generate")
        self.assertEqual((body["model"], body["think"], body["stream"], body["options"]["temperature"]),
                         ("gemma4:12b", False, False, 0))
        self.assertEqual(body["prompt"], captcha_llm.PROMPT)
        import base64
        image = Image.open(io.BytesIO(base64.b64decode(body["images"][0])))
        source = Image.open(FIXTURE)
        self.assertEqual((image.mode, image.size), ("RGB", (source.width * 4, source.height * 4)))
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))   # transparent -> white

    def test_gemma_case_is_corrected_from_matching_nic_glyphs(self):
        for code, raw in (("CEyPSy", "cEyPSy"), ("Vb7Sk1", "Vb7sk1"),
                          ("aLJ3Xs", "aLJ3XS"), ("y1J82h", "y1j82h"),
                          ("y2ZZ3F", "y2zz3F")):
            with self.subTest(code=code):
                data = (FIXTURE.parent / f"nic_{code}.png").read_bytes()
                with mock.patch.object(captcha_llm.requests, "post", return_value=Reply(raw)):
                    answer, note = captcha_llm.read(data, "http://mac:11434")
                self.assertEqual(answer, code)
                self.assertEqual(note, "")

    def test_case_correction_skips_unmatched_shapes(self):
        data = FIXTURE.read_bytes()
        with mock.patch("captcha_ocr.glyph_boxes", return_value=[]):
            self.assertEqual(captcha_llm.correct_case("ytaxep", data), "ytaxep")

    def test_case_correction_skips_other_image_sizes(self):
        buf = io.BytesIO()
        Image.new("RGB", (200, 60), "white").save(buf, format="PNG")
        self.assertEqual(captcha_llm.correct_case("aBcDeF", buf.getvalue()), "aBcDeF")

    def test_case_correction_failure_preserves_model_answer(self):
        with mock.patch("captcha_ocr.glyph_boxes", side_effect=RuntimeError("unavailable")):
            self.assertEqual(captcha_llm.correct_case("aBcDeF", FIXTURE.read_bytes()), "aBcDeF")

    def test_unreachable_endpoint_is_skipped_for_a_while(self):
        with mock.patch.object(captcha_llm.requests, "post", side_effect=requests.ConnectionError("no route")) as post:
            text, note = captcha_llm.read(FIXTURE.read_bytes(), "http://mac:11434")
            self.assertIsNone(text)
            self.assertIn("unreachable", note)
            self.assertFalse(captcha_llm.available_now())
            text, note = captcha_llm.read(FIXTURE.read_bytes(), "http://mac:11434")
            self.assertIn("skipped", note)
        self.assertEqual(post.call_count, 1)

    def test_not_configured(self):
        self.assertEqual(captcha_llm.read(b"x", ""), (None, "not configured"))


class SolverOrderTests(unittest.TestCase):
    def setUp(self):
        captcha_llm._down_until = 0.0
        self._old = core.DB_FILE
        self._tmp = tempfile.TemporaryDirectory(prefix="bidmanager-llm-", ignore_cleanup_errors=True)
        core.DB_FILE = os.path.join(self._tmp.name, "llm.db")
        core.init_db()
        p = mock.patch.object(core.ScraperBackend, "local_ocr_attempts", return_value=2)
        p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        core.ScraperBackend.set_setting("captcha_llm_endpoint", "")   # settings are cached per process
        core.DB_FILE = self._old
        self._tmp.cleanup()

    def test_off_by_default(self):
        self.assertEqual(core.ScraperBackend.local_llm_attempts(), 0)
        self.assertEqual(core.ScraperBackend.captcha_attempt_source(1), "OCR")

    def test_order_llm_then_ocr_then_ai(self):
        core.ScraperBackend.set_setting("captcha_llm_endpoint", "http://mac:11434")
        self.assertEqual(core.ScraperBackend.local_llm_attempts(), 3)
        src = core.ScraperBackend.captcha_attempt_source
        self.assertEqual([src(i) for i in range(1, 8)], ["LLM"] * 3 + ["OCR"] * 2 + ["AI"] * 2)
        with mock.patch.object(core.ScraperBackend, "get_captcha_ai_config",
                               return_value={"provider": "manual", "api_key": "", "model": "", "endpoint": ""}):
            self.assertEqual(core.ScraperBackend.auto_captcha_attempts(3), 5)

    def test_llm_try_uses_the_settings_and_logs(self):
        core.ScraperBackend.set_setting("captcha_llm_endpoint", "http://mac:11434")
        with mock.patch.object(captcha_llm, "read", return_value=("AB12cd", "")) as read, \
                mock.patch.object(core, "log_to_gui") as log:
            self.assertEqual(core.ScraperBackend.solve_captcha_with_ai(b"img", attempt=2), "AB12cd")
        args, kwargs = read.call_args
        self.assertEqual(args[1:], ("http://mac:11434", "gemma4:12b"))
        self.assertEqual(kwargs["expected_length"], 6)
        self.assertIn("local LLM", log.call_args.args[0])

    def test_down_llm_hands_over_to_ocr(self):
        core.ScraperBackend.set_setting("captcha_llm_endpoint", "http://mac:11434")
        captcha_llm._mark_down()
        self.assertEqual(core.ScraperBackend.local_llm_attempts(), 0)
        self.assertEqual(core.ScraperBackend.captcha_attempt_source(1), "OCR")


if __name__ == "__main__":
    unittest.main()


class AdminConfigTests(unittest.TestCase):
    def setUp(self):
        self._old = core.DB_FILE
        self._tmp = tempfile.TemporaryDirectory(prefix="bidmanager-llmcfg-", ignore_cleanup_errors=True)
        core.DB_FILE = os.path.join(self._tmp.name, "cfg.db")
        core.init_db()

    def tearDown(self):
        for key, value in (("captcha_llm_endpoint", ""), ("captcha_ocr_attempts", "3"), ("captcha_ocr_case_fix", "false")):
            core.ScraperBackend.set_setting(key, value)
        core.DB_FILE = self._old
        self._tmp.cleanup()

    def test_console_can_set_the_new_captcha_settings(self):
        import api_server
        api_server.admin_put_config(api_server.AdminConfigPatch(settings={
            "captcha_llm_endpoint": "http://mac:11434", "captcha_ocr_attempts": "6", "captcha_ocr_case_fix": "true"}))
        self.assertEqual(core.ScraperBackend.get_setting("captcha_llm_endpoint", ""), "http://mac:11434")
        self.assertEqual(core.ScraperBackend.local_llm_attempts(), 3)
        self.assertTrue(core.setting_bool("captcha_ocr_case_fix", False))
