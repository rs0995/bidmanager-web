"""Storage for the Tender Screener (the "Tenders for you" agent).

The screener itself runs as a separate service (folder ``Tender Screener/``); the
backend keeps everything it needs and produces:

  shared (operator)  screener_rules (scope='global'), screener_rule_evidence,
                     screener_training, screener_tender_facts, screener_library
  per organisation   screener_rules (scope=owner key: overrides), screener_limits
  per user           screener_prefs, screener_results

Rules are learned from tender documents the operator adds to the training set and
apply only once approved. Postgres-safe: ``?`` placeholders, ON CONFLICT upserts,
TEXT JSON columns.
"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Any, Callable, Optional

WORK_TYPES = ["building", "road", "bridge", "metro", "water_supply", "drainage", "electrical",
              "mechanical", "marine", "railway", "other"]
VERDICTS = ["eligible", "borderline", "not_eligible", "check_rules", "check_limits", "value_unknown"]

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS screener_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scope TEXT NOT NULL,
        dept_key TEXT NOT NULL,
        dept_name TEXT,
        dept_pattern TEXT,
        work_type TEXT NOT NULL,
        similar_json TEXT,
        turnover_json TEXT,
        status TEXT NOT NULL,
        agree INTEGER DEFAULT 0,
        samples INTEGER DEFAULT 0,
        replaces_id INTEGER,
        note TEXT,
        approved_by TEXT,
        updated_at REAL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_screener_rules_key ON screener_rules(scope, dept_key, work_type)",
    """CREATE TABLE IF NOT EXISTS screener_rule_evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        training_id INTEGER,
        dept_key TEXT NOT NULL,
        work_type TEXT NOT NULL,
        tender_db_id INTEGER,
        value_cr REAL,
        tiers_json TEXT,
        turnover_json TEXT,
        source_model TEXT,
        criteria_ref TEXT,
        created_at REAL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_screener_evidence_key ON screener_rule_evidence(dept_key, work_type)",
    """CREATE TABLE IF NOT EXISTS screener_training (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tender_db_id INTEGER,
        upload_json TEXT,
        dept_key TEXT NOT NULL,
        dept_name TEXT,
        work_type TEXT NOT NULL,
        value_cr REAL,
        notes TEXT,
        status TEXT NOT NULL,
        error TEXT,
        result_json TEXT,
        source_model TEXT,
        added_at REAL,
        read_at REAL
    )""",
    """CREATE TABLE IF NOT EXISTS screener_limits (
        owner_key TEXT PRIMARY KEY,
        data_json TEXT,
        updated_by INTEGER,
        updated_at REAL
    )""",
    """CREATE TABLE IF NOT EXISTS screener_prefs (
        user_id INTEGER PRIMARY KEY,
        owner_key TEXT,
        filters_json TEXT,
        instructions TEXT,
        version INTEGER DEFAULT 1,
        updated_at REAL
    )""",
    """CREATE TABLE IF NOT EXISTS screener_tender_facts (
        tender_db_id INTEGER PRIMARY KEY,
        value_cr REAL,
        work_type TEXT,
        source TEXT,
        evaluated_at REAL
    )""",
    """CREATE TABLE IF NOT EXISTS screener_results (
        user_id INTEGER NOT NULL,
        tender_db_id INTEGER NOT NULL,
        verdict TEXT,
        interest TEXT,
        max_value_cr REAL,
        reasons_json TEXT,
        rule_id INTEGER,
        prefs_version INTEGER,
        evaluated_at REAL,
        dismissed INTEGER DEFAULT 0,
        PRIMARY KEY (user_id, tender_db_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_screener_results_user ON screener_results(user_id, evaluated_at)",
    # Department library: a layout profile + a verified ("gold") criteria example per department.
    # Any model reads the approved one as reference, so switching models needs no retraining.
    """CREATE TABLE IF NOT EXISTS screener_library (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dept_key TEXT NOT NULL,
        dept_name TEXT,
        profile TEXT,
        gold_json TEXT,
        status TEXT NOT NULL,
        source TEXT,
        source_training_id INTEGER,
        model TEXT,
        approved_by TEXT,
        updated_at REAL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_screener_library_key ON screener_library(dept_key, status)",
]


def _loads(raw: Any, default: Any) -> Any:
    if raw in (None, ""):
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


