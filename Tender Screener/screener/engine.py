"""Screening maths: plain code, no AI, no network.

* ``parse_value_cr``: tender value text -> ₹ crore.
* ``keyword_work_type``: work type from title / description keywords.
* ``match_rule``: the approved rule for a tender's department and work type
  (the organisation's own override first, then the shared rulebook).
* ``screen``: can we qualify? -> verdict, the maximum value we qualify for, reasons.
* ``apply_filters``: a user's simple interest filters.
* ``criteria_to_evidence`` / ``aggregate``: the rulebook builder's maths, turning a
  training tender's criteria into percentages of its value and combining samples.

Limits (entered by each organisation, ₹ crore)::

    {"turnover": {"avg_5y_cr": 150, "avg_3y_cr": 160, "total_3y_cr": 480, "total_5y_cr": 750},
     "works": {"bridge": [90, 60, 40], "building": [120, 80, 55]}}   # three largest works

Rule::

    {"similar": {"tiers": [{"count": 1, "pct": 60}, {"count": 2, "pct": 40}, {"count": 3, "pct": 30}]},
     "turnover": {"basis": "avg" | "total" | "fixed", "pct": 30, "years": 5, "amount_cr": 0}}
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Optional

WORK_TYPES = ["building", "road", "bridge", "metro", "water_supply", "drainage", "electrical",
              "mechanical", "marine", "railway", "other"]

WORK_TYPE_LABELS = {"building": "Buildings", "road": "Roads", "bridge": "Bridges", "metro": "Metro",
                    "water_supply": "Water supply", "drainage": "Drainage / sewerage", "electrical": "Electrical",
                    "mechanical": "Mechanical", "marine": "Marine", "railway": "Railway", "other": "Other works"}

# Same defaults as the server (bid_agent/screener_routes.py); the console's list wins.
DEFAULT_KEYWORDS = {
    "bridge": ["bridge", "flyover", "fly over", "rob", "rub", "road over bridge", "road under bridge", "viaduct",
               "foot over bridge", "fob", "culvert", "elevated road", "interchange"],
    "metro": ["metro", "mrts", "monorail", "metro station", "rail transit"],
    "railway": ["railway", "rail line", "track work", "platform", "station building", "rvnl", "mrvc", "suburban"],
    "road": ["road", "highway", "concretisation", "concretization", "carriageway", "pavement", "footpath",
             "asphalt", "resurfacing", "widening", "nh-", "sh-", "junction improvement"],
    "water_supply": ["water supply", "pipeline", "water main", "wtp", "water treatment", "reservoir", "esr",
                     "pumping station", "distribution network"],
    "drainage": ["drain", "drainage", "sewer", "sewerage", "storm water", "swd", "nalla", "nallah", "stp",
                 "sewage treatment"],
    "electrical": ["electrical", "electrification", "street light", "substation", "cabling", "hvac", "lift",
                   "elevator", "escalator"],
    "marine": ["jetty", "port", "harbour", "harbor", "coastal", "berth", "dredging", "breakwater"],
    "building": ["building", "school", "hospital", "quarters", "residential", "office", "hostel", "auditorium",
                 "market", "community hall", "construction of", "repairs to", "redevelopment", "toilet", "college"],
}

TURNOVER_KEYS = {("avg", 3): "avg_3y_cr", ("avg", 5): "avg_5y_cr", ("total", 3): "total_3y_cr",
                 ("total", 5): "total_5y_cr"}


# ------------------------------------------------------------------ value
def parse_value_cr(text: Any) -> Optional[float]:
    """'12,34,56,789' -> 12.3457; '45.00 Crore' -> 45.0; '3.2 Lakh' -> 0.032; 'NA' -> None."""
    t = str(text or "").strip().lower().replace("₹", " ").replace("rs.", " ").replace("inr", " ")
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(crores?|cr\b|lakhs?|lacs?|l\b)?", t)
    if not m:
        return None
    try:
        n = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = (m.group(2) or "").strip()
    if unit.startswith("cr"):
        return round(n, 4)
    if unit.startswith(("lakh", "lac", "l")):
        return round(n / 100, 4)
    return round(n / 1e7, 4) if n >= 1000 else None


def fmt_cr(v: Optional[float]) -> str:
    if v is None:
        return "—"
    if v == math.inf:
        return "no limit"
    return f"₹{v:,.2f} Cr" if v < 100 else f"₹{v:,.0f} Cr"


# -------------------------------------------------------------- work type
def keyword_work_type(text: str, keywords: Optional[dict] = None,
                      allowed: Optional[list] = None) -> Optional[str]:
    """First work type whose keyword appears (as a word) in the text; None if none does.
    ``allowed`` is the server's list (built-ins plus types added in the console)."""
    t = f" {(text or '').lower()} "
    ok = allowed or WORK_TYPES
    for wt, words in (keywords or DEFAULT_KEYWORDS).items():
        for w in words:
            if re.search(r"(?<![a-z])" + re.escape(str(w).lower()) + r"(?![a-z])", t):
                return wt if wt in ok else "other"
    return None


