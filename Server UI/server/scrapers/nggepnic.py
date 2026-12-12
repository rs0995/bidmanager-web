"""Scraper for NIC's new single-page tender site ("GePNIC 2X", ``portal_type = "nggepnic"``):
eprocure.gov.in (at ``/nggepnic/``) and, since 2026-12, MahaTenders, ETenders and Rajasthan
(at the site root). The API, captcha and page flow are identical on every host; only the app's
location differs (``spa_base`` reads it from the website URL).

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

``actualOrgId`` (an opaque token) is kept in ``nggepnic_orgs``; step 2 uses it.

Step 2 = tenders (``fetch_tenders``): for each selected organisation,
``POST /rightmenu/tender-list-by-organisation`` with ``encryptedValue = actualOrgId``. Like a click
in the browser, the first page needs a fresh captcha (same AI-then-manual solver); further pages
do not. Details come from ``POST /home/tender-info-details`` ``{workItemId}`` without a captcha, and
only for new or changed tenders (``nggepnic_tenders`` keeps the work-item id and a listing
signature). ``refresh_details`` re-reads details from the stored work-item ids.

Step 3 = documents (``download_tenders`` / ``download_single``): the detail reply lists the files.
Each one is unlocked with ``POST /download/document/validate`` ``{downloadId, docCode, fileName,
packetType, captcha}`` (a fresh captcha per file, same solver) and then fetched with a plain
``GET /download/document`` on the same session. NIT / pre-bid documents go one by one; the work
item documents come as one section zip (``/download/downloadZipDocuments/validate`` then
``GET /download/document/ZipDocuments``), stored as ``<tender id>.zip`` like NIC. Corrigendum
documents are read from ``POST /home/corrigendum-details`` per corrigendum (best effort). Storage,
de-duplication and the tender's download columns reuse ``scrapers/nprocure.py``.
Step 4 = status, results and portal search: ``POST /rightmenu/tender-status-list`` searched by tender
ID (a captcha per search) gives ``tenderStage`` and the tender's id; ``POST
/home/get-tender-summary-list {workItemId}`` (no captcha) lists the opening / evaluation / AOC
documents, fetched like tender documents (one captcha each) into the tender's ``Results`` folder.

Persistence reuses the shared ``organizations`` table the way ``scrapers/nprocure.py`` does, so
selections and bookmarks (matched by organisation name) are preserved.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import re
import time
from urllib.parse import urlencode, urlparse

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
EP_TENDER_LIST = "/rightmenu/tender-list-by-organisation"
EP_TENDER_DETAILS = "/home/tender-info-details"
EP_CORRIGENDUM_DETAILS = "/home/corrigendum-details"
EP_STATUS_LIST = "/rightmenu/tender-status-list"
EP_TENDER_SUMMARY = "/home/get-tender-summary-list"
# Documents: POST the validate call (with a captcha), then GET the file on the same session.
EP_DOC_VALIDATE = "/download/document/validate"
EP_DOC_GET = "/download/document"
EP_ZIP_VALIDATE = "/download/downloadZipDocuments/validate"
EP_ZIP_GET = "/download/document/ZipDocuments"

_ORG_PAGE_URL = "https://eprocure.gov.in/nggepnic/#/TendersByOrganisation"
# The other NIC portals (MahaTenders, ETenders, Rajasthan, ...) serve the same app at the site root.
NIC_SPA_HOSTS = ("mahatenders.gov.in", "etenders.gov.in", "eproc.rajasthan.gov.in")
# The SPA's shareable tender link: validates the id, then opens the tender's detail page.
_TENDER_LINK = "{spa}#/FrontEndTenderDetailsExternal?tnid={work_item_id}"


def spa_base(url, host=None):
    """Where the site's single-page app lives: the part of the website URL before ``#``
    ("https://eprocure.gov.in/nggepnic/", "https://mahatenders.gov.in/")."""
    url = str(url or "").strip()
    host = host or urlparse(url).netloc or DEFAULT_HOST
    if "#" in url:
        base = url.split("#", 1)[0]
    elif host == DEFAULT_HOST:
        base = f"https://{host}/nggepnic/"
    else:
        base = f"https://{host}/"
    return base if base.endswith("/") else base + "/"


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------
class Client:
    """One polite JSON session for a job, with the headers the SPA sends."""

    def __init__(self, base_host: str, spa: str = None, label: str = None):
        self.host = (base_host or DEFAULT_HOST).strip().rstrip("/")
        self.label = label or self.host  # the website's name, for logs and captcha prompts
        self.origin = f"https://{self.host}"
        self.spa = spa or spa_base("", self.host)
        self.api_base = f"{self.origin}/{API_WARNAME}"
        self.session = core._new_scraper_session() or requests.Session()
        self.session.headers.update({
            "Origin": self.origin,
            "Referer": self.spa,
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
        content_type = resp.headers.get("Content-Type", "unknown").split(";", 1)[0]
        if resp.status_code != 200:
            raise RuntimeError(
                f"{self.label} CAPTCHA endpoint returned HTTP {resp.status_code} "
                f"({content_type}); no image was available for automatic or manual solving."
            )
        # Some portal/session errors arrive as HTTP 200 HTML or JSON. Verify the
        # bytes before any solver or manual prompt receives them; MIME alone is
        # insufficient because valid PNGs may be application/octet-stream.
        import io
        from PIL import Image
        try:
            with Image.open(io.BytesIO(resp.content)) as image:
                image.verify()
            with Image.open(io.BytesIO(resp.content)) as image:
                image.load()
        except Exception as exc:
            raise RuntimeError(
                f"{self.label} CAPTCHA endpoint did not return a valid CAPTCHA image "
                f"(HTTP {resp.status_code}, {content_type}, {len(resp.content)} bytes); "
                "automatic and manual solving were not attempted."
            ) from exc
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
        return self._post_json(EP_ORG_LIST, body)

    def tender_list(self, org_token, *, limit, offset, captcha=None):
        """One page of an organisation's tenders. The body is the org-list body with the org's
        ``actualOrgId`` as ``encryptedValue``; the reply is a plain JSON array of tenders.
        Returns (status_code, parsed_json)."""
        body = {
            "limit": str(limit),
            "offset": int(offset),
            "isCountRequest": False,
            "tenderCategoryId": None,
            "productCategoryId": None,
            "tenderExpire": None,
            "encryptedValue": str(org_token or ""),
        }
        if captcha is not None:
            body["captcha"] = captcha
        return self._post_json(EP_TENDER_LIST, body)

    def tender_details(self, work_item_id):
        """A tender's detail page data (no captcha). Returns (status_code, parsed_json)."""
        return self._post_json(EP_TENDER_DETAILS, {"workItemId": str(work_item_id)})

    def status_search(self, tender_id, captcha):
        """Tender Status search by tender ID (the browser's body; captcha on every search).
        Returns (status_code, parsed_json) -> {tendersCount, tenderDetailsDto: [...]}."""
        body = {
            "tenderId": str(tender_id), "tenderRefNo": None, "tenderStatusValue": None, "keyword": None,
            "formOfContractValue": None, "tenderTypeValue": None, "tenderCategoryValue": None,
            "productCategoryValue": None, "secretariatValue": None, "organisationValue": None,
            "departmentValue": None, "divisionValue": None, "subDivisionValue": None, "branchValue": None,
            "blockValue": None, "fromDate": None, "toDate": None,
            "isCountRequest": True, "limit": str(FIRST_PAGE_SIZE), "offset": 0, "captcha": captcha,
        }
        return self._post_json(EP_STATUS_LIST, body)

    def tender_summary(self, work_item_id):
        """The status page's "View" (stages, bids, opening/evaluation/AOC documents); no captcha."""
        return self._post_json(EP_TENDER_SUMMARY, {"workItemId": str(work_item_id)})

    def corrigendum_details(self, arc_id, corrigendum_type):
        """One corrigendum's page data (no captcha). Returns (status_code, parsed_json)."""
        return self._post_json(EP_CORRIGENDUM_DETAILS,
                               {"encryptedValue": str(arc_id), "stringValue": str(corrigendum_type or "")})

    def validate_download(self, *, download_id, doc_code, file_name, captcha, zipped=False):
        """Unlock one file (or a section zip) for this session. Returns (status_code, parsed_json)."""
        body = {
            "downloadId": str(download_id),
            "docCode": str(doc_code),
            "fileName": "" if zipped else str(file_name),
            "packetType": "",
            "captcha": captcha,
        }
        return self._post_json(EP_ZIP_VALIDATE if zipped else EP_DOC_VALIDATE, body)

    def _post_json(self, path, body):
        resp = self.request("POST", path, json=body)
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
        # Per-tender listing state: the portal's internal work-item id (needed to open the detail
        # page and the tender link), and a listing signature so unchanged tenders skip the detail call.
        conn.execute(
            """CREATE TABLE IF NOT EXISTS nggepnic_tenders (
                website_id INTEGER NOT NULL,
                tender_id TEXT NOT NULL,
                work_item_id TEXT,
                org_name TEXT,
                signature TEXT,
                detail_fetched_at REAL,
                PRIMARY KEY (website_id, tender_id)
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
    return {"id": int(row[0]), "name": str(row[1] or ""), "host": host, "url": url or _ORG_PAGE_URL,
            "spa": spa_base(url, host)}


# ---------------------------------------------------------------------------
# Captcha
# ---------------------------------------------------------------------------
_CAPTCHA_ANSWER = re.compile(r"[A-Za-z0-9]+")


def is_valid_captcha_answer(answer) -> bool:
    """Letters and digits only (no spaces, punctuation or other symbols)."""
    return bool(_CAPTCHA_ANSWER.fullmatch(str(answer or "")))


def _is_invalid_captcha(data) -> bool:
    if not isinstance(data, dict):
        return False
    details = data.get("error-details")
    if isinstance(details, dict) and "captcha" in details:
        return True
    return isinstance(details, str) and "captcha" in details.lower()


def _needs_captcha_again(status, data) -> bool:
    """A paging call that comes back asking for a captcha ("Maximum limit reached…")."""
    if status == 200 or not isinstance(data, dict):
        return False
    text = str(data.get("error-details", "")) + str(data.get("error", ""))
    return "captcha" in text.lower()


# ---------------------------------------------------------------------------
# Organisations
# ---------------------------------------------------------------------------
def _solve_with_captcha(client: Client, context: str, call, accepted, what: str):
    """Fetch a captcha, solve it (CAPTCHA AI up to _AI_ATTEMPTS, then manual), pass the answer to
    ``call(answer) -> (status, data)`` and return ``data`` once ``accepted(status, data)``.
    Returns None if it could not be solved or the call failed for another reason."""
    manual_fallback = core.setting_bool("captcha_manual_fallback", True)
    manual_attempts = core.setting_int("retry_attempts", 3, minimum=1, maximum=10)
    manual_wait = core.setting_int("captcha_manual_wait_s", 180, minimum=10, maximum=900)
    ai_retry_delay = core.setting_int("captcha_ai_retry_delay_s", 5, minimum=0, maximum=60)

    auto_attempts = core.ScraperBackend.auto_captcha_attempts(_AI_ATTEMPTS)
    llm_attempts = core.ScraperBackend.local_llm_attempts()
    ocr_attempts = core.ScraperBackend.local_ocr_attempts()
    ai_used = 0
    manual_used = 0
    while True:
        core.check_job_cancelled()
        if ai_used >= auto_attempts and not manual_fallback:
            core.log_to_gui(f"{client.label} captcha: AI attempts exhausted and manual fallback is off.")
            return None
        image = client.captcha_image()
        if not image:
            core.log_to_gui(f"Could not load the {client.label} captcha image.")
            return None

        if ai_used < auto_attempts:
            ai_used += 1
            if ocr_attempts and ai_used == llm_attempts + 1:
                core.log_to_gui(f"{client.label}: starting on-server OCR CAPTCHA attempts.")
            answer = core.ScraperBackend.solve_captcha_with_ai(
                image, attempt=ai_used, llm_attempts=llm_attempts, ocr_attempts=ocr_attempts)
            source = core.ScraperBackend.captcha_attempt_source(ai_used, llm_attempts, ocr_attempts)
            if not answer:
                core.log_to_gui(f"{client.label} captcha auto-solve failed ({ai_used}/{auto_attempts}).")
                if source == "AI" and ai_used < auto_attempts and ai_retry_delay:
                    time.sleep(ai_retry_delay)  # let the AI quota recover before the next try
                continue
        else:
            if not manual_fallback:
                core.log_to_gui(f"{client.label} captcha: AI attempts exhausted and manual fallback is off.")
                return None
            manual_used += 1
            if manual_used > manual_attempts:
                core.log_to_gui(f"{client.label} captcha: manual attempts exhausted.")
                return None
            core.log_to_gui(
                f"Requesting manual {client.label} captcha ({manual_used}/{manual_attempts})…"
            )
            answer = core.request_manual_captcha(image, context=context, timeout=manual_wait)
            if answer is None:
                core.log_to_gui(f"{client.label} manual captcha timed out.")
                return None
            if not answer:
                core.log_to_gui(f"{client.label} manual captcha cancelled.")
                return None
            source = "manual"

        answer = str(answer).strip()
        if not is_valid_captcha_answer(answer):
            # The portal's captchas are letters and digits only; never submit anything else.
            core.log_to_gui(f"{client.label} captcha answer from {source} rejected before submitting: "
                            "only letters and digits are allowed.")
            continue
        status, data = call(answer)
        if accepted(status, data):
            core.log_to_gui(f"{client.label} captcha solved ({source}).")
            return data
        if _is_invalid_captcha(data):
            core.log_to_gui(f"{client.label} captcha ({source}) was rejected; retrying.")
            continue
        core.log_to_gui(f"{client.label} {what} request failed: {data or status}")
        return None


def _solved_first_page(client: Client, site, context: str):
    """Solve the captcha and return the first organisation-list page, or None."""
    return _solve_with_captcha(
        client,
        context,
        lambda answer: client.org_list(limit=FIRST_PAGE_SIZE, offset=0, count=True, captcha=answer),
        lambda status, data: status == 200 and isinstance(data, dict)
        and isinstance(data.get("tenderOrganisationDTO"), list),
        "organisation list",
    )


def _rows_of(data):
    return [r for r in (data.get("tenderOrganisationDTO") or []) if isinstance(r, dict) and r.get("orgName")]


def fetch_organisations(website_id):
    site = _website(website_id)
    if not site:
        core.log_to_gui(f"Website {website_id} not found.")
        return False
    context = f"{site['name']} organisations"
    core.log_to_gui(f"Fetching organisations from the new NIC site ({site['name']})…")
    try:
        client = Client(site["host"], site["spa"], site["name"])
        client.open_session()

        first = _solved_first_page(client, site, context)
        if first is None:
            return False
        total = int(first.get("tendersCount") or 0)
        rows = _rows_of(first)
        core.log_to_gui(f"{site['name']}: {total} organisations; reading at {PAGE_SIZE} per page…")

        offset = len(rows)
        while offset < total:
            status, data = client.org_list(limit=PAGE_SIZE, offset=offset, count=False)
            if _needs_captcha_again(status, data):
                core.log_to_gui(f"{site['name']} asked for the captcha again; solving…")
                again = _solved_first_page(client, site, context)
                if again is None:
                    break
                # The re-solve returns a fresh first page; keep paging from where we are.
                status, data = client.org_list(limit=PAGE_SIZE, offset=offset, count=False)
            page = _rows_of(data) if status == 200 else []
            if not page:
                core.log_to_gui(f"{site['name']}: no rows at offset {offset} (status {status}); stopping.")
                break
            rows += page
            offset += len(page)
            core.log_to_gui(f"{site['name']}: {len(rows)}/{total} organisations…")

        complete = len(rows) >= total and total > 0
        _save(site, rows, complete)
        core.log_to_gui(f"Updated {len(rows)} organizations for {site['name']}.")
        return True
    except core.JobCancelledError:
        raise
    except Exception as exc:
        core.log_to_gui(f"Error fetching {site['name']} organisations: {exc}")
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


# ---------------------------------------------------------------------------
# Tenders (step 2)
# ---------------------------------------------------------------------------
# Tender list: ``POST /rightmenu/tender-list-by-organisation`` with the organisation's
# ``actualOrgId`` as ``encryptedValue``. Like a click on an organisation in the browser, the
# first page needs a fresh captcha; further pages do not. Each row is
#   {id, tenderId, tenderRefNo, tenderTitle, publishDate, closingDate, openingDate, orgChain}
# where ``id`` is the portal's internal work-item id. Details: ``POST /home/tender-info-details``
# with ``{workItemId: id}`` (no captcha) returns ``tenderDetails`` plus ``tenderOtherInfo`` whose
# sections are read below (keys from the SPA's TenderInfoDetails page).

_DETAIL_COLUMNS = (
    "title", "tender_value", "emd", "closing_date", "opening_date", "location",
    "tender_category", "pre_bid_meeting_date", "published_date", "work_description",
)

_DATE_FORMATS = (
    "%d-%b-%Y %I:%M %p",
    "%d-%b-%Y %H:%M",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
)


def _clean(value):
    return " ".join(str(value if value is not None else "").replace("\xa0", " ").split()).strip()


def _value(value):
    """A displayable value, or 'N/A' for the portal's empty markers."""
    text = _clean(value)
    if not text or text.upper() in {"N/A", "NA", "-", "--", "NULL", "NONE"}:
        return "N/A"
    return text


def normalize_date(raw):
    """Any of the portal's date shapes -> '08-Dec-2026 06:00 PM' (the NIC listing format)."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 10**11:
        # epoch milliseconds -> India time
        stamp = datetime.datetime.fromtimestamp(raw / 1000.0, tz=_IST)
        return stamp.strftime("%d-%b-%Y %I:%M %p")
    text = _value(raw)
    if text == "N/A":
        return text
    text = text.replace("Z", "")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.datetime.strptime(text, fmt).strftime("%d-%b-%Y %I:%M %p")
        except ValueError:
            continue
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(text, fmt).strftime("%d-%b-%Y")
        except ValueError:
            continue
    return text


_IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def format_amount(raw):
    """'4301691.00' / 4301691 -> '43,01,691'; empty -> 'N/A' (same output as nProcure/NIC)."""
    if _value(raw) == "N/A":
        return "N/A"
    from scrapers.nprocure import format_amount as _fmt
    return _fmt(str(raw))


def listing_row(raw):
    """One tender-list row -> a plain dict, or None when it carries no tender id."""
    if not isinstance(raw, dict):
        return None
    tender_id = _clean(raw.get("tenderId"))
    if not tender_id:
        return None
    return {
        "tender_id": tender_id,
        "work_item_id": _clean(raw.get("id")),
        "ref_no": _clean(raw.get("tenderRefNo")),
        "title": _value(raw.get("tenderTitle")),
        "published": normalize_date(raw.get("publishDate")),
        "closing": normalize_date(raw.get("closingDate")),
        "opening": normalize_date(raw.get("openingDate")),
    }


def listing_signature(row):
    return "|".join((row["title"], row["ref_no"], row["published"], row["closing"], row["opening"]))


def _count_of(section):
    """Entries in a corrigendum section, which is a list or an object wrapping one."""
    if isinstance(section, list):
        return len(section)
    if isinstance(section, dict):
        for value in section.values():
            if isinstance(value, list):
                return len(value)
        return 0
    return None


def detail_fields(data):
    """``/home/tender-info-details`` reply -> the tenders-table detail columns (+ corrigenda)."""
    data = data if isinstance(data, dict) else {}
    head = data.get("tenderDetails") or {}
    other = data.get("tenderOtherInfo") or {}
    basic = other.get("tenderBasicDetails") or {}
    work = other.get("tenderWorkItemDetails") or {}
    emd = other.get("emdfeeDetails") or {}
    dates = other.get("tenderCriticalDates") or {}
    # The page shows the value only when showTenderValue is set ("NA" otherwise).
    tender_value = work.get("tenderValue") if work.get("showTenderValue") else None
    return {
        "title": _value(work.get("tenderTitle") or head.get("tenderTitle")),
        "work_description": _value(work.get("workDescription")),
        "tender_value": format_amount(tender_value),
        "emd": format_amount(emd.get("emdAmount")),
        "location": _value(work.get("location")),
        "tender_category": _value(basic.get("tenderCategory")),
        "pre_bid_meeting_date": normalize_date(work.get("preBidMeetingDate")),
        "published_date": normalize_date(dates.get("publishDate")),
        "closing_date": normalize_date(dates.get("bidSubEndDate")),
        "opening_date": normalize_date(dates.get("bidOpeningDate")),
        "corrigendum_count": _count_of(other.get("tenderCorrigendums")),
    }


def tender_link(site, work_item_id):
    """The SPA's shareable tender link. ``site`` is a _website() dict (or a bare host)."""
    if isinstance(site, dict):
        spa, page = site.get("spa") or spa_base(site.get("url"), site.get("host")), site.get("url")
    else:
        spa, page = spa_base("", site or DEFAULT_HOST), None
    if not work_item_id:
        return page or spa + "#/TendersByOrganisation"
    return _TENDER_LINK.format(spa=spa, work_item_id=work_item_id)


def _build_tuple(site, org_name, row, details, existing):
    """upsert_tender_row tuple. Dates come from the listing (as on NIC); everything else from
    the detail page, falling back to what is already stored."""
    previous = existing or {}
    details = details or {}

    def choose(column, listing_value=None):
        for candidate in (listing_value, details.get(column), previous.get(column)):
            if candidate and candidate != "N/A":
                return candidate
        return "N/A"

    title = choose("title", row["title"])
    work_description = choose("work_description")
    return (
        site["id"],
        org_name,
        row["tender_id"],
        title,
        choose("tender_value"),
        choose("emd"),
        choose("closing_date", row["closing"]),
        choose("opening_date", row["opening"]),
        tender_link(site, row["work_item_id"]),
        choose("location"),
        choose("tender_category"),
        choose("pre_bid_meeting_date"),
        choose("published_date", row["published"]),
        title if work_description == "N/A" else work_description,
        None,
        details.get("corrigendum_count"),
    )


def _org_tokens(conn, website_id):
    return dict(conn.execute(
        "SELECT org_name, actual_org_id FROM nggepnic_orgs WHERE website_id=?", (website_id,)
    ).fetchall())


def _selected_orgs(conn, website_id, org_ids):
    ids = []
    for value in org_ids or []:
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    if ids:
        placeholders = ",".join("?" for _ in ids)
        return conn.execute(
            f"SELECT id, name, tender_count FROM organizations WHERE website_id=? AND id IN ({placeholders})",
            (website_id, *ids),
        ).fetchall()
    return conn.execute(
        "SELECT id, name, tender_count FROM organizations WHERE website_id=? AND is_selected=1",
        (website_id,),
    ).fetchall()


class _CaptchaUnavailable(Exception):
    """No captcha answer could be had (AI and manual both gave up)."""


def _list_org_tenders(client, org_token, context):
    """All tender rows of one organisation -> (rows, complete).

    The first page carries a fresh captcha; paging continues until a short or empty page.
    ``complete`` is False when paging stopped on an error, so stale-archiving is skipped."""
    accepted = lambda status, data: status == 200 and isinstance(data, list)  # noqa: E731
    first = _solve_with_captcha(
        client,
        context,
        lambda answer: client.tender_list(org_token, limit=FIRST_PAGE_SIZE, offset=0, captcha=answer),
        accepted,
        "tender list",
    )
    if first is None:
        raise _CaptchaUnavailable()
    rows = list(first)
    if len(first) < FIRST_PAGE_SIZE:
        return rows, True
    offset = len(first)
    while True:
        status, data = client.tender_list(org_token, limit=PAGE_SIZE, offset=offset)
        if _needs_captcha_again(status, data):
            core.log_to_gui(f"  {client.label} asked for the captcha again; solving…")
            data = _solve_with_captcha(
                client,
                context,
                lambda answer: client.tender_list(org_token, limit=PAGE_SIZE, offset=offset, captcha=answer),
                accepted,
                "tender list",
            )
            if data is None:
                return rows, False
            status = 200
        if status != 200 or not isinstance(data, list):
            core.log_to_gui(f"  {client.label}: tender list stopped at offset {offset} (status {status}).")
            return rows, False
        rows += data
        offset += len(data)
        if len(data) < PAGE_SIZE:
            return rows, True


def _save_isolated(conn, fn):
    try:
        conn.execute("SAVEPOINT nggepnic_row")
    except Exception:
        return True, fn()
    try:
        result = fn()
    except Exception as exc:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT nggepnic_row")
            conn.execute("RELEASE SAVEPOINT nggepnic_row")
        except Exception:
            conn.rollback()
        return False, exc
    conn.execute("RELEASE SAVEPOINT nggepnic_row")
    return True, result


def _existing_details(conn, website_id, org_name):
    existing = {}
    for record in conn.execute(
        "SELECT tender_id, " + ", ".join(_DETAIL_COLUMNS) + " FROM tenders WHERE website_id=? AND org_chain=?",
        (website_id, org_name),
    ).fetchall():
        existing[str(record[0])] = dict(zip(_DETAIL_COLUMNS, [str(v or "") for v in record[1:]]))
    return existing


def _read_details(client, work_item_id):
    """(details or None, session_expired)."""
    if not work_item_id:
        return None, False
    status, data = client.tender_details(work_item_id)
    if status == 401:
        return None, True
    if status != 200 or not isinstance(data, dict) or not data.get("tenderOtherInfo"):
        return None, False
    return detail_fields(data), False


def _save_rows(conn, site, org_name, rows, detail_for, refresh_only=False):
    """Upsert one org's rows. ``detail_for(row) -> details or None``. Returns (counts, db_errors).
    ``refresh_only`` (a detail refresh, not a listing) leaves the listing signature alone."""
    existing = _existing_details(conn, site["id"], org_name)
    counts = {"inserted": 0, "updated": 0, "unchanged": 0, "details": 0}
    db_errors = 0
    for row in rows:
        details = detail_for(row)
        if details is not None:
            counts["details"] += 1
        core.log_to_gui(f"  > {row['tender_id']}")
        tender_tuple = _build_tuple(site, org_name, row, details, existing.get(row["tender_id"]))

        def _write(tender_tuple=tender_tuple, row=row, details=details):
            outcome = core.ScraperBackend.upsert_tender_row(conn, tender_tuple)
            if row["ref_no"]:
                conn.execute(
                    "UPDATE tenders SET tender_ref_no=? WHERE website_id=? AND normalized_tender_id=?",
                    (row["ref_no"], site["id"], core.ScraperBackend.canonical_tender_id(row["tender_id"])),
                )
            fetched_at = time.time() if details is not None else None
            if refresh_only:
                if fetched_at is not None:
                    conn.execute(
                        "UPDATE nggepnic_tenders SET detail_fetched_at=? WHERE website_id=? AND tender_id=?",
                        (fetched_at, site["id"], row["tender_id"]),
                    )
                return outcome
            conn.execute(
                "INSERT INTO nggepnic_tenders (website_id, tender_id, work_item_id, org_name, signature, "
                "detail_fetched_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (website_id, tender_id) DO UPDATE SET work_item_id=excluded.work_item_id, "
                "org_name=excluded.org_name, "
                "signature=CASE WHEN excluded.detail_fetched_at IS NULL THEN nggepnic_tenders.signature "
                "ELSE excluded.signature END, "
                "detail_fetched_at=COALESCE(excluded.detail_fetched_at, nggepnic_tenders.detail_fetched_at)",
                (site["id"], row["tender_id"], row["work_item_id"], org_name, listing_signature(row), fetched_at),
            )
            return outcome

        ok, outcome = _save_isolated(conn, _write)
        if ok:
            counts[outcome if outcome in counts else "unchanged"] += 1
        else:
            db_errors += 1
            core.log_to_gui(f"Upsert failed for tender '{row['tender_id']}': {outcome}")
    conn.commit()
    return counts, db_errors


def fetch_tenders(website_id, org_ids=None, force_detail_ids=None):
    site = _website(website_id)
    if not site:
        core.log_to_gui(f"Website {website_id} not found.")
        return False
    ensure_tables()
    conn = _connect()
    try:
        selected = _selected_orgs(conn, site["id"], org_ids)
        if not selected:
            core.log_to_gui("No organizations selected. Please select organizations first.")
            return None
        tokens = _org_tokens(conn, site["id"])
        missing = [name for _id, name, _c in selected if not tokens.get(name)]
        if missing:
            # First run after a site moved to this app (or a new organisation): the portal ids come
            # from the organisation list, so read it once (one captcha) instead of failing.
            core.log_to_gui(f"{site['name']}: no portal id yet for {len(missing)} organisation(s); "
                            "fetching the organisation list first…")
            conn.commit()
            if fetch_organisations(site["id"]):
                tokens = _org_tokens(conn, site["id"])
                selected = _selected_orgs(conn, site["id"], org_ids) or selected
        state = {
            str(r[0]): (str(r[1] or ""), r[2])
            for r in conn.execute(
                "SELECT tender_id, signature, detail_fetched_at FROM nggepnic_tenders WHERE website_id=?",
                (site["id"],),
            ).fetchall()
        }
        force_detail_ids = {str(x) for x in (force_detail_ids or [])}
        budget = [core.setting_int("nggepnic_detail_max_per_run", 400, minimum=1, maximum=100000)]
        session_expired = [False]

        client = Client(site["host"], site["spa"], site["name"])
        client.open_session()

        db_errors = 0
        fully_listed = {}
        failed_orgs = []
        for position, (org_id, org_name, tender_count) in enumerate(selected):
            token = str(tokens.get(org_name) or "")
            if not token:
                core.log_to_gui(f"{org_name} is not on {site['name']}'s organisation list (renamed or no "
                                "longer listed); reselect it after Fetch Organisations.")
                failed_orgs.append(org_name)
                continue
            core.log_to_gui(f"Scraping tenders for: {org_name}")
            if tender_count is not None and str(tender_count).strip() == "0":
                rows, complete = [], True
                core.log_to_gui("  The portal lists no tenders for this organisation.")
            else:
                try:
                    raw_rows, complete = _list_org_tenders(
                        client, token, f"{site['name']} tenders ({org_name})"
                    )
                except _CaptchaUnavailable:
                    remaining = [name for _id, name, _c in selected[position:]]
                    failed_orgs.extend(remaining)
                    core.log_to_gui(
                        f"{site['name']} captcha could not be solved; stopping here. Not scraped: "
                        + ", ".join(remaining)
                    )
                    break
                except core.JobCancelledError:
                    raise
                except Exception as exc:
                    core.log_to_gui(f"Error listing tenders for {org_name}: {exc}")
                    failed_orgs.append(org_name)
                    continue
                unique = {}
                for raw in raw_rows:
                    row = listing_row(raw)
                    if row:
                        unique.setdefault(row["tender_id"], row)
                rows = list(unique.values())

            def detail_for(row):
                stored_sig, fetched_at = state.get(row["tender_id"], ("", None))
                needs = (
                    not fetched_at or stored_sig != listing_signature(row)
                    or row["tender_id"] in force_detail_ids
                )
                if not needs or budget[0] <= 0 or session_expired[0]:
                    return None
                budget[0] -= 1
                try:
                    details, expired = _read_details(client, row["work_item_id"])
                except core.JobCancelledError:
                    raise
                except Exception as exc:
                    core.log_to_gui(f"  Detail fetch failed for {row['tender_id']}: {exc}")
                    return None
                if expired:
                    session_expired[0] = True
                    core.log_to_gui(f"  {site['name']} session expired; remaining details fill in next run.")
                return details

            counts, errors = _save_rows(conn, site, org_name, rows, detail_for)
            db_errors += errors
            core.log_to_gui(
                f"  {org_name}: {len(rows)} listed, inserted={counts['inserted']}, updated={counts['updated']}, "
                f"unchanged={counts['unchanged']}, detail pages={counts['details']}"
            )
            if budget[0] <= 0:
                core.log_to_gui("  Detail-page budget for this run is used up; remaining tenders fill in next run.")
            if complete:
                fully_listed[org_name] = {row["tender_id"] for row in rows}
            else:
                core.log_to_gui(f"  Listing for {org_name} came back incomplete; stale-archive skipped.")
                failed_orgs.append(org_name)
            org_row = conn.execute(
                "SELECT COALESCE(scrape_enabled,0), COALESCE(scrape_interval_minutes,0) FROM organizations WHERE id=?",
                (org_id,),
            ).fetchone()
            if org_row and int(org_row[0]) == 1 and int(org_row[1]) > 0:
                now = time.time()
                conn.execute(
                    "UPDATE organizations SET next_scrape_at=?, last_scraped_at=? WHERE id=?",
                    (now + int(org_row[1]) * 60, now, org_id),
                )
                conn.commit()

        ok, removed = _save_isolated(conn, lambda: core.ScraperBackend.dedupe_tenders_for_website(conn, site["id"]))
        archived = 0
        for org_name, seen_ids in fully_listed.items():
            archived += core.ScraperBackend.archive_missing_tenders_for_org(conn, site["id"], org_name, seen_ids)
            conn.execute(
                "UPDATE organizations SET last_scraped_at=? WHERE website_id=? AND name=?",
                (time.time(), site["id"], org_name),
            )
        conn.commit()
        if ok and removed:
            core.log_to_gui(f"Post-scrape dedupe removed {removed} duplicate rows.")
        if archived:
            core.log_to_gui(f"Auto-archived {archived} stale tenders no longer present in latest scrape.")
        if failed_orgs:
            core.log_to_gui(f"Skipped stale-archive for failed org scrape(s): {', '.join(sorted(set(failed_orgs)))}")
        if db_errors:
            core.log_to_gui(
                f"Tender fetching finished with {db_errors} database error(s) — some tenders "
                "may not have been saved. Check the connection and re-run."
            )
            return False
        if not fully_listed and failed_orgs:
            core.log_to_gui("Tender fetching failed: no organisation could be listed.")
            return False
        core.log_to_gui("Tender fetching complete.")
        return True
    finally:
        conn.close()


def refresh_details(website_id, target_db_ids):
    """Re-read the detail pages of specific tenders. Uses the stored work-item id, so it needs
    no captcha and no listing."""
    site = _website(website_id)
    if not site:
        core.log_to_gui(f"Website {website_id} not found.")
        return False
    ensure_tables()
    ids = []
    for value in target_db_ids or []:
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    conn = _connect()
    try:
        sql = (
            "SELECT t.id, t.tender_id, t.org_chain, t.title, t.closing_date, t.opening_date, t.published_date, "
            "t.tender_ref_no, g.work_item_id FROM tenders t JOIN nggepnic_tenders g "
            "ON g.website_id=t.website_id AND g.tender_id=t.tender_id WHERE t.website_id=?"
        )
        params = [site["id"]]
        if ids:
            sql += " AND t.id IN (" + ",".join("?" for _ in ids) + ")"
            params += ids
        else:
            sql += " AND COALESCE(t.is_archived,0)=0"
        targets = conn.execute(sql, params).fetchall()
        if not targets:
            core.log_to_gui(f"No {site['name']} tenders to refresh (fetch tenders first so their portal ids are known).")
            return None
        client = Client(site["host"], site["spa"], site["name"])
        client.open_session()
        by_org = {}
        for record in targets:
            by_org.setdefault(str(record[2] or ""), []).append(record)
        db_errors = 0
        refreshed = 0
        for org_name, records in by_org.items():
            rows = [{
                "tender_id": str(r[1]),
                "work_item_id": str(r[8] or ""),
                "ref_no": str(r[7] or ""),
                "title": _value(r[3]),
                "closing": _value(r[4]),
                "opening": _value(r[5]),
                "published": _value(r[6]),
            } for r in records]

            def detail_for(row):
                details, expired = _read_details(client, row["work_item_id"])
                if expired:
                    core.log_to_gui(f"  {site['name']} session expired reading {row['tender_id']}.")
                return details

            counts, errors = _save_rows(conn, site, org_name, rows, detail_for, refresh_only=True)
            db_errors += errors
            refreshed += counts["details"]
        core.log_to_gui(f"Refreshed details for {refreshed}/{len(targets)} {site['name']} tender(s).")
        return db_errors == 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Documents (step 3)
# ---------------------------------------------------------------------------
def _nprocure():
    from scrapers import nprocure  # shared storage / ledger / result helpers
    return nprocure


def download_file_name(document_name):
    """The SPA's file name rule: cut everything after the extension ("a.pdf (12 KB)" -> "a.pdf").
    None when the name has no extension (the browser refuses those too)."""
    name = str(document_name or "").strip()
    match = re.search(r"\.([A-Za-z0-9]+)\s*(?:\(|$)", name)
    if not match:
        return None
    ext = match.group(1)
    return name.split("." + ext)[0] + "." + ext


def _doc_list(section):
    if isinstance(section, list):
        return [d for d in section if isinstance(d, dict)]
    if isinstance(section, dict):
        for value in section.values():
            if isinstance(value, list):
                return [d for d in value if isinstance(d, dict)]
    return []


def _corrigendum_entries(other):
    """``tenderCorrigendums`` -> [(workItemArcId, corrigendumType, title)]."""
    out = []
    for item in _doc_list((other or {}).get("tenderCorrigendums")):
        arc = item.get("workItemArcId") or item.get("corrId") or item.get("id")
        if arc:
            out.append((str(arc), str(item.get("corrigendumType") or ""), str(item.get("corrigendumTitle") or "")))
    return out


def _walk_corrigendum_docs(node, fallback_id, found):
    """Every dict carrying a ``docCode`` and a file name, wherever the corrigendum type puts it."""
    if isinstance(node, list):
        for item in node:
            _walk_corrigendum_docs(item, fallback_id, found)
        return
    if not isinstance(node, dict):
        return
    code = node.get("docCode")
    name = node.get("fileName") or node.get("documentName") or node.get("fileHash")
    if code and name:
        download_id = node.get("id") or node.get("workItemArcId") or node.get("corrId") or fallback_id
        found.append({"download_id": str(download_id), "doc_code": str(code), "name": str(name)})
    for value in node.values():
        if isinstance(value, (list, dict)):
            _walk_corrigendum_docs(value, fallback_id, found)


def _source_url(client, path, **params):
    """A stable per-file fingerprint for the ledger (changes when the portal's file changes)."""
    return f"{client.api_base}{path}?{urlencode(sorted(params.items()))}"


class _Fetcher:
    """Adapts Client to nprocure._download_file's ``request(method, absolute_url)``, and refuses a
    JSON reply (the portal answers an unlocked-file GET with JSON when the unlock was lost)."""

    def __init__(self, client, get_path):
        self.client = client
        self.get_path = get_path

    def request(self, method, _url, **kwargs):
        kwargs.pop("timeout", None)
        response = self.client.request(method, self.get_path, retry=False, **kwargs)
        if response.status_code >= 400:
            raise ValueError(f"portal answered HTTP {response.status_code}")
        ctype = str((getattr(response, "headers", None) or {}).get("Content-Type", "")).lower()
        if "json" in ctype or "text/html" in ctype:
            raise ValueError("portal sent a page instead of the file (the unlock did not hold)")
        return response


def _unlock(client, context, *, download_id, doc_code, file_name, zipped):
    """True once the file is unlocked; False if the portal refused it. Raises _CaptchaUnavailable
    when no captcha answer was accepted (the run stops instead of asking again for every file)."""
    portal_refused = []

    def call(answer):
        status, data = client.validate_download(download_id=download_id, doc_code=doc_code,
                                                file_name=file_name, captcha=answer, zipped=zipped)
        if not accepted(status, data) and not _is_invalid_captcha(data):
            portal_refused.append(data or status)
        return status, data

    def accepted(status, data):
        if status != 200:
            return False
        if isinstance(data, dict) and (data.get("error-details") or str(data.get("status-code", "200")) not in ("200", "")):
            return False
        return True

    result = _solve_with_captcha(client, context, call, accepted, "document unlock")
    if result is not None:
        return True
    if portal_refused:
        return False
    raise _CaptchaUnavailable(context)


def _fetch_document(client, tender_id, save_dir, *, download_id, doc_code, file_name, file_type, zipped=False,
                    fingerprint=None):
    """Unlock + fetch one file unless it is already stored. Returns (present, newly_downloaded)."""
    np = _nprocure()
    get_path = EP_ZIP_GET if zipped else EP_DOC_GET
    url = _source_url(client, get_path, downloadId=download_id, docCode=fingerprint or doc_code)
    file_path = os.path.join(save_dir, np._safe_file_name(file_name))
    if core.ScraperBackend.should_skip_file(tender_id, os.path.basename(file_path), file_path,
                                            source_url=url, file_type=file_type):
        return True, False
    context = f"{client.label} download {tender_id}: {os.path.basename(file_path)}"
    if not _unlock(client, context, download_id=download_id, doc_code=doc_code, file_name=file_name, zipped=zipped):
        core.log_to_gui(f"    Could not unlock {os.path.basename(file_path)} (captcha or portal refusal).")
        return False, False
    if np._download_file(_Fetcher(client, get_path), url, file_path, tender_id, file_type):
        label = "Corrigendum" if file_type == "corrigendum" else ("Zip file" if zipped else "Document")
        core.log_to_gui(f"    Downloaded {label}: {os.path.basename(file_path)}")
        return True, True
    return False, False


def _work_item_id(conn, website_id, tender_id):
    row = conn.execute(
        "SELECT work_item_id FROM nggepnic_tenders WHERE website_id=? AND tender_id=?",
        (int(website_id), str(tender_id)),
    ).fetchone()
    return str(row[0] or "") if row else ""


def _download_one(client, site, db_id, tender_id, existing_folder, work_item_id):
    np = _nprocure()
    save_dir = np._save_dir(tender_id, existing_folder)
    core.log_to_gui(f"Processing: {tender_id}...")
    try:
        if not work_item_id:
            raise ValueError("portal id unknown; fetch this organisation's tenders first")
        status, data = client.tender_details(work_item_id)
        if status != 200 or not isinstance(data, dict) or not data.get("tenderOtherInfo"):
            raise ValueError(f"could not read the tender's documents (HTTP {status})")
        head = data.get("tenderDetails") or {}
        other = data.get("tenderOtherInfo") or {}
        download_id = str(head.get("id") or work_item_id)
        safe_id = re.sub(r'[\\/*?:"<>|]', "", str(tender_id))

        wanted = 0
        present = 0
        any_new = False

        def take(result):
            nonlocal wanted, present, any_new
            wanted += 1
            present += 1 if result[0] else 0
            any_new = any_new or result[1]

        # NIT and pre-bid documents: one by one.
        for section in ("nitDocuments", "preBidMeetingDocuments"):
            for doc in _doc_list(other.get(section)):
                name = download_file_name(doc.get("documentName"))
                if not name or not doc.get("docCode"):
                    continue
                take(_fetch_document(client, tender_id, save_dir, download_id=download_id,
                                     doc_code=doc["docCode"], file_name=name, file_type="document"))
        # Work item documents: one section zip (one captcha), like NIC's "<tender id>.zip".
        work_docs = _doc_list(other.get("workItemDocuments")) or _doc_list(other.get("ndaDocuments"))
        work_docs = [d for d in work_docs if d.get("docCode")]
        if work_docs:
            codes = ",".join(sorted(str(d["docCode"]) for d in work_docs))
            take(_fetch_document(client, tender_id, save_dir, download_id=download_id,
                                 doc_code=work_docs[0]["docCode"], file_name=f"{safe_id}.zip",
                                 file_type="document", zipped=True,
                                 fingerprint=hashlib.sha1(codes.encode()).hexdigest()[:16]))
        # Corrigendum documents (best effort: the reply shape varies by corrigendum type).
        corrigenda = _corrigendum_entries(other)
        for arc_id, corr_type, _title in corrigenda:
            c_status, c_data = client.corrigendum_details(arc_id, corr_type)
            if c_status != 200 or not isinstance(c_data, (dict, list)):
                core.log_to_gui(f"    Could not read corrigendum {arc_id} (HTTP {c_status}).")
                wanted += 1
                continue
            docs = []
            _walk_corrigendum_docs(c_data, arc_id, docs)
            seen = set()
            for doc in docs:
                name = download_file_name(doc["name"])
                key = (doc["download_id"], doc["doc_code"])
                if not name or key in seen:
                    continue
                seen.add(key)
                take(_fetch_document(client, tender_id, save_dir, download_id=doc["download_id"],
                                     doc_code=doc["doc_code"], file_name=name, file_type="corrigendum"))

        if not wanted:
            core.log_to_gui(f"  No documents listed on the portal for {tender_id}.")
        complete = bool(wanted) and present == wanted
        corrigendum_count = _count_of(other.get("tenderCorrigendums"))
        np._record_result(db_id, tender_id, save_dir, complete, any_new, corrigendum_count)
        return complete
    except core.JobCancelledError:
        raise
    except _CaptchaUnavailable:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE tenders SET download_status='partial', last_update_checked_at=?, "
                "last_download_error='Portal captcha not solved' WHERE id=?",
                (time.time(), int(db_id)),
            )
            conn.commit()
        finally:
            conn.close()
        raise
    except Exception as exc:
        core.log_to_gui(f"Error downloading {tender_id}: {exc}")
        conn = _connect()
        try:
            conn.execute(
                "UPDATE tenders SET download_status='failed', last_update_checked_at=?, last_download_error=? "
                "WHERE id=?",
                (time.time(), str(exc), int(db_id)),
            )
            conn.commit()
        finally:
            conn.close()
        return False
    finally:
        _nprocure().storage_runtime.cleanup_scratch_folder(save_dir)


