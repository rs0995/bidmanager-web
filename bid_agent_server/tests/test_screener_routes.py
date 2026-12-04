"""Tender Screener routes against the real server modules (see test_server_routes.py).

    BID_AGENT_SERVER_DIR="Server UI/server" python -m unittest discover -s bid_agent_server/tests
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

import test_server_routes as base

HERE, SERVER_DIR = base.HERE, base.SERVER_DIR

ADMIN = {"x-admin-key": "admin-secret"}


@unittest.skipUnless(SERVER_DIR and os.path.isdir(os.path.join(SERVER_DIR, "bid_agent")),
                     "set BID_AGENT_SERVER_DIR to a server dir with bid_agent installed")
class ScreenerRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.abspath(SERVER_DIR))
        sys.path.insert(1, HERE)

    def setUp(self):
        base.BidPackRouteTests.setUp(self)
        import app_core as core

        from bid_agent import screener_routes as sr

        # Settings live in a process-wide cache: start every test from a clean screener config.
        for key, value in ((sr.S_ENABLED, "0"), (sr.S_PROVIDERS, "[]"), (sr.S_BUILDER, "{}"), (sr.S_FLAGS, "{}"),
                           (sr.S_KEY_HASH, ""), (sr.S_OPTIONS, "{}"), (sr.S_KEYWORDS, ""), (sr.S_HEARTBEAT, "{}")):
            core.ScraperBackend.set_setting(key, value)
        self.sr = sr

    def tearDown(self):
        base.BidPackRouteTests.tearDown(self)

    def _key(self):
        r = self.client.post("/admin/bid-agent/screener/key", headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        return {"x-screener-key": r.json()["key"]}

    def test_service_auth_config_and_feed(self):
        self.assertEqual(self.client.get("/client/screener-service/config").status_code, 401)
        sk = self._key()
        self.assertEqual(self.client.get("/client/screener-service/config", headers={"x-screener-key": "bad"}).status_code, 401)
        # The screener key opens nothing else
        self.assertEqual(self.client.get("/client/tenders", headers=sk).status_code, 401)
        cfg = self.client.get("/client/screener-service/config", headers=sk).json()
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["providers"], [])

        r = self.client.put("/admin/bid-agent/screener", headers=ADMIN, json={
            "enabled": True,
            "providers": [{"name": "groq", "base_url": "https://api.groq.com/openai/v1", "model": "m1",
                           "enabled": True, "api_key": "gsk_secret_1234567890"}]}).json()
        self.assertTrue(r["enabled"])
        groq = next(p for p in r["providers"] if p["name"] == "groq")
        self.assertNotIn("api_key", groq)
        self.assertTrue(groq["api_key_set"])
        self.assertEqual(r["providers"][0]["name"], "groq")  # saved order first
        # keeping the stored key when it isn't sent again
        r = self.client.put("/admin/bid-agent/screener", headers=ADMIN, json={
            "providers": [{"name": "groq", "base_url": "https://api.groq.com/openai/v1", "model": "m2",
                           "enabled": True}]}).json()
        cfg = self.client.get("/client/screener-service/config", headers=sk).json()
        self.assertEqual([(p["name"], p["model"], p["api_key"]) for p in cfg["providers"]],
                         [("groq", "m2", "gsk_secret_1234567890")])

        feed = self.client.get("/client/screener-service/feed?after_id=0&limit=10", headers=sk).json()
        first = feed["items"][0]
        self.assertEqual((first["id"], first["dept_name"], first["dept_key"]), (1, "Road Authority", "road-authority"))
        opened = self.client.get("/client/screener-service/feed?mode=open&after_id=0", headers=sk).json()
        self.assertNotIn(2, [t["id"] for t in opened["items"]])  # archived tender left out

        hb = self.client.post("/client/screener-service/heartbeat", headers=sk, json={"status": "idle"}).json()
        self.assertIn("flags", hb)
        self.assertTrue(self.client.get("/admin/bid-agent/screener", headers=ADMIN).json()["online"])

    def test_results_prefs_limits_and_apps(self):
        sk = self._key()
        st = self.client.get("/client/screener/status", headers=self.h).json()
        self.assertFalse(st["enabled"])
        self.assertEqual(self.client.get("/client/screener/results", headers=self.h).json(),
                         {"enabled": False, "items": []})
        self.client.put("/admin/bid-agent/screener", headers=ADMIN, json={"enabled": True})

        prefs = self.client.put("/client/screener/prefs", headers=self.h, json={
            "filters": {"value_min_cr": 5, "work_types": ["bridge"]}, "instructions": "Only Mumbai works"}).json()
        self.assertEqual(prefs["filters"]["work_types"], ["bridge"])
        limits = self.client.put("/client/screener/limits", headers=self.h, json={
            "turnover": {"avg_5y_cr": 150}, "works": {"bridge": [90, 60, 40]}}).json()
        self.assertEqual(limits["limits"]["works"]["bridge"], [90, 60, 40])
        cfg = self.client.get("/client/screener-service/config", headers=sk).json()
        self.assertEqual(list(cfg["limits"].values())[0]["turnover"]["avg_5y_cr"], 150)
        me = cfg["prefs"][0]
        self.assertEqual(me["instructions"], "Only Mumbai works")
        self.assertIn("rescreen", cfg["flags"])

        r = self.client.post("/client/screener-service/results", headers=sk, json={
            "facts": [{"tender_db_id": 1, "value_cr": 120, "work_type": "bridge", "source": "keywords"}],
            "results": [{"user_id": me["user_id"], "tender_db_id": 1, "verdict": "eligible", "interest": "yes",
                         "max_value_cr": 150, "reasons": ["Bridges: we qualify up to ₹150 Cr"]},
                        {"user_id": me["user_id"], "tender_db_id": 1, "verdict": "bogus"}]}).json()
        self.assertEqual(r["saved"], 1)
        items = self.client.get("/client/screener/results", headers=self.h).json()["items"]
        self.assertEqual([(i["tender_id"], i["verdict"], i["work_type"]) for i in items], [("T-100", "eligible", "bridge")])
        self.assertEqual(self.client.post("/client/screener/results/1/dismiss", headers=self.h).status_code, 200)
        self.assertEqual(self.client.get("/client/screener/results", headers=self.h).json()["items"], [])

        recent = self.client.get("/admin/bid-agent/screener/recent", headers=ADMIN).json()["items"]
        self.assertEqual((recent[0]["tender_id"], recent[0]["verdict"]), ("T-100", "eligible"))
        stats = self.client.get("/admin/bid-agent/screener/stats", headers=ADMIN).json()
        self.assertEqual(stats["today"]["tenders"], 1)

    def test_rulebook_training_read_and_proposals(self):
        sk = self._key()
        cands = self.client.get("/admin/bid-agent/screener/training/candidates?q=bridge", headers=ADMIN).json()["items"]
        self.assertEqual([(c["id"], c["work_type"]) for c in cands], [(1, "bridge")])
        item = self.client.post("/admin/bid-agent/screener/training", headers=ADMIN,
                                json={"tender_db_id": 1, "notes": "criteria in Section III", "value_cr": 200}).json()
        self.assertEqual((item["status"], item["work_type"], item["dept_key"]), ("queued", "bridge", "road-authority"))

        # builder off -> the service gets nothing to read
        self.assertEqual(self.client.get("/client/screener-service/training", headers=sk).json()["items"], [])
        self.client.put("/admin/bid-agent/screener/builder", headers=ADMIN, json={"enabled": True, "monthly_cap": 5})
        queued = self.client.get("/client/screener-service/training", headers=sk).json()["items"]
        self.assertEqual([q["id"] for q in queued], [item["id"]])
        # no reader chosen yet
        r = self.client.post("/client/screener-service/read-criteria", headers=sk, json={"training_id": item["id"]})
        self.assertEqual(r.status_code, 409, r.text)

        from test_pipeline import FakeLLM

        seen = {}

        class NoteCatcher(FakeLLM):
            def json_call(self, system, content, schema, **kw):
                seen.setdefault("system", system)
                return super().json_call(system, content, schema, **kw)

        self.client.put("/admin/bid-agent/screener/builder", headers=ADMIN, json={"reader": "groq"})
        with mock.patch.object(self.sr, "CompatLLM", lambda p, log: NoteCatcher()):
            read = self.client.post("/client/screener-service/read-criteria", headers=sk,
                                    json={"training_id": item["id"]}).json()
        self.assertEqual(read["status"], "read", read)
        self.assertEqual(read["result"]["value_cr"], 200)
        self.assertEqual(read["result"]["criteria"][0]["metric"], "avg_annual_turnover")
        self.assertIn("criteria in Section III", seen["system"])  # the operator's note reaches the reader
        self.assertEqual(self.client.get("/admin/bid-agent/screener/builder", headers=ADMIN).json()["reads_this_month"], 1)

        # proposals -> approve -> same again keeps it -> different = "changed"
        rule = {"dept_key": "road-authority", "dept_name": "Road Authority", "work_type": "bridge",
                "similar": {"tiers": [{"count": 1, "pct": 60}, {"count": 2, "pct": 40}, {"count": 3, "pct": 30}]},
                "turnover": {"basis": "avg", "pct": 30, "years": 5}, "agree": 1, "samples": 1}
        ev = {"training_id": item["id"], "dept_key": "road-authority", "work_type": "bridge", "tender_db_id": 1,
              "value_cr": 200, "tiers": rule["similar"]["tiers"], "turnover": rule["turnover"]}
        out = self.client.post("/client/screener-service/proposals", headers=sk,
                               json={"evidence": [ev], "rules": [rule]}).json()
        rid = out["rules"][0]["id"]
        self.assertEqual(out["rules"][0]["status"], "proposed")
        self.assertEqual(self.client.get("/client/screener/rules", headers=self.h).json()["rules"], [])
        self.client.post(f"/admin/bid-agent/screener/rules/{rid}/approve", headers=ADMIN)
        self.assertEqual(len(self.client.get("/client/screener/rules", headers=self.h).json()["rules"]), 1)
        out = self.client.post("/client/screener-service/proposals", headers=sk,
                               json={"rules": [dict(rule, agree=2, samples=2)]}).json()
        self.assertEqual((out["rules"][0]["id"], out["rules"][0]["status"]), (rid, "approved"))
        changed = dict(rule, similar={"tiers": [{"count": 1, "pct": 80}]})
        out = self.client.post("/client/screener-service/proposals", headers=sk, json={"rules": [changed]}).json()
        self.assertEqual((out["rules"][0]["status"], out["rules"][0]["replaces_id"]), ("changed", rid))
        evidence = self.client.get(f"/admin/bid-agent/screener/rules/{rid}/evidence", headers=ADMIN).json()
        self.assertEqual(evidence["evidence"][0]["notes"], "criteria in Section III")
        # the approved rule is in the service's config; the pending change is not
        cfg = self.client.get("/client/screener-service/config", headers=sk).json()
        self.assertEqual([r["id"] for r in cfg["rules"]], [rid])

        # monthly cap
        self.client.put("/admin/bid-agent/screener/builder", headers=ADMIN, json={"monthly_cap": 1})
        self.client.post(f"/admin/bid-agent/screener/training/{item['id']}/reread", headers=ADMIN)
        r = self.client.post("/client/screener-service/read-criteria", headers=sk, json={"training_id": item["id"]})
        self.assertEqual(r.status_code, 429)

    def test_upload_training_and_org_override(self):
        r = self.client.post("/admin/bid-agent/screener/training/upload", headers=ADMIN,
                             data={"dept_name": "Brihanmumbai Municipal Corporation", "work_type": "road",
                                   "value_cr": "75", "notes": "NIT clause 4"},
                             files=[("files", ("nit.txt", b"Eligibility criteria", "text/plain"))])
        self.assertEqual(r.status_code, 200, r.text)
        item = r.json()
        self.assertEqual((item["dept_key"], item["work_type"], item["upload"]["files"][0]["name"]),
                         ("brihanmumbai-municipal", "road", "nit.txt"))
        self.assertTrue(os.path.exists(item["upload"]["files"][0]["ref"]))
        lst = self.client.get("/admin/bid-agent/screener/training", headers=ADMIN).json()["items"]
        self.assertEqual(lst[0]["title"], "nit.txt")
        self.assertEqual(self.client.delete(f"/admin/bid-agent/screener/training/{item['id']}", headers=ADMIN).status_code, 200)

        ov = self.client.post("/client/screener/rules", headers=self.h, json={
            "dept_name": "Road Authority", "work_type": "road", "similar": {"tiers": [{"count": 1, "pct": 50}]},
            "turnover": {"basis": "avg", "pct": 30, "years": 3}}).json()
        self.assertEqual(len(ov["overrides"]), 1)
        orgs = self.client.get("/admin/bid-agent/screener/orgs", headers=ADMIN).json()
        self.assertEqual(len(orgs["overrides"]), 1)
        self.assertEqual(self.client.post("/admin/bid-agent/screener/test-provider", headers=ADMIN,
                                          json={"name": "nope"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
