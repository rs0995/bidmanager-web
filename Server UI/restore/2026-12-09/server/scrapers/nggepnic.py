"""Scraper for eprocure.gov.in on its new single-page site (``/nggepnic/``).

The old GePNIC HTML page (``/eprocure/app?page=FrontEndTendersByOrganisation``) is gone;
the site is now a Vue app backed by a JSON API at ``<host>/nggepnic_home_service``.

Architecture (step 1 = organisations only):
  * A session is opened with ``GET /home/getToken`` (sets ``JSESSIONID``); the home-page
    content and the search-criteria calls the browser makes on load are replayed so the
    session is primed exactly as the page does it.
  * ``GET /captcha/generate`` returns a 6-character PNG captcha. The answer is solved by the
    configured CAPTCHA AI (``solve_captcha_with_ai``) for up to ``_AI_ATTEMPTS`` tries, then
    handed to the operator via ``request_manual_captcha`` (same manual entry points the NIC
    flow uses: the app's ``/v1/captcha/pending`` and the console's ``/admin/captchas/pending``).
  * The organisation list is ``POST /rightmenu/tenders-organisation-list``. The first call
    carries the captcha and ``isCountRequest:true`` and returns ``tendersCount`` plus a page of
    ``tenderOrganisationDTO: [{orgName, orgCount, actualOrgId}]``; further pages set
    ``isCountRequest:false``, a new ``offset`` and need no captcha. The exact body the browser
    sends has ``limit`` as a **string** and the three filters as **null** — sending ``""``
    for the filters is rejected with "Your search criteria is not valid".

``actualOrgId`` (an opaque token) is kept in ``nggepnic_orgs`` for step 2 (an organisation's
tenders, ``POST /rightmenu/tender-list-by-organisation`` with ``encryptedValue = actualOrgId``,
which is not implemented yet).

Persistence reuses the shared ``organizations`` table the way ``scrapers/nprocure.py`` does, so
selections and bookmarks (matched by organisation name) are preserved.
"""

from __future__ import annotations

import time
from urllib.parse import urlparse

import requests

import app_core as core

API_WARNAME = "nggepnic_home_service"
DEFAULT_HOST = "eprocure.gov.in"
PAGE_SIZE = 70  # the site's current maximum rows per page
FIRST_PAGE_SIZE = 10  # the browser's first (count) request uses 10
_AI_ATTEMPTS = 3  # CAPTCHA AI tries before switching to manual entry

# Endpoints (relative to the API base)
EP_TOKEN = "/home/getToken"
EP_HOME_CONTENT = "/home/get-home-page-content-by-portal-url"
EP_SEARCH_CRITERIA = "/rightmenu/tenders-organisation-search-criteria"
EP_CAPTCHA = "/captcha/generate"
EP_ORG_LIST = "/rightmenu/tenders-organisation-list"

_ORG_PAGE_URL = "https://eprocure.gov.in/nggepnic/#/TendersByOrganisation"


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------
class Client:
    """One polite JSON session for a job, with the headers the SPA sends."""

    def __init__(self, base_host: str):
        self.host = (base_host or DEFAULT_HOST).strip().rstrip("/")
        self.origin = f"https://{self.host}"
        self.api_base = f"{self.origin}/{API_WARNAME}"
        self.session = core._new_scraper_session() or requests.Session()
        self.session.headers.update({
            "Origin": self.origin,
            "Referer": f"{self.origin}/nggepnic/",
            "Accept": "application/json, text/plain, */*",
        })
        self.delay_s = core.setting_int("nggepnic_request_delay_ms", 600, minimum=0, maximum=10000) / 1000.0
        self.attempts = core.setting_int("retry_attempts", 3, minimum=1, maximum=10)
        self.backoff_s = core.setting_int("retry_backoff_s", 3, minimum=0, maximum=300)
        self.timeout_s = core.setting_int("page_load_timeout_s", 45, minimum=5, maximum=300)
        self._last_request_at = 0.0

    def _pace(self):
        wait = self.delay_s - (time.time() - self._last_request_at)
        if wait > 0:
            time.sleep(wait)

    def request(self, method, path, *, retry=True, **kwargs):
        """One request to the API base. Retries transport errors / 5xx / 429; a 4xx is returned
        as-is (the caller reads the JSON, e.g. an invalid-captcha 400)."""
        url = f"{self.api_base}{path}"
        kwargs.setdefault("timeout", self.timeout_s)
        last_error = None
        for attempt in range(1, self.attempts + 1):
            core.check_job_cancelled()
            self._pace()
            try:
                response = self.session.request(method, url, **kwargs)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = exc
            else:
                if response.status_code < 400 or (400 <= response.status_code < 500 and response.status_code != 429):
                    return response
                last_error = requests.HTTPError(f"HTTP {response.status_code} for {url}")
            finally:
                self._last_request_at = time.time()
            if not retry or attempt >= self.attempts:
                break
            time.sleep(self.backoff_s * attempt)
        if last_error:
            raise last_error
        return response

    def open_session(self):
        """Prime the session the way the SPA does on load."""
        self.request("GET", EP_TOKEN)
        try:
            self.request("GET", EP_HOME_CONTENT)
            self.request("POST", EP_SEARCH_CRITERIA, json={})
        except requests.RequestException:
            pass  # not essential; the captcha + list calls are what matter

    def captcha_image(self) -> bytes:
        resp = self.request("GET", f"{EP_CAPTCHA}?cd={int(time.time() * 1000)}")
        return resp.content

    def org_list(self, *, limit, offset, count, captcha=None):
        """One organisation-list call. Returns (status_code, parsed_json)."""
        body = {
            "limit": str(limit),
            "offset": int(offset),
            "isCountRequest": bool(count),
            "tenderCategoryId": None,
            "productCategoryId": None,
            "tenderExpire": None,
            "encryptedValue": "",
        }
        if captcha is not None:
            body["captcha"] = captcha
        resp = self.request("POST", EP_ORG_LIST, json=body)
        try:
            data = resp.json()
        except ValueError:
            data = {}
        return resp.status_code, data


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------
def _connect():
    return core.sqlite3.connect(core.DB_FILE)


