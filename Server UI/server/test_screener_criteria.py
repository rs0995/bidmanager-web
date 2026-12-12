"""Our limits + free-text qualification criteria: console route, cleaning, and the agent's prompt text."""

import os
import sqlite3
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(__file__))

from fastapi import APIRouter, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from bid_agent import screener_routes  # noqa: E402
from bid_agent.screener_routes import clean_criteria, clean_limits, limits_text  # noqa: E402


class HelperTests(unittest.TestCase):
    def test_clean_criteria(self):
        lines = ["  Class AA  registration ", "", "ISO 9001", "ISO 9001", "x" * 400] + [f"l{i}" for i in range(40)]
        out = clean_criteria(lines)
        self.assertEqual(out[:2], ["Class AA registration", "ISO 9001"])
        self.assertEqual(len(out[2]), 300)
        self.assertEqual(len(out), 30)
        self.assertEqual(clean_criteria("a\n\nb"), ["a", "b"])

    def test_clean_limits(self):
        out = clean_limits({"turnover": {"avg_5y_cr": "60", "avg_3y_cr": "", "bogus": 3},
                            "works": {"road": [40, "90", None], "spaceship": [1]},
                            "criteria": ["ISO 9001", " "], "extra": 1})
        self.assertEqual(out["turnover"], {"avg_5y_cr": 60.0})
        self.assertEqual(out["works"], {"road": [90.0, 40.0]})
        self.assertEqual(out["criteria"], ["ISO 9001"])
        self.assertEqual(out["extra"], 1)
        with self.assertRaises(Exception):
            clean_limits({"turnover": {"avg_5y_cr": -1}})

    def test_limits_text(self):
        text = limits_text({"turnover": {"avg_5y_cr": 60}, "works": {"water_supply": [90, 60]},
                            "criteria": ["Class AA registration with PWD"]})
        self.assertIn("Average turnover, last 5 years: Rs 60 Cr", text)
        self.assertIn("Largest completed water supply works: Rs 90 Cr, Rs 60 Cr", text)
        self.assertIn("- Class AA registration with PWD", text)
        self.assertEqual(limits_text({}), "")


class AdminRouteTests(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(), "t.db")
        self.settings = {}

        def connect():
            return sqlite3.connect(self.db)

        with sqlite3.connect(self.db) as c:
            c.execute("CREATE TABLE client_users (id INTEGER PRIMARY KEY, email TEXT, display_name TEXT, "
                      "status TEXT DEFAULT 'active')")
            c.execute("CREATE TABLE client_org_members (user_id INTEGER, org_id INTEGER, role TEXT)")
            c.execute("INSERT INTO client_users (id, email, display_name) VALUES (1, 'solo@test.com', '')")
            c.execute("INSERT INTO client_users (id, email, display_name) VALUES (2, 'm@test.com', 'Member')")
            c.execute("INSERT INTO client_org_members VALUES (2, 9, 'admin')")

        @contextmanager
        def get_db():
            c = sqlite3.connect(self.db)
            try:
                yield c
            finally:
                c.close()

        core = types.SimpleNamespace(ScraperBackend=types.SimpleNamespace(
            set_setting=lambda k, v: self.settings.__setitem__(k, v)))
        client_api = types.SimpleNamespace(_get_db=get_db, require_client_user=lambda: 1)
        fake_org_access = types.ModuleType("org_access")
        fake_org_access.list_orgs = lambda conn: [{"id": 9, "name": "Acme Infra"}]
        sys.modules["org_access"] = fake_org_access
        self.addCleanup(sys.modules.pop, "org_access", None)
        admin = APIRouter(prefix="/admin/bid-agent")
        self.st = screener_routes.register(
            APIRouter(prefix="/client"), admin, core=core, client_api=client_api, bid_store=None, connect=connect,
            setting=lambda k, d="": self.settings.get(k, d), make_llm=None, materialize=None,
            account=lambda uid: {}, owner_of=lambda uid: f"user:{uid}")
        app = FastAPI()
        app.include_router(admin)
        self.http = TestClient(app)

    def test_save_and_list(self):
        r = self.http.put("/admin/bid-agent/screener/orgs/org:9/limits",
                          json={"turnover": {"avg_5y_cr": 60}, "works": {"road": [40, 90]},
                                "criteria": ["Class AA registration", ""]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["limits"]["criteria"], ["Class AA registration"])
        self.assertEqual(self.st.get_limits("org:9")["works"], {"road": [90.0, 40.0]})
        self.assertIn("rescreen", self.settings.get(screener_routes.S_FLAGS, ""))
        owners = self.http.get("/admin/bid-agent/screener/orgs").json()["owners"]
        self.assertEqual([(o["owner_key"], o["label"]) for o in owners],
                         [("org:9", "Acme Infra"), ("user:1", "solo@test.com")])

    def test_add_and_remove_work_type(self):
        base = "/admin/bid-agent/screener"
        r = self.http.post(base + "/work-types", json={"label": "Tunnels"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["added"], "tunnels")
        self.assertEqual(body["work_types"][-2:], ["tunnels", "other"])
        self.assertEqual(body["work_type_labels"], {"tunnels": "Tunnels"})
        # registered as keywords, matched before the broad built-in words
        self.assertEqual(list(body["keywords"])[0], "tunnels")
        self.assertEqual(body["keywords"]["tunnels"], ["tunnels", "tunnel"])
        self.assertEqual(screener_routes.guess_work_type("Construction of tunnel at Thane", body["keywords"]),
                         "tunnels")
        # duplicates of built-in or added types are refused, plural or not
        self.assertEqual(self.http.post(base + "/work-types", json={"label": "Roads"}).status_code, 409)
        self.assertEqual(self.http.post(base + "/work-types", json={"label": "tunnel"}).status_code, 409)
        self.assertEqual(self.http.post(base + "/work-types", json={"label": "  "}).status_code, 400)
        # limits for it are kept; it reaches the config the service reads
        r = self.http.put(base + "/orgs/org:9/limits", json={"works": {"tunnels": [120]}})
        self.assertEqual(r.json()["limits"]["works"], {"tunnels": [120.0]})
        self.assertIn("tunnels", self.http.get(base).json()["work_types"])
        # a keywords save keeps added types first
        kw = self.http.get(base + "/keywords").json()["keywords"]
        r = self.http.put(base + "/keywords", json={"keywords": {k: kw[k] for k in reversed(list(kw))}})
        self.assertEqual(list(r.json()["keywords"])[0], "tunnels")
        # built-ins can't be removed; added ones can, with their keywords
        self.assertEqual(self.http.delete(base + "/work-types/road").status_code, 400)
        self.assertEqual(self.http.delete(base + "/work-types/nope").status_code, 404)
        r = self.http.delete(base + "/work-types/tunnels")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("tunnels", r.json()["work_types"])
        self.assertNotIn("tunnels", r.json()["keywords"])

    def test_bad_owner_key(self):
        r = self.http.put("/admin/bid-agent/screener/orgs/admin/limits", json={})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
