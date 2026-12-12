import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from screener import engine  # noqa: E402

BMC = {"id": 1, "scope": "global", "status": "approved", "dept_key": "brihanmumbai-municipal",
       "dept_pattern": "BMC, Municipal Corporation of Greater Mumbai", "work_type": "building",
       "similar": {"tiers": [{"count": 1, "pct": 60}, {"count": 2, "pct": 40}, {"count": 3, "pct": 30}]},
       "turnover": {"basis": "avg", "pct": 30, "years": 5}}
MMRDA = {"id": 2, "scope": "global", "status": "approved", "dept_key": "mumbai-metropolitan-region-development-authority",
         "work_type": "bridge",
         "similar": {"tiers": [{"count": 1, "pct": 80}, {"count": 2, "pct": 50}, {"count": 3, "pct": 40}]},
         "turnover": {"basis": "total", "pct": 150, "years": 3}}
LIMITS = {"turnover": {"avg_5y_cr": 60, "total_3y_cr": 150},
          "works": {"building": [90, 60, 40], "bridge": [40, 30, 20]}}


class ValueTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(engine.parse_value_cr("12,34,56,789"), 12.3457)
        self.assertEqual(engine.parse_value_cr("Rs. 45.00 Crore"), 45.0)
        self.assertEqual(engine.parse_value_cr("3.2 Lakh"), 0.032)
        self.assertIsNone(engine.parse_value_cr("NA"))
        self.assertIsNone(engine.parse_value_cr(""))

    def test_work_type(self):
        self.assertEqual(engine.keyword_work_type("Construction of ROB at Dadar"), "bridge")
        self.assertEqual(engine.keyword_work_type("Concretisation of roads in K-West ward"), "road")
        self.assertIsNone(engine.keyword_work_type("Supply of laptops"))
        self.assertEqual(engine.keyword_work_type("Repairs to municipal school building"), "building")

    def test_work_type_added_in_console(self):
        kw = {"tunnels": ["tunnels", "tunnel"], **engine.DEFAULT_KEYWORDS}
        allowed = engine.WORK_TYPES[:-1] + ["tunnels", "other"]
        self.assertEqual(engine.keyword_work_type("Construction of tunnel at Thane", kw, allowed), "tunnels")
        # an older server (no list) still gets only the built-ins
        self.assertEqual(engine.keyword_work_type("Construction of tunnel at Thane", kw), "other")


class ScreenTests(unittest.TestCase):
    def t(self, chain):
        return {"org_chain": chain, "dept_key": "", "dept_name": chain.split("||")[0]}

    def test_rule_matching_override_first(self):
        t = self.t("Municipal Corporation of Greater Mumbai||Buildings")
        self.assertEqual(engine.match_rule(t, "building", [BMC], "org:1")["id"], 1)
        self.assertIsNone(engine.match_rule(t, "road", [BMC], "org:1"))
        mine = dict(BMC, id=9, scope="org:1")
        self.assertEqual(engine.match_rule(t, "building", [BMC, mine], "org:1")["id"], 9)
        self.assertEqual(engine.match_rule(t, "building", [BMC, mine], "org:2")["id"], 1)

    def test_max_values(self):
        # building: 90/0.6=150, 60/0.4=150, 40/0.3=133 -> 150; turnover 60/0.3 = 200 -> 150
        tech, _ = engine.technical_max(LIMITS, BMC, "building")
        fin, _ = engine.financial_max(LIMITS, BMC)
        self.assertEqual((round(tech), round(fin)), (150, 200))
        # bridge MMRDA: 40/0.8=50, 30/0.5=60, 20/0.4=50 -> 60 ; total 3y 150/1.5 = 100
        self.assertEqual(round(engine.technical_max(LIMITS, MMRDA, "bridge")[0]), 60)
        self.assertEqual(round(engine.financial_max(LIMITS, MMRDA)[0]), 100)
        fixed = dict(BMC, turnover={"basis": "fixed", "amount_cr": 50, "years": 5})
        self.assertEqual(engine.financial_max(LIMITS, fixed)[0], math.inf)

    def test_verdicts(self):
        t = self.t("BMC||Buildings")
        self.assertEqual(engine.screen(t, 120, "building", BMC, LIMITS)["verdict"], "eligible")
        self.assertEqual(engine.screen(t, 160, "building", BMC, LIMITS)["verdict"], "borderline")
        self.assertEqual(engine.screen(t, 200, "building", BMC, LIMITS)["verdict"], "not_eligible")
        self.assertEqual(engine.screen(t, None, "building", BMC, LIMITS)["verdict"], "value_unknown")
        self.assertEqual(engine.screen(t, 10, "building", None, LIMITS)["verdict"], "check_rules")
        self.assertEqual(engine.screen(t, 10, "road", dict(BMC, work_type="road"), LIMITS)["verdict"], "check_limits")
        r = engine.screen(t, 120, "building", BMC, LIMITS)
        self.assertIn("we qualify up to ₹150 Cr", r["reasons"][0])
        self.assertEqual(r["max_value_cr"], 150)

    def test_filters(self):
        t = {"org_chain": "BMC||Roads", "location": "Mumbai", "title": "Road works"}
        f = {"value_min_cr": 5, "value_max_cr": 100, "work_types": ["road"], "locations": ["mumbai", "thane"],
             "departments_exclude": ["mmrda"]}
        self.assertEqual(engine.apply_filters(t, 50, "road", f), (True, ""))
        self.assertFalse(engine.apply_filters(t, 2, "road", f)[0])
        self.assertFalse(engine.apply_filters(t, 50, "bridge", f)[0])
        self.assertFalse(engine.apply_filters(dict(t, location="Pune", title="x"), 50, "road", f)[0])
        self.assertFalse(engine.apply_filters(t, 50, "road", {"departments_include": ["mmrda"]})[0])