def download_tenders(website_id, target_db_ids=None, forced_mode=None, include_all=False):
    """Same target rules as nProcure / NIC. Every mode lists the portal's files and fetches what is
    not stored yet ('redownload' re-fetches all). Each file needs its own captcha."""
    np = _nprocure()
    np.storage_runtime.require_durable_cloud_storage()
    core.ScraperBackend.ensure_download_tables()
    ensure_tables()
    site = _website(website_id)
    if not site:
        core.log_to_gui(f"Website {website_id} not found.")
        return False
    ids = []
    for value in target_db_ids or []:
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    where = "t.website_id=? AND COALESCE(t.is_archived,0)=0"
    params = [site["id"]]
    if ids:
        where += f" AND t.id IN ({','.join('?' for _ in ids)})"
        params.extend(ids)
    elif not include_all:
        where += " AND COALESCE(t.is_downloaded,0)=1"
    conn = _connect()
    try:
        targets = conn.execute(
            "SELECT t.id, t.tender_id, t.folder_path, g.work_item_id FROM tenders t "
            "LEFT JOIN nggepnic_tenders g ON g.website_id=t.website_id AND g.tender_id=t.tender_id "
            f"WHERE {where}", tuple(params),
        ).fetchall()
    finally:
        conn.close()
    if not targets:
        core.log_to_gui("No tenders marked for download.")
        return False
    core.log_to_gui(f"Starting download for {len(targets)} tenders...")
    client = Client(site["host"], site["spa"], site["name"])
    client.open_session()
    failed = 0
    for index, (db_id, tender_id, folder_path, work_item_id) in enumerate(targets):
        try:
            if not _download_one(client, site, db_id, str(tender_id), folder_path, str(work_item_id or "")):
                failed += 1
        except _CaptchaUnavailable:
            left = len(targets) - index
            core.log_to_gui(f"{site['name']} captcha could not be solved; stopping. {left} tender(s) left for the next run.")
            failed += left
            break
    core.log_to_gui(f"Download process finished ({len(targets) - failed}/{len(targets)} complete).")
    return True


