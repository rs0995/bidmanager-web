import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from screener.ai import AI, AIError  # noqa: E402
from screener.run import Screener, State  # noqa: E402
from screener.server_api import ServerError  # noqa: E402

RULE = {"id": 7, "scope": "global", "status": "approved", "dept_key": "bmc", "work_type": "road",
        "similar": {"tiers": [{"count": 1, "pct": 60}, {"count": 2, "pct": 40}, {"count": 3, "pct": 30}]},
        "turnover": {"basis": "avg", "pct": 30, "years": 5}}
TENDERS = [
    {"id": 1, "title": "Concretisation of roads in K-West", "org_chain": "BMC||Roads", "dept_key": "bmc",
     "dept_name": "BMC", "tender_value": "50.00 Crore", "location": "Mumbai"},
    {"id": 2, "title": "Supply and laying of something unusual", "org_chain": "BMC||Roads", "dept_key": "bmc",
     "dept_name": "BMC", "tender_value": "NA"},
    {"id": 3, "title": "Road resurfacing", "org_chain": "PWD||Pune", "dept_key": "pwd", "dept_name": "PWD",
     "tender_value": "12,00,00,000", "location": "Pune"},
]


class FakeServer:
    def __init__(self, enabled=True, instructions="", builder=None, training=None):
        self.cfg = {"enabled": enabled, "providers": [{"name": "groq", "base_url": "x", "model": "m"}],
                    "options": {"batch_size": 50, "rpm": 600}, "keywords": None, "builder": builder or {},
                    "flags": {}, "rules": [RULE],
                    "limits": {"org:1": {"turnover": {"avg_5y_cr": 60}, "works": {"road": [90, 60, 40]}}},
                    "prefs": [{"user_id": 5, "owner_key": "org:1", "filters": {}, "instructions": instructions,
                               "version": 2}]}
        self.posted, self.beats, self.feeds = [], [], []
        self.training_items = training or []
        self.proposed = None
        self.reads = []

    def config(self):
        return self.cfg

    def feed(self, mode, after_id, limit):
        self.feeds.append((mode, after_id))
        items = [t for t in TENDERS if t["id"] > after_id]
        return {"items": items, "next_after_id": items[-1]["id"] if items else after_id, "has_more": False}

    def post_results(self, facts, results):
        self.posted.append((facts, results))
        return {"ok": True}

    def heartbeat(self, info):
        self.beats.append(info)
        return {"ok": True}

    def training(self, status):
        return {"items": [t for t in self.training_items if t["status"] == status]}

    def read_criteria(self, tid):
        self.reads.append(tid)
        for t in self.training_items:
            if t["id"] == tid:
                t["status"] = "read"
                return t
        raise ServerError("nope", 404)

    def proposals(self, evidence, rules):
        self.proposed = (evidence, rules)
        return {"ok": True}


def fake_ai(answer):
    def factory(providers, rpm):
        return AI(providers, rpm=600, log=lambda m: None, chat=lambda p, s, u, mt, to: answer(s, u),
                  sleep=lambda s: None)
    return factory


def work_type_answer(system, user):
    if "label" in system:
        return '{"items": [{"id": 2, "type": "road"}]}'
    return '{"items": [{"id": 1, "match": true, "reason": "Mumbai road work"}]}'