def ensure_tables(conn=None):
    """Module-owned table: the opaque per-organisation token (``actualOrgId``) for step 2."""
    owns = conn is None
    conn = conn or _connect()
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS nggepnic_orgs (
                website_id INTEGER NOT NULL,
                org_name TEXT NOT NULL,
                actual_org_id TEXT,
                fetched_at REAL,
                PRIMARY KEY (website_id, org_name)
            )"""
        )
        conn.commit()
    finally:
        if owns:
            conn.close()


def _website(website_id):
    conn = _connect()
    try:
        row = conn.execute("SELECT id, name, url FROM websites WHERE id=?", (int(website_id),)).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    url = str(row[2] or "").strip()
    host = urlparse(url).netloc or DEFAULT_HOST
    return {"id": int(row[0]), "name": str(row[1] or ""), "host": host, "url": url or _ORG_PAGE_URL}


# ---------------------------------------------------------------------------
# Captcha
# ---------------------------------------------------------------------------
def _is_invalid_captcha(data) -> bool:
    details = (data or {}).get("error-details")
    if isinstance(details, dict) and "captcha" in details:
        return True
    return isinstance(details, str) and "captcha" in details.lower()


def _needs_captcha_again(status, data) -> bool:
    """A paging call that comes back asking for a captcha ("Maximum limit reached…")."""
    if status == 200:
        return False
    text = str((data or {}).get("error-details", "")) + str((data or {}).get("error", ""))
    return "captcha" in text.lower()


# ---------------------------------------------------------------------------
# Organisations
# ---------------------------------------------------------------------------
def _solved_first_page(client: Client, site, context: str):
    """Solve the captcha (AI up to _AI_ATTEMPTS, then manual) and return the first
    organisation-list page, or None if it could not be solved."""
    manual_fallback = core.setting_bool("captcha_manual_fallback", True)
    manual_attempts = core.setting_int("retry_attempts", 3, minimum=1, maximum=10)
    manual_wait = core.setting_int("captcha_manual_wait_s", 180, minimum=10, maximum=900)
    ai_retry_delay = core.setting_int("captcha_ai_retry_delay_s", 5, minimum=0, maximum=60)

    ai_used = 0
    manual_used = 0
    while True:
        core.check_job_cancelled()
        image = client.captcha_image()
        if not image:
            core.log_to_gui("Could not load the Eprocure captcha image.")
            return None

        if ai_used < _AI_ATTEMPTS:
            ai_used += 1
            answer = core.ScraperBackend.solve_captcha_with_ai(image)
            if not answer:
                core.log_to_gui(f"Eprocure captcha auto-solve failed ({ai_used}/{_AI_ATTEMPTS}).")
                if ai_used < _AI_ATTEMPTS and ai_retry_delay:
                    time.sleep(ai_retry_delay)  # let the AI quota recover before the next try
                continue
            source = "AI"
        else:
            if not manual_fallback:
                core.log_to_gui("Eprocure captcha: AI attempts exhausted and manual fallback is off.")
                return None
            manual_used += 1
            if manual_used > manual_attempts:
                core.log_to_gui("Eprocure captcha: manual attempts exhausted.")
                return None
            core.log_to_gui(
                f"Requesting manual Eprocure captcha ({manual_used}/{manual_attempts})…"
            )
            answer = core.request_manual_captcha(image, context=context, timeout=manual_wait)
            if answer is None:
                core.log_to_gui("Eprocure manual captcha timed out.")
                return None
            if not answer:
                core.log_to_gui("Eprocure manual captcha cancelled.")
                return None
            source = "manual"

        status, data = client.org_list(limit=FIRST_PAGE_SIZE, offset=0, count=True, captcha=answer)
        if status == 200 and isinstance(data.get("tenderOrganisationDTO"), list):
            core.log_to_gui(f"Eprocure captcha solved ({source}).")
            return data
        if _is_invalid_captcha(data):
            core.log_to_gui(f"Eprocure captcha ({source}) was rejected; retrying.")
            continue
        core.log_to_gui(f"Eprocure organisation list request failed: {data or status}")
        return None


def _rows_of(data):
    return [r for r in (data.get("tenderOrganisationDTO") or []) if isinstance(r, dict) and r.get("orgName")]


def fetch_organisations(website_id):
    site = _website(website_id)
    if not site:
        core.log_to_gui(f"Website {website_id} not found.")
        return False
    context = f"Eprocure organisations ({site['name']})" if site.get("name") else "Eprocure organisations"
    core.log_to_gui("Fetching organisations from the new Eprocure site…")
    try:
        client = Client(site["host"])
        client.open_session()

        first = _solved_first_page(client, site, context)
        if first is None:
            return False
        total = int(first.get("tendersCount") or 0)
        rows = _rows_of(first)
        core.log_to_gui(f"Eprocure: {total} organisations; reading at {PAGE_SIZE} per page…")

        offset = len(rows)
        while offset < total:
            status, data = client.org_list(limit=PAGE_SIZE, offset=offset, count=False)
            if _needs_captcha_again(status, data):
                core.log_to_gui("Eprocure asked for the captcha again; solving…")
                again = _solved_first_page(client, site, context)
                if again is None:
                    break
                # The re-solve returns a fresh first page; keep paging from where we are.
                status, data = client.org_list(limit=PAGE_SIZE, offset=offset, count=False)
            page = _rows_of(data) if status == 200 else []
            if not page:
                core.log_to_gui(f"Eprocure: no rows at offset {offset} (status {status}); stopping.")
                break
            rows += page
            offset += len(page)
            core.log_to_gui(f"Eprocure: {len(rows)}/{total} organisations…")

        complete = len(rows) >= total and total > 0
        _save(site, rows, complete)
        core.log_to_gui(f"Updated {len(rows)} organizations for {site['name']}.")
        return True
    except core.JobCancelledError:
        raise
    except Exception as exc:
        core.log_to_gui(f"Error fetching Eprocure organisations: {exc}")
        return False


def _save(site, rows, complete):
    now = time.time()
    ensure_tables()
    conn = _connect()
    try:
        seen = []
        for site_order, row in enumerate(rows, start=1):
            name = str(row.get("orgName") or "").strip()
            if not name:
                continue
            seen.append(name)
            count = row.get("orgCount")
            token = str(row.get("actualOrgId") or "")
            existing = conn.execute(
                "SELECT id FROM organizations WHERE website_id=? AND name=?", (site["id"], name)
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE organizations SET tender_count=?, tenders_url=?, is_available=1, last_seen_at=?, "
                    "site_order=? WHERE id=?",
                    (count, site["url"], now, site_order, existing[0]),
                )
            else:
                conn.execute(
                    "INSERT INTO organizations (website_id, name, tender_count, tenders_url, is_available, "
                    "last_seen_at, site_order) VALUES (?, ?, ?, ?, 1, ?, ?)",
                    (site["id"], name, count, site["url"], now, site_order),
                )
            conn.execute(
                "INSERT INTO nggepnic_orgs (website_id, org_name, actual_org_id, fetched_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (website_id, org_name) DO UPDATE SET actual_org_id=excluded.actual_org_id, "
                "fetched_at=excluded.fetched_at",
                (site["id"], name, token, now),
            )
        # Flag organisations that vanished from the site, but only after a complete pass so a
        # partial/failed run never hides them (mirrors archive_missing_tenders_for_org).
        if complete and seen:
            placeholders = ",".join("?" for _ in seen)
            conn.execute(
                f"UPDATE organizations SET is_available=0 WHERE website_id=? AND name NOT IN ({placeholders})",
                (site["id"], *seen),
            )
        conn.commit()
    finally:
        conn.close()