# ------------------------------------------------------------------ rules
def _patterns(rule: dict) -> list[str]:
    return [p.strip().lower() for p in re.split(r"[,;\n]", rule.get("dept_pattern") or "") if p.strip()]


def rule_matches(rule: dict, tender: dict, work_type: str) -> bool:
    if rule.get("work_type") != work_type:
        return False
    if rule.get("dept_key") and rule["dept_key"] == tender.get("dept_key"):
        return True
    chain = (tender.get("org_chain") or "").lower()
    return any(p in chain for p in _patterns(rule))


def match_rule(tender: dict, work_type: str, rules: list[dict], owner_key: str) -> Optional[dict]:
    """The organisation's own approved override first, then the shared approved rule."""
    for scope in (owner_key, "global"):
        for r in rules:
            if r.get("scope") == scope and r.get("status", "approved") == "approved" and rule_matches(r, tender, work_type):
                return r
    return None


# --------------------------------------------------------------- qualify
def technical_max(limits: dict, rule: dict, work_type: str) -> tuple[Optional[float], str]:
    """Largest tender value our three largest works of this type satisfy."""
    tiers = (rule.get("similar") or {}).get("tiers") or []
    if not tiers:
        return math.inf, "No similar-work rule"
    works = sorted((float(w) for w in ((limits.get("works") or {}).get(work_type) or []) if w), reverse=True)
    if not works:
        return None, f"Enter your largest {WORK_TYPE_LABELS.get(work_type, work_type).lower()} works in Our limits"
    best, why = 0.0, ""
    for t in tiers:
        n, pct = int(t.get("count") or 1), float(t.get("pct") or 0)
        if pct <= 0 or len(works) < n:
            continue
        v = works[n - 1] * 100 / pct
        if v > best:
            best, why = v, f"{n} similar work{'s' if n > 1 else ''} of {pct:g}%"
    return best, why


def financial_max(limits: dict, rule: dict) -> tuple[Optional[float], str]:
    to = rule.get("turnover") or {}
    basis = to.get("basis") or ""
    if not basis:
        return math.inf, "No turnover rule"
    turnover = limits.get("turnover") or {}
    years = int(to.get("years") or 5)
    if basis == "fixed":
        have = turnover.get(TURNOVER_KEYS.get(("avg", years)) or "avg_5y_cr") or turnover.get("avg_5y_cr")
        if have in (None, ""):
            return None, "Enter your average turnover in Our limits"
        ok = float(have) >= float(to.get("amount_cr") or 0)
        return (math.inf if ok else 0.0), f"Turnover of {fmt_cr(float(to.get('amount_cr') or 0))} needed"
    key = TURNOVER_KEYS.get((basis, years)) or TURNOVER_KEYS.get((basis, 5))
    have = turnover.get(key)
    pct = float(to.get("pct") or 0)
    if have in (None, "") or pct <= 0:
        return None, f"Enter your {'average' if basis == 'avg' else 'total'} {years}-year turnover in Our limits"
    label = f"{'average' if basis == 'avg' else 'total'} turnover of {years} years ≥ {pct:g}%"
    return float(have) * 100 / pct, label


