"""Tests for the new Eprocure (/nggepnic/) organisations scraper.

Mocked HTTP + temp DB, in the style of test_nprocure.py. The NIC/Selenium path is poisoned
so a mistake there fails loudly.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app_core as core
from scrapers import nggepnic


CAPTCHA_PNG = (Path(__file__).parent / "test_fixtures/captcha/nic_YTAXEP.png").read_bytes()


def make_orgs(n):
    return [{"orgName": f"Org {i:03d}", "orgCount": i, "actualOrgId": f"tok{i:03d}"} for i in range(1, n + 1)]


class FakeResponse:
    def __init__(self, data=None, content=b"", text="", status_code=200, headers=None):
        self._data = data
        self.content = content
        self.text = text if text else (json.dumps(data) if data is not None else "")
        self.status_code = status_code
        self.headers = headers if headers is not None else (
            {"Content-Type": "application/json"} if data is not None else {"Content-Type": "application/octet-stream"})

    def iter_content(self, chunk_size=8192):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i:i + chunk_size]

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
            return FakeResponse(content=CAPTCHA_PNG)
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
        self.website_id = self._rows("SELECT id FROM websites WHERE name='Eprocure'")[0][0]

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
        # Fixed automatic budget: no on-server OCR tries, 3 AI tries (independent of whether
        # ddddocr is installed or which provider the test DB names).
        for name, value in (("local_llm_attempts", 0), ("local_ocr_attempts", 0), ("auto_captcha_attempts", 3)):
            p = mock.patch.object(core.ScraperBackend, name, return_value=value)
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
    def test_migrations_move_the_nic_sites_to_the_new_app(self):
        rows = {r[0]: r[1:] for r in self._rows("SELECT name, portal_type, url, status_url FROM websites")}
        self.assertEqual(rows["Eprocure"], ("nggepnic", "https://eprocure.gov.in/nggepnic/#/TendersByOrganisation",
                                            "https://eprocure.gov.in/nggepnic/#/TenderStatus"))
        self.assertEqual(rows["ETenders"], ("nggepnic", "https://etenders.gov.in/#/TendersByOrganisation",
                                            "https://etenders.gov.in/#/TenderStatus"))
        self.assertEqual(rows["MahaTenders"], ("nggepnic", "https://mahatenders.gov.in/#/TendersByOrganisation",
                                               "https://mahatenders.gov.in/#/TenderStatus"))

    def test_nic_migration_leaves_other_sites_and_runs_once(self):
        conn = core.sqlite3.connect(core.DB_FILE)
        conn.execute("INSERT INTO websites (name, url, status_url, portal_type) VALUES "
                     "('Other', 'https://other.gov.in/nicgep/app?page=X', '', 'nic')")
        conn.execute("UPDATE websites SET portal_type='nic', url='https://mahatenders.gov.in/nicgep/app' "
                     "WHERE name='MahaTenders'")   # an admin switched it back
        conn.commit(); conn.close()
        core.init_db()
        by = dict(self._rows("SELECT name, portal_type FROM websites"))
        self.assertEqual(by["Other"], "nic")
        self.assertEqual(by["MahaTenders"], "nic")   # one-time: not undone again

    def test_app_location_comes_from_the_website_url(self):
        f = nggepnic.spa_base
        self.assertEqual(f("https://eprocure.gov.in/nggepnic/#/TendersByOrganisation"), "https://eprocure.gov.in/nggepnic/")
        self.assertEqual(f("https://mahatenders.gov.in/#/TendersByOrganisation"), "https://mahatenders.gov.in/")
        maha = self._rows("SELECT id FROM websites WHERE name='MahaTenders'")[0][0]
        site = nggepnic._website(maha)
        self.assertEqual(nggepnic.tender_link(site, "77"),
                         "https://mahatenders.gov.in/#/FrontEndTenderDetailsExternal?tnid=77")
        self.assertEqual(nggepnic.Client(site["host"], site["spa"]).session.headers["Referer"],
                         "https://mahatenders.gov.in/")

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
        self.assertEqual(manual.call_args.args[0], CAPTCHA_PNG)              # the image reaches the entry point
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

    def test_unported_actions_still_no_op(self):
        # Nothing selected / nothing fetched yet: no requeue (not False), never the NIC path.
        self.assertIsNone(core.ScraperBackend.fetch_tenders_logic(self.website_id))
        self.assertEqual(core.ScraperBackend.check_tender_status_logic(self.website_id), 0)
        self.assertIsNone(core.ScraperBackend.download_tender_results_logic(self.website_id))
        self.assertIsNone(core.ScraperBackend.refresh_tender_details_logic(self.website_id, []))
        self.assertFalse(core.ScraperBackend.download_tenders_logic(self.website_id))  # nothing to download


def make_tender(org, n, **overrides):
    row = {
        "id": f"WI-{org}-{n}",
        "tenderId": f"2026_{org}_{1000 + n}_1",
        "tenderRefNo": f"REF/{org}/{n}",
        "tenderTitle": f"Work {n} for {org}",
        "publishDate": "01-Dec-2026 10:00 AM",
        "closingDate": "20-Dec-2026 03:00 PM",
        "openingDate": "21-Dec-2026 03:30 PM",
        "orgChain": f"{org}||Division",
    }
    row.update(overrides)
    return row


def make_details(row, *, show_value=True, corrigenda=0):
    return {
        "tenderDetails": {"id": row["id"], "tenderId": row["tenderId"], "tenderTitle": row["tenderTitle"],
                          "tenderRefNo": row["tenderRefNo"], "orgChain": row["orgChain"]},
        "tenderOtherInfo": {
            "tenderBasicDetails": {"tenderCategory": "Works", "tenderType": "Open Tender", "paymentMode": "Online"},
            "emdfeeDetails": {"emdAmount": "250000.00"},
            "tenderWorkItemDetails": {
                "tenderTitle": row["tenderTitle"], "workDescription": "Construction of " + row["tenderTitle"],
                "showTenderValue": show_value, "tenderValue": "12500000", "location": "New Delhi",
                "preBidMeetingDate": "05-12-2026 11:00",
            },
            "tenderCriticalDates": {"publishDate": "01-12-2026 10:00", "bidSubEndDate": "20-12-2026 15:00",
                                    "bidOpeningDate": "21-12-2026 15:30"},
            "tenderCorrigendums": [{"corrNo": i} for i in range(corrigenda)],
            "nitDocuments": [], "workItemDocuments": [],
        },
    }


class TenderPortal(FakePortal):
    """FakePortal plus the tender list (captcha on the first page) and the detail call."""

    def __init__(self, orgs, tenders, correct="GOOD12"):
        super().__init__(orgs, correct)
        self.tenders = tenders            # org token -> list of rows
        self.details = {}                 # work item id -> detail reply (default: make_details)
        self.tender_calls = []            # (token, limit, offset, captcha)
        self.detail_calls = []
        self.fail_offset = None           # paging error at this offset (status 500)
        self.ask_captcha_at = None        # paging asks for a captcha again at this offset

    def __call__(self, client, method, path, retry=True, **kwargs):
        if path == nggepnic.EP_TENDER_LIST:
            body = kwargs["json"]
            token, limit, offset = body["encryptedValue"], int(body["limit"]), int(body["offset"])
            captcha = body.get("captcha")
            self.tender_calls.append((token, body["limit"], offset, captcha))
            self.assertion_body(body)
            if offset == 0 or (self.ask_captcha_at == offset and captcha is not None):
                if captcha != self.correct:
                    return FakeResponse(data={"error-details": {"captcha": "Invalid CAPTCHA"},
                                              "error": "VALIDATION FAILED"}, status_code=400)
            elif self.ask_captcha_at == offset:
                return FakeResponse(data={"error-details": "Please enter the captcha", "error": "Failed"},
                                    status_code=400)
            if self.fail_offset is not None and offset == self.fail_offset:
                return FakeResponse(data={"error": "Failed"}, status_code=500)
            return FakeResponse(data=list(self.tenders.get(token, []))[offset:offset + limit])
        if path == nggepnic.EP_TENDER_DETAILS:
            wid = kwargs["json"]["workItemId"]
            self.detail_calls.append(wid)
            if wid in self.details:
                return FakeResponse(data=self.details[wid])
            for rows in self.tenders.values():
                for row in rows:
                    if row["id"] == wid:
                        return FakeResponse(data=make_details(row))
            return FakeResponse(data={"error": "not found"}, status_code=404)
        return super().__call__(client, method, path, retry=retry, **kwargs)

    @staticmethod
    def assertion_body(body):
        # The browser's body shape: string limit, null filters, not a count request.
        assert isinstance(body["limit"], str), body
        assert body["tenderCategoryId"] is None and body["productCategoryId"] is None, body
        assert body["isCountRequest"] is False, body


class NggepnicTenderTests(unittest.TestCase):
    """Step 2: tenders. Borrows the org fixture; orgs are fetched first so tokens exist."""

    tearDown = NggepnicTests.tearDown
    _rows = NggepnicTests._rows

    def setUp(self):
        NggepnicTests.setUp(self)
        self.tenders = {
            "tok003": [make_tender("ORGA", i) for i in range(1, 86)],   # 10 + 70 + 5
            "tok004": [make_tender("ORGB", i) for i in range(1, 4)],
        }
        self.portal = TenderPortal(make_orgs(125), self.tenders)
        nggepnic.Client.request.side_effect = self.portal
        self.assertTrue(nggepnic.fetch_organisations(self.website_id))
        self.portal.captcha_fetches = 0
        conn = core.sqlite3.connect(core.DB_FILE)
        conn.execute("UPDATE organizations SET is_selected=1 WHERE website_id=? AND name IN ('Org 003','Org 004')",
                     (self.website_id,))
        conn.commit(); conn.close()

    def _tender(self, tender_id):
        cols = ("org_chain", "title", "tender_value", "emd", "closing_date", "opening_date", "tender_url",
                "location", "tender_category", "pre_bid_meeting_date", "published_date", "work_description",
                "tender_ref_no", "corrigendum_count", "COALESCE(is_archived,0)")
        row = self._rows(f"SELECT {', '.join(cols)} FROM tenders WHERE tender_id=?", (tender_id,))
        return dict(zip([c.split("(")[-1].split(",")[0] for c in cols], row[0])) if row else None

    def test_fetch_tenders_through_dispatch(self):
        self.assertTrue(core.ScraperBackend.fetch_tenders_logic(self.website_id))
        self.assertEqual(self._rows("SELECT COUNT(*) FROM tenders WHERE org_chain='Org 003'")[0][0], 85)
        self.assertEqual(self._rows("SELECT COUNT(*) FROM tenders WHERE org_chain='Org 004'")[0][0], 3)
        t = self._tender("2026_ORGA_1001_1")
        self.assertEqual(t["title"], "Work 1 for ORGA")
        self.assertEqual(t["tender_value"], "1,25,00,000")
        self.assertEqual(t["emd"], "2,50,000")
        self.assertEqual(t["location"], "New Delhi")
        self.assertEqual(t["tender_category"], "Works")
        self.assertEqual(t["closing_date"], "20-Dec-2026 03:00 PM")      # listing date, NIC format
        self.assertEqual(t["opening_date"], "21-Dec-2026 03:30 PM")
        self.assertEqual(t["published_date"], "01-Dec-2026 10:00 AM")
        self.assertEqual(t["pre_bid_meeting_date"], "05-Dec-2026 11:00 AM")
        self.assertEqual(t["work_description"], "Construction of Work 1 for ORGA")
        self.assertEqual(t["tender_ref_no"], "REF/ORGA/1")
        self.assertEqual(t["corrigendum_count"], 0)
        self.assertEqual(t["tender_url"],
                         "https://eprocure.gov.in/nggepnic/#/FrontEndTenderDetailsExternal?tnid=WI-ORGA-1")

    def test_one_captcha_per_org_then_paging_without(self):
        nggepnic.fetch_tenders(self.website_id)
        calls = self.portal.tender_calls
        org_a = [c for c in calls if c[0] == "tok003"]
        self.assertEqual([c[1:3] for c in org_a], [("10", 0), ("70", 10), ("70", 80)])
        self.assertEqual(org_a[0][3], self.portal.correct)
        self.assertTrue(all(c[3] is None for c in org_a[1:]))
        org_b = [c for c in calls if c[0] == "tok004"]
        self.assertEqual(len(org_b), 1)                                     # 3 rows < 10: one page
        self.assertEqual(self.portal.captcha_fetches, 2)                    # one captcha per org
        self.assertEqual(len(self.portal.detail_calls), 88)

    def test_unchanged_tenders_skip_details_on_the_next_run(self):
        nggepnic.fetch_tenders(self.website_id)
        self.portal.detail_calls.clear()
        self.tenders["tok004"][1]["closingDate"] = "27-Dec-2026 03:00 PM"   # extended
        self.assertTrue(nggepnic.fetch_tenders(self.website_id))
        self.assertEqual(self.portal.detail_calls, ["WI-ORGB-2"])
        self.assertEqual(self._tender("2026_ORGB_1002_1")["closing_date"], "27-Dec-2026 03:00 PM")

    def test_hidden_tender_value_and_corrigenda(self):
        row = self.tenders["tok004"][0]
        self.portal.details[row["id"]] = make_details(row, show_value=False, corrigenda=2)
        nggepnic.fetch_tenders(self.website_id)
        t = self._tender(row["tenderId"])
        self.assertEqual(t["tender_value"], "N/A")
        self.assertEqual(t["corrigendum_count"], 2)

    def test_complete_listing_archives_missing_tender(self):
        nggepnic.fetch_tenders(self.website_id)
        del self.tenders["tok004"][2]
        self.assertTrue(nggepnic.fetch_tenders(self.website_id))
        self.assertEqual(self._tender("2026_ORGB_1003_1")["is_archived"], 1)
        self.assertEqual(self._tender("2026_ORGB_1001_1")["is_archived"], 0)

    def test_incomplete_listing_does_not_archive(self):
        nggepnic.fetch_tenders(self.website_id)
        self.portal.fail_offset = 10                                        # Org 003 page 2 fails
        self.assertTrue(nggepnic.fetch_tenders(self.website_id))            # Org 004 still listed
        self.assertEqual(self._tender("2026_ORGA_1050_1")["is_archived"], 0)

    def test_paging_captcha_is_solved_again(self):
        self.portal.ask_captcha_at = 10
        self.assertTrue(nggepnic.fetch_tenders(self.website_id))
        self.assertEqual(self._rows("SELECT COUNT(*) FROM tenders WHERE org_chain='Org 003'")[0][0], 85)
        retried = [c for c in self.portal.tender_calls if c[0] == "tok003" and c[2] == 10]
        self.assertEqual([c[3] for c in retried], [None, self.portal.correct])

    def test_unsolvable_captcha_stops_the_run(self):
        core.ScraperBackend.solve_captcha_with_ai.return_value = None
        core.ScraperBackend.solve_captcha_with_ai.side_effect = None
        with mock.patch.object(core, "setting_bool",
                               side_effect=lambda k, d=False: False if k == "captcha_manual_fallback" else d):
            self.assertFalse(nggepnic.fetch_tenders(self.website_id))
        self.assertEqual(self.portal.captcha_fetches, 3)                    # first org only, then stop
        self.assertEqual(self._rows("SELECT COUNT(*) FROM tenders")[0][0], 0)

    def test_manual_captcha_for_tenders_names_the_org(self):
        core.ScraperBackend.solve_captcha_with_ai.side_effect = [None, None, None, self.portal.correct]
        manual = mock.Mock(return_value=self.portal.correct)
        with mock.patch.object(core, "request_manual_captcha", manual):
            self.assertTrue(nggepnic.fetch_tenders(self.website_id))
        self.assertEqual(manual.call_count, 1)
        self.assertIn("Org 003", manual.call_args.kwargs["context"])

    def test_refresh_details_without_captcha(self):
        nggepnic.fetch_tenders(self.website_id)
        row = self.tenders["tok004"][0]
        details = make_details(row)
        details["tenderOtherInfo"]["tenderWorkItemDetails"]["location"] = "Mumbai"
        self.portal.details[row["id"]] = details
        self.portal.captcha_fetches = 0
        self.portal.detail_calls.clear()
        db_id = self._rows("SELECT id FROM tenders WHERE tender_id=?", (row["tenderId"],))[0][0]
        self.assertTrue(core.ScraperBackend.refresh_tender_details_logic(self.website_id, [db_id]))
        self.assertEqual(self.portal.detail_calls, [row["id"]])
        self.assertEqual(self.portal.captcha_fetches, 0)
        self.assertEqual(self._tender(row["tenderId"])["location"], "Mumbai")
        # refresh did not disturb the listing signature: the next fetch reads no details
        self.portal.detail_calls.clear()
        nggepnic.fetch_tenders(self.website_id)
        self.assertEqual(self.portal.detail_calls, [])

    def test_status_actions_with_nothing_selected(self):
        self.assertEqual(core.ScraperBackend.check_tender_status_logic(self.website_id), 0)
        self.assertIsNone(core.ScraperBackend.download_tender_results_logic(self.website_id))


def doc(code, name, **extra):
    d = {"docCode": code, "documentName": name, "description": "d", "docSize": "12"}
    d.update(extra)
    return d


class OtherNicSiteTests(unittest.TestCase):
    """MahaTenders on the new app: no organisation fetch has run yet."""

    tearDown = NggepnicTests.tearDown
    _rows = NggepnicTests._rows

    def setUp(self):
        NggepnicTests.setUp(self)
        self.maha = self._rows("SELECT id FROM websites WHERE name='MahaTenders'")[0][0]
        self.portal = TenderPortal(make_orgs(20), {"tok003": [make_tender("MCGM", i) for i in range(1, 4)]})
        nggepnic.Client.request.side_effect = self.portal
        conn = core.sqlite3.connect(core.DB_FILE)
        conn.execute("INSERT INTO organizations (website_id, name, tender_count, is_selected) VALUES (?,?,?,1)",
                     (self.maha, "Org 003", 3))
        conn.execute("INSERT INTO organizations (website_id, name, tender_count, is_selected) VALUES (?,?,?,1)",
                     (self.maha, "Renamed Org", 4))
        conn.commit(); conn.close()

    def test_missing_portal_ids_fetch_the_organisation_list_first(self):
        contexts = []
        real = core.request_manual_captcha
        with mock.patch.object(core.ScraperBackend, "solve_captcha_with_ai", return_value=None), \
                mock.patch.object(core, "request_manual_captcha",
                                  side_effect=lambda img, context="", timeout=0: contexts.append(context) or "GOOD12"):
            self.assertTrue(core.ScraperBackend.fetch_tenders_logic(self.maha))
        self.assertEqual(self._rows("SELECT COUNT(*) FROM tenders WHERE website_id=?", (self.maha,))[0][0], 3)
        self.assertEqual(self._rows("SELECT COUNT(*) FROM nggepnic_orgs WHERE website_id=?", (self.maha,))[0][0], 20)
        # Prompts name the right site, never Eprocure.
        self.assertEqual(contexts, ["MahaTenders organisations", "MahaTenders tenders (Org 003)"])
        link = self._rows("SELECT tender_url FROM tenders WHERE website_id=? LIMIT 1", (self.maha,))[0][0]
        self.assertTrue(link.startswith("https://mahatenders.gov.in/#/FrontEndTenderDetailsExternal?tnid="), link)
        # Eprocure's organisations are untouched.
        self.assertEqual(self._rows("SELECT COUNT(*) FROM nggepnic_orgs WHERE website_id=?", (self.website_id,))[0][0], 0)


class DownloadPortal(TenderPortal):
    """TenderPortal plus the document unlock (captcha) + GET pair and corrigendum details."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.unlocks = []             # (path, body without captcha, captcha)
        self.gets = []                # paths fetched
        self.unlocked = None          # what the session may GET next
        self.refuse_codes = set()     # docCodes the portal refuses ("download-error")
        self.lose_unlock = False      # GET answers JSON instead of the file
        self.corrigenda = {}          # arc id -> corrigendum-details reply

    def __call__(self, client, method, path, retry=True, **kwargs):
        if path in (nggepnic.EP_DOC_VALIDATE, nggepnic.EP_ZIP_VALIDATE):
            body = dict(kwargs["json"])
            captcha = body.pop("captcha", None)
            self.unlocks.append((path, body, captcha))
            if captcha != self.correct:
                return FakeResponse(data={"status-code": 400, "error-details": {"captcha": "Invalid CAPTCHA"}},
                                    status_code=400)
            if body["docCode"] in self.refuse_codes:
                return FakeResponse(data={"status-code": 400,
                                          "error-details": {"download-error": "File not found."}}, status_code=400)
            self.unlocked = (path, body["downloadId"], body["docCode"], body["fileName"])
            return FakeResponse(data={"status": "success"})
        if path in (nggepnic.EP_DOC_GET, nggepnic.EP_ZIP_GET):
            self.gets.append(path)
            if self.lose_unlock or not self.unlocked:
                return FakeResponse(data={"error": "Session expired"})
            _p, did, code, name = self.unlocked
            self.unlocked = None
            return FakeResponse(content=f"{did}|{code}|{name}".encode())
        if path == nggepnic.EP_CORRIGENDUM_DETAILS:
            arc = kwargs["json"]["encryptedValue"]
            if arc in self.corrigenda:
                return FakeResponse(data=self.corrigenda[arc])
            return FakeResponse(data={"error": "nf"}, status_code=404)
        return super().__call__(client, method, path, retry=retry, **kwargs)


