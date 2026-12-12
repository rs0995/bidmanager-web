"""Routes for the Tender Screener ("Tenders for you").

Three audiences:

* the screener service (folder ``Tender Screener/``, its own container) under
  ``/client/screener-service/*`` with the ``x-screener-key`` header: reads the
  feed and its config, writes results, reads training documents' criteria and
  posts proposed rules;
* the apps under ``/client/screener/*`` (``x-client-key``): results, dismiss,
  "Our limits" (org admins), interests (each user), rules (read; org overrides);
* the operator console under ``/admin/bid-agent/screener/*`` (admin key): on/off,
  AI providers and keys, the learned rulebook and its training set, stats.

Registered from ``server_routes.create_routers`` so ``api_server.py`` is unchanged.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import time
import uuid
from typing import Any, Callable, Optional

from fastapi import Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field

from . import agent
from . import ai_list
from .openai_compat import CompatLLM, LibraryLLM, NotedLLM, ProviderError, chat
from .screener_store import VERDICTS, WORK_TYPES, ScreenerStore
from .store import employer_from_org_chain, org_key_for

S_ENABLED = "screener_enabled"
S_PROVIDERS = "screener_providers"
S_OPTIONS = "screener_options"
S_KEYWORDS = "screener_keywords"
S_BUILDER = "screener_builder"
S_FLAGS = "screener_flags"
S_KEY_HASH = "screener_key_hash"
S_HEARTBEAT = "screener_heartbeat"
S_WORK_TYPES = "screener_custom_work_types"  # [{"key", "label"}] added from the console
CUSTOM_TYPES_MAX = 30

DEFAULT_OPTIONS = {"batch_size": 50, "rpm": 20, "borderline_pct": 10}
DEFAULT_BUILDER = {"enabled": False, "reader": "list", "monthly_cap": 100}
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


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    label: str = ""
    base_url: str = Field(min_length=1, max_length=300)
    model: str = Field(min_length=1, max_length=200)
    doc_model: str = Field(default="", max_length=200)  # optional: the Bid Agent reads documents with it
    enabled: bool = False
    api_key: Optional[str] = None  # None = keep the stored key, "" = remove it


class ScreenerConfigIn(BaseModel):
    enabled: Optional[bool] = None
    providers: Optional[list[ProviderIn]] = None
    options: Optional[dict] = None


class BuilderIn(BaseModel):
    enabled: Optional[bool] = None
    reader: Optional[str] = None
    monthly_cap: Optional[int] = Field(default=None, ge=0, le=100000)


class RuleIn(BaseModel):
    dept_key: Optional[str] = None
    dept_name: str = ""
    dept_pattern: str = ""
    work_type: str
    similar: dict = Field(default_factory=dict)
    turnover: dict = Field(default_factory=dict)
    note: str = ""


class TrainingIn(BaseModel):
    tender_db_id: int
    dept_name: str = ""
    work_type: str = ""
    value_cr: Optional[float] = None
    notes: str = Field(default="", max_length=1000)


class TrainingPatch(BaseModel):
    dept_name: Optional[str] = None
    work_type: Optional[str] = None
    value_cr: Optional[float] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class LibraryIn(BaseModel):
    dept_name: Optional[str] = Field(default=None, max_length=300)
    profile: Optional[str] = Field(default=None, max_length=20000)
    gold: Optional[Any] = None


class PrefsIn(BaseModel):
    filters: dict = Field(default_factory=dict)
    instructions: str = Field(default="", max_length=4000)


class ResultsIn(BaseModel):
    facts: list[dict] = Field(default_factory=list)
    results: list[dict] = Field(default_factory=list)


class ProposalsIn(BaseModel):
    evidence: list[dict] = Field(default_factory=list)
    rules: list[dict] = Field(default_factory=list)


class ReadIn(BaseModel):
    training_id: int


# ----------------------------------------------------------------- helpers
def parse_value_cr(text: Any) -> Optional[float]:
    """Tender value text -> ₹ crore ('12,34,567' / '45.00 Crore' / '3.2 Lakh' / 'NA')."""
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


_VALUE_LABEL = re.compile(
    r"(estimated\s+(?:project\s+)?(?:cost|value|amount)|estimate\s+cost|approx(?:imate|\.)?\s+(?:cost|value)|"
    r"tender\s+value|value\s+of\s+(?:the\s+)?(?:work|contract|tender)|amount\s+put\s+to\s+tender|"
    r"cost\s+of\s+(?:the\s+)?work|cost\s+put\s+to\s+tender|\becv\b)", re.I)
_VALUE_SKIP = re.compile(r"tender\s+(?:document|form|fee)|processing\s+fee|\bemd\b|earnest", re.I)


def value_from_text(text: str) -> Optional[float]:
    """Tender value (₹ crore) stated in document text, e.g. 'Estimated cost: Rs. 45.20 Crore' or
    'Estimated cost put to tender Rs.1,30,94,42,561/-'. The most frequent value found wins."""
    found: list[float] = []
    for m in _VALUE_LABEL.finditer(text or ""):
        tail = text[m.end(): m.end() + 160]
        if _VALUE_SKIP.search(tail[:40]):
            continue
        digit = re.search(r"\d", tail)
        if not digit:
            continue
        # The value's own words only (stop at the next line break after the number starts).
        chunk = tail[max(0, digit.start() - 12):]
        chunk = re.split(r"\n\s*\n|\n(?=\s*[A-Za-z(]{3})", chunk, maxsplit=1)[0]
        v = parse_value_cr(chunk)
        if v and 0.01 <= v <= 100000:
            found.append(v)
    if not found:
        return None
    return max(found, key=lambda v: (found.count(v), -found.index(v)))


def value_from_docs(folder: str, max_pages: int = 15) -> Optional[float]:
    """The tender value from the first pages of the tender's files (uploads give no listing value)."""
    from .docreader import list_tender_files, load_document

    texts = []
    for path in list_tender_files(folder):
        try:
            doc = load_document(path, with_tables=False, max_pages=max_pages)
        except Exception:
            continue
        if doc.pages:
            texts.append(doc.text_range(1, max_pages))
    return value_from_text("\n\n".join(texts))


PROFILE_SYSTEM = (
    "You write a short layout profile of a government department's tender documents, to help another "
    "model read the next tender from the same department. From the outline below, write at most 20 "
    "short lines: which file is the master document, where the qualification criteria are (section, "
    "clause, page range), the usual pattern of the criteria (similar works tiers, turnover, net worth, "
    "bid capacity), and pitfalls (alternatives joined by OR, criteria that do not apply to enlisted "
    "contractors, associate or consultant criteria kept apart, corrigenda). Describe layout and "
    "patterns, not this tender's figures.")