class AIWorkTypeTests(unittest.TestCase):
    def test_added_types_are_offered_and_accepted(self):
        seen = {}

        def answer(system, user):
            seen["system"] = system
            return '{"items": [{"id": 1, "type": "tunnels"}, {"id": 2, "type": "spaceship"}]}'

        ai = fake_ai(answer)([{"name": "x", "base_url": "u", "model": "m", "api_key": "k"}], 600)
        labels, _ = ai.work_types([{"id": 1, "title": "Twin tube tunnel"}, {"id": 2, "title": "?"}],
                                  ["road", "tunnels", "other"], {"tunnels": "Tunnels"})
        self.assertIn("tunnels", seen["system"])
        self.assertEqual(labels, {1: "tunnels", 2: "other"})


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = State(os.path.join(self.tmp, "state.json"))

    def test_off_only_heartbeats(self):
        srv = FakeServer(enabled=False)
        Screener(srv, self.state, fake_ai(work_type_answer)).tick()
        self.assertEqual(srv.posted, [])
        self.assertEqual(srv.beats[0]["status"], "off")

    def test_screens_users_and_uses_ai_for_unclear_titles(self):
        srv = FakeServer(instructions="Only road works in Mumbai")
        s = Screener(srv, self.state, fake_ai(work_type_answer))
        info = s.tick()
        facts, results = srv.posted[0]
        self.assertEqual({f["tender_db_id"]: (f["work_type"], f["source"]) for f in facts},
                         {1: ("road", "keywords"), 2: ("road", "groq"), 3: ("road", "keywords")})
        by = {r["tender_db_id"]: r for r in results}
        self.assertEqual(by[1]["verdict"], "eligible")          # 50 Cr <= 150 Cr
        self.assertEqual(by[1]["interest"], "yes")
        self.assertIn("Matches your interests", by[1]["reasons"][0])
        self.assertEqual(by[2]["verdict"], "value_unknown")
        self.assertEqual(by[3]["verdict"], "check_rules")       # no PWD rule
        self.assertEqual(info["status"], "on")
        self.assertEqual(srv.feeds, [("open", 0)])              # first run screens every open tender
        # next tick: only new tenders after the cursor, and work types are remembered
        s.tick()
        self.assertEqual(srv.feeds[-1], ("new", 3))
        # a rescreen flag re-reads all open tenders
        srv.cfg["flags"] = {"rescreen": 99.0}
        s.tick()
        self.assertEqual(srv.feeds[-1], ("open", 0))
        state = State(os.path.join(self.tmp, "state.json"))
        self.assertEqual(state.data["work_types"]["2"], ["road", "groq"])

    def _criteria_server(self, lines, members=1):
        srv = FakeServer()
        srv.cfg["limits"]["org:1"]["criteria"] = lines
        srv.cfg["prefs"] = [{"user_id": 5 + i, "owner_key": "org:1", "filters": {}, "instructions": "",
                             "version": 1} for i in range(members)]
        return srv

    def test_criteria_false_makes_not_eligible(self):
        calls = []

        def answer(system, user):
            if "qualifications" in system:
                calls.append(user)
                return '{"items": [{"id": 1, "meets": false, "reason": "needs Class AA registration"}]}'
            return work_type_answer(system, user)
        srv = self._criteria_server(["Class A registration with PWD"], members=2)
        Screener(srv, self.state, fake_ai(answer)).tick()
        by = {}
        for r in srv.posted[0][1]:
            by.setdefault(r["tender_db_id"], []).append(r)
        self.assertEqual([r["verdict"] for r in by[1]], ["not_eligible", "not_eligible"])
        self.assertEqual(by[1][0]["reasons"][0], "Criteria: needs Class AA registration")
        self.assertEqual(len(calls), 1)                       # one call shared by both members
        self.assertIn("Class A registration with PWD", calls[0])
        self.assertEqual(by[2][0]["verdict"], "value_unknown")  # only eligible/borderline are checked

    def test_criteria_unknown_keeps_verdict_and_met_adds_reason(self):
        def answer(system, user):
            if "qualifications" in system:
                return '{"items": [{"id": 1, "meets": null, "reason": ""}]}'
            return work_type_answer(system, user)
        srv = self._criteria_server(["ISO 9001"])
        Screener(srv, self.state, fake_ai(answer)).tick()
        r1 = next(r for r in srv.posted[0][1] if r["tender_db_id"] == 1)
        self.assertEqual(r1["verdict"], "eligible")
        self.assertFalse(any(x.startswith("Criteria") for x in r1["reasons"]))

        def met(system, user):
            if "qualifications" in system:
                return '{"items": [{"id": 1, "meets": true, "reason": "road work in Mumbai"}]}'
            return work_type_answer(system, user)
        srv = self._criteria_server(["ISO 9001"])
        Screener(srv, State(os.path.join(self.tmp, "s2.json")), fake_ai(met)).tick()
        r1 = next(r for r in srv.posted[0][1] if r["tender_db_id"] == 1)
        self.assertEqual(r1["verdict"], "eligible")
        self.assertEqual(r1["reasons"][-1], "Criteria met: road work in Mumbai")

    def test_no_criteria_no_call(self):
        calls = []

        def answer(system, user):
            if "qualifications" in system:
                calls.append(user)
            return work_type_answer(system, user)
        srv = self._criteria_server([])
        Screener(srv, self.state, fake_ai(answer)).tick()
        self.assertEqual(calls, [])

    def test_ai_down_falls_back_to_keywords(self):
        def broken(system, user):
            raise AIError("down", 500)
        srv = FakeServer(instructions="anything")
        Screener(srv, self.state, fake_ai(broken)).tick()
        facts, results = srv.posted[0]
        self.assertEqual({f["tender_db_id"]: f["source"] for f in facts}[2], "guessed")
        self.assertEqual({r["tender_db_id"]: r["interest"] for r in results}[1], "")  # not checked, not dropped
        self.assertTrue(srv.beats[-1]["errors"])

    def test_builder_reads_queued_and_proposes(self):
        crit = [{"metric": "similar_work_value", "threshold_inr_cr": 30, "threshold_count": 1},
                {"metric": "avg_annual_turnover", "threshold_inr_cr": 15, "period_years": 5, "requirement": "avg"}]
        items = [{"id": i, "status": "queued", "dept_key": "bmc", "dept_name": "BMC", "work_type": "road",
                  "value_cr": 50, "result": {"value_cr": 50, "criteria": crit}} for i in (11, 12)]
        srv = FakeServer(enabled=False, builder={"enabled": True, "reader": "groq"}, training=items)
        info = Screener(srv, self.state, fake_ai(work_type_answer)).tick()
        self.assertEqual(srv.reads, [11, 12])
        self.assertEqual(info["builder"]["proposed"], 1)
        evidence, rules = srv.proposed
        self.assertEqual(len(evidence), 2)
        self.assertEqual((rules[0]["similar"]["tiers"], rules[0]["turnover"]["pct"], rules[0]["agree"]),
                         ([{"count": 1, "pct": 60}], 30, 2))

    def test_builder_waits_for_reader(self):
        srv = FakeServer(enabled=False, builder={"enabled": True, "reader": ""},
                         training=[{"id": 1, "status": "queued", "dept_key": "x", "work_type": "road"}])
        info = Screener(srv, self.state, fake_ai(work_type_answer)).tick()
        self.assertEqual(srv.reads, [])
        self.assertIn("reader", info["builder"]["message"])


if __name__ == "__main__":
    unittest.main()