class NggepnicDownloadTests(unittest.TestCase):
    """Step 3: documents."""

    tearDown = NggepnicTests.tearDown
    _rows = NggepnicTests._rows

    def setUp(self):
        NggepnicTests.setUp(self)
        self._old_dl = core.BASE_DOWNLOAD_DIRECTORY
        core.BASE_DOWNLOAD_DIRECTORY = os.path.join(self._tmp.name, "downloads")
        self.addCleanup(setattr, core, "BASE_DOWNLOAD_DIRECTORY", self._old_dl)
        self.tenders = {"tok003": [make_tender("ORGA", 1), make_tender("ORGA", 2)]}
        self.portal = DownloadPortal(make_orgs(125), self.tenders)
        nggepnic.Client.request.side_effect = self.portal
        self.assertTrue(nggepnic.fetch_organisations(self.website_id))
        conn = core.sqlite3.connect(core.DB_FILE)
        conn.execute("UPDATE organizations SET is_selected=1 WHERE website_id=? AND name='Org 003'", (self.website_id,))
        conn.commit(); conn.close()
        for row in self.tenders["tok003"]:
            d = make_details(row)
            d["tenderDetails"]["id"] = "TB-" + row["id"]
            other = d["tenderOtherInfo"]
            other["nitDocuments"] = [doc("N1", "Tendernotice_1.pdf (120 KB)")]
            other["workItemDocuments"] = [doc("W1", "BOQ_1.xls", documentType="BOQ"),
                                          doc("W2", "Drawings.pdf", documentType="Tender Documents")]
            other["tenderCorrigendums"] = [{"corrigendumTitle": "Date extension", "corrigendumType": "DOC",
                                            "workItemArcId": "ARC-" + row["id"]}]
            self.portal.details[row["id"]] = d
            self.portal.corrigenda["ARC-" + row["id"]] = {
                "objectOne": {"tenderId": row["tenderId"]},
                "objectTwo": [{"id": "CD-" + row["id"], "docCode": "C1", "fileHash": "Corr_1.pdf", "docSize": "3"}],
            }
        self.assertTrue(nggepnic.fetch_tenders(self.website_id))
        self.portal.captcha_fetches = 0
        self.db_id = self._rows("SELECT id FROM tenders WHERE tender_id=?", ("2026_ORGA_1001_1",))[0][0]

    def _files(self, db_id=None):
        return dict(self._rows("SELECT file_name, file_type FROM downloaded_files WHERE tender_id=?",
                               ("2026_ORGA_1001_1",)))

    def test_single_download_unlocks_each_file_and_stores_them(self):
        self.assertTrue(core.ScraperBackend.download_single_tender_logic(self.db_id, "full"))
        self.assertEqual(self._files(), {"Tendernotice_1.pdf": "document", "2026_ORGA_1001_1.zip": "document",
                                         "Corr_1.pdf": "corrigendum"})
        paths = [u[0] for u in self.portal.unlocks]
        self.assertEqual(paths, [nggepnic.EP_DOC_VALIDATE, nggepnic.EP_ZIP_VALIDATE, nggepnic.EP_DOC_VALIDATE])
        nit, zipped, corr = (u[1] for u in self.portal.unlocks)
        self.assertEqual(nit, {"downloadId": "TB-WI-ORGA-1", "docCode": "N1", "fileName": "Tendernotice_1.pdf",
                               "packetType": ""})
        self.assertEqual(zipped, {"downloadId": "TB-WI-ORGA-1", "docCode": "W1", "fileName": "", "packetType": ""})
        self.assertEqual(corr["downloadId"], "CD-WI-ORGA-1")
        self.assertEqual(self.portal.captcha_fetches, 3)  # one captcha per file
        status = self._rows("SELECT download_status, is_downloaded, corrigendum_count FROM tenders WHERE id=?",
                            (self.db_id,))[0]
        self.assertEqual(status, ("complete", 1, 1))

    def test_stored_files_are_skipped_until_redownload(self):
        core.ScraperBackend.download_single_tender_logic(self.db_id, "full")
        self.portal.unlocks.clear()
        self.assertTrue(core.ScraperBackend.download_single_tender_logic(self.db_id, "update"))
        self.assertEqual(self.portal.unlocks, [])
        self.assertTrue(core.ScraperBackend.download_single_tender_logic(self.db_id, "redownload"))
        self.assertEqual(len(self.portal.unlocks), 3)

    def test_changed_work_item_documents_refetch_the_zip(self):
        core.ScraperBackend.download_single_tender_logic(self.db_id, "full")
        self.portal.unlocks.clear()
        other = self.portal.details["WI-ORGA-1"]["tenderOtherInfo"]
        other["workItemDocuments"].append(doc("W3", "Addendum.pdf"))
        core.ScraperBackend.download_single_tender_logic(self.db_id, "update")
        self.assertEqual([u[0] for u in self.portal.unlocks], [nggepnic.EP_ZIP_VALIDATE])

    def test_portal_refusal_marks_partial_and_continues(self):
        self.portal.refuse_codes = {"N1"}
        self.assertTrue(core.ScraperBackend.download_single_tender_logic(self.db_id, "full"))
        self.assertEqual(set(self._files()), {"2026_ORGA_1001_1.zip", "Corr_1.pdf"})
        self.assertEqual(self._rows("SELECT download_status FROM tenders WHERE id=?", (self.db_id,))[0][0],
                         "partial")

    def test_lost_unlock_is_not_stored_as_a_file(self):
        self.portal.lose_unlock = True
        core.ScraperBackend.download_single_tender_logic(self.db_id, "full")
        self.assertEqual(self._files(), {})
        self.assertEqual(self._rows("SELECT download_status FROM tenders WHERE id=?", (self.db_id,))[0][0],
                         "partial")

    def test_unsolvable_captcha_stops_the_whole_run(self):
        core.ScraperBackend.solve_captcha_with_ai.return_value = None
        with mock.patch.object(core, "request_manual_captcha", return_value=None) as manual:
            self.assertTrue(core.ScraperBackend.download_tenders_logic(self.website_id, include_all=True))
        self.assertEqual(manual.call_count, 1)        # asked once, then the run stopped
        self.assertEqual(self._files(), {})
        statuses = [r[0] for r in self._rows("SELECT download_status FROM tenders WHERE website_id=? ORDER BY id",
                                             (self.website_id,))]
        self.assertEqual(statuses[0], "partial")
        self.assertEqual(statuses[1], "not_downloaded")  # never touched

    def test_unknown_portal_id_fails_cleanly(self):
        conn = core.sqlite3.connect(core.DB_FILE)
        conn.execute("DELETE FROM nggepnic_tenders")
        conn.commit(); conn.close()
        self.assertTrue(core.ScraperBackend.download_single_tender_logic(self.db_id, "full"))
        self.assertEqual(self._rows("SELECT download_status FROM tenders WHERE id=?", (self.db_id,))[0][0], "failed")
        self.assertEqual(self.portal.unlocks, [])


