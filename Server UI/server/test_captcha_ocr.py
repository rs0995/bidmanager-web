"""On-server captcha OCR (captcha_ocr.py) and how the solver uses it."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import app_core as core
import captcha_ocr

FIXTURES = Path(__file__).resolve().parent / "test_fixtures" / "captcha"


class PrepareTests(unittest.TestCase):
    def test_transparent_background_becomes_white_and_noise_is_dropped(self):
        image = Image.new("RGBA", (20, 10), (0, 0, 0, 0))          # transparent "black"
        image.putpixel((3, 3), (0, 0, 0, 255))                       # a glyph pixel
        image.putpixel((5, 5), (0, 0, 255, 255))                     # blue noise
        buf = io.BytesIO(); image.save(buf, "PNG")
        out = Image.open(io.BytesIO(captcha_ocr.prepare(buf.getvalue())))
        self.assertEqual(out.mode, "L")
        self.assertEqual(out.size, (40, 30))                         # 10 px white margin
        self.assertEqual(out.getpixel((13, 13)), 0)
        self.assertEqual(out.getpixel((15, 15)), 255)
        self.assertEqual(out.getpixel((0, 0)), 255)

    def test_implausible_text_is_rejected(self):
        engine = mock.Mock()
        engine.classification.side_effect = ["ab", "ab-c1d", "ab c1d", "由由由由", " AB12cd "]
        with mock.patch.object(captcha_ocr, "_get_engine", return_value=engine):
            self.assertIsNone(captcha_ocr.read(b"x"))             # too short
            self.assertIsNone(captcha_ocr.read(b"x"))             # special character: rejected, not trimmed
            self.assertIsNone(captcha_ocr.read(b"x"))             # inner space
            self.assertIsNone(captcha_ocr.read(b"x"))             # non-Latin
            self.assertEqual(captcha_ocr.read(b"x"), "AB12cd")    # surrounding whitespace is fine


class DecodeTests(unittest.TestCase):
    def test_symbols_never_win_a_position(self):
        import numpy as np
        charset = ["", "a", ";", "B", "丁", "7"]
        def frame(best, second=None):
            f = np.zeros(len(charset)); f[charset.index(best)] = 5
            if second is not None:
                f[charset.index(second)] = 3
            return f
        frames = [frame("a"), frame("a"), frame(""), frame(";", "B"), frame("丁", "7"), frame("")]
        self.assertEqual(captcha_ocr.decode_alnum(np.array(frames), charset), "aB7")
        # A blank between two equal letters keeps both.
        self.assertEqual(captcha_ocr.decode_alnum(np.array([frame("a"), frame(""), frame("a")]), charset), "aa")


@unittest.skipUnless(captcha_ocr.available(), "ddddocr not installed")
class RealCaptchaTests(unittest.TestCase):
    """Two real portal captchas (answers typed by the operator)."""

    def test_reads_portal_captchas(self):
        """Real portal captchas, answers confirmed by the operator (file name = answer).
        Baseline 2026-12-11 on 42: 6 exact, 24 ignoring capitals; never a non-alphanumeric answer.
        Raise the floors when the reader improves; never lower them to make a change pass."""
        exact = ignoring_case = 0
        for path in sorted(FIXTURES.glob("nic_*.png")):
            truth = path.stem[4:]
            text = captcha_ocr.read(path.read_bytes())
            self.assertIsNotNone(text, path.name)
            self.assertRegex(text, r"^[A-Za-z0-9]+$", path.name)
            exact += text == truth
            ignoring_case += text.lower() == truth.lower()
        self.assertGreaterEqual(exact, 6)
        self.assertGreaterEqual(ignoring_case, 24)
        self.assertEqual(captcha_ocr.read((FIXTURES / "nic_62bXz2.png").read_bytes()), "62bXz2")
        # A symbol and a non-Latin character used to win positions here; now letters do.
        self.assertEqual(captcha_ocr.read((FIXTURES / "nic_YTAXEP.png").read_bytes()).lower(), "ytaxep")


class SolverTests(unittest.TestCase):
    def setUp(self):
        self._old = core.DB_FILE
        self._tmp = tempfile.TemporaryDirectory(prefix="bidmanager-ocr-", ignore_cleanup_errors=True)
        core.DB_FILE = os.path.join(self._tmp.name, "ocr.db")
        core.init_db()
        p = mock.patch.object(captcha_ocr, "available", return_value=True)
        p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        core.DB_FILE = self._old
        self._tmp.cleanup()

    def _provider(self, name):
        return mock.patch.object(core.ScraperBackend, "get_captcha_ai_config",
                                 return_value={"provider": name, "api_key": "k", "model": "m", "endpoint": ""})

    def test_attempt_budget(self):
        with self._provider("manual"):
            self.assertEqual(core.ScraperBackend.auto_captcha_attempts(3), 3)      # OCR only
        with self._provider("gemini"):
            self.assertEqual(core.ScraperBackend.auto_captcha_attempts(3), 6)      # OCR, then Gemini
        core.ScraperBackend.set_setting("captcha_ocr_enabled", "false")
        try:
            with self._provider("gemini"):
                self.assertEqual(core.ScraperBackend.auto_captcha_attempts(3), 3)
        finally:  # settings are cached per process
            core.ScraperBackend.set_setting("captcha_ocr_enabled", "true")

    def test_first_tries_use_ocr_then_the_provider(self):
        with self._provider("gemini"), \
                mock.patch.object(captcha_ocr, "read", return_value="AB12cd") as ocr, \
                mock.patch.object(core.ScraperBackend, "_solve_captcha_with_gemini", return_value="GEM123") as gem, \
                mock.patch.object(core, "ensure_scraper_dependencies", return_value=True):
            self.assertEqual(core.ScraperBackend.solve_captcha_with_ai(b"img", attempt=1), "AB12cd")
            self.assertEqual(core.ScraperBackend.solve_captcha_with_ai(b"img", attempt=3), "AB12cd")
            self.assertEqual(core.ScraperBackend.solve_captcha_with_ai(b"img", attempt=4), "GEM123")
            self.assertEqual(core.ScraperBackend.solve_captcha_with_ai(b"img"), "GEM123")   # NIC caller
        self.assertEqual(ocr.call_count, 2)
        self.assertEqual(gem.call_count, 2)



@unittest.skipUnless(captcha_ocr.available(), "ddddocr not installed")
class CaseFixTests(unittest.TestCase):
    """Capital vs small letter by glyph height (setting captcha_ocr_case_fix)."""

    def test_on_the_labelled_set(self):
        # Fitted on the first 26, confirmed on 16 fresh ones (2 -> 3 exact, 11 fixed, 1 broken).
        # All 42: 6 -> 10 exact, 2 broken.
        exact_off = exact_on = broken = 0
        for path in sorted(FIXTURES.glob("nic_*.png")):
            truth = path.stem[4:]
            raw = path.read_bytes()
            off, on = captcha_ocr.read(raw), captcha_ocr.read(raw, case_fix=True)
            self.assertRegex(on, r"^[A-Za-z0-9]+$")
            self.assertEqual(on.lower(), off.lower(), path.name)   # only the case may change
            exact_off += off == truth
            exact_on += on == truth
            if len(off) == len(truth):
                broken += sum(1 for a, b, c in zip(off, on, truth) if a == c and b != c)
        self.assertEqual(exact_off, 6)
        self.assertGreaterEqual(exact_on, 10)
        self.assertLessEqual(broken, 2)

    def test_examples(self):
        read = lambda name: captcha_ocr.read((FIXTURES / name).read_bytes(), case_fix=True)
        self.assertEqual(read("nic_YTAXEP.png"), "YTAXEP")     # x -> X (capital height)
        self.assertEqual(read("nic_CEyPSy.png"), "CEyPSy")     # s -> S
        self.assertEqual(read("nic_62bXz2.png"), "62bXz2")     # already right: unchanged

    def test_off_by_default_in_the_solver(self):
        with mock.patch.object(captcha_ocr, "read", return_value="abc123") as read, \
                mock.patch.object(core.ScraperBackend, "local_ocr_attempts", return_value=3):
            core.ScraperBackend.solve_captcha_with_ai(b"img", attempt=1)
        self.assertEqual(read.call_args.kwargs, {"case_fix": False})


if __name__ == "__main__":
    unittest.main()