PROFILE_SCHEMA = {"type": "object", "properties": {"profile": {"type": "string"}}, "required": ["profile"],
                  "additionalProperties": False}


def profile_outline(res: dict, files: list[str]) -> str:
    """What the reader learnt about this tender's layout, as plain text."""
    lines = ["Files: " + "; ".join(files)]
    for s in res.get("key_sections") or []:
        if s.get("found"):
            lines.append(f"{s['label']}: " + "; ".join(
                f"{loc['file']} p{loc['start_page']}-{loc['end_page']}" for loc in s.get("locations", [])))
    pages = res.get("criteria_pages") or []
    if pages:
        lines.append("Qualification criteria read from: " + "; ".join(
            f"{p['file']} p{p['start_page']}-{p['end_page']}" for p in pages))
    crit = (res.get("criteria") or {}).get("criteria") or []
    if crit:
        lines.append("Criteria found (subjects): " + "; ".join(
            str(c.get("ref") or "") + " " + str(c.get("subject") or c.get("requirement") or "")[:80] for c in crit[:20]))
    return "\n".join(lines)


def gold_of(res: dict, value_cr: Optional[float], tender_ref: str) -> dict:
    crit = res.get("criteria") or {}
    keep = ("ref", "subject", "requirement", "metric", "threshold_inr_cr", "threshold_count", "period_years", "page")
    return {"tender": tender_ref, "value_cr": value_cr,
            "similar_work_definition": crit.get("similar_work_definition", ""),
            "criteria": [{k: c.get(k) for k in keep} for c in crit.get("criteria", [])],
            "criteria_pages": res.get("criteria_pages") or []}


def guess_work_type(text: str, keywords: dict) -> str:
    t = f" {(text or '').lower()} "
    for wt, words in keywords.items():
        for w in words:
            if re.search(r"(?<![a-z])" + re.escape(w.lower()) + r"(?![a-z])", t):
                return wt
    return "other"


def dept_of(org_chain: str) -> tuple[str, str]:
    name = employer_from_org_chain(org_chain or "") or "Unknown"
    return org_key_for(name), name


def _json_setting(setting: Callable, key: str, default: Any) -> Any:
    raw = setting(key, "")
    if not raw:
        return json.loads(json.dumps(default))
    try:
        return json.loads(raw)
    except ValueError:
        return json.loads(json.dumps(default))


def _hint(key: str) -> str:
    return (key[:4] + "…" + key[-4:]) if len(key or "") > 10 else ("set" if key else "")


OWNER_KEY_RE = re.compile(r"^(org|user):\d+$")
CRITERIA_MAX_LINES = 30
CRITERIA_MAX_CHARS = 300


def clean_criteria(lines: Any) -> list[str]:
    """Free-text qualification lines: trimmed, blanks dropped, at most 30 of 300 characters."""
    if isinstance(lines, str):
        lines = lines.splitlines()
    out = []
    for line in lines or []:
        text = " ".join(str(line or "").split())[:CRITERIA_MAX_CHARS]
        if text and text not in out:
            out.append(text)
    return out[:CRITERIA_MAX_LINES]


def _num_or_none(v: Any) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise HTTPException(400, f"Not a number: {v!r}")
    if f < 0 or f != f:
        raise HTTPException(400, "Amounts can't be negative.")
    return round(f, 4)


def slug_work_type(label: str) -> str:
    """"Tunnels & Shafts" -> "tunnels_shafts" (the stored key of a custom work type)."""
    return re.sub(r"[^a-z0-9]+", "_", (label or "").lower()).strip("_")[:40]


def work_type_words(label: str) -> list[str]:
    """Starting keywords for a new work type: its name, plus the singular when it ends in "s"."""
    name = " ".join((label or "").lower().split())
    words = [name] if name else []
    if len(name) > 3 and name.endswith("s") and not name.endswith("ss"):
        words.append(name[:-1])
    return words


def clean_limits(body: Any, allowed: Optional[list] = None) -> dict:
    """Our limits as saved by the console: turnover (Rs Cr), the three largest works per work type,
    and the free-text criteria lines. Unknown keys are kept as they are (the apps may add more)."""
    allowed = allowed or WORK_TYPES
    body = dict(body or {})
    turnover = body.get("turnover") if isinstance(body.get("turnover"), dict) else {}
    body["turnover"] = {k: _num_or_none(turnover.get(k)) for k in ("avg_5y_cr", "avg_3y_cr", "total_5y_cr", "total_3y_cr")
                        if _num_or_none(turnover.get(k)) is not None}
    works = body.get("works") if isinstance(body.get("works"), dict) else {}
    body["works"] = {}
    for wt, vals in works.items():
        if wt not in allowed:
            continue
        nums = [n for n in (_num_or_none(v) for v in (vals or [])[:3]) if n is not None]
        if nums:
            body["works"][wt] = sorted(nums, reverse=True)
    body["criteria"] = clean_criteria(body.get("criteria"))
    return body


def limits_text(limits: dict) -> str:
    """Our limits in plain lines for the Bid Agent's prompt ("" when nothing is entered)."""
    limits = limits or {}
    lines = []
    names = {"avg_5y_cr": "Average turnover, last 5 years", "avg_3y_cr": "Average turnover, last 3 years",
             "total_5y_cr": "Total turnover, last 5 years", "total_3y_cr": "Total turnover, last 3 years"}
    for k, label in names.items():
        v = (limits.get("turnover") or {}).get(k)
        if v not in (None, ""):
            lines.append(f"- {label}: Rs {v} Cr")
    for wt, vals in (limits.get("works") or {}).items():
        vals = [v for v in (vals or []) if v not in (None, "", 0)]
        if vals:
            lines.append(f"- Largest completed {wt.replace('_', ' ')} works: " + ", ".join(f"Rs {v} Cr" for v in vals))
    for c in clean_criteria(limits.get("criteria")):
        lines.append(f"- {c}")
    return "\n".join(lines)