def download_single(tender_db_id, mode):
    try:
        target_id = int(tender_db_id)
    except (TypeError, ValueError):
        core.log_to_gui("Download: invalid tender selection.")
        return False
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT website_id, COALESCE(is_archived,0) FROM tenders WHERE id=?", (target_id,)
        ).fetchone()
    finally:
        conn.close()
    if not row:
        core.log_to_gui("Download: selected tender not found.")
        return False
    if int(row[1] or 0) != 0:
        core.log_to_gui("Download: selected tender is archived; only active tenders are allowed.")
        return False
    forced = str(mode or "").strip().lower() == "redownload"
    if forced:
        core.log_to_gui(f"Re-download requested for tender #{target_id}: existing stored files will be fetched again.")
    core._job_runtime.force_redownload = forced
    try:
        result = download_tenders(row[0], target_db_ids=[target_id])
    finally:
        core._job_runtime.force_redownload = False
    return result is not False


# ---------------------------------------------------------------------------
# Status, results and portal search (step 4)
# ---------------------------------------------------------------------------
_RESULT_STAGES = {stage.lower() for stage in ("Financial Bid Opening", "Financial Evaluation", "AOC", "Concluded")}

# Summary sections and the (file name, doc code) field pairs the status page offers for download.
_SUMMARY_DOCS = {
    "technicalOpeningSummary": (("summaryDoc", "docCode"), ("boqFileName", "boqDocCode"),
                                ("qcbsFileName", "qcbsDocCode")),
    "technicalEvalSummary": (("technicalUploadedFileName", "docCode"),
                             ("marketRateDocumentName", "marketRateDocCode")),
    "financialOpeningSummary": (("summaryDoc", "docCode"), ("boqFileName", "boqDocCode"),
                                ("qcbsFileName", "qcbsDocCode")),
    "financialEvalSummary": (("financeUploadedFileName", "docCode"),),
    "aocDetails": (("fileName", "docCode"),),
    "auctionConcludeDocuments": (("fileName", "docCode"),),
}