class BuilderTests(unittest.TestCase):
    def test_criteria_to_evidence_from_thresholds(self):
        crit = [{"metric": "similar_work_value", "threshold_inr_cr": 60, "threshold_count": 1, "requirement": "x"},
                {"metric": "similar_work_value", "threshold_inr_cr": 40, "threshold_count": 2, "requirement": "x"},
                {"metric": "similar_work_value", "threshold_inr_cr": 30, "threshold_count": 3, "requirement": "x"},
                {"metric": "avg_annual_turnover", "threshold_inr_cr": 30, "period_years": 5,
                 "requirement": "Average annual turnover of last 5 years"}]
        ev = engine.criteria_to_evidence(crit, 100)
        self.assertEqual(ev["tiers"], [{"count": 1, "pct": 60}, {"count": 2, "pct": 40}, {"count": 3, "pct": 30}])
        self.assertEqual(ev["turnover"], {"basis": "avg", "pct": 30, "years": 5})

    def test_criteria_to_evidence_from_text(self):
        crit = [{"subject": "Similar work", "requirement": "One similar work of 80% or two similar works each of 50% "
                                                          "or three similar works each of 40% of estimated cost"},
                {"subject": "Financial", "requirement": "Cumulative turnover of last three financial years shall be "
                                                        "at least 150% of the estimated cost"}]
        ev = engine.criteria_to_evidence(crit, 55)
        self.assertEqual([(t["count"], t["pct"]) for t in ev["tiers"]], [(1, 80), (2, 50), (3, 40)])
        self.assertEqual(ev["turnover"], {"basis": "total", "pct": 150, "years": 3})

    def test_aggregate(self):
        a = {"tiers": [{"count": 1, "pct": 60}], "turnover": {"basis": "avg", "pct": 30, "years": 5}}
        b = {"tiers": [{"count": 1, "pct": 65}], "turnover": {"basis": "avg", "pct": 30, "years": 5}}
        c = {"tiers": [{"count": 1, "pct": 80}], "turnover": {"basis": "avg", "pct": 30, "years": 5}}
        r = engine.aggregate([a, a, b])
        self.assertEqual((r["agree"], r["samples"], r["status"], r["similar"]["tiers"][0]["pct"]), (2, 3, "proposed", 60))
        self.assertEqual(engine.aggregate([a, a, c])["status"], "varies")
        self.assertIsNone(engine.aggregate([{"tiers": [], "turnover": {}}]))


if __name__ == "__main__":
    unittest.main()