def screen(tender: dict, value_cr: Optional[float], work_type: str, rule: Optional[dict], limits: dict,
           borderline_pct: float = 10) -> dict:
    """-> {verdict, max_value_cr, reasons, rule_id}."""
    label = WORK_TYPE_LABELS.get(work_type, work_type)
    if value_cr is None:
        return {"verdict": "value_unknown", "max_value_cr": None, "rule_id": rule.get("id") if rule else None,
                "reasons": ["The tender value isn't stated in the listing."]}
    if rule is None:
        return {"verdict": "check_rules", "max_value_cr": None, "rule_id": None,
                "reasons": [f"No approved rule yet for {tender.get('dept_name') or 'this department'} · {label}."]}
    tech, tech_why = technical_max(limits, rule, work_type)
    fin, fin_why = financial_max(limits, rule)
    if tech is None or fin is None:
        return {"verdict": "check_limits", "max_value_cr": None, "rule_id": rule.get("id"),
                "reasons": [r for r, v in ((tech_why, tech), (fin_why, fin)) if v is None]}
    limit = min(tech, fin)
    reasons = [f"{label}: we qualify up to {fmt_cr(limit)}; this tender is {fmt_cr(value_cr)}."]
    reasons.append(f"Similar works: up to {fmt_cr(tech)} ({tech_why})." if tech != math.inf else tech_why + ".")
    reasons.append(f"Turnover: up to {fmt_cr(fin)} ({fin_why})." if fin != math.inf else fin_why + ".")
    if value_cr <= limit:
        verdict = "eligible"
    elif limit > 0 and value_cr <= limit * (1 + borderline_pct / 100):
        verdict = "borderline"
    else:
        verdict = "not_eligible"
    return {"verdict": verdict, "max_value_cr": None if limit == math.inf else round(limit, 2),
            "rule_id": rule.get("id"), "reasons": reasons}


# ---------------------------------------------------------------- filters
def apply_filters(tender: dict, value_cr: Optional[float], work_type: str, filters: dict) -> tuple[bool, str]:
    f = filters or {}
    lo, hi = f.get("value_min_cr"), f.get("value_max_cr")
    if value_cr is not None:
        if lo not in (None, "") and value_cr < float(lo):
            return False, f"Below your minimum value ({fmt_cr(float(lo))})"
        if hi not in (None, "") and value_cr > float(hi):
            return False, f"Above your maximum value ({fmt_cr(float(hi))})"
    wts = [w for w in (f.get("work_types") or []) if w]
    if wts and work_type not in wts:
        return False, f"Not one of your work types ({WORK_TYPE_LABELS.get(work_type, work_type)})"
    chain = (tender.get("org_chain") or "").lower()
    inc = [d.lower() for d in (f.get("departments_include") or []) if d]
    if inc and not any(d in chain for d in inc):
        return False, "Not one of your departments"
    exc = [d.lower() for d in (f.get("departments_exclude") or []) if d]
    if exc and any(d in chain for d in exc):
        return False, "Department excluded"
    locs = [loc.lower() for loc in (f.get("locations") or []) if loc]
    if locs:
        where = f"{tender.get('location') or ''} {tender.get('title') or ''} {chain}".lower()
        if not any(loc in where for loc in locs):
            return False, "Not in your locations"
    return True, ""


# ----------------------------------------------------------- rule builder
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "single": 1, "1": 1, "2": 2, "3": 3, "4": 4}


def _round5(x: float) -> int:
    return int(5 * round(float(x) / 5))