RULE_COLS = ["id", "scope", "dept_key", "dept_name", "dept_pattern", "work_type", "similar_json",
             "turnover_json", "status", "agree", "samples", "replaces_id", "note", "approved_by", "updated_at"]
TRAINING_COLS = ["id", "tender_db_id", "upload_json", "dept_key", "dept_name", "work_type", "value_cr", "notes",
                 "status", "error", "result_json", "source_model", "added_at", "read_at"]


def _rule(row) -> dict:
    d = dict(zip(RULE_COLS, tuple(row)))
    d["similar"] = _loads(d.pop("similar_json"), {})
    d["turnover"] = _loads(d.pop("turnover_json"), {})
    return d


def _training(row) -> dict:
    d = dict(zip(TRAINING_COLS, tuple(row)))
    d["upload"] = _loads(d.pop("upload_json"), None)
    d["result"] = _loads(d.pop("result_json"), None)
    return d


LIBRARY_COLS = ["id", "dept_key", "dept_name", "profile", "gold_json", "status", "source", "source_training_id",
                "model", "approved_by", "updated_at"]


def _library(row) -> dict:
    d = dict(zip(LIBRARY_COLS, tuple(row)))
    d["gold"] = _loads(d.pop("gold_json"), None)
    return d


class ScreenerStore:
    def __init__(self, connect: Callable[[], Any]):
        self._connect = connect

    @contextmanager
    def conn(self):
        c = self._connect()
        try:
            yield c
        finally:
            c.close()

    def init_schema(self) -> None:
        with self.conn() as c:
            for stmt in SCHEMA:
                c.execute(stmt)
            c.commit()

    # ------------------------------------------------------------- rules
    def list_rules(self, scope: Optional[str] = "global", status: Optional[str] = None) -> list[dict]:
        q, args = f"SELECT {', '.join(RULE_COLS)} FROM screener_rules WHERE 1=1", []
        if scope is not None:
            q += " AND scope=?"
            args.append(scope)
        if status:
            q += " AND status=?"
            args.append(status)
        with self.conn() as c:
            rows = c.execute(q + " ORDER BY dept_key, work_type, id", args).fetchall()
        return [_rule(r) for r in rows]

    def get_rule(self, rule_id: int) -> Optional[dict]:
        with self.conn() as c:
            r = c.execute(f"SELECT {', '.join(RULE_COLS)} FROM screener_rules WHERE id=?", (int(rule_id),)).fetchone()
        return _rule(r) if r else None

    def find_rule(self, scope: str, dept_key: str, work_type: str, statuses: tuple) -> Optional[dict]:
        marks = ",".join("?" for _ in statuses)
        with self.conn() as c:
            r = c.execute(f"SELECT {', '.join(RULE_COLS)} FROM screener_rules WHERE scope=? AND dept_key=? "
                          f"AND work_type=? AND status IN ({marks}) ORDER BY id DESC",
                          (scope, dept_key, work_type, *statuses)).fetchone()
        return _rule(r) if r else None

    def save_rule(self, rule: dict) -> int:
        now = time.time()
        vals = (rule.get("scope", "global"), rule["dept_key"], rule.get("dept_name", ""), rule.get("dept_pattern", ""),
                rule["work_type"], _dumps(rule.get("similar") or {}), _dumps(rule.get("turnover") or {}),
                rule.get("status", "proposed"), int(rule.get("agree") or 0), int(rule.get("samples") or 0),
                rule.get("replaces_id"), rule.get("note", ""), rule.get("approved_by", ""), now)
        with self.conn() as c:
            if rule.get("id"):
                c.execute("UPDATE screener_rules SET scope=?, dept_key=?, dept_name=?, dept_pattern=?, work_type=?, "
                          "similar_json=?, turnover_json=?, status=?, agree=?, samples=?, replaces_id=?, note=?, "
                          "approved_by=?, updated_at=? WHERE id=?", vals + (int(rule["id"]),))
                c.commit()
                return int(rule["id"])
            cur = c.execute("INSERT INTO screener_rules (scope, dept_key, dept_name, dept_pattern, work_type, "
                            "similar_json, turnover_json, status, agree, samples, replaces_id, note, approved_by, "
                            "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", vals)
            c.commit()
            return int(cur.lastrowid or 0)

    def set_rule_status(self, rule_id: int, status: str, by: str = "") -> Optional[dict]:
        rule = self.get_rule(rule_id)
        if not rule:
            return None
        with self.conn() as c:
            if status == "approved":
                # One approved rule per department + work type and scope: the old one is retired.
                c.execute("UPDATE screener_rules SET status='retired', updated_at=? WHERE scope=? AND dept_key=? "
                          "AND work_type=? AND status='approved' AND id<>?",
                          (time.time(), rule["scope"], rule["dept_key"], rule["work_type"], int(rule_id)))
            c.execute("UPDATE screener_rules SET status=?, approved_by=?, updated_at=? WHERE id=?",
                      (status, by if status == "approved" else rule.get("approved_by", ""), time.time(), int(rule_id)))
            c.commit()
        return self.get_rule(rule_id)

    def delete_rule(self, rule_id: int, scope: Optional[str] = None) -> bool:
        with self.conn() as c:
            q, args = "DELETE FROM screener_rules WHERE id=?", [int(rule_id)]
            if scope is not None:
                q += " AND scope=?"
                args.append(scope)
            cur = c.execute(q, args)
            c.commit()
            return bool(getattr(cur, "rowcount", 0))

    # ---------------------------------------------------------- evidence
    def add_evidence(self, ev: dict) -> int:
        with self.conn() as c:
            if ev.get("training_id"):
                c.execute("DELETE FROM screener_rule_evidence WHERE training_id=?", (int(ev["training_id"]),))
            cur = c.execute("INSERT INTO screener_rule_evidence (training_id, dept_key, work_type, tender_db_id, value_cr, "
                            "tiers_json, turnover_json, source_model, criteria_ref, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (ev.get("training_id"), ev["dept_key"], ev["work_type"], ev.get("tender_db_id"),
                             ev.get("value_cr"), _dumps(ev.get("tiers") or []), _dumps(ev.get("turnover") or {}),
                             ev.get("source_model", ""), _dumps(ev.get("criteria_ref") or {}), time.time()))
            c.commit()
            return int(cur.lastrowid or 0)

    def evidence(self, dept_key: str, work_type: str) -> list[dict]:
        cols = ["id", "training_id", "dept_key", "work_type", "tender_db_id", "value_cr", "tiers_json",
                "turnover_json", "source_model", "criteria_ref", "created_at"]
        with self.conn() as c:
            rows = c.execute(f"SELECT {', '.join(cols)} FROM screener_rule_evidence WHERE dept_key=? AND work_type=? "
                             "ORDER BY id", (dept_key, work_type)).fetchall()
        out = []
        for r in rows:
            d = dict(zip(cols, tuple(r)))
            d["tiers"] = _loads(d.pop("tiers_json"), [])
            d["turnover"] = _loads(d.pop("turnover_json"), {})
            d["criteria_ref"] = _loads(d.get("criteria_ref"), {})
            out.append(d)
        return out

    # ---------------------------------------------------------- training
    def add_training(self, item: dict) -> int:
        with self.conn() as c:
            if item.get("tender_db_id"):
                dup = c.execute("SELECT id FROM screener_training WHERE tender_db_id=?", (int(item["tender_db_id"]),)).fetchone()
                if dup:
                    return int(dup[0])
            cur = c.execute("INSERT INTO screener_training (tender_db_id, upload_json, dept_key, dept_name, work_type, "
                            "value_cr, notes, status, added_at) VALUES (?,?,?,?,?,?,?,?,?)",
                            (item.get("tender_db_id"), _dumps(item["upload"]) if item.get("upload") else None,
                             item["dept_key"], item.get("dept_name", ""), item["work_type"], item.get("value_cr"),
                             (item.get("notes") or "")[:1000], "queued", time.time()))
            c.commit()
            return int(cur.lastrowid or 0)

    def list_training(self, status: Optional[str] = None) -> list[dict]:
        q, args = f"SELECT {', '.join(TRAINING_COLS)} FROM screener_training", []
        if status:
            q += " WHERE status=?"
            args.append(status)
        with self.conn() as c:
            rows = c.execute(q + " ORDER BY id", args).fetchall()
        return [_training(r) for r in rows]

    def get_training(self, item_id: int) -> Optional[dict]:
        with self.conn() as c:
            r = c.execute(f"SELECT {', '.join(TRAINING_COLS)} FROM screener_training WHERE id=?", (int(item_id),)).fetchone()
        return _training(r) if r else None

    def update_training(self, item_id: int, **fields) -> Optional[dict]:
        allowed = {"dept_key", "dept_name", "work_type", "value_cr", "notes", "status", "error", "source_model",
                   "read_at"}
        sets, args = [], []
        for k, v in fields.items():
            if k in allowed:
                sets.append(f"{k}=?")
                args.append(v)
            elif k == "result":
                sets.append("result_json=?")
                args.append(_dumps(v) if v is not None else None)
        if sets:
            with self.conn() as c:
                c.execute(f"UPDATE screener_training SET {', '.join(sets)} WHERE id=?", args + [int(item_id)])
                c.commit()
        return self.get_training(item_id)

    def delete_training(self, item_id: int) -> bool:
        with self.conn() as c:
            c.execute("DELETE FROM screener_rule_evidence WHERE training_id=?", (int(item_id),))
            cur = c.execute("DELETE FROM screener_training WHERE id=?", (int(item_id),))
            c.commit()
            return bool(getattr(cur, "rowcount", 0))

    def reads_since(self, since: float) -> int:
        with self.conn() as c:
            r = c.execute("SELECT COUNT(*) FROM screener_training WHERE read_at IS NOT NULL AND read_at>=?",
                          (since,)).fetchone()
        return int(r[0] or 0)

    # ----------------------------------------------------------- library
    def list_library(self, dept_key: Optional[str] = None, status: Optional[str] = None) -> list[dict]:
        q, args = f"SELECT {', '.join(LIBRARY_COLS)} FROM screener_library WHERE status<>'retired'", []
        if dept_key is not None:
            q += " AND dept_key=?"
            args.append(dept_key)
        if status:
            q += " AND status=?"
            args.append(status)
        with self.conn() as c:
            rows = c.execute(q + " ORDER BY dept_key, id", args).fetchall()
        return [_library(r) for r in rows]

    def get_library(self, entry_id: int) -> Optional[dict]:
        with self.conn() as c:
            r = c.execute(f"SELECT {', '.join(LIBRARY_COLS)} FROM screener_library WHERE id=?", (int(entry_id),)).fetchone()
        return _library(r) if r else None

    def approved_library(self, dept_key: str) -> Optional[dict]:
        if not dept_key:
            return None
        with self.conn() as c:
            r = c.execute(f"SELECT {', '.join(LIBRARY_COLS)} FROM screener_library WHERE dept_key=? "
                          "AND status='approved' ORDER BY id DESC", (dept_key,)).fetchone()
        return _library(r) if r else None

    def save_library_draft(self, entry: dict) -> int:
        """One draft per department: a new draft replaces the old one (the approved entry is kept)."""
        now = time.time()
        vals = (entry["dept_key"], entry.get("dept_name", ""), entry.get("profile", ""),
                _dumps(entry["gold"]) if entry.get("gold") is not None else None, "draft",
                entry.get("source", "training"), entry.get("source_training_id"), entry.get("model", ""), now)
        with self.conn() as c:
            old = c.execute("SELECT id FROM screener_library WHERE dept_key=? AND status='draft' ORDER BY id DESC",
                            (entry["dept_key"],)).fetchone()
            if old:
                c.execute("UPDATE screener_library SET dept_key=?, dept_name=?, profile=?, gold_json=?, status=?, "
                          "source=?, source_training_id=?, model=?, updated_at=? WHERE id=?", vals + (int(old[0]),))
                c.commit()
                return int(old[0])
            cur = c.execute("INSERT INTO screener_library (dept_key, dept_name, profile, gold_json, status, source, "
                            "source_training_id, model, updated_at) VALUES (?,?,?,?,?,?,?,?,?)", vals)
            c.commit()
            return int(cur.lastrowid or 0)

    def update_library(self, entry_id: int, **fields) -> Optional[dict]:
        sets, args = [], []
        for k, v in fields.items():
            if k in ("dept_name", "profile"):
                sets.append(f"{k}=?")
                args.append(v or "")
            elif k == "gold":
                sets.append("gold_json=?")
                args.append(_dumps(v) if v is not None else None)
        if sets:
            sets.append("updated_at=?")
            args.append(time.time())
            with self.conn() as c:
                c.execute(f"UPDATE screener_library SET {', '.join(sets)} WHERE id=?", args + [int(entry_id)])
                c.commit()
        return self.get_library(entry_id)

    def approve_library(self, entry_id: int, by: str = "") -> Optional[dict]:
        entry = self.get_library(entry_id)
        if not entry:
            return None
        with self.conn() as c:
            # One approved entry per department: the old one is retired.
            c.execute("UPDATE screener_library SET status='retired', updated_at=? WHERE dept_key=? "
                      "AND status='approved' AND id<>?", (time.time(), entry["dept_key"], int(entry_id)))
            c.execute("UPDATE screener_library SET status='approved', approved_by=?, updated_at=? WHERE id=?",
                      (by, time.time(), int(entry_id)))
            c.commit()
        return self.get_library(entry_id)

    def delete_library(self, entry_id: int) -> bool:
        with self.conn() as c:
            cur = c.execute("DELETE FROM screener_library WHERE id=?", (int(entry_id),))
            c.commit()
            return bool(getattr(cur, "rowcount", 0))

    # ----------------------------------------------------- limits / prefs
    def get_limits(self, owner_key: str) -> dict:
        with self.conn() as c:
            r = c.execute("SELECT data_json FROM screener_limits WHERE owner_key=?", (owner_key,)).fetchone()
        return _loads(r[0], {}) if r else {}

    def all_limits(self) -> dict[str, dict]:
        with self.conn() as c:
            rows = c.execute("SELECT owner_key, data_json FROM screener_limits").fetchall()
        return {r[0]: _loads(r[1], {}) for r in rows}

    def set_limits(self, owner_key: str, data: dict, user_id: Optional[int] = None) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO screener_limits (owner_key, data_json, updated_by, updated_at) VALUES (?,?,?,?) "
                      "ON CONFLICT (owner_key) DO UPDATE SET data_json=excluded.data_json, "
                      "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                      (owner_key, _dumps(data), user_id, time.time()))
            c.commit()

    def get_prefs(self, user_id: int) -> Optional[dict]:
        with self.conn() as c:
            r = c.execute("SELECT owner_key, filters_json, instructions, version FROM screener_prefs WHERE user_id=?",
                          (int(user_id),)).fetchone()
        if not r:
            return None
        return {"owner_key": r[0], "filters": _loads(r[1], {}), "instructions": r[2] or "", "version": int(r[3] or 1)}

    def all_prefs(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT user_id, owner_key, filters_json, instructions, version FROM screener_prefs").fetchall()
        return [{"user_id": int(r[0]), "owner_key": r[1], "filters": _loads(r[2], {}), "instructions": r[3] or "",
                 "version": int(r[4] or 1)} for r in rows]

    def set_prefs(self, user_id: int, owner_key: str, filters: dict, instructions: str) -> dict:
        cur = self.get_prefs(user_id)
        version = (cur["version"] + 1) if cur else 1
        with self.conn() as c:
            c.execute("INSERT INTO screener_prefs (user_id, owner_key, filters_json, instructions, version, updated_at) "
                      "VALUES (?,?,?,?,?,?) ON CONFLICT (user_id) DO UPDATE SET owner_key=excluded.owner_key, "
                      "filters_json=excluded.filters_json, instructions=excluded.instructions, "
                      "version=excluded.version, updated_at=excluded.updated_at",
                      (int(user_id), owner_key, _dumps(filters), (instructions or "")[:4000], version, time.time()))
            c.commit()
        return self.get_prefs(user_id) or {}

    # ------------------------------------------------------ facts/results
    def save_facts(self, facts: list[dict]) -> None:
        with self.conn() as c:
            for f in facts:
                c.execute("INSERT INTO screener_tender_facts (tender_db_id, value_cr, work_type, source, evaluated_at) "
                          "VALUES (?,?,?,?,?) ON CONFLICT (tender_db_id) DO UPDATE SET value_cr=excluded.value_cr, "
                          "work_type=excluded.work_type, source=excluded.source, evaluated_at=excluded.evaluated_at",
                          (int(f["tender_db_id"]), f.get("value_cr"), f.get("work_type") or "other",
                           f.get("source") or "", time.time()))
            c.commit()

    def get_facts(self, ids: list[int]) -> dict[int, dict]:
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        with self.conn() as c:
            rows = c.execute(f"SELECT tender_db_id, value_cr, work_type, source FROM screener_tender_facts "
                             f"WHERE tender_db_id IN ({marks})", [int(i) for i in ids]).fetchall()
        return {int(r[0]): {"value_cr": r[1], "work_type": r[2], "source": r[3]} for r in rows}

    def save_results(self, results: list[dict]) -> int:
        now = time.time()
        with self.conn() as c:
            for r in results:
                c.execute("INSERT INTO screener_results (user_id, tender_db_id, verdict, interest, max_value_cr, "
                          "reasons_json, rule_id, prefs_version, evaluated_at, dismissed) VALUES (?,?,?,?,?,?,?,?,?,0) "
                          "ON CONFLICT (user_id, tender_db_id) DO UPDATE SET verdict=excluded.verdict, "
                          "interest=excluded.interest, max_value_cr=excluded.max_value_cr, "
                          "reasons_json=excluded.reasons_json, rule_id=excluded.rule_id, "
                          "prefs_version=excluded.prefs_version, evaluated_at=excluded.evaluated_at",
                          (int(r["user_id"]), int(r["tender_db_id"]), r.get("verdict"), r.get("interest") or "",
                           r.get("max_value_cr"), _dumps(r.get("reasons") or []), r.get("rule_id"),
                           int(r.get("prefs_version") or 0), now))
            c.commit()
        return len(results)

    def dismiss(self, user_id: int, tender_db_id: int, dismissed: bool = True) -> bool:
        with self.conn() as c:
            cur = c.execute("UPDATE screener_results SET dismissed=? WHERE user_id=? AND tender_db_id=?",
                            (1 if dismissed else 0, int(user_id), int(tender_db_id)))
            c.commit()
            return bool(getattr(cur, "rowcount", 0))

    def results(self, user_id: int, verdicts: Optional[list[str]] = None, since: float = 0,
                include_dismissed: bool = False, interested_only: bool = True, limit: int = 200) -> list[dict]:
        q = ("SELECT r.tender_db_id, r.verdict, r.interest, r.max_value_cr, r.reasons_json, r.rule_id, r.evaluated_at, "
             "r.dismissed, f.value_cr, f.work_type, f.source FROM screener_results r "
             "LEFT JOIN screener_tender_facts f ON f.tender_db_id=r.tender_db_id WHERE r.user_id=? AND r.evaluated_at>=?")
        args: list = [int(user_id), float(since or 0)]
        if verdicts:
            q += f" AND r.verdict IN ({','.join('?' for _ in verdicts)})"
            args += verdicts
        if not include_dismissed:
            q += " AND COALESCE(r.dismissed,0)=0"
        if interested_only:
            q += " AND COALESCE(r.interest,'') IN ('', 'yes')"
        q += " ORDER BY r.evaluated_at DESC LIMIT ?"
        args.append(int(limit))
        cols = ["tender_db_id", "verdict", "interest", "max_value_cr", "reasons_json", "rule_id", "evaluated_at",
                "dismissed", "value_cr", "work_type", "work_type_source"]
        with self.conn() as c:
            rows = c.execute(q, args).fetchall()
        out = []
        for row in rows:
            d = dict(zip(cols, tuple(row)))
            d["reasons"] = _loads(d.pop("reasons_json"), [])
            out.append(d)
        return out

    def stats(self, since: float) -> dict:
        with self.conn() as c:
            facts = c.execute("SELECT COUNT(*) FROM screener_tender_facts WHERE evaluated_at>=?", (since,)).fetchone()
            by = c.execute("SELECT verdict, COUNT(*) FROM screener_results WHERE evaluated_at>=? GROUP BY verdict",
                           (since,)).fetchall()
            src = c.execute("SELECT source, COUNT(*) FROM screener_tender_facts WHERE evaluated_at>=? GROUP BY source",
                            (since,)).fetchall()
        return {"tenders": int(facts[0] or 0), "verdicts": {r[0]: int(r[1]) for r in by},
                "sources": {r[0] or "": int(r[1]) for r in src}}

    def recent(self, limit: int = 50) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT f.tender_db_id, f.value_cr, f.work_type, f.source, f.evaluated_at, "
                             "(SELECT r.verdict FROM screener_results r WHERE r.tender_db_id=f.tender_db_id "
                             "ORDER BY r.evaluated_at DESC LIMIT 1), "
                             "(SELECT r.rule_id FROM screener_results r WHERE r.tender_db_id=f.tender_db_id "
                             "ORDER BY r.evaluated_at DESC LIMIT 1) "
                             "FROM screener_tender_facts f ORDER BY f.evaluated_at DESC LIMIT ?", (int(limit),)).fetchall()
        cols = ["tender_db_id", "value_cr", "work_type", "source", "evaluated_at", "verdict", "rule_id"]
        return [dict(zip(cols, tuple(r))) for r in rows]