def is_result_stage(stage):
    return str(stage or "").strip().lower() in _RESULT_STAGES


def summary_documents(summary):
    """``get-tender-summary-list`` reply -> (download id, [(file name, doc code)])."""
    summary = summary if isinstance(summary, dict) else {}
    head = summary.get("tenderDetailListDTO") or {}
    download_id = str(head.get("id") or "") if isinstance(head, dict) else ""
    other = summary.get("tenderSummaryOtherDetails") or {}
    docs = []
    seen = set()
    for section, pairs in _SUMMARY_DOCS.items():
        entries = other.get(section)
        entries = entries if isinstance(entries, list) else [entries]
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for name_key, code_key in pairs:
                name = download_file_name(entry.get(name_key))
                code = entry.get(code_key)
                if name and code and (name, str(code)) not in seen:
                    seen.add((name, str(code)))
                    docs.append((name, str(code)))
    return download_id, docs


def _status_row(client, tender_id, context):
    """Search one tender ID. Returns the matching status row (dict) or None when the portal has no
    such tender. Raises _CaptchaUnavailable when no captcha answer was accepted."""
    portal_failed = []

    def accepted(status, data):
        return status == 200 and isinstance(data, dict) and isinstance(data.get("tenderDetailsDto", []), list)

    def call(answer):
        status, data = client.status_search(tender_id, answer)
        if not accepted(status, data) and not _is_invalid_captcha(data):
            portal_failed.append(data or status)
        return status, data

    data = _solve_with_captcha(client, context, call, accepted, "tender status")
    if data is None:
        if portal_failed:
            raise ValueError(f"status search failed: {portal_failed[-1]}")
        raise _CaptchaUnavailable(context)
    rows = [r for r in (data.get("tenderDetailsDto") or []) if isinstance(r, dict)]
    want = core.ScraperBackend.canonical_tender_id(tender_id)
    for row in rows:
        if core.ScraperBackend.canonical_tender_id(row.get("tenderId")) == want:
            return row
    return None


