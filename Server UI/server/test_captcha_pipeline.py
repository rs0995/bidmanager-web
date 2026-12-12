"""CAPTCHA response validation and Gemma -> OCR -> manual ordering."""
import unittest
from pathlib import Path
from unittest import mock
import app_core as core
from scrapers import nggepnic
from test_nggepnic import FakeResponse

PNG = (Path(__file__).parent / "test_fixtures/captcha/nic_YTAXEP.png").read_bytes()

class CaptchaResponseTests(unittest.TestCase):
    def client(self, response):
        client = nggepnic.Client.__new__(nggepnic.Client)
        client.label = "Eprocure"
        client.request = mock.Mock(return_value=response)
        return client

    def test_forbidden_html_is_a_portal_error_not_an_image(self):
        client = self.client(FakeResponse(status_code=403, content=b"<html>Forbidden</html>",
                                         headers={"Content-Type": "text/html"}))
        with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
            client.captcha_image()

    def test_http_200_html_json_empty_and_truncated_images_are_rejected(self):
        for data in (b"<html>error</html>", b'{"error":"expired"}', b"", PNG[:40]):
            with self.subTest(data=data[:20]):
                client = self.client(FakeResponse(content=data))
                with self.assertRaisesRegex(RuntimeError, "valid CAPTCHA image"):
                    client.captcha_image()

    def test_real_png_with_generic_content_type_is_accepted(self):
        self.assertEqual(self.client(FakeResponse(content=PNG)).captcha_image(), PNG)

    def test_invalid_response_never_reaches_solver_or_manual(self):
        client = self.client(FakeResponse(status_code=403, content=b"Forbidden"))
        with mock.patch.object(core.ScraperBackend, "auto_captcha_attempts", return_value=6), \
             mock.patch.object(core.ScraperBackend, "local_llm_attempts", return_value=3), \
             mock.patch.object(core.ScraperBackend, "local_ocr_attempts", return_value=3), \
             mock.patch.object(core.ScraperBackend, "solve_captcha_with_ai") as solve, \
             mock.patch.object(core, "request_manual_captcha") as manual:
            with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
                nggepnic._solved_first_page(client, {}, "test")
            solve.assert_not_called()
            manual.assert_not_called()

class CaptchaFallbackTests(unittest.TestCase):
    def run_pipeline(self, ocr_answer):
        events = []
        client = mock.Mock(label="Test portal")
        client.captcha_image.return_value = PNG
        def llm(*args, **kwargs):
            events.append("Gemma")
            return "WRONG1", ""
        def ocr(*args, **kwargs):
            events.append("OCR")
            return ocr_answer
        def manual(*args, **kwargs):
            events.append("manual")
            return "GOOD12"
        def call(answer):
            if answer == "GOOD12":
                return 200, {"tenderOrganisationDTO": []}
            return 400, {"error-details": {"captcha": "Invalid CAPTCHA"}}
        with mock.patch.object(core.ScraperBackend, "local_llm_attempts", return_value=3), \
             mock.patch.object(core.ScraperBackend, "local_ocr_attempts", return_value=3), \
             mock.patch.object(core.ScraperBackend, "get_captcha_ai_config", return_value={"provider":"manual"}), \
             mock.patch("captcha_llm.read", side_effect=llm), \
             mock.patch("captcha_ocr.read", side_effect=ocr), \
             mock.patch.object(core, "request_manual_captcha", side_effect=manual), \
             mock.patch.object(core, "setting_bool", side_effect=lambda k,d: d), \
             mock.patch.object(core, "setting_int", side_effect=lambda k,d,**kw: d):
            result = nggepnic._solve_with_captcha(client, "test", call,
                       lambda status,data: status == 200, "test")
        self.assertIsNotNone(result)
        return events

    def test_ocr_success_after_gemma_rejection_does_not_prompt_manual(self):
        self.assertEqual(self.run_pipeline("GOOD12"), ["Gemma"]*3 + ["OCR"])

    def test_manual_only_after_both_gemma_and_ocr_fail(self):
        self.assertEqual(self.run_pipeline(None), ["Gemma"]*3 + ["OCR"]*3 + ["manual"])
