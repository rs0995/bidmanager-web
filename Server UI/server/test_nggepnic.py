"""Tests for the new Eprocure (/nggepnic/) organisations scraper.

Mocked HTTP + temp DB, in the style of test_nprocure.py. The NIC/Selenium path is poisoned
so a mistake there fails loudly.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

import app_core as core
from scrapers import nggepnic


def make_orgs(n):
    return [{"orgName": f"Org {i:03d}", "orgCount": i, "actualOrgId": f"tok{i:03d}"} for i in range(1, n + 1)]


class FakeResponse:
    def __init__(self, data=None, content=b"", text="", status_code=200):
        self._data = data
        self.content = content
        self.text = text if text else (json.dumps(data) if data is not None else "")
        self.status_code = status_code

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakePortal:
    """Routes Client.request to canned responses and records the org-list calls."""

    def __init__(self, orgs, correct="GOOD12"):
        self.orgs = orgs
        self.correct = correct
        self.calls = []          # (limit, offset, isCountRequest, captcha)
        self.captcha_fetches = 0
        self.truncate = False    # when True, paging returns no rows (incomplete pass)

    def __call__(self, client, method, path, retry=True, **kwargs):
        if path == nggepnic.EP_TOKEN:
            return FakeResponse(text="Server is up")
        if path in (nggepnic.EP_HOME_CONTENT, nggepnic.EP_SEARCH_CRITERIA):
            return FakeResponse(data={})
        if path.startswith(nggepnic.EP_CAPTCHA):
            self.captcha_fetches += 1
            return FakeResponse(content=b"PNGIMAGE")
        if path == nggepnic.EP_ORG_LIST:
            body = kwargs["json"]
            limit = int(body["limit"])
            offset = int(body["offset"])
            count = bool(body["isCountRequest"])
            captcha = body.get("captcha")
            self.calls.append((body["limit"], offset, count, captcha))
            if count:
                if captcha != self.correct:
                    return FakeResponse(
                        data={"error-details": {"captcha": "Invalid CAPTCHA"}, "error": "VALIDATION FAILED"},
                        status_code=400,
                    )
                return FakeResponse(data={"tendersCount": len(self.orgs),
                                          "tenderOrganisationDTO": self.orgs[:limit]})
            if self.truncate:
                return FakeResponse(data={"tenderOrganisationDTO": []})
            return FakeResponse(data={"tenderOrganisationDTO": self.orgs[offset:offset + limit]})
        return FakeResponse(data={}, status_code=404)


class NggepnicTests(unittest.TestCase):
    def setUp(self):
        self._old_db = core.DB_FILE
        self._tmp = tempfile.TemporaryDirectory(prefix="bidmanager-nggepnic-", ignore_cleanup_errors=True)
        core.DB_FILE = os.path.join(self._tmp.name, "nggepnic.db")
        core.init_db()
        self.website_id = self._rows("SELECT id FROM websites WHERE portal_type='nggepnic'")[0][0]

        self.portal = FakePortal(make_orgs(125))
        patches = [
            mock.patch.object(nggepnic.Client, "request", autospec=True, side_effect=self.portal),
            mock.patch.object(nggepnic.time, "sleep", lambda *_a, **_k: None),
            mock.patch.object(core, "ensure_scraper_dependencies", side_effect=AssertionError("NIC path used")),
            mock.patch.object(core.ScraperBackend, "safe_request", side_effect=AssertionError("NIC path used")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # By default the AI solves the captcha correctly on the first try.
        self.ai = mock.patch.object(core.ScraperBackend, "solve_captcha_with_ai", return_value=self.portal.correct)
        self.ai.start()
        self.addCleanup(self.ai.stop)

    def tearDown(self):
        core.DB_FILE = self._old_db
        self._tmp.cleanup()

    def _rows(self, sql, params=()):
        conn = core.sqlite3.connect(core.DB_FILE)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    # --- migration / dispatch -------------------------------------------------
    def test_migration_moves_only_eprocure(self):
        by = dict(self._rows("SELECT name, portal_type FROM websites"))
        self.assertEqual(by["Eprocure"], "nggepnic")
        self.assertEqual(by["ETenders"], "nic")
        self.assertEqual(by["MahaTenders"], "nic")
        url = self._rows("SELECT url FROM websites WHERE name='Eprocure'")[0][0]
        self.assertEqual(url, "https://eprocure.gov.in/nggepnic/#/TendersByOrganisation")
        # etenders also uses /eprocure/app but a different host -> untouched
        et = self._rows("SELECT url FROM websites WHERE name='ETenders'")[0][0]
        self.assertIn("etenders.gov.in", et)

    def test_fetch_through_dispatch_saves_all(self):
        self.assertTrue(core.ScraperBackend.fetch_organisations_logic(self.website_id))
        rows = self._rows(
            "SELECT name, tender_count, tenders_url, is_available, site_order FROM organizations "
            "WHERE website_id=? ORDER BY site_order", (self.website_id,))
        self.assertEqual(len(rows), 125)
        self.assertEqual(rows[0], ("Org 001", 1, "https://eprocure.gov.in/nggepnic/#/TendersByOrganisation", 1, 1))
        self.assertEqual(rows[-1][4], 125)  # running site_order
        tokens = dict(self._rows("SELECT org_name, actual_org_id FROM nggepnic_orgs WHERE website_id=?",
                                 (self.website_id,)))
        self.assertEqual(tokens["Org 010"], "tok010")

    def test_first_page_ten_with_captcha_then_seventy(self):
        core.ScraperBackend.fetch_organisations_logic(self.website_id)
        calls = self.portal.calls
        self.assertEqual(calls[0], ("10", 0, True, self.portal.correct))     # first: string 10 + captcha
        self.assertEqual([c[:3] for c in calls[1:]],
                         [("70", 10, False), ("70", 80, False)])             # then 70s, no captcha
        self.assertTrue(all(c[3] is None for c in calls[1:]))

    def test_ai_retries_then_manual(self):
        core.ScraperBackend.solve_captcha_with_ai.side_effect = [None, None, None]
        manual = mock.Mock(return_value=self.portal.correct)
        with mock.patch.object(core, "request_manual_captcha", manual):
            self.assertTrue(nggepnic.fetch_organisations(self.website_id))
        self.assertEqual(core.ScraperBackend.solve_captcha_with_ai.call_count, 3)
        self.assertEqual(manual.call_count, 1)
        self.assertEqual(manual.call_args.args[0], b"PNGIMAGE")              # the image reaches the entry point
        self.assertIn("Eprocure organisations", manual.call_args.kwargs["context"])

    def test_invalid_captcha_counts_as_attempt(self):
        # AI gives a wrong answer (portal rejects it), then the right one.
        core.ScraperBackend.solve_captcha_with_ai.side_effect = ["WRONG1", self.portal.correct]
        with mock.patch.object(core, "request_manual_captcha", side_effect=AssertionError("manual not expected")):
            self.assertTrue(nggepnic.fetch_organisations(self.website_id))
        self.assertEqual(core.ScraperBackend.solve_captcha_with_ai.call_count, 2)
        self.assertEqual(len(self._rows("SELECT 1 FROM organizations WHERE website_id=?", (self.website_id,))), 125)

    def test_manual_fallback_off_gives_up(self):
        core.ScraperBackend.solve_captcha_with_ai.return_value = None
        core.ScraperBackend.solve_captcha_with_ai.side_effect = None
        manual = mock.Mock()
        with mock.patch.object(core, "setting_bool", side_effect=lambda k, d=False: False if k == "captcha_manual_fallback" else d), \
             mock.patch.object(core, "request_manual_captcha", manual):
            self.assertFalse(nggepnic.fetch_organisations(self.website_id))
        self.assertEqual(core.ScraperBackend.solve_captcha_with_ai.call_count, 3)
        manual.assert_not_called()

    def test_partial_run_keeps_availability(self):
        # A pre-existing selected org that won't be in this (truncated) run.
        conn = core.sqlite3.connect(core.DB_FILE)
        conn.execute("INSERT INTO organizations (website_id, name, is_available, is_selected) VALUES (?, 'Old Org', 1, 1)",
                     (self.website_id,))
        conn.commit(); conn.close()
        # Make paging stop early (incomplete): pages after the first return nothing.
        self.portal.truncate = True
        self.assertTrue(nggepnic.fetch_organisations(self.website_id))
        # Incomplete pass: Old Org must stay available.
        self.assertEqual(self._rows("SELECT is_available FROM organizations WHERE name='Old Org'")[0][0], 1)

    def test_complete_run_marks_missing_unavailable(self):
        conn = core.sqlite3.connect(core.DB_FILE)
        conn.execute("INSERT INTO organizations (website_id, name, is_available, is_selected) VALUES (?, 'Gone Org', 1, 1)",
                     (self.website_id,))
        conn.commit(); conn.close()
        self.assertTrue(nggepnic.fetch_organisations(self.website_id))
        self.assertEqual(self._rows("SELECT is_available FROM organizations WHERE name='Gone Org'")[0][0], 0)
        # a real org from the run stays available
        self.assertEqual(self._rows("SELECT is_available FROM organizations WHERE name='Org 001'")[0][0], 1)

    def test_selection_is_preserved_on_refetch(self):
        core.ScraperBackend.fetch_organisations_logic(self.website_id)
        conn = core.sqlite3.connect(core.DB_FILE)
        conn.execute("UPDATE organizations SET is_selected=1 WHERE name='Org 005' AND website_id=?", (self.website_id,))
        conn.commit(); conn.close()
        core.ScraperBackend.fetch_organisations_logic(self.website_id)  # second pass
        self.assertEqual(self._rows("SELECT is_selected FROM organizations WHERE name='Org 005'")[0][0], 1)

    def test_tender_stage_actions_not_ported(self):
        # fetch_tenders: must not requeue (not False) and must not touch the NIC path.
        self.assertIsNot(core.ScraperBackend.fetch_tenders_logic(self.website_id), False)
        self.assertEqual(core.ScraperBackend.check_tender_status_logic(self.website_id), 0)
        self.assertIsNone(core.ScraperBackend.download_tender_results_logic(self.website_id))
        self.assertIsNone(core.ScraperBackend.refresh_tender_details_logic(self.website_id, []))
        self.assertIsNone(core.ScraperBackend.download_tenders_logic(self.website_id))


if __name__ == "__main__":
    unittest.main()
