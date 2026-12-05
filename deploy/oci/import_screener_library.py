#!/usr/bin/env python3
"""Copy the Mac Tender QC example library into the server's department library, as drafts.

Each folder in the library (e.g. ~/bidmanager-web/Tenders/library/CPWD/) holds profile.md and/or
gold.json. Every folder becomes one *draft* entry in the console (Tender AI -> Training ->
Department library). Nothing is used by the models until it is approved there; rename the
department to the name tenders show (e.g. "CPWD" -> "Central Public Works Department") first.

    BACKEND_URL=https://<server> ADMIN_API_KEY=... \
        python3 deploy/oci/import_screener_library.py [~/bidmanager-web/Tenders/library] [--dry-run]

Standard library only. Running it twice replaces each department's draft (approved entries are kept).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


def post_form(url: str, key: str, fields: dict) -> dict:
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "x-admin-key": key, "content-type": "application/x-www-form-urlencoded", "user-agent": "bidmanager-import"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode() or "{}")


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    root = os.path.expanduser(args[0] if args else "~/bidmanager-web/Tenders/library")
    base = os.environ.get("BACKEND_URL", "").rstrip("/")
    key = os.environ.get("ADMIN_API_KEY", "")
    if not os.path.isdir(root):
        print(f"No library folder at {root}")
        return 1
    if not dry and (not base or not key):
        print("Set BACKEND_URL and ADMIN_API_KEY (or use --dry-run).")
        return 1
    done = 0
    for dept in sorted(os.listdir(root)):
        folder = os.path.join(root, dept)
        if not os.path.isdir(folder):
            continue
        profile, gold = "", ""
        p = os.path.join(folder, "profile.md")
        g = os.path.join(folder, "gold.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                profile = f.read()
        if os.path.exists(g):
            with open(g, encoding="utf-8") as f:
                gold = f.read()
            try:
                json.loads(gold)
            except ValueError as e:
                print(f"{dept}: gold.json is not valid JSON ({e}); skipped")
                continue
        if not profile.strip() and not gold.strip():
            print(f"{dept}: no profile.md or gold.json; skipped")
            continue
        what = " + ".join(x for x, v in (("profile", profile.strip()), ("gold", gold.strip())) if v)
        if dry:
            print(f"{dept}: would import {what}")
            continue
        try:
            out = post_form(f"{base}/admin/bid-agent/screener/library/import", key,
                            {"dept_name": dept, "profile": profile, "gold": gold, "source": "mac-import"})
            print(f"{dept}: imported {what} as draft #{out.get('id')} (key {out.get('dept_key')})")
            done += 1
        except urllib.error.HTTPError as e:
            print(f"{dept}: failed {e.code} {e.read().decode(errors='replace')[:200]}")
    print(f"{done} department(s) imported as drafts. Approve them in the console.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
