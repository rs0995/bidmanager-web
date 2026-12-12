"""The Tender Screener service loop.

    python -m screener.run            (env: BACKEND_URL, SCREENER_KEY, STATE_DIR)

Every minute it reads its config from the backend. When switched off in the
console it only sends a heartbeat. When on, it screens tenders scraped since its
last run (and every open tender after a rule / limit / interest change), and posts
each user's results. When the rulebook builder is on, it reads the training
tenders' criteria (through the backend) and posts proposed rules.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from collections import defaultdict
from typing import Any, Callable, Optional

from . import engine
from .ai import AI, AIError, batches
from .server_api import Server, ServerError

POLL_SEC = 60
BUILDER_EVERY_SEC = 600


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


class State:
    """Cursor, handled flags and work types already worked out (survives restarts)."""

    def __init__(self, path: Optional[str]):
        self.path = path
        self.data: dict[str, Any] = {"after_id": 0, "flags": {}, "work_types": {}}
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    self.data.update(json.load(f))
            except (OSError, ValueError):
                pass

    def save(self) -> None:
        if not self.path:
            return
        wt = self.data.get("work_types") or {}
        if len(wt) > 50000:  # keep the newest
            self.data["work_types"] = dict(sorted(wt.items(), key=lambda kv: int(kv[0]))[-40000:])
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, self.path)


class Screener:
    def __init__(self, server: Server, state: State, ai_factory: Callable[[list, int], AI] = None,
                 clock: Callable[[], float] = time.time):
        self.server = server
        self.state = state
        self.ai_factory = ai_factory or (lambda providers, rpm: AI(providers, rpm, log=log))
        self.clock = clock
        self.last_builder = 0.0
        self.counts: dict[str, int] = {}

    # ------------------------------------------------------------ one tick
    def tick(self) -> dict:
        cfg = self.server.config()
        flags = cfg.get("flags") or {}
        handled = self.state.data.setdefault("flags", {})
        ai = self.ai_factory(cfg.get("providers") or [], int((cfg.get("options") or {}).get("rpm") or 20))
        info: dict[str, Any] = {"status": "off", "counts": {}}

        builder = cfg.get("builder") or {}
        train_flag = float(flags.get("train") or 0)
        if builder.get("enabled") and (train_flag > float(handled.get("train") or 0)
                                       or self.clock() - self.last_builder > BUILDER_EVERY_SEC):
            handled["train"] = train_flag
            self.last_builder = self.clock()
            info["builder"] = self.build_rules(cfg)

        if not cfg.get("enabled"):
            self.state.save()
            info["ai"] = ai.answered
            info["errors"] = ai.errors
            self.server.heartbeat(info)
            return info

        rescreen = float(flags.get("rescreen") or 0) > float(handled.get("rescreen") or 0)
        first = not self.state.data.get("started")
        if rescreen or first:
            handled["rescreen"] = float(flags.get("rescreen") or 0)
            counts = self.screen_all(cfg, ai, mode="open", after_id=0)
            self.state.data["started"] = True
        else:
            counts = self.screen_all(cfg, ai, mode="new", after_id=int(self.state.data.get("after_id") or 0))
        handled["run_now"] = float(flags.get("run_now") or 0)
        self.state.save()
        info.update(status="on", counts=counts, ai=ai.answered, errors=ai.errors, last_run=self.clock())
        self.server.heartbeat(info)
        return info

    # ------------------------------------------------------------ screening
    def screen_all(self, cfg: dict, ai: AI, mode: str, after_id: int) -> dict:
        counts: dict[str, int] = defaultdict(int)
        cursor = after_id
        while True:
            page = self.server.feed(mode, cursor, 500)
            items = page.get("items") or []
            if not items:
                break
            self.screen_batch(cfg, ai, items, counts)
            cursor = int(page.get("next_after_id") or cursor)
            self.state.data["after_id"] = max(int(self.state.data.get("after_id") or 0), cursor)
            if not page.get("has_more"):
                break
        return dict(counts)

    def work_types(self, cfg: dict, ai: AI, tenders: list[dict]) -> dict[int, tuple[str, str]]:
        known = self.state.data.setdefault("work_types", {})
        kw = cfg.get("keywords") or engine.DEFAULT_KEYWORDS
        out: dict[int, tuple[str, str]] = {}
        unclear = []
        for t in tenders:
            k = str(t["id"])
            if k in known:
                out[t["id"]] = tuple(known[k])  # type: ignore[assignment]
                continue
            wt = engine.keyword_work_type(f"{t.get('title') or ''} {t.get('work_description') or ''}", kw,
                                          cfg.get("work_types"))
            if wt:
                out[t["id"]] = (wt, "keywords")
            else:
                unclear.append(t)
        if unclear and ai.available:
            for chunk in batches(unclear, int((cfg.get("options") or {}).get("batch_size") or 50)):
                try:
                    labels, name = ai.work_types(chunk, cfg.get("work_types"), cfg.get("work_type_labels"))
                except AIError:
                    break
                for t in chunk:
                    if t["id"] in labels:
                        out[t["id"]] = (labels[t["id"]], name)
        for t in tenders:
            if t["id"] not in out:
                out[t["id"]] = ("other", "guessed")
            if out[t["id"]][1] != "guessed":
                known[str(t["id"])] = list(out[t["id"]])
        return out

    def screen_batch(self, cfg: dict, ai: AI, tenders: list[dict], counts: dict) -> None:
        wts = self.work_types(cfg, ai, tenders)
        facts = []
        values = {}
        for t in tenders:
            values[t["id"]] = engine.parse_value_cr(t.get("tender_value"))
            facts.append({"tender_db_id": t["id"], "value_cr": values[t["id"]], "work_type": wts[t["id"]][0],
                          "source": wts[t["id"]][1]})
        rules = cfg.get("rules") or []
        limits_by_owner = cfg.get("limits") or {}
        border = float((cfg.get("options") or {}).get("borderline_pct") or 10)
        results = []
        size = int((cfg.get("options") or {}).get("batch_size") or 50)
        criteria_cache: dict[str, dict[int, tuple[Optional[bool], str]]] = {}

        def criteria_for(owner: str, lines: list[str], candidates: list[dict]) -> dict:
            """Qualification check per organisation, shared by its members; {} when no AI answers."""
            done = criteria_cache.setdefault(owner, {})
            todo = [t for t in candidates if t["id"] not in done]
            if todo and ai.available:
                for chunk in batches(todo, size):
                    try:
                        done.update(ai.criteria(lines, chunk))
                    except AIError:
                        break
                    for t in chunk:  # asked and not answered: don't ask again for the next member
                        done.setdefault(t["id"], (None, ""))
            return done

        for pref in cfg.get("prefs") or []:
            owner = pref.get("owner_key") or ""
            limits = limits_by_owner.get(owner) or {}
            filters = pref.get("filters") or {}
            instructions = (pref.get("instructions") or "").strip()
            ask: list[dict] = []
            mine = []
            for t in tenders:
                wt = wts[t["id"]][0]
                rule = engine.match_rule(t, wt, rules, owner)
                res = engine.screen(t, values[t["id"]], wt, rule, limits, border)
                ok, why = engine.apply_filters(t, values[t["id"]], wt, filters)
                row = {"user_id": pref["user_id"], "tender_db_id": t["id"], "verdict": res["verdict"],
                       "max_value_cr": res["max_value_cr"], "reasons": res["reasons"], "rule_id": res["rule_id"],
                       "prefs_version": pref.get("version") or 0, "interest": "" if ok else "no"}
                if not ok:
                    row["reasons"] = [why] + row["reasons"]
                elif instructions and res["verdict"] in ("eligible", "borderline"):
                    ask.append(dict(t, value_text=engine.fmt_cr(values[t["id"]])))
                mine.append(row)
            lines = [str(x).strip() for x in (limits.get("criteria") or []) if str(x).strip()]
            if lines:
                passing = [t for t in tenders if any(r["tender_db_id"] == t["id"] and r["verdict"] in
                                                     ("eligible", "borderline") for r in mine)]
                checked = criteria_for(owner, lines, [dict(t, value_text=engine.fmt_cr(values[t["id"]]))
                                                       for t in passing]) if passing else {}
                for row in mine:
                    meets, why = checked.get(row["tender_db_id"], (None, ""))
                    if row["verdict"] not in ("eligible", "borderline") or meets is None:
                        continue
                    if meets:
                        row["reasons"] = row["reasons"] + ["Criteria met" + (f": {why}" if why else ".")]
                    else:
                        row["verdict"] = "not_eligible"
                        row["reasons"] = ["Criteria: " + (why or "doesn't meet your qualification criteria")] \
                            + row["reasons"]
                ask = [t for t in ask if not any(r["tender_db_id"] == t["id"] and r["verdict"] == "not_eligible"
                                                 for r in mine)]
            if ask and ai.available:
                decided: dict[int, tuple[bool, str]] = {}
                for chunk in batches(ask, int((cfg.get("options") or {}).get("batch_size") or 50)):
                    try:
                        decided.update(ai.interests(instructions, chunk))
                    except AIError:
                        break
                for row in mine:
                    if row["tender_db_id"] in decided:
                        match, why = decided[row["tender_db_id"]]
                        row["interest"] = "yes" if match else "no"
                        if why:
                            row["reasons"] = [("Matches your interests: " if match else "Not your interests: ") + why] \
                                + row["reasons"]
            for row in mine:
                counts[row["verdict"]] += 1
            results += mine
        first = True
        for chunk in batches(results, 2000) or [[]]:  # facts go with the first post
            self.server.post_results(facts if first else [], chunk)
            first = False
        counts["tenders"] += len(tenders)

    # --------------------------------------------------------- rule builder
    def build_rules(self, cfg: dict) -> dict:
        """Read queued training tenders (through the backend), then propose rules."""
        out = {"read": 0, "failed": 0, "proposed": 0, "message": ""}
        builder = cfg.get("builder") or {}
        if not builder.get("reader"):
            out["message"] = "Choose a rulebook reader model in the console."
            return out
        queued = self.server.training("queued").get("items") or []
        for item in queued:
            try:
                res = self.server.read_criteria(item["id"])
                out["read" if res.get("status") == "read" else "failed"] += 1
            except ServerError as e:
                if e.status in (409, 429):
                    out["message"] = str(e)[:200]
                    break
                out["failed"] += 1
                log(f"builder: read {item['id']} failed: {e}")
        done = self.server.training("read").get("items") or []
        groups: dict[tuple, list] = defaultdict(list)
        evidence = []
        names = {}
        for item in done:
            if not item.get("dept_key"):  # uploaded without a department and none found in the documents
                continue
            result = item.get("result") or {}
            ev = engine.criteria_to_evidence(result.get("criteria") or [], result.get("value_cr") or item.get("value_cr"))
            key = (item["dept_key"], item["work_type"])
            names[key] = item.get("dept_name") or ""
            groups[key].append(ev)
            evidence.append({"training_id": item["id"], "dept_key": item["dept_key"], "work_type": item["work_type"],
                             "tender_db_id": item.get("tender_db_id"), "value_cr": result.get("value_cr"),
                             "tiers": ev["tiers"], "turnover": ev["turnover"], "source_model": item.get("source_model"),
                             "criteria_ref": {"pages": result.get("criteria_pages") or []}})
        rules = []
        for (dept, wt), evs in groups.items():
            agg = engine.aggregate(evs)
            if agg:
                rules.append(dict(agg, dept_key=dept, work_type=wt, dept_name=names[(dept, wt)]))
        if evidence or rules:
            self.server.proposals(evidence, rules)
        out["proposed"] = len(rules)
        return out


def main() -> None:
    base = os.environ.get("BACKEND_URL", "http://backend:8080")
    key = os.environ.get("SCREENER_KEY", "").strip()
    state_dir = os.environ.get("STATE_DIR", "/var/lib/screener")
    os.makedirs(state_dir, exist_ok=True)
    if not key:
        log("SCREENER_KEY is not set: create it in the server console (Tender Screener tab), put it in "
            "deploy/oci/.env and redeploy. Waiting…")
    screener = Screener(Server(base, key), State(os.path.join(state_dir, "state.json")))
    log(f"Tender Screener started; backend {base}")
    while True:
        if key:
            try:
                info = screener.tick()
                if info.get("status") == "on" and info.get("counts"):
                    log(f"screened: {info['counts']}")
            except ServerError as e:
                log(f"backend: {e}")
            except Exception:
                traceback.print_exc(file=sys.stdout)
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