def _save_status(conn, db_id, stage):
    old = conn.execute("SELECT status FROM tenders WHERE id=?", (int(db_id),)).fetchone()
    conn.execute("UPDATE tenders SET status=?, last_status_checked_at=? WHERE id=?",
                 (stage, time.time(), int(db_id)))
    core.ScraperBackend._record_field_change_if_different(conn, int(db_id), "status", old[0] if old else None, stage)
    conn.commit()


def _remember_work_item(conn, website_id, tender_id, work_item_id, org_name=""):
    if not work_item_id:
        return
    conn.execute(
        "INSERT INTO nggepnic_tenders (website_id, tender_id, work_item_id, org_name) VALUES (?,?,?,?) "
        "ON CONFLICT(website_id, tender_id) DO UPDATE SET work_item_id=excluded.work_item_id",
        (int(website_id), str(tender_id), str(work_item_id), str(org_name or "")),
    )
    conn.commit()


def _download_results(client, db_id, tender_id, folder_path, work_item_id):
    """Fetch the status page's result documents into <tender>/Results. Returns True if any is new."""
    np = _nprocure()
    status, summary = client.tender_summary(work_item_id)
    if status != 200 or not isinstance(summary, dict):
        core.log_to_gui(f"  Could not open the status details of {tender_id} (HTTP {status}).")
        return False
    download_id, docs = summary_documents(summary)
    if not docs:
        core.log_to_gui(f"  No result document available yet for {tender_id}.")
        return False
    base_dir = np._save_dir(tender_id, folder_path)
    results_dir = os.path.join(base_dir, "Results")
    os.makedirs(results_dir, exist_ok=True)
    any_new = False
    try:
        for name, code in docs:
            _present, new = _fetch_document(client, tender_id, results_dir, download_id=download_id or work_item_id,
                                            doc_code=code, file_name=name, file_type="result")
            any_new = any_new or new
        if any_new:
            storage = np.storage_runtime.active_document_storage()
            durable = storage.folder_reference(base_dir, str(tender_id),
                                               core.ScraperBackend.get_setting("storage_prefix", "tenders/"))
            now_iso = datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z"
            conn = _connect()
            try:
                conn.execute("UPDATE tenders SET folder_path=?, last_downloaded_at=? WHERE id=?",
                             (durable, now_iso, int(db_id)))
                conn.commit()
            finally:
                conn.close()
            core.log_to_gui(f"Downloaded status document(s) for {tender_id} into 'Results'.")
    finally:
        np.storage_runtime.cleanup_scratch_folder(base_dir)
    return any_new