def register(client, admin, *, core, client_api, bid_store, connect, setting, make_llm, materialize, account,
             owner_of) -> ScreenerStore:
    st = ScreenerStore(connect)
    try:
        st.init_schema()
    except Exception as e:  # never block server start-up
        print(f"[screener] schema init failed: {e}")

    def put(key: str, value: Any) -> None:
        core.ScraperBackend.set_setting(key, value if isinstance(value, str) else json.dumps(value))

    def providers(with_keys: bool) -> list[dict]:
        # The one AI model list (Bid Agent + Screener): saved order first (the fallback order),
        # then defaults not yet configured.
        out = ai_list.load_rows(setting)
        for p in out:
            key = p.get("api_key", "")
            if not with_keys:
                p.pop("api_key", None)
                p["api_key_set"] = bool(key)
                p["api_key_hint"] = _hint(key)
        return out

    def provider_by_name(name: str) -> Optional[dict]:
        return next((p for p in providers(True) if p.get("name") == name), None)

    def options() -> dict:
        return DEFAULT_OPTIONS | _json_setting(setting, S_OPTIONS, {})

    def builder() -> dict:
        return DEFAULT_BUILDER | _json_setting(setting, S_BUILDER, {})

    def keywords() -> dict:
        return _json_setting(setting, S_KEYWORDS, DEFAULT_KEYWORDS)

    def custom_types() -> list[dict]:
        rows = _json_setting(setting, S_WORK_TYPES, [])
        return [r for r in (rows if isinstance(rows, list) else [])
                if isinstance(r, dict) and r.get("key") and r["key"] not in WORK_TYPES]

    def work_types() -> list[str]:
        """Built-in work types, then the ones added from the console, with "other" last."""
        return [w for w in WORK_TYPES if w != "other"] + [r["key"] for r in custom_types()] + ["other"]

    def work_type_labels() -> dict:
        return {r["key"]: r.get("label") or r["key"] for r in custom_types()}

    def keywords_custom_first(kw: dict) -> dict:
        # Added types are usually narrower ("tunnel"), so their words are matched before the
        # broad built-in ones ("construction of" -> building).
        first = [r["key"] for r in custom_types()]
        return {k: kw[k] for k in first if k in kw} | {k: v for k, v in kw.items() if k not in first}

    def enabled() -> bool:
        return setting(S_ENABLED, "0") == "1"

    def flags() -> dict:
        return _json_setting(setting, S_FLAGS, {})

    def raise_flag(name: str) -> dict:
        f = flags()
        f[name] = time.time()
        put(S_FLAGS, f)
        return f

    def heartbeat() -> dict:
        return _json_setting(setting, S_HEARTBEAT, {})

    def require_screener(x_screener_key: str = Header(default="")) -> None:
        stored = setting(S_KEY_HASH, "")
        given = hashlib.sha256((x_screener_key or "").encode()).hexdigest()
        if not stored or not x_screener_key or not secrets.compare_digest(stored, given):
            raise HTTPException(401, detail={"reason": "screener_key", "message": "Invalid screener key."})

    def month_start() -> float:
        t = time.localtime()
        return time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))

    def tender_rows(where: str, args: list, limit: int) -> list[dict]:
        cols = ["id", "tender_id", "title", "work_description", "org_chain", "tender_value", "location",
                "tender_category", "closing_date", "status", "is_archived"]
        with client_api._get_db() as conn:
            rows = conn.execute(
                f"SELECT {', '.join('t.' + c for c in cols)} FROM tenders t WHERE {where} ORDER BY t.id LIMIT ?",
                args + [int(limit)]).fetchall()
        out = []
        for r in rows:
            d = dict(zip(cols, tuple(r)))
            d["dept_key"], d["dept_name"] = dept_of(d.get("org_chain") or "")
            out.append(d)
        return out

    # ===================================================== screener service
    svc = "/screener-service"

    @client.get(svc + "/config", dependencies=[Depends(require_screener)])
    def svc_config() -> dict:
        rules = [r for r in st.list_rules(scope=None, status="approved")]
        return {
            "enabled": enabled(), "providers": [p for p in providers(True) if p.get("enabled")],
            "options": options(), "keywords": keywords(), "builder": builder(), "flags": flags(),
            "work_types": work_types(), "work_type_labels": work_type_labels(),
            "rules": rules, "limits": st.all_limits(), "prefs": st.all_prefs(), "now": time.time(),
        }

    @client.get(svc + "/feed", dependencies=[Depends(require_screener)])
    def svc_feed(mode: str = "new", after_id: int = 0, limit: int = 500) -> dict:
        limit = max(1, min(int(limit), 1000))
        where, args = "t.id>?", [int(after_id)]
        if mode == "open":
            where += " AND COALESCE(t.is_archived,0)=0"
        items = tender_rows(where, args, limit)
        return {"items": items, "next_after_id": items[-1]["id"] if items else int(after_id),
                "has_more": len(items) == limit}

    @client.post(svc + "/results", dependencies=[Depends(require_screener)])
    def svc_results(body: ResultsIn) -> dict:
        if body.facts:
            st.save_facts(body.facts)
        n = st.save_results([r for r in body.results if r.get("verdict") in VERDICTS])
        return {"ok": True, "saved": n}

    @client.post(svc + "/heartbeat", dependencies=[Depends(require_screener)])
    def svc_heartbeat(body: dict) -> dict:
        hb = dict(body or {})
        hb["at"] = time.time()
        put(S_HEARTBEAT, hb)
        return {"ok": True, "flags": flags()}

    @client.get(svc + "/training", dependencies=[Depends(require_screener)])
    def svc_training(status: str = "queued") -> dict:
        b = builder()
        return {"builder": b, "items": st.list_training(status or None) if b.get("enabled") else [],
                "reads_this_month": st.reads_since(month_start())}

    @client.post(svc + "/read-criteria", dependencies=[Depends(require_screener)])
    def svc_read_criteria(body: ReadIn) -> dict:
        return read_training(body.training_id)

    @client.post(svc + "/proposals", dependencies=[Depends(require_screener)])
    def svc_proposals(body: ProposalsIn) -> dict:
        for ev in body.evidence:
            if ev.get("dept_key") and ev.get("work_type"):
                st.add_evidence(ev)
        saved = []
        for r in body.rules:
            if not (r.get("dept_key") and r.get("work_type")):
                continue
            saved.append(upsert_proposal(r))
        return {"ok": True, "rules": saved}

    def same_rule(a: dict, b: dict) -> bool:
        return json.dumps(a.get("similar") or {}, sort_keys=True) == json.dumps(b.get("similar") or {}, sort_keys=True) \
            and json.dumps(a.get("turnover") or {}, sort_keys=True) == json.dumps(b.get("turnover") or {}, sort_keys=True)

    def upsert_proposal(r: dict) -> dict:
        key = ("global", r["dept_key"], r["work_type"])
        approved = st.find_rule(*key, statuses=("approved",))
        pending = st.find_rule(*key, statuses=("proposed", "varies", "changed"))
        if approved and same_rule(approved, r):
            approved.update(agree=r.get("agree", 0), samples=r.get("samples", 0))
            st.save_rule(approved)
            if pending:
                st.delete_rule(pending["id"])
            return approved
        status = "varies" if r.get("status") == "varies" else ("changed" if approved else "proposed")
        rule = {"id": pending["id"] if pending else None, "scope": "global", "dept_key": r["dept_key"],
                "dept_name": r.get("dept_name", ""),
                "dept_pattern": (pending or approved or {}).get("dept_pattern") or r.get("dept_pattern", ""),
                "work_type": r["work_type"], "similar": r.get("similar") or {}, "turnover": r.get("turnover") or {},
                "status": status, "agree": r.get("agree", 0), "samples": r.get("samples", 0),
                "replaces_id": approved["id"] if approved else None, "note": r.get("note", "")}
        rule["id"] = st.save_rule(rule)
        return rule

    # ------------------------------------------------ reading training items
    def reader_llm(log):
        b = builder()
        reader = (b.get("reader") or "").strip()
        if reader in ("", "list", "claude"):  # the AI model list, in order ("claude": older consoles)
            llm = make_llm(log)
            if not llm.available:
                raise HTTPException(409, detail={"reason": "no_reader",
                                                 "message": "No AI model is set up: add one with its key in the AI model list."})
            return llm, "list"
        p = provider_by_name(reader)
        if not p:
            raise HTTPException(409, detail={"reason": "no_reader", "message": f"Unknown reader '{reader}'."})
        return CompatLLM(p, log), f"{p['name']}:{p['model']}"

    def fetch_ref(ref: str, dest: str) -> None:
        if str(ref).startswith("gdrive://"):
            import drive_storage

            _meta, response = drive_storage.open_download(ref[len("gdrive://"):].split("/", 1)[0])
            with open(dest, "wb") as f:
                for chunk in drive_storage.iter_download_response(response):
                    f.write(chunk)
        else:
            shutil.copyfile(ref, dest)

    def draft_library(item_id: int, dept_key: str, dept_name: str, res: dict, value: Optional[float],
                      tender_ref: str, llm, model: str) -> int:
        """Save this read as the department's draft library entry (used only once approved)."""
        files = [d["file"] for d in res.get("documents") or [] if not d.get("error")]
        outline = profile_outline(res, files)
        profile = ""
        try:
            data = llm.json_call(PROFILE_SYSTEM, outline, PROFILE_SCHEMA, effort="low", max_tokens=2000)
            profile = str((data or {}).get("profile") or "").strip()
        except Exception:
            profile = ""
        return st.save_library_draft({"dept_key": dept_key, "dept_name": dept_name, "profile": profile or outline,
                                      "gold": gold_of(res, value, tender_ref), "source": "training",
                                      "source_training_id": item_id, "model": model})

    def read_training(item_id: int) -> dict:
        item = st.get_training(item_id)
        if not item:
            raise HTTPException(404, "Training item not found.")
        b = builder()
        if st.reads_since(month_start()) >= int(b.get("monthly_cap") or 0):
            raise HTTPException(429, detail={"reason": "monthly_cap", "message": "Monthly read limit reached."})
        logs: list[str] = []
        llm, model_name = reader_llm(logs.append)
        st.update_training(item_id, status="reading", error="")
        work = tempfile.mkdtemp(prefix="screener_train_")
        try:
            if item.get("tender_db_id"):
                with client_api._get_db() as conn:
                    tender = dict(client_api._find_tender(conn, int(item["tender_db_id"])))
                if not materialize(tender, work):
                    raise RuntimeError("No downloaded documents for this tender.")
            else:
                tender = {"id": 0, "tender_id": f"training-{item_id}", "title": item.get("dept_name") or "",
                          "org_chain": item.get("dept_name") or ""}
                for f in (item.get("upload") or {}).get("files", []):
                    fetch_ref(f["ref"], os.path.join(work, os.path.basename(f["name"])))
            # The department's approved library entry (profile + gold example) guides whichever model reads.
            ref_entry = st.approved_library(item.get("dept_key") or "")
            reader = NotedLLM(LibraryLLM(llm, ref_entry), item.get("notes") or "")
            res = agent.analyze_files(work, tender, bid_store, reader, {}, log=logs.append, parts=("criteria",))
            crit = res.get("criteria") or {}
            # Department and value can be left out on upload: the documents say them.
            found: dict = {}
            dept_key, dept_name = item.get("dept_key") or "", item.get("dept_name") or ""
            if not dept_key:
                employer = ((res.get("tender") or {}).get("employer") or "").strip()
                if employer:
                    dept_key, dept_name = org_key_for(employer), employer
                    found.update(dept_key=dept_key, dept_name=dept_name)
            value = item.get("value_cr")
            if value is None and item.get("tender_db_id"):
                value = parse_value_cr(tender.get("tender_value"))
            if value is None:
                value = value_from_docs(work)
            keep = ("ref", "subject", "requirement", "metric", "threshold_inr_cr", "threshold_count",
                    "period_years", "page")
            result = {"value_cr": value, "source": crit.get("source", ""), "ai_error": crit.get("ai_error", ""),
                      "criteria": [{k: c.get(k) for k in keep} for c in crit.get("criteria", [])],
                      "criteria_pages": res.get("criteria_pages", []),
                      "library_used": bool(ref_entry)}
            ok = crit.get("source") == "ai" and result["criteria"]
            used_model = (getattr(llm, "used_name", "") or model_name) if model_name == "list" else model_name
            if ok and dept_key:
                try:
                    draft_library(item_id, dept_key, dept_name, res, value,
                                  str(tender.get("tender_id") or "") if item.get("tender_db_id") else
                                  (item.get("upload") or {}).get("title", ""), llm, used_model)
                except Exception as e:  # the read itself succeeded; the draft is a bonus
                    logs.append(f"library draft failed: {e}")
            return st.update_training(item_id, status="read" if ok else "failed", value_cr=value, result=result,
                                      error="" if ok else (crit.get("ai_error") or "No criteria found."),
                                      source_model=used_model, read_at=time.time(), **found) or {}
        except HTTPException:
            st.update_training(item_id, status="queued")
            raise
        except Exception as e:
            return st.update_training(item_id, status="failed", error=str(e)[:500], read_at=time.time()) or {}
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # ================================================================ apps
    def require_active(user_id: int) -> None:
        client_api._require_section(user_id, "active")

    def can_edit(user_id: int) -> bool:
        acc = account(user_id)
        return acc.get("org_id") is None or acc.get("role") == "admin"

    def ensure_prefs(user_id: int) -> dict:
        p = st.get_prefs(user_id)
        if p is None:
            p = st.set_prefs(user_id, owner_of(user_id), {}, "")
        return p

    def with_tenders(user_id: int, items: list[dict]) -> list[dict]:
        out = []
        with client_api._get_db() as conn:
            for it in items:
                try:
                    client_api._require_tender_access(conn, user_id, int(it["tender_db_id"]))
                    t = dict(client_api._find_tender(conn, int(it["tender_db_id"])))
                except Exception:
                    continue
                it.update({"id": t.get("id"), "tender_id": t.get("tender_id"), "title": t.get("title"),
                           "organization": t.get("org_chain"), "tender_value": t.get("tender_value"),
                           "closing_date": t.get("closing_date"), "location": t.get("location"),
                           "status": t.get("status"), "website_name": t.get("website_name")})
                out.append(it)
        return out

    @client.get("/screener/status")
    def screener_status(user_id: int = Depends(client_api.require_client_user)) -> dict:
        hb = heartbeat()
        return {"enabled": enabled(), "last_run": hb.get("last_run") or hb.get("at"), "can_edit": can_edit(user_id),
                "work_types": work_types(), "work_type_labels": work_type_labels()}

    @client.get("/screener/results")
    def screener_results(verdict: str = "eligible,borderline", since: float = 0, include_dismissed: bool = False,
                         interested_only: bool = True, limit: int = 200,
                         user_id: int = Depends(client_api.require_client_user)) -> dict:
        require_active(user_id)
        ensure_prefs(user_id)
        if not enabled():
            return {"enabled": False, "items": []}
        vs = [v for v in (verdict or "").split(",") if v in VERDICTS] or None
        items = st.results(user_id, vs, since, include_dismissed, interested_only, max(1, min(int(limit), 500)))
        return {"enabled": True, "items": with_tenders(user_id, items), "now": time.time()}

    @client.post("/screener/results/{tender_db_id}/dismiss")
    def screener_dismiss(tender_db_id: int, undo: bool = False,
                         user_id: int = Depends(client_api.require_client_user)) -> dict:
        require_active(user_id)
        if not st.dismiss(user_id, tender_db_id, not undo):
            raise HTTPException(404, "Not found.")
        return {"ok": True}

    @client.get("/screener/limits")
    def screener_limits(user_id: int = Depends(client_api.require_client_user)) -> dict:
        require_active(user_id)
        return {"limits": st.get_limits(owner_of(user_id)), "can_edit": can_edit(user_id), "work_types": work_types(), "work_type_labels": work_type_labels()}

    @client.put("/screener/limits")
    def screener_limits_save(body: dict, user_id: int = Depends(client_api.require_client_user)) -> dict:
        require_active(user_id)
        if not can_edit(user_id):
            raise HTTPException(403, detail={"reason": "org_admin_only",
                                             "message": "Only your organisation's admins can change these limits."})
        if len(json.dumps(body or {})) > 20000:
            raise HTTPException(413, "Too large.")
        data = dict(body or {})
        if "criteria" in data:
            data["criteria"] = clean_criteria(data.get("criteria"))
        st.set_limits(owner_of(user_id), data, user_id)
        raise_flag("rescreen")
        return screener_limits(user_id)

    @client.get("/screener/prefs")
    def screener_prefs(user_id: int = Depends(client_api.require_client_user)) -> dict:
        require_active(user_id)
        p = ensure_prefs(user_id)
        return {"filters": p.get("filters") or {}, "instructions": p.get("instructions") or "", "work_types": work_types(), "work_type_labels": work_type_labels()}

    @client.put("/screener/prefs")
    def screener_prefs_save(body: PrefsIn, user_id: int = Depends(client_api.require_client_user)) -> dict:
        require_active(user_id)
        st.set_prefs(user_id, owner_of(user_id), body.filters, body.instructions)
        raise_flag("rescreen")
        return screener_prefs(user_id)

    @client.get("/screener/rules")
    def screener_rules(user_id: int = Depends(client_api.require_client_user)) -> dict:
        require_active(user_id)
        return {"rules": st.list_rules("global", "approved"),
                "overrides": [r for r in st.list_rules(owner_of(user_id)) if r["status"] == "approved"],
                "can_edit": can_edit(user_id)}

    @client.post("/screener/rules")
    def screener_rule_override(body: RuleIn, user_id: int = Depends(client_api.require_client_user)) -> dict:
        require_active(user_id)
        if not can_edit(user_id):
            raise HTTPException(403, detail={"reason": "org_admin_only", "message": "Only org admins can do this."})
        if body.work_type not in work_types():
            raise HTTPException(400, "Unknown work type.")
        key = body.dept_key or org_key_for(body.dept_name)
        existing = st.find_rule(owner_of(user_id), key, body.work_type, ("approved",))
        st.save_rule({"id": existing["id"] if existing else None, "scope": owner_of(user_id), "dept_key": key,
                      "dept_name": body.dept_name, "dept_pattern": body.dept_pattern, "work_type": body.work_type,
                      "similar": body.similar, "turnover": body.turnover, "status": "approved", "note": body.note,
                      "approved_by": f"user:{user_id}"})
        raise_flag("rescreen")
        return screener_rules(user_id)

    @client.delete("/screener/rules/{rule_id}")
    def screener_rule_override_delete(rule_id: int, user_id: int = Depends(client_api.require_client_user)) -> dict:
        require_active(user_id)
        if not can_edit(user_id):
            raise HTTPException(403, detail={"reason": "org_admin_only", "message": "Only org admins can do this."})
        if not st.delete_rule(rule_id, scope=owner_of(user_id)):
            raise HTTPException(404, "Not found.")
        raise_flag("rescreen")
        return screener_rules(user_id)

    # =============================================================== admin
    base = "/screener"

    def admin_config() -> dict:
        hb = heartbeat()
        return {"enabled": enabled(), "providers": providers(False), "options": options(), "builder": builder(),
                "key_set": bool(setting(S_KEY_HASH, "")), "heartbeat": hb,
                "online": bool(hb.get("at")) and time.time() - float(hb.get("at") or 0) < 180,
                "work_types": work_types(), "verdicts": VERDICTS, "work_type_labels": work_type_labels()}

    @admin.get(base)
    def admin_screener() -> dict:
        return admin_config()

    @admin.put(base)
    def admin_screener_save(body: ScreenerConfigIn) -> dict:
        if body.enabled is not None:
            put(S_ENABLED, "1" if body.enabled else "0")
        if body.providers is not None:
            old = {p["name"]: p for p in providers(True)}
            out = []
            for p in body.providers:
                d = p.model_dump()
                key = d.pop("api_key")
                d["api_key"] = (old.get(p.name, {}).get("api_key", "") if key is None else key.strip())
                out.append(d)
            put(S_PROVIDERS, out)
        if body.options is not None:
            put(S_OPTIONS, options() | {k: v for k, v in body.options.items() if k in DEFAULT_OPTIONS})
        return admin_config()

    @admin.post(base + "/test-provider")
    def admin_test_provider(body: dict) -> dict:
        p = provider_by_name(str((body or {}).get("name") or ""))
        if not p:
            raise HTTPException(404, "Unknown provider.")
        sample = (body or {}).get("title") or "Construction of RCC road over bridge at km 12/400 including approaches"
        t0 = time.time()
        if p["name"] in ai_list.NATIVE:  # tested on the native path the Bid Agent uses
            try:
                if not ai_list.row_key(p):
                    raise RuntimeError("No API key for this row.")
                ans = ai_list.candidate(dict(p, doc_model=""), lambda _m: None).json_call(
                    "Classify the tender's work type.", sample,
                    {"type": "object", "properties": {"work_type": {"type": "string", "enum": work_types()}},
                     "required": ["work_type"], "additionalProperties": False}, effort="low", max_tokens=400)
                return {"ok": True, "answer": json.dumps(ans)[:500], "ms": int((time.time() - t0) * 1000)}
            except Exception as e:
                return {"ok": False, "error": f"{p['name']}: {str(e)[:480]}", "ms": int((time.time() - t0) * 1000)}
        try:
            text = chat(p,[{"role": "system", "content": "Classify the tender's work type. Answer JSON "
                                                          '{"work_type": one of ' + json.dumps(work_types()) + "}."},
                            {"role": "user", "content": sample}], max_tokens=200, timeout=45)
            return {"ok": True, "answer": text[:500], "ms": int((time.time() - t0) * 1000)}
        except ProviderError as e:
            return {"ok": False, "error": str(e)[:500], "ms": int((time.time() - t0) * 1000)}

    @admin.post(base + "/run-now")
    def admin_run_now() -> dict:
        return {"flags": raise_flag("run_now")}

    @admin.post(base + "/rescreen")
    def admin_rescreen() -> dict:
        return {"flags": raise_flag("rescreen")}

    @admin.post(base + "/key")
    def admin_new_key() -> dict:
        key = "scr_" + secrets.token_urlsafe(32)
        put(S_KEY_HASH, hashlib.sha256(key.encode()).hexdigest())
        return {"key": key, "message": "Copy it now: it is not shown again. Put it in deploy/oci/.env as SCREENER_KEY."}

    @admin.get(base + "/keywords")
    def admin_keywords() -> dict:
        return {"keywords": keywords(), "work_types": work_types(), "work_type_labels": work_type_labels()}

    @admin.put(base + "/keywords")
    def admin_keywords_save(body: dict) -> dict:
        kw = {k: [str(w).strip().lower() for w in v if str(w).strip()][:200]
              for k, v in (body.get("keywords") or {}).items() if k in work_types() and isinstance(v, list)}
        put(S_KEYWORDS, keywords_custom_first(kw))
        raise_flag("rescreen")
        return admin_keywords()

    @admin.post(base + "/work-types")
    def admin_work_type_add(body: dict) -> dict:
        """Add a work type (e.g. "Tunnels"). Its name becomes its first keyword and the AI is
        told about it, so new listings can be sorted into it."""
        label = " ".join(str((body or {}).get("label") or "").split())[:40]
        key = slug_work_type(label)
        if not key:
            raise HTTPException(400, "Give the work type a name.")
        existing = work_types()
        singular = key[:-1] if key.endswith("s") else key
        clash = next((w for w in existing if w in (key, singular) or w.rstrip("s") == singular), None)
        if clash:
            raise HTTPException(409, f"That work type already exists ({clash}).")
        rows = custom_types()
        if len(rows) >= CUSTOM_TYPES_MAX:
            raise HTTPException(400, f"At most {CUSTOM_TYPES_MAX} added work types.")
        put(S_WORK_TYPES, rows + [{"key": key, "label": label}])
        kw = keywords()
        words = work_type_words(label) + [str(w).strip().lower() for w in (body or {}).get("keywords") or []
                                          if str(w).strip()]
        kw[key] = list(dict.fromkeys(words))[:200]
        put(S_KEYWORDS, keywords_custom_first(kw))
        raise_flag("rescreen")
        return admin_keywords() | {"added": key}

    @admin.delete(base + "/work-types/{key}")
    def admin_work_type_delete(key: str) -> dict:
        rows = custom_types()
        if key not in {r["key"] for r in rows}:
            raise HTTPException(404 if key not in WORK_TYPES else 400,
                                "Built-in work types can't be removed." if key in WORK_TYPES else "Unknown work type.")
        put(S_WORK_TYPES, [r for r in rows if r["key"] != key])
        kw = keywords()
        kw.pop(key, None)
        put(S_KEYWORDS, kw)
        raise_flag("rescreen")
        return admin_keywords()

    # ------------------------------------------------------------ rulebook
    @admin.get(base + "/rules")
    def admin_rules(status: str = "") -> dict:
        return {"rules": st.list_rules("global", status or None)}

    @admin.put(base + "/rules/{rule_id}")
    def admin_rule_edit(rule_id: int, body: RuleIn) -> dict:
        rule = st.get_rule(rule_id)
        if not rule or rule["scope"] != "global":
            raise HTTPException(404, "Rule not found.")
        if body.work_type not in work_types():
            raise HTTPException(400, "Unknown work type.")
        rule.update(dept_name=body.dept_name or rule["dept_name"], dept_pattern=body.dept_pattern,
                    work_type=body.work_type, similar=body.similar, turnover=body.turnover, note=body.note)
        st.save_rule(rule)
        raise_flag("rescreen")
        return st.get_rule(rule_id) or {}

    @admin.post(base + "/rules")
    def admin_rule_add(body: RuleIn) -> dict:
        if body.work_type not in work_types():
            raise HTTPException(400, "Unknown work type.")
        rid = st.save_rule({"scope": "global", "dept_key": body.dept_key or org_key_for(body.dept_name),
                            "dept_name": body.dept_name, "dept_pattern": body.dept_pattern, "work_type": body.work_type,
                            "similar": body.similar, "turnover": body.turnover, "status": "proposed",
                            "note": body.note or "Added by hand"})
        return st.get_rule(rid) or {}

    @admin.post(base + "/rules/{rule_id}/{action}")
    def admin_rule_action(rule_id: int, action: str) -> dict:
        rule = st.get_rule(rule_id)
        if not rule or rule["scope"] != "global":
            raise HTTPException(404, "Rule not found.")
        if action == "approve":
            out = st.set_rule_status(rule_id, "approved", "operator")
        elif action == "reject":
            out = st.set_rule_status(rule_id, "rejected")
        elif action == "relearn":
            for t in st.list_training():
                if t["dept_key"] == rule["dept_key"] and t["work_type"] == rule["work_type"]:
                    st.update_training(t["id"], status="queued", error="")
            raise_flag("train")
            out = rule
        else:
            raise HTTPException(404, "Unknown action.")
        raise_flag("rescreen")
        return out or {}

    @admin.delete(base + "/rules/{rule_id}")
    def admin_rule_delete(rule_id: int) -> dict:
        if not st.delete_rule(rule_id, scope="global"):
            raise HTTPException(404, "Rule not found.")
        return {"ok": True}

    @admin.get(base + "/rules/{rule_id}/evidence")
    def admin_rule_evidence(rule_id: int) -> dict:
        rule = st.get_rule(rule_id)
        if not rule:
            raise HTTPException(404, "Rule not found.")
        items = st.evidence(rule["dept_key"], rule["work_type"])
        training = {t["id"]: t for t in st.list_training()}
        for ev in items:
            t = training.get(ev.get("training_id")) or {}
            ev["notes"] = t.get("notes", "")
            ev["criteria"] = ((t.get("result") or {}).get("criteria") or [])
            ev["criteria_pages"] = ((t.get("result") or {}).get("criteria_pages") or [])
        return {"rule": rule, "evidence": items}

    @admin.get(base + "/builder")
    def admin_builder() -> dict:
        return {"builder": builder(), "reads_this_month": st.reads_since(month_start()),
                "readers": [{"name": "list", "label": "AI model list (in order)"}] +
                           [{"name": p["name"], "label": p.get("label") or p["name"]} for p in providers(False)]}

    @admin.put(base + "/builder")
    def admin_builder_save(body: BuilderIn) -> dict:
        b = builder()
        for k in ("enabled", "reader", "monthly_cap"):
            v = getattr(body, k)
            if v is not None:
                b[k] = v
        put(S_BUILDER, b)
        return admin_builder()

    @admin.post(base + "/builder/train")
    def admin_train() -> dict:
        return {"flags": raise_flag("train")}

    @admin.get(base + "/training")
    def admin_training() -> dict:
        items = st.list_training()
        ids = [t["tender_db_id"] for t in items if t.get("tender_db_id")]
        titles = {}
        if ids:
            for row in tender_rows(f"t.id IN ({','.join('?' for _ in ids)})", ids, len(ids)):
                titles[row["id"]] = row
        for t in items:
            row = titles.get(t.get("tender_db_id")) or {}
            t["title"] = row.get("title", "") if row else ((t.get("upload") or {}).get("title") or "Uploaded documents")
            t["tender_ref"] = row.get("tender_id", "")
        return {"items": items, "work_types": work_types()}

    @admin.get(base + "/training/candidates")
    def admin_training_candidates(q: str = "", limit: int = 30) -> dict:
        args: list = []
        where = ("EXISTS (SELECT 1 FROM downloaded_files d WHERE d.tender_db_id=t.id OR "
                 "(d.tender_db_id IS NULL AND UPPER(TRIM(COALESCE(d.tender_id,'')))=UPPER(TRIM(COALESCE(t.tender_id,'')))))")
        if q.strip():
            where += " AND (LOWER(t.title) LIKE ? OR LOWER(t.tender_id) LIKE ? OR LOWER(t.org_chain) LIKE ?)"
            like = f"%{q.strip().lower()}%"
            args += [like, like, like]
        rows = tender_rows(where, args, max(1, min(int(limit), 100)))
        kw = keywords()
        for r in rows:
            r["value_cr"] = parse_value_cr(r.get("tender_value"))
            r["work_type"] = guess_work_type(f"{r.get('title', '')} {r.get('work_description') or ''}", kw)
        return {"items": rows}

    @admin.post(base + "/training")
    def admin_training_add(body: TrainingIn) -> dict:
        rows = tender_rows("t.id=?", [int(body.tender_db_id)], 1)
        if not rows:
            raise HTTPException(404, "Tender not found.")
        t = rows[0]
        wt = body.work_type if body.work_type in work_types() else guess_work_type(
            f"{t.get('title', '')} {t.get('work_description') or ''}", keywords())
        name = body.dept_name or t["dept_name"]
        tid = st.add_training({"tender_db_id": t["id"], "dept_key": org_key_for(name) if body.dept_name else t["dept_key"],
                               "dept_name": name, "work_type": wt,
                               "value_cr": body.value_cr if body.value_cr is not None else parse_value_cr(t.get("tender_value")),
                               "notes": body.notes})
        return st.get_training(tid) or {}

    @admin.post(base + "/training/upload")
    def admin_training_upload(work_type: str = Form(...), dept_name: str = Form(""), value_cr: str = Form(""),
                              notes: str = Form(""), title: str = Form(""),
                              files: list[UploadFile] = File(...)) -> dict:
        # Department and value are optional: left blank, the reader takes them from the documents.
        if work_type not in work_types():
            raise HTTPException(400, "Unknown work type.")
        dept_name = (dept_name or "").strip()
        value = None
        if str(value_cr or "").strip():
            try:
                value = float(str(value_cr).replace(",", "").strip())
            except ValueError:
                value = parse_value_cr(value_cr)
                if value is None:
                    raise HTTPException(400, "Tender value should be a number in ₹ crore.")
        import project_files
        import storage_runtime

        max_bytes = core.setting_int("max_file_size_mb", 80, minimum=1, maximum=2048) * 1024 * 1024
        batch = uuid.uuid4().hex[:12]
        folder = f"Bid Agent Library/Rulebook training/{batch}"
        root = os.path.join(core.BASE_DOWNLOAD_DIRECTORY, "project-files", *folder.split("/"))
        os.makedirs(root, exist_ok=True)
        storage = storage_runtime.active_document_storage()
        saved = []
        for f in files[:20]:
            name = os.path.basename(str(f.filename or "file")) or "file"
            path = os.path.join(root, name)
            size = 0
            with open(path, "wb") as out:
                while True:
                    chunk = f.file.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise HTTPException(413, f"{name} is larger than {max_bytes // (1024 * 1024)} MB.")
                    out.write(chunk)
            stored = storage.persist(path, folder, "project_file", project_files.FILE_PREFIX, tag="Bid Agent Library")
            if storage.remote and getattr(stored, "remove_local_copy", False):
                try:
                    os.remove(path)
                except OSError:
                    pass
            saved.append({"name": name, "ref": stored.reference, "size": size})
        if not saved:
            raise HTTPException(400, "No files.")
        tid = st.add_training({"upload": {"title": title or ", ".join(s["name"] for s in saved), "files": saved},
                               "dept_key": org_key_for(dept_name) if dept_name else "", "dept_name": dept_name,
                               "work_type": work_type, "value_cr": value, "notes": notes})
        return st.get_training(tid) or {}

    @admin.patch(base + "/training/{item_id}")
    def admin_training_patch(item_id: int, body: TrainingPatch) -> dict:
        fields = {k: v for k, v in body.model_dump().items() if v is not None}
        if "work_type" in fields and fields["work_type"] not in work_types():
            raise HTTPException(400, "Unknown work type.")
        if "dept_name" in fields:
            fields["dept_key"] = org_key_for(fields["dept_name"])
        out = st.update_training(item_id, **fields)
        if not out:
            raise HTTPException(404, "Not found.")
        return out

    @admin.delete(base + "/training/{item_id}")
    def admin_training_delete(item_id: int) -> dict:
        if not st.delete_training(item_id):
            raise HTTPException(404, "Not found.")
        raise_flag("train")
        return {"ok": True}

    @admin.post(base + "/training/{item_id}/reread")
    def admin_training_reread(item_id: int) -> dict:
        out = st.update_training(item_id, status="queued", error="")
        if not out:
            raise HTTPException(404, "Not found.")
        raise_flag("train")
        return out

    # ------------------------------------------------ department library
    # A layout profile + a checked criteria example per department. Training drafts them;
    # once approved, every model that reads that department's documents gets them as reference.
    @admin.get(base + "/library")
    def admin_library() -> dict:
        items = st.list_library()
        names = {}
        for t in st.list_training():
            if t.get("dept_key") and t.get("dept_name"):
                names[t["dept_key"]] = t["dept_name"]
        for r in st.list_rules(scope="global"):
            if r.get("dept_key") and r.get("dept_name"):
                names.setdefault(r["dept_key"], r["dept_name"])
        return {"items": items,
                "departments": [{"dept_key": k, "dept_name": v} for k, v in sorted(names.items(), key=lambda kv: kv[1].lower())]}

    @admin.put(base + "/library/{entry_id}")
    def admin_library_save(entry_id: int, body: LibraryIn) -> dict:
        entry = st.get_library(entry_id)
        if not entry:
            raise HTTPException(404, "Library entry not found.")
        fields = {k: v for k, v in body.model_dump().items() if v is not None}
        if "gold" in fields and not isinstance(fields["gold"], (dict, list)):
            raise HTTPException(400, "The gold example must be JSON (an object or a list).")
        out = st.update_library(entry_id, **fields)
        if body.dept_name is not None and body.dept_name.strip():
            key = org_key_for(body.dept_name)
            if key != entry["dept_key"]:
                with st.conn() as c:
                    c.execute("UPDATE screener_library SET dept_key=? WHERE id=?", (key, int(entry_id)))
                    c.commit()
                out = st.get_library(entry_id)
        return out or {}

    @admin.post(base + "/library/{entry_id}/approve")
    def admin_library_approve(entry_id: int) -> dict:
        out = st.approve_library(entry_id, "operator")
        if not out:
            raise HTTPException(404, "Library entry not found.")
        return out

    @admin.delete(base + "/library/{entry_id}")
    def admin_library_delete(entry_id: int) -> dict:
        if not st.delete_library(entry_id):
            raise HTTPException(404, "Library entry not found.")
        return {"ok": True}

    @admin.post(base + "/library/import")
    def admin_library_import(dept_name: str = Form(...), profile: str = Form(""), gold: str = Form(""),
                             source: str = Form("mac-import")) -> dict:
        """Adds a department entry made elsewhere (e.g. the Mac Tender QC library) as a draft."""
        name = dept_name.strip()
        if not name:
            raise HTTPException(400, "Department name is required.")
        gold_val = None
        if gold.strip():
            try:
                gold_val = json.loads(gold)
            except ValueError:
                raise HTTPException(400, "gold is not valid JSON.")
        if not profile.strip() and gold_val is None:
            raise HTTPException(400, "Give a profile, a gold example, or both.")
        eid = st.save_library_draft({"dept_key": org_key_for(name), "dept_name": name, "profile": profile.strip(),
                                     "gold": gold_val, "source": (source or "manual")[:40], "model": ""})
        return st.get_library(eid) or {}

    def owner_list(limits: dict) -> list[dict]:
        """Organisations, then individual users (not in an organisation), for the console's picker."""
        import org_access

        out = []
        try:
            with client_api._get_db() as conn:
                for o in org_access.list_orgs(conn):
                    out.append({"owner_key": f"org:{o['id']}", "label": o["name"] or f"Organisation {o['id']}",
                                "kind": "organisation"})
                rows = conn.execute(
                    "SELECT u.id, u.display_name, u.email FROM client_users u "
                    "WHERE u.status='active' AND NOT EXISTS (SELECT 1 FROM client_org_members m WHERE m.user_id=u.id) "
                    "ORDER BY LOWER(u.email), u.id").fetchall()
                for r in rows:
                    out.append({"owner_key": f"user:{int(r[0])}", "label": str(r[1] or "").strip() or str(r[2] or ""),
                                "kind": "user"})
        except Exception as e:  # the picker still shows owners that already have limits
            print(f"[screener] owner list failed: {e}")
        known = {o["owner_key"] for o in out}
        out += [{"owner_key": k, "label": k, "kind": "other"} for k in sorted(limits) if k not in known]
        return out

    @admin.get(base + "/orgs")
    def admin_orgs() -> dict:
        overrides = [r for r in st.list_rules(scope=None) if r["scope"] != "global"]
        limits = st.all_limits()
        return {"limits": limits, "overrides": overrides, "owners": owner_list(limits)}

    @admin.put(base + "/orgs/{owner_key}/limits")
    def admin_org_limits_save(owner_key: str, body: dict) -> dict:
        if not OWNER_KEY_RE.match(owner_key or ""):
            raise HTTPException(400, "owner_key must look like org:<id> or user:<id>.")
        if len(json.dumps(body or {})) > 20000:
            raise HTTPException(413, "Too large.")
        data = clean_limits(body, work_types())
        st.set_limits(owner_key, data, None)
        raise_flag("rescreen")
        return {"owner_key": owner_key, "limits": st.get_limits(owner_key)}

    @admin.get(base + "/stats")
    def admin_stats() -> dict:
        now = time.time()
        return {"today": st.stats(now - 86400), "week": st.stats(now - 7 * 86400), "heartbeat": heartbeat(),
                "reads_this_month": st.reads_since(month_start())}

    @admin.get(base + "/recent")
    def admin_recent(limit: int = 50) -> dict:
        items = st.recent(max(1, min(int(limit), 200)))
        ids = [i["tender_db_id"] for i in items]
        rows = {r["id"]: r for r in tender_rows(f"t.id IN ({','.join('?' for _ in ids)})", ids, len(ids))} if ids else {}
        for i in items:
            r = rows.get(i["tender_db_id"]) or {}
            i.update(title=r.get("title", ""), tender_id=r.get("tender_id", ""), dept_name=r.get("dept_name", ""),
                     tender_value=r.get("tender_value", ""))
        return {"items": items}

    return st
