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

``actualOrgId`` (an opaque token) is kept in ``nggepnic_orgs``; step 2 uses it.

Step 2 = tenders (``fetch_tenders``): for each selected organisation,
``POST /rightmenu/tender-list-by-organisation`` with ``encryptedValue = actualOrgId``. Like a click
in the browser, the first page needs a fresh captcha (same AI-then-manual solver); further pages
do not. Details come from ``POST /home/tender-info-details`` ``{workItemId}`` without a captcha, and
only for new or changed tenders (``nggepnic_tenders`` keeps the work-item id and a listing
signature). ``refresh_details`` re-reads details from the stored work-item ids. Status checks,
results and document downloads are not ported yet.

Persistence reuses the shared ``organizations`` table the way ``scrapers/nprocure.py`` does, so
selections and bookmarks (matched by organisation name) are preserved.
"""

from __future__ import annotations

import datetime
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
EP_TENDER_LIST = "/rightmenu/tender-list-by-organisation"
EP_TENDER_DETAILS = "/home/tender-info-details"

_ORG_PAGE_URL = "https://eprocure.gov.in/nggepnic/#/TendersByOrganisation"
# The SPA's shareable tender link: validates the id, then opens the tender's detail page.
_TENDER_LINK = "https://{host}/nggepnic/#/FrontEndTenderDetailsExternal?tnid={work_item_id}"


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
    return {"id": int(row[0]), "name": str(row[1] or ""), "host": host, "url": url or _ORG_PAGE_URL}


# ---------------------------------------------------------------------------
# Captcha
# ---------------------------------------------------------------------------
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

    ai_used = 0
    manual_used = 0
    while True:
        core.check_job_cancelled()
        if ai_used >= _AI_ATTEMPTS and not manual_fallback:
            core.log_to_gui("Eprocure captcha: AI attempts exhausted and manual fallback is off.")
            return None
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

        status, data = call(answer)
        if accepted(status, data):
            core.log_to_gui(f"Eprocure captcha solved ({source}).")
            return data
        if _is_invalid_captcha(data):
            core.log_to_gui(f"Eprocure captcha ({source}) was rejected; retrying.")
            continue
        core.log_to_gui(f"Eprocure {what} request failed: {data or status}")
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


def tender_link(host, work_item_id):
    if not work_item_id:
        return _ORG_PAGE_URL
    return _TENDER_LINK.format(host=host or DEFAULT_HOST, work_item_id=work_item_id)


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
        tender_link(site["host"], row["work_item_id"]),
        choose("location"),
        choose("tender_category"),
        choose("pre_bid_meeting_date"),
        choose("published_date", row["published"]),
        title if work_description == "N/A" else work_description,
        None,
        details.get("corrigendum_count"),
    )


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
            core.log_to_gui("  Eprocure asked for the captcha again; solving…")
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
            core.log_to_gui(f"  Eprocure: tender list stopped at offset {offset} (status {status}).")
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
        tokens = dict(conn.execute(
            "SELECT org_name, actual_org_id FROM nggepnic_orgs WHERE website_id=?", (site["id"],)
        ).fetchall())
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

        client = Client(site["host"])
        client.open_session()

        db_errors = 0
        fully_listed = {}
        failed_orgs = []
        for position, (org_id, org_name, tender_count) in enumerate(selected):
            token = str(tokens.get(org_name) or "")
            if not token:
                core.log_to_gui(f"No Eprocure id stored for {org_name}; refresh organizations first.")
                failed_orgs.append(org_name)
                continue
            core.log_to_gui(f"Scraping tenders for: {org_name}")
            if tender_count is not None and str(tender_count).strip() == "0":
                rows, complete = [], True
                core.log_to_gui("  The portal lists no tenders for this organisation.")
            else:
                try:
                    raw_rows, complete = _list_org_tenders(
                        client, token, f"Eprocure tenders ({org_name})"
                    )
                except _CaptchaUnavailable:
                    remaining = [name for _id, name, _c in selected[position:]]
                    failed_orgs.extend(remaining)
                    core.log_to_gui(
                        "Eprocure captcha could not be solved; stopping here. Not scraped: "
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
                    core.log_to_gui("  Eprocure session expired; remaining details fill in next run.")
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
            core.log_to_gui("No Eprocure tenders to refresh (fetch tenders first so their portal ids are known).")
            return None
        client = Client(site["host"])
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
                    core.log_to_gui(f"  Eprocure session expired reading {row['tender_id']}.")
                return details

            counts, errors = _save_rows(conn, site, org_name, rows, detail_for, refresh_only=True)
            db_errors += errors
            refreshed += counts["details"]
        core.log_to_gui(f"Refreshed details for {refreshed}/{len(targets)} Eprocure tender(s).")
        return db_errors == 0
    finally:
        conn.close()