def _check_one(client, site, db_id, tender_id, folder_path, *, context, results):
    """Status (+ result documents when ``results`` and the stage has them) for one stored tender.
    Returns (stage or None, results_downloaded)."""
    row = _status_row(client, tender_id, context)
    if not row or not row.get("tenderStage"):
        core.log_to_gui(f"No Tender Stage found for {tender_id}")
        return None, False
    stage = str(row["tenderStage"]).strip()
    conn = _connect()
    try:
        _save_status(conn, db_id, stage)
        _remember_work_item(conn, site["id"], tender_id, row.get("id"))
    finally:
        conn.close()
    core.log_to_gui(f"Updated status for {tender_id}: {stage}")
    if not results:
        return stage, False
    if not is_result_stage(stage):
        core.log_to_gui(f"  Status '{stage}' not eligible for result docs yet.")
        return stage, False
    return stage, _download_results(client, db_id, tender_id, folder_path, str(row.get("id") or ""))


def _status_targets(website_id, where_extra):
    conn = _connect()
    try:
        return conn.execute(
            "SELECT id, tender_id, folder_path FROM tenders WHERE website_id=? "
            "AND TRIM(COALESCE(tender_id,''))<>'' " + where_extra, (int(website_id),),
        ).fetchall()
    finally:
        conn.close()