class StatusPortal(DownloadPortal):
    """DownloadPortal plus the Tender Status search (captcha per search) and the summary view."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.stages = {}              # tender id -> (work item id, stage)
        self.status_calls = []        # request bodies (without captcha)
        self.summaries = {}           # work item id -> summary reply

    def __call__(self, client, method, path, retry=True, **kwargs):
        if path == nggepnic.EP_STATUS_LIST:
            body = dict(kwargs["json"])
            captcha = body.pop("captcha", None)
            self.status_calls.append(body)
            if captcha != self.correct:
                return FakeResponse(data={"status-code": 400, "error-details": {"captcha": "Invalid CAPTCHA"}},
                                    status_code=400)
            hit = self.stages.get(body["tenderId"])
            rows = [] if not hit else [{"id": hit[0], "tenderId": body["tenderId"], "tenderTitle": "Road work",
                                        "tenderRefNo": "REF/9", "orgChain": "Org X||Div", "tenderStage": hit[1]}]
            return FakeResponse(data={"tendersCount": len(rows), "tenderDetailsDto": rows})
        if path == nggepnic.EP_TENDER_SUMMARY:
            wid = kwargs["json"]["workItemId"]
            return FakeResponse(data=self.summaries.get(wid, {"tenderDetailListDTO": {"id": wid},
                                                              "tenderSummaryOtherDetails": {}}))
        return super().__call__(client, method, path, retry=retry, **kwargs)


def make_summary(work_item_id):
    return {
        "tenderDetailListDTO": {"id": "SUM-" + work_item_id},
        "tenderSummaryOtherDetails": {
            "technicalOpeningSummary": [{"summaryDoc": "TechOpening.pdf", "docCode": "T1",
                                         "viewBoq": False, "boqFileName": None}],
            "financialOpeningSummary": {"summaryDoc": "FinOpening.pdf", "docCode": "F1",
                                        "boqFileName": "BOQ_Comparative.xlsx", "boqDocCode": "B1"},
            "aocDetails": {"fileName": "AOC.pdf", "docCode": "A1", "contractValue": "100"},
            "bidsList": [{"bidderName": "X"}],
        },
    }


class NggepnicStatusTests(unittest.TestCase):
    """Step 4: status, results, portal search."""

    tearDown = NggepnicTests.tearDown
    _rows = NggepnicTests._rows

    def setUp(self):
        NggepnicDownloadTests.setUp(self)
        portal = StatusPortal(make_orgs(125), self.tenders)
        portal.details = self.portal.details
        portal.corrigenda = self.portal.corrigenda
        self.portal = portal
        nggepnic.Client.request.side_effect = portal
        conn = core.sqlite3.connect(core.DB_FILE)
        conn.execute("UPDATE tenders SET is_downloaded=1 WHERE website_id=?", (self.website_id,))
        conn.commit(); conn.close()
        self.portal.stages = {"2026_ORGA_1001_1": ("WI-ORGA-1", "AOC"),
                              "2026_ORGA_1002_1": ("WI-ORGA-2", "Technical Evaluation")}
        self.portal.summaries = {"WI-ORGA-1": make_summary("WI-ORGA-1")}

    def _status(self, tender_id):
        return self._rows("SELECT status FROM tenders WHERE tender_id=?", (tender_id,))[0][0]

    def test_check_status_updates_selected_tenders(self):
        self.assertEqual(core.ScraperBackend.check_tender_status_logic(self.website_id), 2)
        self.assertEqual(self._status("2026_ORGA_1001_1"), "AOC")
        self.assertEqual(self._status("2026_ORGA_1002_1"), "Technical Evaluation")
        body = self.portal.status_calls[0]
        self.assertEqual((body["tenderId"], body["isCountRequest"], body["limit"], body["offset"]),
                         ("2026_ORGA_1001_1", True, "10", 0))
        self.assertIsNone(body["tenderStatusValue"])
        self.assertEqual(self.portal.unlocks, [])          # a status check fetches no documents

    def test_single_status_at_aoc_downloads_result_documents(self):
        self.assertTrue(core.ScraperBackend.fetch_tender_status_single_logic(self.db_id))
        files = dict(self._rows("SELECT file_name, file_type FROM downloaded_files WHERE tender_id=?",
                                ("2026_ORGA_1001_1",)))
        self.assertEqual(files, {"TechOpening.pdf": "result", "FinOpening.pdf": "result",
                                 "BOQ_Comparative.xlsx": "result", "AOC.pdf": "result"})
        self.assertTrue(all(u[1]["downloadId"] == "SUM-WI-ORGA-1" for u in self.portal.unlocks))
        # Fetched again: nothing new to unlock.
        self.portal.unlocks.clear()
        self.assertTrue(core.ScraperBackend.fetch_tender_status_single_logic(self.db_id, client_source=True))
        self.assertEqual(self.portal.unlocks, [])

    def test_single_status_before_results(self):
        db2 = self._rows("SELECT id FROM tenders WHERE tender_id=?", ("2026_ORGA_1002_1",))[0][0]
        self.assertFalse(core.ScraperBackend.fetch_tender_status_single_logic(db2))
        self.assertTrue(core.ScraperBackend.fetch_tender_status_single_logic(db2, client_source=True))
        self.assertEqual(self._status("2026_ORGA_1002_1"), "Technical Evaluation")
        self.assertEqual(self.portal.unlocks, [])

    def test_single_status_unknown_on_portal(self):
        self.portal.stages = {}
        self.assertFalse(core.ScraperBackend.fetch_tender_status_single_logic(self.db_id))

    def test_download_results_through_dispatch(self):
        core.ScraperBackend.download_tender_results_logic(self.website_id)
        self.assertEqual(self._status("2026_ORGA_1001_1"), "AOC")
        n = self._rows("SELECT COUNT(*) FROM downloaded_files WHERE file_type='result'")[0][0]
        self.assertEqual(n, 4)

    def test_unsolvable_captcha_stops_status_batch(self):
        core.ScraperBackend.solve_captcha_with_ai.return_value = None
        with mock.patch.object(core, "request_manual_captcha", return_value=None) as manual:
            self.assertEqual(core.ScraperBackend.check_tender_status_logic(self.website_id), 0)
        self.assertEqual(manual.call_count, 1)

    def test_portal_search_adds_new_tender_and_its_portal_id(self):
        self.portal.stages["2026_NEW_9_1"] = ("WI-NEW", "AOC")
        self.portal.summaries["WI-NEW"] = make_summary("WI-NEW")
        result = core.ScraperBackend.portal_search_tender_logic(self.website_id, "2026_NEW_9_1", client_source=True)
        self.assertTrue(result["found"])
        self.assertTrue(result["created"])
        self.assertTrue(result["is_archived"])             # AOC is past bidding
        self.assertTrue(result["result_files"])
        row = self._rows("SELECT title, org_chain, status, tender_url FROM tenders WHERE tender_id='2026_NEW_9_1'")[0]
        self.assertEqual(row[:3], ("Road work", "Org X", "AOC"))
        self.assertIn("tnid=WI-NEW", row[3])
        self.assertEqual(self._rows("SELECT work_item_id FROM nggepnic_tenders WHERE tender_id='2026_NEW_9_1'")[0][0],
                         "WI-NEW")

    def test_portal_search_not_found_and_existing(self):
        missing = core.ScraperBackend.portal_search_tender_logic(self.website_id, "NOPE_1")
        self.assertEqual(missing["found"], False)
        found = core.ScraperBackend.portal_search_tender_logic(self.website_id, "2026_ORGA_1002_1")
        self.assertFalse(found["created"])
        self.assertEqual(found["tender_db_id"], self._rows(
            "SELECT id FROM tenders WHERE tender_id='2026_ORGA_1002_1'")[0][0])

    def test_status_url_points_at_new_page(self):
        url = self._rows("SELECT status_url FROM websites WHERE id=?", (self.website_id,))[0][0]
        self.assertEqual(url, "https://eprocure.gov.in/nggepnic/#/TenderStatus")


class CaptchaAnswerCheckTests(unittest.TestCase):
    tearDown = NggepnicTests.tearDown
    _rows = NggepnicTests._rows

    def setUp(self):
        NggepnicTests.setUp(self)

    def test_answers_with_special_characters_are_never_submitted(self):
        # AI: two bad answers, then a good one. Manual is not needed.
        core.ScraperBackend.solve_captcha_with_ai.side_effect = ["GO0D-1", "GOOD 2", self.portal.correct]
        self.assertTrue(nggepnic.fetch_organisations(self.website_id))
        submitted = [c[3] for c in self.portal.calls if c[3] is not None]
        self.assertEqual(submitted, [self.portal.correct])
        self.assertEqual(self.portal.captcha_fetches, 3)

    def test_manual_answer_with_symbols_asks_again(self):
        core.ScraperBackend.solve_captcha_with_ai.return_value = None
        with mock.patch.object(core, "request_manual_captcha",
                               side_effect=["AB#12C", f" {self.portal.correct} "]) as manual:
            self.assertTrue(nggepnic.fetch_organisations(self.website_id))
        self.assertEqual(manual.call_count, 2)
        submitted = [c[3] for c in self.portal.calls if c[3] is not None]
        self.assertEqual(submitted, [self.portal.correct])   # trimmed, and the bad one never sent

    def test_is_valid_captcha_answer(self):
        ok = nggepnic.is_valid_captcha_answer
        self.assertTrue(ok("aB3dE9"))
        for bad in ("", "ab c", "ab-c", "ab_c", "abc!", "ab\nc", "é12345", None):
            self.assertFalse(ok(bad), bad)


class NggepnicParsingTests(unittest.TestCase):
    def test_summary_documents(self):
        download_id, docs = nggepnic.summary_documents(make_summary("W"))
        self.assertEqual(download_id, "SUM-W")
        self.assertEqual(docs, [("TechOpening.pdf", "T1"), ("FinOpening.pdf", "F1"),
                                ("BOQ_Comparative.xlsx", "B1"), ("AOC.pdf", "A1")])
        self.assertEqual(nggepnic.summary_documents({}), ("", []))

    def test_download_file_name(self):
        f = nggepnic.download_file_name
        self.assertEqual(f("Tendernotice_1.pdf (120 KB)"), "Tendernotice_1.pdf")
        self.assertEqual(f("BOQ.xls"), "BOQ.xls")
        self.assertIsNone(f("no extension"))

    def test_dates(self):
        n = nggepnic.normalize_date
        self.assertEqual(n("08-Dec-2026 06:00 PM"), "08-Dec-2026 06:00 PM")
        self.assertEqual(n("08-12-2026 18:00"), "08-Dec-2026 06:00 PM")
        self.assertEqual(n("2026-12-08 18:00:00.0"), "08-Dec-2026 06:00 PM")
        self.assertEqual(n("2026-12-08T18:00:00Z"), "08-Dec-2026 06:00 PM")
        self.assertEqual(n(1796733000000), "08-Dec-2026 06:00 PM")          # epoch ms, India time
        self.assertEqual(n(""), "N/A")
        self.assertEqual(n("NA"), "N/A")
        self.assertEqual(n("soon"), "soon")

    def test_listing_row_without_tender_id_is_dropped(self):
        self.assertIsNone(nggepnic.listing_row({"id": "x", "tenderId": " "}))
        self.assertIsNone(nggepnic.listing_row("junk"))


if __name__ == "__main__":
    unittest.main()