def _pct_tiers_from_text(text: str) -> list[dict]:
    """'one similar work of 60% … two similar works each of 40% … three … 30%' -> tiers."""
    tiers = []
    for m in re.finditer(r"\b(one|two|three|four|single|[1-4])\s+(?:\w+\s+){0,4}?works?\b[^%]{0,120}?(\d{1,3}(?:\.\d+)?)\s*%",
                         text or "", re.I):
        n = _WORD_NUM.get(m.group(1).lower())
        if n and all(t["count"] != n for t in tiers):
            tiers.append({"count": n, "pct": _round5(float(m.group(2)))})
    return sorted(tiers, key=lambda t: t["count"])


def criteria_to_evidence(criteria: list[dict], value_cr: Optional[float]) -> dict:
    """A training tender's criteria rows -> {tiers, turnover} as % of its value."""
    tiers: list[dict] = []
    turnover: dict = {}
    for c in criteria or []:
        metric = (c.get("metric") or "").lower()
        text = f"{c.get('subject') or ''} {c.get('requirement') or ''}"
        thr = c.get("threshold_inr_cr")
        if metric == "similar_work_value" or (re.search(r"similar\s+works?", text, re.I) and not turnover_like(text)):
            from_text = _pct_tiers_from_text(text)
            if from_text:
                for t in from_text:
                    if all(x["count"] != t["count"] for x in tiers):
                        tiers.append(t)
            elif thr and value_cr:
                n = int(c.get("threshold_count") or 1)
                if all(x["count"] != n for x in tiers):
                    tiers.append({"count": n, "pct": _round5(float(thr) / value_cr * 100)})
        elif metric == "avg_annual_turnover" or turnover_like(text):
            if turnover:
                continue
            years = int(c.get("period_years") or 0) or (3 if re.search(r"\b(three|3)\s*(financial\s*)?years", text, re.I) else 5)
            basis = "total" if re.search(r"cumulative|aggregate|total|combined|put together", text, re.I) else "avg"
            m = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", text)
            if m:
                turnover = {"basis": basis, "pct": _round5(float(m.group(1))), "years": years}
            elif thr and value_cr:
                turnover = {"basis": basis, "pct": _round5(float(thr) / value_cr * 100), "years": years}
            elif thr:
                turnover = {"basis": "fixed", "amount_cr": float(thr), "years": years}
    return {"tiers": sorted(tiers, key=lambda t: t["count"]), "turnover": turnover}


def turnover_like(text: str) -> bool:
    return bool(re.search(r"turn\s*-?\s*over", text or "", re.I))


def _key(ev: dict) -> tuple:
    return (tuple((t["count"], t["pct"]) for t in ev.get("tiers") or []),
            tuple(sorted((ev.get("turnover") or {}).items())))


def aggregate(evidence: list[dict], max_spread: float = 10) -> Optional[dict]:
    """Samples of one department + work type -> proposed rule (most common), "varies" when
    samples disagree by more than ``max_spread`` percentage points."""
    usable = [e for e in evidence if e.get("tiers") or e.get("turnover")]
    if not usable:
        return None
    counts = Counter(_key(e) for e in usable)
    best_key, agree = counts.most_common(1)[0]
    best = next(e for e in usable if _key(e) == best_key)
    status = "proposed"
    best_tiers = {t["count"]: t["pct"] for t in best.get("tiers") or []}
    best_to = best.get("turnover") or {}
    for e in usable:
        if _key(e) == best_key:
            continue
        tiers = {t["count"]: t["pct"] for t in e.get("tiers") or []}
        diff = max([abs(tiers[n] - best_tiers[n]) for n in tiers.keys() & best_tiers.keys()] + [0])
        to = e.get("turnover") or {}
        if to.get("pct") is not None and best_to.get("pct") is not None:
            diff = max(diff, abs(float(to["pct"]) - float(best_to["pct"])))
        if to.get("basis") != best_to.get("basis") or set(tiers) != set(best_tiers):
            diff = max(diff, max_spread + 1)
        if diff > max_spread:
            status = "varies"
    return {"similar": {"tiers": best.get("tiers") or []}, "turnover": best_to, "agree": agree,
            "samples": len(usable), "status": status}