def _run_status_batch(site, targets, *, results, context_prefix):
    ensure_tables()
    client = Client(site["host"], site["spa"], site["name"])
    client.open_session()
    updated = 0
    for index, (db_id, tender_id, folder_path) in enumerate(targets):
        tender_id = str(tender_id).strip()
        core.log_to_gui(f"Checking: {tender_id}")
        try:
            stage, _got = _check_one(client, site, db_id, tender_id, folder_path,
                                     context=f"{context_prefix} {tender_id}", results=results)
            if stage:
                updated += 1
        except core.JobCancelledError:
            raise
        except _CaptchaUnavailable:
            core.log_to_gui(f"{site['name']} captcha could not be solved; stopping. "
                            f"{len(targets) - index} tender(s) left for the next run.")
            break
        except Exception as exc:
            core.log_to_gui(f"Error checking {tender_id}: {exc}")
    return updated


def check_status(website_id, archived_only=False):
    """Same targets as the NIC status check: selected (downloaded) tenders, active or archived."""
    site = _website(website_id)
    if not site:
        return 0
    if archived_only:
        targets = _status_targets(site["id"], "AND COALESCE(is_archived,0)=1 AND COALESCE(is_downloaded,0)=1")
    else:
        conn = _connect()
        try:
            conn.execute("UPDATE tenders SET status='' WHERE website_id=? AND COALESCE(is_archived,0)=0 "
                         "AND COALESCE(is_downloaded,0)=0", (site["id"],))
            conn.commit()
        finally:
            conn.close()
        targets = _status_targets(site["id"], "AND COALESCE(is_archived,0)=0 AND COALESCE(is_downloaded,0)=1")
    if not targets:
        core.log_to_gui("No selected archived tenders to check status." if archived_only
                        else "No selected tenders to check status.")
        return 0
    core.log_to_gui(f"Checking status for {len(targets)} {'selected archived' if archived_only else 'selected'} tenders...")
    updated = _run_status_batch(site, targets, results=False, context_prefix="Status")
    core.log_to_gui("Status check complete.")
    return updated


