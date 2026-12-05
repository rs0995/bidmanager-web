"""Department library (profile + gold per department) and uploads without department/value.

    BID_AGENT_SERVER_DIR="Server UI/server" python -m unittest discover -s bid_agent_server/tests
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

import test_server_routes as base
from test_screener_routes import ADMIN, ScreenerRouteTests

SERVER_DIR = base.SERVER_DIR


@unittest.skipUnless(SERVER_DIR and os.path.isdir(os.path.join(SERVER_DIR, "bid_agent")),
                     "set BID_AGENT_SERVER_DIR to a server dir with bid_agent installed")
class ScreenerLibraryTests(unittest.TestCase):
    setUpClass = ScreenerRouteTests.setUpClass
    setUp = ScreenerRouteTests.setUp
    tearDown = ScreenerRouteTests.tearDown
    _key = ScreenerRouteTests._key

    def test_value_from_text(self):
        v = self.sr.value_from_text
        self.assertEqual(v("Estimated cost: Rs. 45.20 Crore"), 45.2)
        self.assertEqual(v("Estimated cost put to tender Rs.1,30,94,42,561/-\nTime allowed: 24 months"), 130.9443)
        self.assertEqual(v("Cost of tender document Rs 5000\nEstimated Cost (Rs) 2,45,67,890"), 2.4568)
        self.assertIsNone(v("No value stated here"))

    def test_upload_without_department_or_value(self):
        r = self.client.post("/admin/bid-agent/screener/training/upload", headers=ADMIN,
                             data={"work_type": "road"},
                             files=[("files", ("nit.txt", b"Eligibility criteria", "text/plain"))])
        self.assertEqual(r.status_code, 200, r.text)
        item = r.json()
        self.assertEqual((item["dept_key"], item["dept_name"], item["value_cr"]), ("", "", None))
        bad = self.client.post("/admin/bid-agent/screener/training/upload", headers=ADMIN,
                               data={"work_type": "road", "value_cr": "lots"},
                               files=[("files", ("nit.txt", b"x", "text/plain"))])
        self.assertEqual(bad.status_code, 400)

    def test_training_drafts_library_used_by_any_model_after_approval(self):
        sk = self._key()
        item = self.client.post("/admin/bid-agent/screener/training", headers=ADMIN,
                                json={"tender_db_id": 1, "value_cr": 200}).json()
        self.client.put("/admin/bid-agent/screener/builder", headers=ADMIN,
                        json={"enabled": True, "monthly_cap": 10, "reader": "groq"})

        from test_pipeline import FakeLLM

        systems = []

        class Catcher(FakeLLM):
            def json_call(self, system, content, schema, **kw):
                systems.append((sorted(schema["properties"]), system))
                if "profile" in schema["properties"]:
                    return {"profile": "Master file is the NIT; criteria in the PQ volume."}
                return super().json_call(system, content, schema, **kw)

        from bid_agent.store import Store

        def read():
            systems.clear()
            # No document cache, so every read asks the model again (same documents each time here).
            with mock.patch.object(self.sr, "CompatLLM", lambda p, log: Catcher()), \
                    mock.patch.object(Store, "get_doc_cache", return_value=None):
                return self.client.post("/client/screener-service/read-criteria", headers=sk,
                                        json={"training_id": item["id"]}).json()

        out = read()
        self.assertEqual(out["status"], "read", out)
        self.assertFalse(out["result"]["library_used"])
        lib = self.client.get("/admin/bid-agent/screener/library", headers=ADMIN).json()
        self.assertEqual(len(lib["items"]), 1)
        draft = lib["items"][0]
        self.assertEqual((draft["dept_key"], draft["status"], draft["source"]), ("road-authority", "draft", "training"))
        self.assertEqual(draft["profile"], "Master file is the NIT; criteria in the PQ volume.")
        self.assertEqual(draft["gold"]["criteria"][0]["metric"], "avg_annual_turnover")
        self.assertIn({"dept_key": "road-authority", "dept_name": "Road Authority"}, lib["departments"])

        # A draft is not used: the next read has no reference.
        self.client.post(f"/admin/bid-agent/screener/training/{item['id']}/reread", headers=ADMIN)
        read()
        self.assertFalse(any("Reference from earlier tenders" in s for _p, s in systems))

        # Approved: the profile goes on every call, the gold example only on the criteria read.
        self.client.put(f"/admin/bid-agent/screener/library/{draft['id']}", headers=ADMIN,
                        json={"profile": "Criteria are in the PQ volume, section 3."})
        self.assertEqual(self.client.post(f"/admin/bid-agent/screener/library/{draft['id']}/approve",
                                          headers=ADMIN).json()["status"], "approved")
        self.client.post(f"/admin/bid-agent/screener/training/{item['id']}/reread", headers=ADMIN)
        out = read()
        self.assertTrue(out["result"]["library_used"])
        crit_sys = [s for p, s in systems if "criteria" in p and "ranges" not in p]
        self.assertTrue(crit_sys and "Criteria are in the PQ volume, section 3." in crit_sys[0])
        self.assertIn("avg_annual_turnover", crit_sys[0])
        seg_sys = [s for p, s in systems if "segments" in p]
        if seg_sys:  # cached segment maps skip this call
            self.assertIn("section 3", seg_sys[0])
            self.assertNotIn("avg_annual_turnover", seg_sys[0])
        # The re-read made a new draft; the approved entry stays.
        statuses = sorted(i["status"] for i in self.client.get("/admin/bid-agent/screener/library",
                                                                   headers=ADMIN).json()["items"])
        self.assertEqual(statuses, ["approved", "draft"])

    def test_import_rename_and_delete(self):
        r = self.client.post("/admin/bid-agent/screener/library/import", headers=ADMIN,
                             data={"dept_name": "CPWD", "profile": "Section A and B is the master.",
                                   "gold": '{"checklist": {"similar_work_experience": {"status": "stated"}}}'})
        self.assertEqual(r.status_code, 200, r.text)
        e = r.json()
        self.assertEqual((e["dept_key"], e["status"], e["source"]), ("cpwd", "draft", "mac-import"))
        self.assertEqual(self.client.post("/admin/bid-agent/screener/library/import", headers=ADMIN,
                                          data={"dept_name": "X", "gold": "{bad"}).status_code, 400)
        e = self.client.put(f"/admin/bid-agent/screener/library/{e['id']}", headers=ADMIN,
                            json={"dept_name": "Central Public Works Department"}).json()
        self.assertEqual(e["dept_key"], "central-public-works-department")
        self.assertEqual(self.client.delete(f"/admin/bid-agent/screener/library/{e['id']}", headers=ADMIN).status_code, 200)
        self.assertEqual(self.client.get("/admin/bid-agent/screener/library", headers=ADMIN).json()["items"], [])


if __name__ == "__main__":
    unittest.main()
