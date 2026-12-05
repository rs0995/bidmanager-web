"""Pre-bid meeting reminder pushes (api_server._run_push_notification_pass)."""
import datetime as real_datetime
import sqlite3
import time
from unittest import mock
from zoneinfo import ZoneInfo

import app_core as core
import api_server
import client_api
import org_access
import unittest

import test_push_notification_pass as _base

_IST = ZoneInfo("Asia/Kolkata")


def _ist_text(epoch):
    return real_datetime.datetime.fromtimestamp(epoch, _IST).strftime("%d-%b-%Y %I:%M %p")


class PrebidReminderPassTests(unittest.TestCase):
    # The push-pass fixture and helpers, without its tests.
    setUp = _base.PushNotificationPassTests.setUp
    tearDown = _base.PushNotificationPassTests.tearDown
    _set_sync_blob = _base.PushNotificationPassTests._set_sync_blob
    _register_device = _base.PushNotificationPassTests._register_device

    def _insert_prebid_tender(self, row_id, meeting_text, is_archived=0, tender_id=None):
        conn = sqlite3.connect(core.DB_FILE)
        conn.execute(
            "INSERT INTO tenders (id,website_id,org_chain,tender_id,title,closing_date,pre_bid_meeting_date,"
            "is_archived,first_seen_at) VALUES (?,1,'Road Authority',?,?,'',?,?,?)",
            (row_id, tender_id or f"T-{row_id}", f"Tender {row_id}", meeting_text, is_archived,
             time.time() - 86400 * 3),
        )
        conn.commit()
        conn.close()

    def _meeting_in(self, minutes):
        # Whole minutes (the portal text has no seconds): round up so the
        # meeting is at least `minutes` away.
        at = int(time.time() // 60 * 60 + 60 + minutes * 60)
        return at, _ist_text(at)

    def _run(self):
        conn = sqlite3.connect(core.DB_FILE)
        conn.execute("UPDATE scheduler_leases SET lease_until=0, last_run_at=NULL WHERE name='push-notifications'")
        conn.commit()
        conn.close()
        ok = api_server.apns_push.PushResult(ok=True)
        with mock.patch.object(api_server.apns_push, "send", return_value=ok) as fake_send:
            api_server._run_push_notification_pass()
        return fake_send

    def _sent_rows(self):
        conn = sqlite3.connect(core.DB_FILE)
        rows = conn.execute(
            "SELECT tender_key, lead_minutes, meeting_at FROM prebid_push_sent ORDER BY lead_minutes"
        ).fetchall()
        conn.close()
        return rows

    def test_switched_on_tender_gets_one_push_at_the_nearest_lead(self):
        _at, text = self._meeting_in(100)  # past the 120 lead, before 60
        self._insert_prebid_tender(10, text)
        self._set_sync_blob(1, {"prebidReminderIds": ["t-10"], "notificationPrefs": {}})
        self._register_device()
        fake_send = self._run()
        fake_send.assert_called_once()
        kwargs = fake_send.call_args.kwargs
        self.assertEqual(kwargs["title"], "Pre-bid meeting")
        self.assertIn("“Tender 10” pre-bid meeting in 2 hours (", kwargs["body"])
        self.assertEqual(kwargs["thread_id"], "tender")
        self.assertEqual(kwargs["extra"], {"tenderId": 10})
        # 120 and the larger default 1440 are both marked: no catch-up push.
        self.assertEqual([r[1] for r in self._sent_rows()], [120, 1440])
        self._run().assert_not_called()

    def test_switching_on_late_sends_one_push_not_one_per_lead(self):
        _at, text = self._meeting_in(29)
        self._insert_prebid_tender(11, text)
        self._set_sync_blob(1, {"prebidReminderIds": ["T-11"],
                                "notificationPrefs": {"prebidLeads": [1440, 240, 120, 60]}})
        self._register_device()
        fake_send = self._run()
        fake_send.assert_called_once()
        self.assertIn("in 30 minutes", fake_send.call_args.kwargs["body"])
        self.assertEqual([r[1] for r in self._sent_rows()], [60, 120, 240, 1440])

    def test_next_lead_still_fires_after_an_earlier_one(self):
        at, text = self._meeting_in(90)
        self._insert_prebid_tender(12, text)
        self._set_sync_blob(1, {"prebidReminderIds": ["T-12"],
                                "notificationPrefs": {"prebidLeads": [120, 60]}})
        self._register_device()
        self.assertEqual(self._run().call_count, 1)  # the 120 lead
        conn = sqlite3.connect(core.DB_FILE)
        device_id = conn.execute("SELECT id FROM client_push_tokens").fetchone()[0]
        conn.close()
        # 59 minutes before: the 60 lead is due now.
        later = at - 59 * 60
        with mock.patch.object(api_server.time, "time", return_value=later):
            fake_send = self._run()
        fake_send.assert_called_once()
        self.assertIn("in 59 minutes", fake_send.call_args.kwargs["body"])
        self.assertEqual(sorted(r[1] for r in self._sent_rows()), [60, 120])
        self.assertTrue(device_id)

    def test_moved_meeting_reminds_again(self):
        _at, text = self._meeting_in(100)
        self._insert_prebid_tender(13, text)
        self._set_sync_blob(1, {"prebidReminderIds": ["T-13"], "notificationPrefs": {}})
        self._register_device()
        self.assertEqual(self._run().call_count, 1)
        _at2, text2 = self._meeting_in(110)
        conn = sqlite3.connect(core.DB_FILE)
        conn.execute("UPDATE tenders SET pre_bid_meeting_date=? WHERE id=13", (text2,))
        conn.commit()
        conn.close()
        self.assertEqual(self._run().call_count, 1)

    def test_fires_outside_the_daytime_window(self):
        _at, text = self._meeting_in(50)
        self._insert_prebid_tender(14, text)
        self._set_sync_blob(1, {"prebidReminderIds": ["T-14"], "notificationPrefs": {"prebidLeads": [60]}})
        self._register_device()
        conn = sqlite3.connect(core.DB_FILE)
        conn.execute("UPDATE scheduler_leases SET lease_until=0, last_run_at=NULL WHERE name='push-notifications'")
        conn.commit()
        conn.close()
        ok = api_server.apns_push.PushResult(ok=True)
        with mock.patch.object(api_server.apns_push, "send", return_value=ok) as fake_send, \
                mock.patch("api_server.datetime") as fake_dt:
            fake_dt.now.return_value.hour = 2
            fake_dt.now.return_value.strftime.return_value = "2026-11-24"
            api_server._run_push_notification_pass()
        fake_send.assert_called_once()

    def test_auto_bookmarked_minus_switched_off(self):
        for row_id in (15, 16, 17):
            self._insert_prebid_tender(row_id, self._meeting_in(100)[1])
        self._set_sync_blob(1, {
            "bookmarkTenderIds": ["T-15", "T-16"],
            "prebidReminderOffIds": ["T-16"],
            "notificationPrefs": {"prebidAutoBookmarked": True},
        })
        self._register_device()
        fake_send = self._run()
        self.assertEqual([c.kwargs["extra"]["tenderId"] for c in fake_send.call_args_list], [15])

    def test_bookmarks_alone_do_not_remind_without_auto(self):
        self._insert_prebid_tender(18, self._meeting_in(100)[1])
        self._set_sync_blob(1, {"bookmarkTenderIds": ["T-18"], "notificationPrefs": {}})
        self._register_device()
        self._run().assert_not_called()

    def test_empty_leads_archived_na_and_date_only_are_skipped(self):
        self._insert_prebid_tender(19, self._meeting_in(100)[1], is_archived=1)
        self._insert_prebid_tender(20, "NA")
        self._insert_prebid_tender(21, _ist_text(time.time() + 3600)[:11])  # date only
        self._insert_prebid_tender(22, self._meeting_in(-5)[1])  # already started
        self._set_sync_blob(1, {"prebidReminderIds": ["T-19", "T-20", "T-21", "T-22"], "notificationPrefs": {}})
        self._register_device()
        self._run().assert_not_called()
        self._insert_prebid_tender(23, self._meeting_in(100)[1])
        self._set_sync_blob(1, {"prebidReminderIds": ["T-23"], "notificationPrefs": {"prebidLeads": []}})
        self._run().assert_not_called()

    def test_every_device_of_the_user_is_reminded(self):
        self._insert_prebid_tender(24, self._meeting_in(100)[1])
        self._set_sync_blob(1, {"prebidReminderIds": ["T-24"], "notificationPrefs": {}})
        self._register_device(token="phone-aaaa", app="bidwise")
        self._register_device(token="ipad-bbbb", app="bmpro")
        self.assertEqual(self._run().call_count, 2)


def test_push_text_wording():
    now = real_datetime.datetime(2026, 11, 24, 9, 0, tzinfo=_IST).timestamp()
    at = int(real_datetime.datetime(2026, 11, 24, 15, 0, tzinfo=_IST).timestamp())
    assert api_server._prebid_push_text("Road", int(now) + 7200, now)[1] == \
        "“Road” pre-bid meeting in 2 hours (11:00)."
    assert "in 6 hours (15:00)" in api_server._prebid_push_text("Road", at, now)[1]
    tomorrow = int(real_datetime.datetime(2026, 11, 25, 9, 0, tzinfo=_IST).timestamp())
    assert "in 1 day (tomorrow 09:00)" in api_server._prebid_push_text("Road", tomorrow, now)[1]
    assert "in 1 minute (" in api_server._prebid_push_text("Road", int(now) + 30, now)[1]
    later = int(real_datetime.datetime(2026, 11, 27, 11, 30, tzinfo=_IST).timestamp())
    assert "in 3 days (27 Nov 11:30)" in api_server._prebid_push_text("Road", later, now)[1]


def test_due_lead_selection():
    at = 100_000
    leads = [60, 120, 240, 1440]
    assert api_server._prebid_due(at, leads, set(), at - 30 * 60) == (60, [60, 120, 240, 1440])
    assert api_server._prebid_due(at, leads, set(), at - 200 * 60) == (240, [240, 1440])
    assert api_server._prebid_due(at, leads, {240, 1440}, at - 200 * 60) is None
    assert api_server._prebid_due(at, leads, set(), at - 2000 * 60) is None
    assert api_server._prebid_due(at, leads, set(), at + 1) is None


def test_lead_prefs():
    assert api_server._prebid_leads({}) == [120, 1440]
    assert api_server._prebid_leads({"prebidLeads": []}) == []
    assert api_server._prebid_leads({"prebidLeads": [60, "240", 15, None]}) == [60, 240]


def test_meeting_time_parsing():
    at = api_server._prebid_meeting_at("25-Nov-2026 03:00 PM")
    assert at == int(real_datetime.datetime(2026, 11, 25, 15, 0, tzinfo=_IST).timestamp())
    assert api_server._prebid_meeting_at("25-Nov-2026") is None
    assert api_server._prebid_meeting_at("NA") is None
    assert api_server._prebid_meeting_at("") is None


def test_switch_keys_are_org_shared_bookmark_keys():
    for key in ("prebidReminderIds", "prebidReminderOffIds"):
        assert key in org_access.SECTION_KEYS["bookmarks"]
        assert key in org_access.SHARED_KEYS


def test_sync_merge_unions_switches_and_applies_removed():
    conn = sqlite3.connect(":memory:")
    stored = {"prebidReminderIds": ["T-1", "T-2"], "prebidReminderOffIds": ["T-9"]}
    merged = client_api._merge_sync_blob(
        stored,
        {"prebidReminderIds": [" t-3 "], "prebidReminderOffIds": []},
        {"prebidReminderIds": ["T-1"], "prebidReminderOffIds": ["t-9"]},
        conn,
    )
    assert merged["prebidReminderIds"] == ["T-2", "T-3"]
    assert merged["prebidReminderOffIds"] == []
    # A device holding only a subset can't shrink the set by pushing it.
    merged = client_api._merge_sync_blob({"prebidReminderIds": ["T-2", "T-3"]},
                                         {"prebidReminderIds": ["T-3"]}, {}, conn)
    assert merged["prebidReminderIds"] == ["T-2", "T-3"]