def download_results(website_id):
    """Status + result documents for every selected (downloaded) tender."""
    site = _website(website_id)
    if not site:
        core.log_to_gui(f"Website {website_id} not found.")
        return None
    _nprocure().storage_runtime.require_durable_cloud_storage()
    core.ScraperBackend.ensure_download_tables()
    targets = _status_targets(site["id"], "AND is_downloaded=1")
    if not targets:
        core.log_to_gui("No tenders marked for download/result check.")
        return None
    core.log_to_gui(f"Starting result file checks for {len(targets)} tenders...")
    _run_status_batch(site, targets, results=True, context_prefix="Result Check")
    core.log_to_gui("Result file check complete.")
    return None


def fetch_status_single(tender_db_id, client_source=False):
    """One tender's status, then its result documents when the stage has them. Like NIC, a client
    request counts as done once the status is saved even if no result document exists yet."""
    try:
        target_id = int(tender_db_id)
    except (TypeError, ValueError):
        core.log_to_gui("Fetch status: invalid tender selection.")
        return False
    conn = _connect()
    try:
        row = conn.execute("SELECT website_id, tender_id, folder_path FROM tenders WHERE id=?",
                           (target_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        core.log_to_gui("Fetch status: selected tender not found.")
        return False
    site = _website(row[0])
    tender_id = str(row[1] or "").strip()
    if not site or not tender_id:
        core.log_to_gui("Fetch status: selected tender has no tender ID.")
        return False
    _nprocure().storage_runtime.require_durable_cloud_storage()
    core.ScraperBackend.ensure_download_tables()
    ensure_tables()
    client = Client(site["host"], site["spa"], site["name"])
    client.open_session()
    core.log_to_gui(f"Checking status: {tender_id}")
    try:
        stage, got = _check_one(client, site, target_id, tender_id, row[2],
                                context=f"Status {tender_id}", results=True)
    except _CaptchaUnavailable:
        core.log_to_gui(f"  CAPTCHA failed for {tender_id}.")
        return False
    except core.JobCancelledError:
        raise
    except Exception as exc:
        core.log_to_gui(f"Fetch status error for {tender_id}: {exc}")
        return False
    if not stage:
        return False
    return bool(got or client_source)


def portal_search(website_id, tender_id, client_source=False):
    """Search a tender ID on the portal's Tender Status page and save what it finds, exactly like the
    NIC portal search (``_apply_portal_search_result``); result documents when the stage has them."""
    site = _website(website_id)
    if not site:
        raise core.PortalActionUnsupported("Choose a portal to search.")
    _nprocure().storage_runtime.require_durable_cloud_storage()
    core.ScraperBackend.ensure_download_tables()
    ensure_tables()
    client = Client(site["host"], site["spa"], site["name"])
    client.open_session()
    core.log_to_gui(f"Portal search: {tender_id}")
    try:
        row = _status_row(client, tender_id, f"Portal search {tender_id}")
    except _CaptchaUnavailable:
        core.log_to_gui(f"  CAPTCHA failed for {tender_id}.")
        return False
    except Exception as exc:
        core.log_to_gui(f"Portal search error for {tender_id}: {exc}")
        return False
    if not row or not row.get("tenderStage"):
        core.log_to_gui(f"Portal search: {tender_id} not found on this portal.")
        return {"found": False, "tender_id": tender_id, "website_id": site["id"]}
    stage = str(row["tenderStage"]).strip()
    org_name = str(row.get("orgChain") or "").split("||")[0].strip()
    fields = {
        "Tender Title": _value(row.get("tenderTitle")),
        "Organisation Chain": org_name,
        "Tender Ref No": _value(row.get("tenderRefNo")),
        "Tender Stage": stage,
    }
    fields = {k: ("" if v == "N/A" else v) for k, v in fields.items()}
    tender_db_id, created, is_archived = core.ScraperBackend._apply_portal_search_result(
        site["id"], tender_id, stage, fields, tender_link(site, row.get("id")),
    )
    conn = _connect()
    try:
        _remember_work_item(conn, site["id"], str(tender_id).strip(), row.get("id"), org_name)
    finally:
        conn.close()
    core.log_to_gui(
        f"Portal search: {tender_id} -> '{stage}', "
        f"{'added to' if created else 'updated in'} {'archive' if is_archived else 'current'} (#{tender_db_id})."
    )
    result_files = False
    if is_result_stage(stage) and row.get("id"):
        conn = _connect()
        try:
            folder = conn.execute("SELECT folder_path FROM tenders WHERE id=?", (tender_db_id,)).fetchone()
        finally:
            conn.close()
        try:
            result_files = _download_results(client, tender_db_id, str(tender_id).strip(),
                                             folder[0] if folder else "", str(row["id"]))
        except _CaptchaUnavailable:
            core.log_to_gui("  Result documents skipped: the captcha could not be solved.")
    return {
        "found": True, "tender_id": tender_id, "website_id": site["id"],
        "tender_db_id": tender_db_id, "created": created, "is_archived": is_archived,
        "stage": stage, "fields": fields, "result_files": bool(result_files),
    }
