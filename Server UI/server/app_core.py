import sqlite3
import os
import sys
import shutil
import socket
import subprocess
import platform
import datetime
import threading
import queue
import time
import json
import re
import io
import csv
import zipfile
import hashlib
import textwrap
import tempfile
import importlib
import base64
import random
import urllib.request
import urllib.error
from urllib.parse import urlparse, urljoin, parse_qs, parse_qsl, urlencode, urlunparse

import db_compat
import org_access
import storage_runtime

db_compat.patch_sqlite3(sqlite3)

# --- External Libraries for Scraper (lazy-loaded for faster app startup) ---
requests = None
BeautifulSoup = None
Image = None
genai = None
webdriver = None
FirefoxService = None
FirefoxOptions = None
FirefoxWebDriver = None
ChromeService = None
ChromeOptions = None
ChromeWebDriver = None
By = None
WebDriverWait = None
Select = None
EC = None
TimeoutException = None
WebDriverException = None
StaleElementReferenceException = None
NoSuchElementException = None
GeckoDriverManager = None
SCRAPER_AVAILABLE = False
SCRAPER_IMPORT_ERROR = ""
SCRAPER_IMPORT_TRACEBACK = ""
_SCRAPER_IMPORT_ATTEMPTED = False

# --- CONFIGURATION ---
# Distinct from the main app's "BidManager" so this standalone admin-console copy
# gets its own %LOCALAPPDATA% folder when packaged/frozen, instead of colliding
# with the main app's data.
APP_NAME = "BidManagerControl"
DEFAULT_EXE_NAME = "BidManager.exe"
UPDATE_MANIFEST_FILE = "build_version.json"

try:
    from app_version import APP_VERSION, BUILD_UTC
except Exception:
    APP_VERSION = "dev"
    BUILD_UTC = ""

# --- Optional PDF support (PyMuPDF) ---
fitz = None
PDF_SUPPORT = False
try:
    import fitz as _fitz  # PyMuPDF

    fitz = _fitz
    PDF_SUPPORT = True
except Exception:
    fitz = None
    PDF_SUPPORT = False

def _local_data_root():
    # Per-user data folder for the packaged desktop app: %LOCALAPPDATA% on
    # Windows, ~/Library/Application Support on macOS.
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    return os.getenv("LOCALAPPDATA") or os.path.expanduser("~")

def _get_app_base_dir():
    if getattr(sys, "frozen", False):
        return os.path.join(_local_data_root(), APP_NAME)
    return os.path.dirname(os.path.abspath(__file__))

def _safe_getcwd():
    try:
        return os.getcwd()
    except Exception:
        return _get_app_base_dir()

def _resolve_path(raw, fallback=""):
    txt = str(raw or "").strip()
    if not txt:
        txt = str(fallback or "").strip()
    if not txt:
        return _get_app_base_dir()
    if os.path.isabs(txt):
        return os.path.normpath(txt)
    return os.path.normpath(os.path.join(_get_app_base_dir(), txt))

APP_CONFIG_DIR = _get_app_base_dir()
APP_PATHS_FILE = os.path.join(APP_CONFIG_DIR, "app_paths.json")
USER_SETTINGS_FILE = os.path.join(APP_CONFIG_DIR, "user_settings.json")
LEGACY_LOCALAPPDATA_DIR = os.path.join(_local_data_root(), APP_NAME)
LEGACY_LOCALAPPDATA_USER_SETTINGS_FILE = os.path.join(LEGACY_LOCALAPPDATA_DIR, "user_settings.json")
DB_FILE = "tender_manager.db"
ROOT_FOLDER = "My_Tender_Projects"
BASE_DOWNLOAD_DIRECTORY = "Tender_Downloads"
TEMPLATE_LIBRARY_FOLDER = "Checklist_Templates"
GOOGLE_API_KEY = str(os.getenv("GOOGLE_API_KEY", "") or "").strip()

_USER_AGENTS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
)


def setting_bool(key, default=False):
    fallback = "true" if default else "false"
    value = ScraperBackend.get_setting(key, fallback)
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def setting_int(key, default, minimum=None, maximum=None):
    try:
        value = int(ScraperBackend.get_setting(key, str(default)))
    except Exception:
        value = int(default)
    if minimum is not None:
        value = max(int(minimum), value)
    if maximum is not None:
        value = min(int(maximum), value)
    return value


def configured_headless():
    override = str(os.getenv("BIDMANAGER_HEADLESS", "") or "").strip().lower()
    if override:
        return override in {"1", "true", "yes", "on"}
    return setting_bool("headless", True)


def configured_proxy_url():
    pool = str(ScraperBackend.get_setting("proxy_pool", "none") or "none").strip().lower()
    if pool in {"", "none", "off", "disabled"}:
        return ""
    urls = [item.strip() for item in os.getenv("BIDMANAGER_PROXY_URLS", "").split(",") if item.strip()]
    return random.choice(urls) if urls else ""


def new_firefox_options():
    options = FirefoxOptions()
    if configured_headless():
        options.add_argument("-headless")
    if setting_bool("rotate_user_agent", True):
        options.set_preference("general.useragent.override", random.choice(_USER_AGENTS))
    proxy_url = configured_proxy_url()
    if proxy_url:
        parsed = urlparse(proxy_url)
        if parsed.hostname:
            options.set_preference("network.proxy.type", 1)
            options.set_preference("network.proxy.http", parsed.hostname)
            options.set_preference("network.proxy.http_port", parsed.port or 80)
            options.set_preference("network.proxy.ssl", parsed.hostname)
            options.set_preference("network.proxy.ssl_port", parsed.port or 443)
    return options


def configured_browser():
    browser = str(os.getenv("BIDMANAGER_BROWSER", "") or ScraperBackend.get_setting("browser", "firefox") or "firefox").strip().lower()
    if browser in {"chrome", "chromium"}:
        return "chromium"
    return "firefox"


def new_chromium_options():
    options = ChromeOptions()
    if configured_headless():
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1365,900")
    binary = str(os.getenv("BIDMANAGER_CHROME_BINARY", "") or "").strip()
    if not binary:
        for candidate in (shutil.which("chromium"), shutil.which("chromium-browser"), "/usr/bin/chromium"):
            if candidate and os.path.exists(candidate):
                binary = candidate
                break
    if binary:
        options.binary_location = binary
    if setting_bool("rotate_user_agent", True):
        options.add_argument(f"--user-agent={random.choice(_USER_AGENTS)}")
    proxy_url = configured_proxy_url()
    if proxy_url:
        options.add_argument(f"--proxy-server={proxy_url}")
    return options


# Keep in sync with the geckodriver version pre-warmed in Dockerfile so the
# container never falls back to an unpinned "latest" lookup at runtime.
GECKODRIVER_VERSION = "v0.37.1"


def new_browser_driver(register=True):
    # register=False keeps the driver OUT of _job_runtime.resources, so
    # clear_job_runtime() at the end of a job won't quit it — used for the
    # persistent download session that must survive across download jobs.
    _finalize = register_job_driver if register else _apply_driver_timeout_only
    if configured_browser() == "chromium":
        options = new_chromium_options()
        # Use the system chromedriver when present (the OCI container ships a
        # version-matched /usr/bin/chromedriver); otherwise let Selenium Manager
        # resolve one, as on a dev machine.
        driver_path = (
            os.getenv("BIDMANAGER_CHROMEDRIVER", "").strip()
            or shutil.which("chromedriver")
            or "/usr/bin/chromedriver"
        )
        service = ChromeService(executable_path=driver_path) if os.path.exists(driver_path) else ChromeService()
        return _finalize(ChromeWebDriver(service=service, options=options))
    options = new_firefox_options()
    service = FirefoxService(GeckoDriverManager(version=GECKODRIVER_VERSION).install())
    return _finalize(FirefoxWebDriver(service=service, options=options))


_socket_timeout_applied = False


def _apply_browser_command_timeout():
    # Selenium's remote connection has no read timeout by default (it falls back to
    # socket.getdefaulttimeout(), which is None/blocking). Without this, a wedged
    # marionette/geckodriver channel hangs the WebDriver call forever instead of
    # raising, so nothing downstream (logging, cancellation, error handling) ever runs.
    global _socket_timeout_applied
    if _socket_timeout_applied:
        return
    timeout_s = setting_int("browser_command_timeout_s", 75, minimum=15, maximum=300)
    socket.setdefaulttimeout(timeout_s)
    _socket_timeout_applied = True


def create_browser_driver(attempts=2, register=True):
    _apply_browser_command_timeout()
    last_error = None
    for attempt in range(1, max(1, int(attempts)) + 1):
        try:
            return new_browser_driver(register=register)
        except Exception as e:
            last_error = e
            if attempt < attempts:
                log_to_gui(f"Browser failed to start ({e}); retrying...")
                time.sleep(3)
    raise RuntimeError(f"Could not start the browser after {attempts} attempts: {last_error}")


def _new_scraper_session():
    if requests is None:
        return None
    s = requests.Session()
    user_agent = random.choice(_USER_AGENTS) if setting_bool("rotate_user_agent", True) else _USER_AGENTS[0]
    s.headers.update({
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "DNT": "1",
    })
    proxy_url = configured_proxy_url()
    if proxy_url:
        s.proxies.update({"http": proxy_url, "https": proxy_url})
    return s


def ensure_scraper_dependencies():
    global requests, BeautifulSoup, Image, genai
    global webdriver, FirefoxService, FirefoxOptions, FirefoxWebDriver, By, WebDriverWait, Select, EC
    global ChromeService, ChromeOptions, ChromeWebDriver
    global TimeoutException, WebDriverException, StaleElementReferenceException, NoSuchElementException
    global GeckoDriverManager, SCRAPER_AVAILABLE, SCRAPER_IMPORT_ERROR, SCRAPER_IMPORT_TRACEBACK, _SCRAPER_IMPORT_ATTEMPTED
    if SCRAPER_AVAILABLE:
        return True
    if _SCRAPER_IMPORT_ATTEMPTED and not SCRAPER_AVAILABLE:
        return False
    _SCRAPER_IMPORT_ATTEMPTED = True
    try:
        _requests = importlib.import_module("requests")
        _BeautifulSoup = getattr(importlib.import_module("bs4"), "BeautifulSoup")
        _Image = importlib.import_module("PIL.Image")
        _genai = importlib.import_module("google.generativeai")
        _webdriver = importlib.import_module("selenium.webdriver")
        _FirefoxService = getattr(importlib.import_module("selenium.webdriver.firefox.service"), "Service")
        _FirefoxOptions = getattr(importlib.import_module("selenium.webdriver.firefox.options"), "Options")
        from selenium.webdriver.firefox.webdriver import WebDriver as _FirefoxWebDriver
        _ChromeService = getattr(importlib.import_module("selenium.webdriver.chrome.service"), "Service")
        _ChromeOptions = getattr(importlib.import_module("selenium.webdriver.chrome.options"), "Options")
        from selenium.webdriver.chrome.webdriver import WebDriver as _ChromeWebDriver
        _By = getattr(importlib.import_module("selenium.webdriver.common.by"), "By")
        _ui_mod = importlib.import_module("selenium.webdriver.support.ui")
        _WebDriverWait = getattr(_ui_mod, "WebDriverWait")
        _Select = getattr(_ui_mod, "Select")
        _EC = importlib.import_module("selenium.webdriver.support.expected_conditions")
        _exc_mod = importlib.import_module("selenium.common.exceptions")
        _TimeoutException = getattr(_exc_mod, "TimeoutException")
        _WebDriverException = getattr(_exc_mod, "WebDriverException")
        _StaleElementReferenceException = getattr(_exc_mod, "StaleElementReferenceException")
        _NoSuchElementException = getattr(_exc_mod, "NoSuchElementException")
        _GeckoDriverManager = getattr(importlib.import_module("webdriver_manager.firefox"), "GeckoDriverManager")
    except Exception as e:
        import traceback as _traceback
        SCRAPER_IMPORT_ERROR = f"{e.__class__.__name__}: {e}"
        SCRAPER_IMPORT_TRACEBACK = _traceback.format_exc()
        SCRAPER_AVAILABLE = False
        print(f"Scraper dependencies missing: {SCRAPER_IMPORT_ERROR}")
        print(SCRAPER_IMPORT_TRACEBACK)
        return False
    requests = _requests
    BeautifulSoup = _BeautifulSoup
    Image = _Image
    genai = _genai
    webdriver = _webdriver
    FirefoxService = _FirefoxService
    FirefoxOptions = _FirefoxOptions
    FirefoxWebDriver = _FirefoxWebDriver
    ChromeService = _ChromeService
    ChromeOptions = _ChromeOptions
    ChromeWebDriver = _ChromeWebDriver
    By = _By
    WebDriverWait = _WebDriverWait
    Select = _Select
    EC = _EC
    TimeoutException = _TimeoutException
    WebDriverException = _WebDriverException
    StaleElementReferenceException = _StaleElementReferenceException
    NoSuchElementException = _NoSuchElementException
    GeckoDriverManager = _GeckoDriverManager
    SCRAPER_AVAILABLE = True
    SCRAPER_IMPORT_ERROR = ""
    SCRAPER_IMPORT_TRACEBACK = ""
    return True


def scraper_dependency_message():
    """User-facing reason a scraper job cannot run, including the real import error."""
    detail = SCRAPER_IMPORT_ERROR or "unknown import error"
    return f"Scraper dependencies unavailable: {detail}"

def _normalize_db_file(raw):
    txt = str(raw or "").strip()
    if not txt:
        return _resolve_path("tender_manager.db")
    if not txt.lower().endswith(".db"):
        return _resolve_path(os.path.join(txt, "tender_manager.db"))
    return _resolve_path(txt)

def load_app_paths_config():
    if storage_runtime.is_cloud_runtime():
        return storage_runtime.cloud_runtime_paths()
    defaults = {
        "db_file": _normalize_db_file(DB_FILE),
        "root_folder": _resolve_path(ROOT_FOLDER),
        "download_folder": _resolve_path(BASE_DOWNLOAD_DIRECTORY),
        "template_folder": _resolve_path(TEMPLATE_LIBRARY_FOLDER),
    }
    if not os.path.exists(APP_PATHS_FILE):
        return defaults
    try:
        with open(APP_PATHS_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return {
            "db_file": _normalize_db_file(raw.get("db_file", defaults["db_file"])),
            "root_folder": _resolve_path(raw.get("root_folder", defaults["root_folder"])),
            "download_folder": _resolve_path(raw.get("download_folder", defaults["download_folder"])),
            "template_folder": _resolve_path(raw.get("template_folder", defaults["template_folder"])),
        }
    except Exception:
        return defaults

def save_app_paths_config(db_file, root_folder, download_folder, template_folder=None):
    if storage_runtime.is_cloud_runtime():
        raise RuntimeError("Filesystem paths are runtime-managed in staging and production.")
    payload = {
        "db_file": _normalize_db_file(db_file),
        "root_folder": _resolve_path(root_folder),
        "download_folder": _resolve_path(download_folder),
        "template_folder": _resolve_path(template_folder or TEMPLATE_LIBRARY_FOLDER),
    }
    os.makedirs(APP_CONFIG_DIR, exist_ok=True)
    with open(APP_PATHS_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

def _load_user_settings():
    candidates = [USER_SETTINGS_FILE, LEGACY_LOCALAPPDATA_USER_SETTINGS_FILE]
    for cand in candidates:
        if not os.path.exists(cand):
            continue
        try:
            with open(cand, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                return raw
        except Exception:
            continue
    return {}

def _save_user_settings(settings):
    os.makedirs(APP_CONFIG_DIR, exist_ok=True)
    tmp_file = USER_SETTINGS_FILE + ".tmp"
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
    os.replace(tmp_file, USER_SETTINGS_FILE)

_user_settings_lock = threading.Lock()
_user_settings_cache = _load_user_settings()

def get_user_setting(key, default=None):
    with _user_settings_lock:
        return _user_settings_cache.get(key, default)

def set_user_setting(key, value):
    with _user_settings_lock:
        _user_settings_cache[key] = value
        try:
            _save_user_settings(_user_settings_cache)
        except Exception:
            pass


def _version_tuple(raw):
    parts = re.findall(r"\d+", str(raw or ""))
    return tuple(int(p) for p in parts) if parts else (0,)


def is_newer_version(candidate, current=None):
    return _version_tuple(candidate) > _version_tuple(current or APP_VERSION)


def get_local_update_info(update_dir):
    folder = str(update_dir or "").strip()
    if not folder:
        return {"ok": False, "message": "Update folder is not configured."}
    if not os.path.isdir(folder):
        return {"ok": False, "message": f"Update folder not found: {folder}"}

    manifest_path = os.path.join(folder, UPDATE_MANIFEST_FILE)
    if not os.path.exists(manifest_path):
        return {
            "ok": False,
            "message": f"Missing {UPDATE_MANIFEST_FILE} in update folder.",
        }

    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f) or {}
    except Exception as e:
        return {"ok": False, "message": f"Invalid update manifest: {e}"}

    version = str(manifest.get("version", "") or "").strip()
    exe_name = str(manifest.get("exe_name", DEFAULT_EXE_NAME) or DEFAULT_EXE_NAME).strip() or DEFAULT_EXE_NAME
    exe_path = os.path.join(folder, exe_name)
    if not version:
        return {"ok": False, "message": "Update manifest does not contain a version."}
    if not os.path.exists(exe_path):
        return {"ok": False, "message": f"Update EXE not found: {exe_path}"}

    newer = is_newer_version(version, APP_VERSION)
    return {
        "ok": True,
        "source": "local",
        "newer": newer,
        "current_version": APP_VERSION,
        "available_version": version,
        "exe_path": exe_path,
        "manifest_path": manifest_path,
        "built_at_utc": str(manifest.get("built_at_utc", "") or "").strip(),
        "notes": str(manifest.get("notes", "") or "").strip(),
    }


def get_remote_update_info(manifest_url):
    url = str(manifest_url or "").strip()
    if not url:
        return {"ok": False, "message": "Update manifest URL is not configured."}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BidManager-Updater/1.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        manifest = json.loads(raw) or {}
    except urllib.error.HTTPError as e:
        return {"ok": False, "message": f"Manifest request failed: HTTP {e.code}"}
    except urllib.error.URLError as e:
        return {"ok": False, "message": f"Manifest request failed: {e}"}
    except Exception as e:
        return {"ok": False, "message": f"Invalid remote manifest: {e}"}

    version = str(manifest.get("version", "") or "").strip()
    exe_url = str(manifest.get("exe_url", "") or "").strip()
    installer_url = str(manifest.get("installer_url", "") or "").strip()
    if not version:
        return {"ok": False, "message": "Remote update manifest does not contain a version."}
    if not exe_url and not installer_url:
        return {"ok": False, "message": "Remote update manifest missing exe_url/installer_url."}

    newer = is_newer_version(version, APP_VERSION)
    return {
        "ok": True,
        "source": "remote",
        "newer": newer,
        "current_version": APP_VERSION,
        "available_version": version,
        "exe_url": exe_url,
        "installer_url": installer_url,
        "manifest_url": url,
        "built_at_utc": str(manifest.get("built_at_utc", "") or "").strip(),
        "notes": str(manifest.get("notes", "") or "").strip(),
    }


def get_update_info(update_dir=None, manifest_url=None):
    remote_url = str(manifest_url or "").strip()
    if remote_url:
        info = get_remote_update_info(remote_url)
        if info.get("ok"):
            return info
        local_info = get_local_update_info(update_dir)
        if local_info.get("ok"):
            local_info["message"] = f"Remote update check failed, using local folder. ({info.get('message', '')})"
            return local_info
        return info
    return get_local_update_info(update_dir)


def download_remote_update_binary(binary_url, suffix=".exe"):
    url = str(binary_url or "").strip()
    if not url:
        return {"ok": False, "message": "Update URL is empty."}
    try:
        tmp_dir = tempfile.mkdtemp(prefix="bidmanager_remote_update_")
        out_path = os.path.join(tmp_dir, f"update{suffix}")
        req = urllib.request.Request(url, headers={"User-Agent": "BidManager-Updater/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp, open(out_path, "wb") as out:
            shutil.copyfileobj(resp, out)
        return {"ok": True, "path": out_path}
    except urllib.error.HTTPError as e:
        return {"ok": False, "message": f"Download failed: HTTP {e.code}"}
    except urllib.error.URLError as e:
        return {"ok": False, "message": f"Download failed: {e}"}
    except Exception as e:
        return {"ok": False, "message": f"Download failed: {e}"}


def _write_self_updater_script(source_exe, target_exe):
    updater_dir = tempfile.mkdtemp(prefix="bidmanager_updater_")
    script_path = os.path.join(updater_dir, "update_and_restart.cmd")
    script = "\n".join([
        "@echo off",
        "setlocal",
        f'set "SRC={source_exe}"',
        f'set "DST={target_exe}"',
        ":retry_copy",
        'copy /Y "%SRC%" "%DST%" >nul',
        "if errorlevel 1 (",
        "  timeout /t 1 /nobreak >nul",
        "  goto retry_copy",
        ")",
        'start "" "%DST%" --updated',
        'del "%~f0"',
    ])
    with open(script_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(script)
    return script_path


def launch_self_update(update_exe_path):
    if not getattr(sys, "frozen", False):
        return False, "Self-update is available only in packaged EXE mode."
    current_exe = os.path.abspath(sys.executable)
    source_exe = os.path.abspath(str(update_exe_path or "").strip())
    if not os.path.exists(source_exe):
        return False, f"Update EXE not found: {source_exe}"
    try:
        script_path = _write_self_updater_script(source_exe, current_exe)
        flags = 0
        if platform.system().lower().startswith("win"):
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(["cmd", "/c", script_path], creationflags=flags)
        return True, "Updater started. Closing app..."
    except Exception as e:
        return False, f"Failed to launch updater: {e}"


def launch_installer_update(installer_path):
    source_installer = os.path.abspath(str(installer_path or "").strip())
    if not os.path.exists(source_installer):
        return False, f"Installer not found: {source_installer}"
    try:
        flags = 0
        if platform.system().lower().startswith("win"):
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen([source_installer], creationflags=flags)
        return True, "Installer launched. Closing app..."
    except Exception as e:
        return False, f"Failed to launch installer update: {e}"


def install_runtime_exe_if_needed():
    """
    First-run installer for onefile EXE:
    - Copies the EXE into LocalAppData\\BidManager\\installed.
    - Copies local config/data files if present.
    - Relaunches the installed EXE once.
    Returns True when current process should exit immediately.
    """
    if not getattr(sys, "frozen", False):
        return False
    if not platform.system().lower().startswith("win"):
        return False

    current_exe = os.path.abspath(sys.executable)
    current_dir = os.path.dirname(current_exe)
    # Onedir/installer layout keeps required runtime files in a local "_internal" folder.
    # Re-copying only the EXE to a different folder breaks startup (missing python*.dll).
    if os.path.isdir(os.path.join(current_dir, "_internal")):
        return False
    # If app is already running from LocalAppData app root, skip legacy self-install.
    try:
        local_root = os.path.normcase(os.path.abspath(LEGACY_LOCALAPPDATA_DIR))
        if os.path.normcase(current_exe).startswith(local_root + os.sep):
            return False
    except Exception:
        pass

    install_dir = os.path.join(LEGACY_LOCALAPPDATA_DIR, "installed")
    install_exe = os.path.join(install_dir, DEFAULT_EXE_NAME)
    if os.path.normcase(current_exe) == os.path.normcase(install_exe):
        return False
    if "--installed-launch" in sys.argv:
        return False

    try:
        os.makedirs(install_dir, exist_ok=True)
        src_stat = os.stat(current_exe)
        needs_copy = True
        if os.path.exists(install_exe):
            dst_stat = os.stat(install_exe)
            needs_copy = (dst_stat.st_size != src_stat.st_size) or (int(dst_stat.st_mtime) != int(src_stat.st_mtime))
        if needs_copy:
            shutil.copy2(current_exe, install_exe)
            src_internal = os.path.join(current_dir, "_internal")
            dst_internal = os.path.join(install_dir, "_internal")
            if os.path.isdir(src_internal):
                shutil.copytree(src_internal, dst_internal, dirs_exist_ok=True)

        # Migrate sidecar files from launch directory once.
        launch_dir = os.path.dirname(current_exe)
        for fname in ("app_paths.json", "user_settings.json", "tender_manager.db"):
            src = os.path.join(launch_dir, fname)
            dst = os.path.join(install_dir, fname)
            if os.path.exists(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)

        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen([install_exe, "--installed-launch"], creationflags=flags)
        return True
    except Exception as e:
        log_to_gui(f"Runtime install skipped: {e}")
        return False


def ensure_uninstall_files():
    if not getattr(sys, "frozen", False):
        return
    if not platform.system().lower().startswith("win"):
        return
    app_dir = _get_app_base_dir()
    ps1_path = os.path.join(app_dir, "uninstall.ps1")
    cmd_path = os.path.join(app_dir, "uninstall.cmd")
    ps1_lines = [
        "$ErrorActionPreference = 'SilentlyContinue'",
        "$AppName = 'BidManager'",
        "$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path",
        "$Desktop = [Environment]::GetFolderPath('Desktop')",
        "$Programs = Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs'",
        "$links = @(",
        "  (Join-Path $Desktop \"$AppName.lnk\"),",
        "  (Join-Path $Programs \"$AppName.lnk\"),",
        "  (Join-Path (Join-Path $Programs $AppName) \"$AppName.lnk\")",
        ")",
        "foreach ($lnk in $links) { if (Test-Path $lnk) { Remove-Item $lnk -Force } }",
        "$legacy = Join-Path $env:LOCALAPPDATA $AppName",
        "if ((Test-Path $legacy) -and ($legacy -ne $AppDir)) {",
        "  Remove-Item $legacy -Recurse -Force",
        "}",
        "Start-Sleep -Milliseconds 500",
        "Remove-Item $AppDir -Recurse -Force",
    ]
    cmd_lines = [
        "@echo off",
        "setlocal",
        "powershell -NoProfile -ExecutionPolicy Bypass -File \"%~dp0uninstall.ps1\"",
        "echo Uninstall started. You can close this window.",
        "timeout /t 2 /nobreak >nul",
    ]
    try:
        with open(ps1_path, "w", encoding="utf-8", newline="\r\n") as f:
            f.write("\r\n".join(ps1_lines) + "\r\n")
        with open(cmd_path, "w", encoding="utf-8", newline="\r\n") as f:
            f.write("\r\n".join(cmd_lines) + "\r\n")
    except Exception:
        pass

_path_cfg = load_app_paths_config()
DB_FILE = _path_cfg["db_file"]
ROOT_FOLDER = _path_cfg["root_folder"]
BASE_DOWNLOAD_DIRECTORY = _path_cfg["download_folder"]
TEMPLATE_LIBRARY_FOLDER = _path_cfg["template_folder"]

try:
    os.makedirs(os.path.dirname(DB_FILE) or ".", exist_ok=True)
except Exception:
    DB_FILE = _resolve_path("tender_manager.db")
    os.makedirs(os.path.dirname(DB_FILE) or ".", exist_ok=True)

try:
    os.makedirs(ROOT_FOLDER, exist_ok=True)
except Exception:
    ROOT_FOLDER = _resolve_path("My_Tender_Projects")
    os.makedirs(ROOT_FOLDER, exist_ok=True)

try:
    os.makedirs(BASE_DOWNLOAD_DIRECTORY, exist_ok=True)
except Exception:
    BASE_DOWNLOAD_DIRECTORY = _resolve_path("Tender_Downloads")
    os.makedirs(BASE_DOWNLOAD_DIRECTORY, exist_ok=True)

try:
    os.makedirs(TEMPLATE_LIBRARY_FOLDER, exist_ok=True)
except Exception:
    TEMPLATE_LIBRARY_FOLDER = _resolve_path("Checklist_Templates")
    os.makedirs(TEMPLATE_LIBRARY_FOLDER, exist_ok=True)


def sanitize_name(name, fallback="item"):
    txt = str(name or "").strip()
    txt = re.sub(r'[<>:"/\\|?*]+', "_", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" .")
    return txt or fallback


def ensure_template_storage_folder(organization, template_name, template_id):
    org = sanitize_name(organization, "Organization")
    tname = sanitize_name(template_name, "Template")
    tid = int(template_id or 0)
    folder = os.path.join(TEMPLATE_LIBRARY_FOLDER, org, f"{tname}_{tid}")
    os.makedirs(folder, exist_ok=True)
    return folder

# --- THREAD COMMUNICATION ---
log_queue = queue.Queue()
captcha_req_queue = queue.Queue()
captcha_res_queue = queue.Queue()


class JobCancelledError(BaseException):
    """Raised cooperatively inside scraper work when its durable job is cancelled."""


class JobRequeueError(Exception):
    """Raised when recoverable scraper work should return to the durable queue."""


class PortalActionUnsupported(Exception):
    """Raised when a website's portal type does not support the requested action."""


PORTAL_NIC = "nic"
PORTAL_NPROCURE = "nprocure"
PORTAL_NGGEPNIC = "nggepnic"  # eprocure.gov.in on its new SPA (/nggepnic/, JSON API)
PORTAL_TYPES = (PORTAL_NIC, PORTAL_NPROCURE, PORTAL_NGGEPNIC)


_job_runtime = threading.local()


def configure_job_runtime(log_handler=None, cancel_checker=None, captcha_handler=None):
    _job_runtime.log_handler = log_handler
    _job_runtime.cancel_checker = cancel_checker
    _job_runtime.captcha_handler = captcha_handler
    _job_runtime.resources = []


def clear_job_runtime():
    for resource in reversed(getattr(_job_runtime, "resources", [])):
        try:
            resource.quit()
        except Exception:
            pass
    for name in ("log_handler", "cancel_checker", "captcha_handler", "resources"):
        if hasattr(_job_runtime, name):
            delattr(_job_runtime, name)


def _apply_driver_timeout_only(driver):
    try:
        driver.set_page_load_timeout(setting_int("page_load_timeout_s", 45, minimum=5, maximum=300))
    except Exception:
        pass
    return driver


def register_job_driver(driver):
    resources = getattr(_job_runtime, "resources", None)
    if isinstance(resources, list):
        resources.append(driver)
    return _apply_driver_timeout_only(driver)


def check_job_cancelled():
    checker = getattr(_job_runtime, "cancel_checker", None)
    if callable(checker) and checker():
        raise JobCancelledError("Job cancellation requested.")


def request_manual_captcha(image_data, context="captcha", timeout=300):
    check_job_cancelled()
    handler = getattr(_job_runtime, "captcha_handler", None)
    if callable(handler):
        return handler(image_data, context, timeout)
    captcha_req_queue.put(image_data)
    try:
        return captcha_res_queue.get(timeout=timeout)
    except queue.Empty:
        return None

def log_to_gui(message):
    """Puts a message into the queue for the GUI to display."""
    check_job_cancelled()
    handler = getattr(_job_runtime, "log_handler", None)
    if callable(handler):
        handler(message)
    log_queue.put(message)
    print(message)

def resolve_project_folder_path(saved_path, project_title=""):
    raw = str(saved_path or "").strip()
    title = str(project_title or "").strip()
    if not raw:
        base = re.sub(r'[<>:"/\\|?*]+', "_", title).strip(" .") or "Project"
        return os.path.join(ROOT_FOLDER, base)
    drive, _ = os.path.splitdrive(raw)
    if drive and not os.path.exists(drive + os.sep):
        leaf = os.path.basename(raw.rstrip("\\/")) or title or "Project"
        leaf = re.sub(r'[<>:"/\\|?*]+', "_", str(leaf)).strip(" .") or "Project"
        return os.path.join(ROOT_FOLDER, leaf)
    return _resolve_path(raw)

def ensure_project_standard_folders(project_root):
    root = resolve_project_folder_path(project_root, os.path.basename(str(project_root or "").strip()))
    try:
        os.makedirs(root, exist_ok=True)
    except Exception:
        leaf = os.path.basename(str(root or "").rstrip("\\/")) or "Project"
        leaf = re.sub(r'[<>:"/\\|?*]+', "_", leaf).strip(" .") or "Project"
        root = os.path.join(ROOT_FOLDER, leaf)
        os.makedirs(root, exist_ok=True)
    ready = os.path.join(root, "Ready Docs")
    tender = os.path.join(root, "Tender Docs")
    working = os.path.join(root, "Working Docs")
    for p in (ready, tender, working):
        os.makedirs(p, exist_ok=True)
    return {
        "project_root": root,
        "ready_docs": ready,
        "tender_docs": tender,
        "working_docs": working,
    }

def copy_tree_contents(src_dir, dest_dir, exclude_names=None):
    if not (src_dir and os.path.isdir(src_dir)):
        return 0
    os.makedirs(dest_dir, exist_ok=True)
    excluded = {str(x).strip().lower() for x in (exclude_names or []) if str(x).strip()}
    copied = 0
    for name in os.listdir(src_dir):
        if str(name).strip().lower() in excluded:
            continue
        src = os.path.join(src_dir, name)
        dst = os.path.join(dest_dir, name)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
            copied += 1
        elif os.path.isfile(src):
            shutil.copy2(src, dst)
            copied += 1
    return copied

# --- DATABASE LAYER ---
def _is_db_corruption_error(message):
    txt = str(message or "").lower()
    return (
        "database disk image is malformed" in txt
        or "file is not a database" in txt
    )


def _quarantine_corrupt_db(db_path):
    src = str(db_path or "").strip()
    if not src or not os.path.exists(src):
        return ""
    base, ext = os.path.splitext(src)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = ext or ".db"
    backup_path = f"{base}.corrupt_{stamp}{suffix}"
    try:
        os.replace(src, backup_path)
        return backup_path
    except Exception:
        try:
            shutil.copy2(src, backup_path)
            os.remove(src)
            return backup_path
        except Exception:
            return ""


def _init_db_schema(conn):
    c = conn.cursor()

    # Existing tables
    c.execute('''CREATE TABLE IF NOT EXISTS projects (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, client_name TEXT, deadline TEXT, description TEXT, folder_path TEXT, project_value TEXT, prebid TEXT, status TEXT DEFAULT 'Active', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    c.execute('''CREATE TABLE IF NOT EXISTS checklist_items (id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER, sr_no INTEGER, req_file_name TEXT, description TEXT, subfolder TEXT DEFAULT 'Main', linked_file_path TEXT, status TEXT DEFAULT 'Pending', FOREIGN KEY(project_id) REFERENCES projects(id))''')

    # New tables for Scraper
    c.execute('''CREATE TABLE IF NOT EXISTS websites (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE,
        url TEXT,
        status_url TEXT
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS organizations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        website_id INTEGER,
        name TEXT,
        tender_count INTEGER,
        tenders_url TEXT,
        is_selected INTEGER DEFAULT 0,
        FOREIGN KEY(website_id) REFERENCES websites(id),
        UNIQUE(website_id, name)
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS tenders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        website_id INTEGER,
        org_chain TEXT,
        tender_ref_no TEXT,
        tender_id TEXT UNIQUE,
        title TEXT,
        tender_value TEXT,
        emd TEXT,
        closing_date TEXT,
        opening_date TEXT,
        tender_url TEXT,
        status TEXT,
        is_archived INTEGER DEFAULT 0,
        is_downloaded INTEGER DEFAULT 0,
        is_bookmarked INTEGER DEFAULT 0,
        folder_path TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        location TEXT,
        tender_category TEXT,
        pre_bid_meeting_date TEXT,
        published_date TEXT,
        work_description TEXT,
        normalized_tender_url TEXT,
        FOREIGN KEY(website_id) REFERENCES websites(id)
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS downloaded_files (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tender_id TEXT,
        file_name TEXT,
        file_type TEXT DEFAULT 'document',
        source_url TEXT,
        local_path TEXT,
        downloaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS checklist_templates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        template_no INTEGER,
        organization TEXT NOT NULL,
        template_name TEXT NOT NULL,
        description TEXT,
        notes TEXT,
        folder_path TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS checklist_template_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        template_id INTEGER NOT NULL,
        sr_no INTEGER DEFAULT 0,
        req_file_name TEXT,
        description TEXT,
        subfolder TEXT DEFAULT 'Main',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(template_id) REFERENCES checklist_templates(id) ON DELETE CASCADE
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS checklist_template_item_files (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        template_item_id INTEGER NOT NULL,
        file_name TEXT,
        source_name TEXT,
        stored_path TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(template_item_id) REFERENCES checklist_template_items(id) ON DELETE CASCADE
    )''')
    # Template migrations for existing DBs.
    for col, ddl in [
        ("template_no", "INTEGER"),
        ("description", "TEXT"),
    ]:
        try:
            c.execute(f"ALTER TABLE checklist_templates ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass
    c.execute("CREATE INDEX IF NOT EXISTS idx_tpl_org_name ON checklist_templates(organization, template_name)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_tpl_no ON checklist_templates(template_no)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_tpl_items_tid ON checklist_template_items(template_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_tpl_files_item ON checklist_template_item_files(template_item_id)")

    # Seed Websites if empty
    c.execute("SELECT count(*) FROM websites")
    if c.fetchone()[0] == 0:
        websites = [
            ("MahaTenders", "https://mahatenders.gov.in/nicgep/app?page=FrontEndTendersByOrganisation&service=page", "https://mahatenders.gov.in/nicgep/app?page=WebTenderStatusLists&service=page"),
            ("ETenders", "https://etenders.gov.in/eprocure/app?page=FrontEndTendersByOrganisation&service=page", "https://etenders.gov.in/eprocure/app?page=WebTenderStatusLists&service=page"),
            ("Eprocure", "https://eprocure.gov.in/eprocure/app?page=FrontEndTendersByOrganisation&service=page", "https://eprocure.gov.in/eprocure/app?page=WebTenderStatusLists&service=page")
        ]
        c.executemany("INSERT OR IGNORE INTO websites (name, url, status_url) VALUES (?, ?, ?)", websites)

    # Migrations for existing databases
    migrations = [
        "location",
        "tender_category",
        "pre_bid_meeting_date",
        "published_date",
        "last_downloaded_at",
        "normalized_tender_url",
        "work_description",
    ]
    for col in migrations:
        try:
            c.execute(f"ALTER TABLE tenders ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError:
            pass
    tender_tracking_migrations = [
        ("normalized_tender_id", "TEXT"),
        ("tender_key", "TEXT"),
        ("content_hash", "TEXT"),
        ("first_seen_at", "REAL"),
        ("last_seen_at", "REAL"),
        ("last_scraped_at", "REAL"),
        ("last_changed_at", "REAL"),
        ("scrape_interval_minutes", "INTEGER DEFAULT 0"),
        ("next_scrape_at", "REAL DEFAULT 0"),
        ("scrape_enabled", "INTEGER DEFAULT 0"),
        ("download_status", "TEXT DEFAULT 'not_downloaded'"),
        ("initial_download_completed_at", "REAL"),
        ("last_update_checked_at", "REAL"),
        ("last_download_error", "TEXT"),
        ("scrape_count", "INTEGER DEFAULT 0"),
        ("prebid_count", "INTEGER DEFAULT 0"),
        ("corrigendum_count", "INTEGER DEFAULT 0"),
        ("pushed_to_cloud_at", "REAL"),
        # Portal prebid/corrigendum counts as of the last completed download/
        # update run -- what "new files exist on the portal" is measured against.
        ("last_dl_prebid_count", "INTEGER"),
        ("last_dl_corrigendum_count", "INTEGER"),
        # The detail page's "Latest Corrigendum List" as text ("CSD | Other; ...").
        # It shows only the latest corrigenda, so a new one can replace the old
        # row with the count unchanged; this catches that. last_dl_* is the list
        # as of the last completed download (see new_portal_files_available).
        ("corrigendum_latest", "TEXT"),
        ("last_dl_corrigendum_latest", "TEXT"),
        ("last_status_checked_at", "REAL"),
    ]
    for col, ddl in tender_tracking_migrations:
        try:
            c.execute(f"ALTER TABLE tenders ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass
    now_epoch = time.time()
    # Same normaliser as the scraper (canonical_tender_id), so a backfilled id
    # always equals the one a later scrape looks up.
    for row_id, raw_id in c.execute(
        "SELECT id, tender_id FROM tenders WHERE COALESCE(normalized_tender_id,'')=''"
    ).fetchall():
        c.execute(
            "UPDATE tenders SET normalized_tender_id=? WHERE id=?",
            (ScraperBackend.canonical_tender_id(raw_id), row_id),
        )
    c.execute(
        "UPDATE tenders SET tender_key=CAST(website_id AS TEXT) || ':' || normalized_tender_id "
        "WHERE COALESCE(tender_key,'')='' AND COALESCE(normalized_tender_id,'')!=''"
    )
    # A tender's first_seen_at must reflect when it actually first existed, not
    # when this backfill happened to run -- /client/changes's "new tenders"
    # alert filters on first_seen_at > since, so stamping every pre-existing
    # row with "now" here made them all look freshly created to any client
    # whose cursor predates this migration. published_date is scraped from
    # the portal and is a real historical anchor; only fall back to "now"
    # when it can't be parsed at all (better than nothing, but rare).
    rows_needing_first_seen = c.execute(
        "SELECT id, published_date FROM tenders WHERE first_seen_at IS NULL"
    ).fetchall()
    for row_id, published_date in rows_needing_first_seen:
        parsed = ScraperBackend.parse_closing_datetime(published_date)
        epoch = parsed.timestamp() if parsed else now_epoch
        c.execute("UPDATE tenders SET first_seen_at=? WHERE id=?", (epoch, row_id))
    c.execute(
        "UPDATE tenders SET "
        "last_seen_at=COALESCE(last_seen_at, first_seen_at, ?), "
        "last_scraped_at=COALESCE(last_scraped_at, last_seen_at, first_seen_at, ?)",
        (now_epoch, now_epoch),
    )
    # Merge any legacy case/whitespace duplicates before enforcing the canonical key.
    canonical_rows = c.execute(
        "SELECT id, website_id, normalized_tender_id, COALESCE(is_downloaded,0), "
        "COALESCE(is_bookmarked,0), COALESCE(folder_path,''), last_downloaded_at "
        "FROM tenders WHERE COALESCE(normalized_tender_id,'')!='' ORDER BY id DESC"
    ).fetchall()
    canonical_keep = {}
    canonical_delete = []
    for row in canonical_rows:
        key = (int(row[1]), str(row[2]))
        if key not in canonical_keep:
            canonical_keep[key] = row
            continue
        keep = canonical_keep[key]
        c.execute(
            "UPDATE tenders SET is_downloaded=CASE WHEN COALESCE(is_downloaded,0)=1 OR ?=1 THEN 1 ELSE 0 END, "
            "is_bookmarked=CASE WHEN COALESCE(is_bookmarked,0)=1 OR ?=1 THEN 1 ELSE 0 END, "
            "folder_path=CASE WHEN COALESCE(folder_path,'')='' THEN ? ELSE folder_path END, "
            "last_downloaded_at=COALESCE(last_downloaded_at, ?) WHERE id=?",
            (int(row[3] or 0), int(row[4] or 0), str(row[5] or ''), row[6], int(keep[0])),
        )
        canonical_delete.append((int(row[0]),))
    if canonical_delete:
        c.executemany("DELETE FROM tenders WHERE id=?", canonical_delete)
    c.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tenders_canonical_unique "
        "ON tenders(website_id, normalized_tender_id) "
        "WHERE normalized_tender_id IS NOT NULL AND TRIM(normalized_tender_id)!=''"
    )
    c.execute("CREATE INDEX IF NOT EXISTS idx_tenders_next_scrape ON tenders(scrape_enabled, next_scrape_at)")
    org_migrations = [
        ("scrape_enabled", "INTEGER DEFAULT 0"),
        ("scrape_interval_minutes", "INTEGER DEFAULT 0"),
        ("next_scrape_at", "REAL DEFAULT 0"),
        ("last_scraped_at", "REAL"),
        # Whether this org was found on the site's own organisation-list page
        # during the most recent fetch_organisations_logic pass for its
        # website — distinct from scrape_enabled (an admin's per-org
        # auto-scrape toggle). Defaults to 1 so every pre-existing row reads
        # as available until the next org-list scrape says otherwise.
        ("is_available", "INTEGER DEFAULT 1"),
        ("last_seen_at", "REAL"),
        # The org's position in the portal's own organisation list (NIC: the
        # S.No column; nProcure: 1-based place in the client list), so apps
        # can list orgs in portal order. NULL until the next org-list fetch.
        ("site_order", "INTEGER"),
    ]
    for col, ddl in org_migrations:
        try:
            c.execute(f"ALTER TABLE organizations ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass
    c.execute("CREATE INDEX IF NOT EXISTS idx_organizations_next_scrape ON organizations(scrape_enabled, next_scrape_at)")
    c.execute('''CREATE TABLE IF NOT EXISTS tender_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tender_db_id INTEGER NOT NULL,
        tender_key TEXT NOT NULL,
        scraped_at REAL NOT NULL,
        content_hash TEXT NOT NULL,
        changed_fields TEXT NOT NULL DEFAULT '[]',
        snapshot_json TEXT NOT NULL DEFAULT '{}',
        FOREIGN KEY(tender_db_id) REFERENCES tenders(id) ON DELETE CASCADE
    )''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_tender_history_tender_scraped ON tender_history(tender_db_id, scraped_at)")
    try:
        c.execute("ALTER TABLE organizations ADD COLUMN last_scraped_at REAL")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE tenders ADD COLUMN is_archived INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    # Backfill legacy archive marker stored in status.
    c.execute("UPDATE tenders SET is_archived=1 WHERE COALESCE(status,'')='Archived'")
    c.execute("UPDATE tenders SET status='' WHERE COALESCE(status,'')='Archived'")
    c.execute("UPDATE tenders SET status='' WHERE COALESCE(status,'')='Active'")
    c.execute("CREATE INDEX IF NOT EXISTS idx_tenders_site_normurl ON tenders(website_id, normalized_tender_url)")
    download_migrations = [
        ("file_type", "TEXT DEFAULT 'document'"),
        ("source_url", "TEXT"),
        ("local_path", "TEXT"),
        ("tender_db_id", "INTEGER"),
        ("source_fingerprint", "TEXT"),
        ("content_sha256", "TEXT"),
        ("drive_file_id", "TEXT"),
        ("download_status", "TEXT DEFAULT 'complete'"),
        ("first_downloaded_at", "REAL"),
        ("last_checked_at", "REAL"),
        ("last_error", "TEXT"),
        ("file_size_bytes", "INTEGER"),
        ("seen_count", "INTEGER DEFAULT 0"),
        ("pushed_to_cloud_at", "REAL"),
    ]
    for col, ddl in download_migrations:
        try:
            c.execute(f"ALTER TABLE downloaded_files ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass
    if db_compat.using_postgres():
        # Drop the legacy downloaded_files.tender_id -> tenders.tender_id text FK.
        # It has no ON UPDATE CASCADE, so a re-scrape that rewrites
        # tenders.tender_id (or a dedupe DELETE) for an already-downloaded tender
        # raised "update or delete on table tenders violates foreign key
        # constraint downloaded_files_tender_id_fkey" and aborted the whole
        # scrape transaction. Referential integrity is already enforced by
        # downloaded_files.tender_db_id -> tenders(id) ON DELETE CASCADE.
        try:
            c.execute(
                "ALTER TABLE downloaded_files "
                "DROP CONSTRAINT IF EXISTS downloaded_files_tender_id_fkey"
            )
        except Exception:
            pass
    try:
        c.execute("ALTER TABLE projects ADD COLUMN source_tender_id TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE projects ADD COLUMN project_value TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE projects ADD COLUMN prebid TEXT")
    except sqlite3.OperationalError:
        pass
    c.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_source_tender_unique
           ON projects(source_tender_id)
           WHERE source_tender_id IS NOT NULL AND TRIM(source_tender_id) != ''"""
    )
    c.execute("DROP INDEX IF EXISTS idx_downloaded_file_unique")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_downloaded_file_unique ON downloaded_files(tender_id, file_name, file_type)")
    c.execute(
        "UPDATE downloaded_files SET tender_db_id=(SELECT id FROM tenders "
        "WHERE UPPER(TRIM(COALESCE(tenders.tender_id,'')))="
        "UPPER(TRIM(COALESCE(downloaded_files.tender_id,''))) ORDER BY id DESC LIMIT 1) "
        # Re-point by tender id whenever the linked row isn't that tender
        # (e.g. after the tenders table was cleared and restored).
        "WHERE COALESCE(TRIM(downloaded_files.tender_id),'')!='' AND (tender_db_id IS NULL OR NOT EXISTS ("
        "SELECT 1 FROM tenders t WHERE t.id=downloaded_files.tender_db_id "
        "AND UPPER(TRIM(COALESCE(t.tender_id,'')))=UPPER(TRIM(COALESCE(downloaded_files.tender_id,'')))))"
    )
    c.execute(
        "UPDATE downloaded_files SET first_downloaded_at=COALESCE(first_downloaded_at, ?), "
        "last_checked_at=COALESCE(last_checked_at, first_downloaded_at, ?), "
        "download_status=COALESCE(NULLIF(download_status,''),'complete')",
        (now_epoch, now_epoch),
    )
    ledger_rows = c.execute(
        "SELECT id,tender_db_id,file_name,file_type,content_sha256 FROM downloaded_files "
        "WHERE tender_db_id IS NOT NULL ORDER BY id DESC"
    ).fetchall()
    seen_ledger_keys = set()
    duplicate_ledger_ids = []
    for row in ledger_rows:
        digest = str(row[4] or "").strip().lower()
        name_key = (int(row[1]), "name", str(row[2]), str(row[3] or "document"))
        hash_key = (int(row[1]), "hash", digest) if digest else None
        if name_key in seen_ledger_keys or (hash_key and hash_key in seen_ledger_keys):
            duplicate_ledger_ids.append((int(row[0]),))
        else:
            seen_ledger_keys.add(name_key)
            if hash_key:
                seen_ledger_keys.add(hash_key)
    if duplicate_ledger_ids:
        c.executemany("DELETE FROM downloaded_files WHERE id=?", duplicate_ledger_ids)
    c.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_downloaded_file_tender_unique "
        "ON downloaded_files(tender_db_id, file_name, file_type) WHERE tender_db_id IS NOT NULL"
    )
    c.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_downloaded_file_content_unique "
        "ON downloaded_files(tender_db_id, content_sha256) "
        "WHERE tender_db_id IS NOT NULL AND content_sha256 IS NOT NULL AND TRIM(content_sha256)!=''"
    )
    c.execute('''CREATE TABLE IF NOT EXISTS app_settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )''')
    # Portal architecture per website: 'nic' (GePNIC, ScraperBackend) or
    # 'nprocure' (scrapers/nprocure.py). Existing sites stay 'nic'.
    try:
        c.execute(f"ALTER TABLE websites ADD COLUMN portal_type TEXT DEFAULT '{PORTAL_NIC}'")
    except sqlite3.OperationalError:
        pass
    c.execute(
        "UPDATE websites SET portal_type=? WHERE COALESCE(TRIM(portal_type),'')=''", (PORTAL_NIC,)
    )
    # One-time nProcure seed; the settings flag keeps an admin-deleted site deleted.
    if not c.execute("SELECT 1 FROM app_settings WHERE key='seed_nprocure_v1'").fetchone():
        if not c.execute(
            # Pattern passed as a parameter: a literal '%n' breaks psycopg on Postgres.
            "SELECT 1 FROM websites WHERE portal_type=? OR url LIKE ?", (PORTAL_NPROCURE, "%nprocure.com%")
        ).fetchone():
            c.execute(
                "INSERT OR IGNORE INTO websites (name, url, status_url, portal_type) VALUES (?, ?, ?, ?)",
                ("nProcure Gujarat", "https://tender.nprocure.com", "", PORTAL_NPROCURE),
            )
        c.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('seed_nprocure_v1', '1')")

    # One-time: eprocure.gov.in moved to its new SPA (/nggepnic/, JSON API). Switch the old
    # Eprocure website row (eprocure.gov.in + /eprocure/app) to the nggepnic portal type and the
    # new org page URL. etenders.gov.in and other NIC portals are untouched. The LIKE pattern is a
    # parameter (a literal '%' breaks psycopg on Postgres).
    if not c.execute("SELECT 1 FROM app_settings WHERE key='nggepnic_eprocure_v1'").fetchone():
        c.execute(
            "UPDATE websites SET portal_type=?, url=? "
            "WHERE url LIKE ? AND url LIKE ? AND COALESCE(portal_type,'')!=?",
            (
                PORTAL_NGGEPNIC,
                "https://eprocure.gov.in/nggepnic/#/TendersByOrganisation",
                "%eprocure.gov.in%",
                "%/eprocure/app%",
                PORTAL_NGGEPNIC,
            ),
        )
        c.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('nggepnic_eprocure_v1', '1')")
    # One-time: point a nggepnic site's status URL at the new SPA's Tender Status page (the old
    # /eprocure/app status page is gone; the nggepnic scraper uses the JSON API either way).
    if not c.execute("SELECT 1 FROM app_settings WHERE key='nggepnic_status_url_v1'").fetchone():
        c.execute(
            "UPDATE websites SET status_url=? WHERE portal_type=? AND url LIKE ? "
            "AND (COALESCE(status_url,'')='' OR status_url LIKE ?)",
            ("https://eprocure.gov.in/nggepnic/#/TenderStatus", PORTAL_NGGEPNIC,
             "%eprocure.gov.in%", "%/eprocure/app%"),
        )
        c.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('nggepnic_status_url_v1', '1')")
    # One-time: MahaTenders, ETenders and Rajasthan moved to the same new NIC app as Eprocure
    # (served at the site root, "/#/..."); their old /nicgep/app and /eprocure/app pages no longer
    # list tenders. Switch those website rows to nggepnic with the new page URLs. Tenders, selections
    # and files are kept (matched by tender ID / organisation name).
    if not c.execute("SELECT 1 FROM app_settings WHERE key='nggepnic_nic_sites_v1'").fetchone():
        for nic_host in ("mahatenders.gov.in", "etenders.gov.in", "eproc.rajasthan.gov.in"):
            c.execute(
                "UPDATE websites SET portal_type=?, url=?, status_url=? "
                "WHERE COALESCE(portal_type,'nic')=? AND (url LIKE ? OR url LIKE ?)",
                (
                    PORTAL_NGGEPNIC,
                    f"https://{nic_host}/#/TendersByOrganisation",
                    f"https://{nic_host}/#/TenderStatus",
                    PORTAL_NIC,
                    f"%://{nic_host}/%",
                    f"%://{nic_host}",
                ),
            )
        c.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('nggepnic_nic_sites_v1', '1')")

    c.execute('''CREATE TABLE IF NOT EXISTS background_jobs (
        id TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        action TEXT NOT NULL,
        payload_json TEXT NOT NULL DEFAULT '{}',
        result_json TEXT,
        error TEXT,
        logs_json TEXT NOT NULL DEFAULT '[]',
        progress INTEGER DEFAULT 0,
        created_at REAL NOT NULL,
        started_at REAL,
        finished_at REAL,
        heartbeat_at REAL,
        cancel_requested INTEGER DEFAULT 0,
        attempt_count INTEGER DEFAULT 0,
        worker_id TEXT
    )''')
    try:
        c.execute("ALTER TABLE background_jobs ADD COLUMN dedupe_key TEXT")
    except sqlite3.OperationalError:
        pass
    c.execute("CREATE INDEX IF NOT EXISTS idx_background_jobs_status_created ON background_jobs(status, created_at)")
    active_dedupe_rows = c.execute(
        "SELECT id,dedupe_key FROM background_jobs WHERE status IN ('queued','running') "
        "AND dedupe_key IS NOT NULL AND TRIM(dedupe_key)!='' ORDER BY created_at DESC"
    ).fetchall()
    seen_active_dedupe = set()
    for row in active_dedupe_rows:
        key = str(row[1])
        if key in seen_active_dedupe:
            c.execute(
                "UPDATE background_jobs SET status='cancelled', cancel_requested=1, finished_at=?, "
                "error='Cancelled during migration because an equivalent active job already exists.' WHERE id=?",
                (now_epoch, str(row[0])),
            )
        else:
            seen_active_dedupe.add(key)
    c.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_background_jobs_active_dedupe "
        "ON background_jobs(dedupe_key) "
        "WHERE dedupe_key IS NOT NULL AND TRIM(dedupe_key)!='' AND status IN ('queued','running')"
    )
    # Finished jobs the operator cleared (or that aged out of the live queue),
    # kept 30 days for the console's Jobs > Archive view. No logs, to stay small.
    c.execute('''CREATE TABLE IF NOT EXISTS background_jobs_archive (
        id TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        action TEXT NOT NULL,
        payload_json TEXT NOT NULL DEFAULT '{}',
        error TEXT,
        created_at REAL NOT NULL,
        started_at REAL,
        finished_at REAL,
        archived_at REAL NOT NULL
    )''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_background_jobs_archive_archived ON background_jobs_archive(archived_at)")
    c.execute('''CREATE TABLE IF NOT EXISTS saved_custom_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_name TEXT NOT NULL,
        name TEXT NOT NULL,
        website_id INTEGER NOT NULL,
        job_type TEXT NOT NULL,
        org_ids_json TEXT NOT NULL DEFAULT '[]',
        tender_ids_json TEXT NOT NULL DEFAULT '[]',
        all_organizations INTEGER DEFAULT 0,
        all_tenders INTEGER DEFAULT 0,
        download_mode TEXT DEFAULT 'full',
        schedule_enabled INTEGER DEFAULT 0,
        schedule_mode TEXT DEFAULT 'manual',
        interval_minutes INTEGER DEFAULT 0,
        scheduled_for_at REAL DEFAULT 0,
        next_run_at REAL DEFAULT 0,
        last_run_at REAL,
        last_job_id TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        FOREIGN KEY(website_id) REFERENCES websites(id),
        UNIQUE(owner_name, name)
    )''')
    for col, ddl in [
        ("schedule_mode", "TEXT DEFAULT 'manual'"),
        ("scheduled_for_at", "REAL DEFAULT 0"),
        # 'admin' = hand-built in the console · 'user' = auto-managed from the
        # union of client-app bookmarks (client_api._reconcile_bookmark_jobs).
        ("created_by", "TEXT DEFAULT 'admin'"),
        # Weekdays (IST, comma list) an interval job may run on; the default
        # backfills every existing job to Mon-Sat (Sunday off).
        ("run_days", "TEXT DEFAULT 'mon,tue,wed,thu,fri,sat'"),
    ]:
        try:
            c.execute(f"ALTER TABLE saved_custom_jobs ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass
    c.execute(
        "UPDATE saved_custom_jobs SET schedule_mode="
        "CASE WHEN COALESCE(schedule_enabled,0)=1 THEN 'interval' ELSE 'manual' END "
        "WHERE COALESCE(schedule_mode,'') NOT IN ('manual','once','interval')"
    )
    c.execute(
        "UPDATE saved_custom_jobs SET schedule_mode='interval' "
        "WHERE COALESCE(schedule_enabled,0)=1 AND COALESCE(interval_minutes,0)>0 "
        "AND COALESCE(schedule_mode,'manual')='manual'"
    )
    c.execute(
        "UPDATE saved_custom_jobs SET scheduled_for_at=COALESCE(next_run_at,0) "
        "WHERE COALESCE(schedule_enabled,0)=1 AND COALESCE(scheduled_for_at,0)<=0"
    )
    # "Download" now includes the required scrape/DB refresh step, so the
    # former combined type is redundant. Preserve existing saved jobs by
    # migrating them to the new behavior.
    c.execute("UPDATE saved_custom_jobs SET job_type='download' WHERE LOWER(TRIM(job_type))='both'")
    c.execute("UPDATE saved_custom_jobs SET download_mode='auto' WHERE LOWER(TRIM(job_type))='download'")
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_saved_custom_jobs_due "
        "ON saved_custom_jobs(schedule_enabled,next_run_at)"
    )
    c.execute('''CREATE TABLE IF NOT EXISTS captcha_requests (
        id TEXT PRIMARY KEY,
        job_id TEXT,
        context TEXT,
        image_base64 TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        response_text TEXT,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        answered_at REAL,
        user_id INTEGER,
        FOREIGN KEY(job_id) REFERENCES background_jobs(id)
    )''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_captcha_requests_status_created ON captcha_requests(status, created_at)")
    # user_id: the mobile user (if any) whose own client-initiated job hit this
    # CAPTCHA, resolved from background_jobs.payload's requested_by_user_id at
    # creation time -- lets /client/captcha/pending scope to just this user's
    # own pending request, and lets api_server.py push them a notification the
    # moment it's created, same idea as _push_download_complete.
    try:
        c.execute("ALTER TABLE captcha_requests ADD COLUMN user_id INTEGER")
    except sqlite3.OperationalError:
        pass
    c.execute("CREATE INDEX IF NOT EXISTS idx_captcha_requests_user_status ON captcha_requests(user_id, status)")
    c.execute('''CREATE TABLE IF NOT EXISTS scheduler_leases (
        name TEXT PRIMARY KEY,
        lease_until REAL NOT NULL DEFAULT 0,
        last_run_at REAL,
        worker_id TEXT
    )''')
    if db_compat.using_postgres():
        for table, columns in {
            "background_jobs": (
                "created_at", "started_at", "finished_at", "heartbeat_at"
            ),
            "captcha_requests": ("created_at", "expires_at", "answered_at"),
            "scheduler_leases": ("lease_until", "last_run_at"),
        }.items():
            for column in columns:
                type_row = c.execute(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_schema=current_schema() AND table_name=? AND column_name=?",
                    (table, column),
                ).fetchone()
                if type_row and str(type_row[0]).lower() == "real":
                    c.execute(
                        f'ALTER TABLE "{table}" ALTER COLUMN "{column}" '
                        f'TYPE DOUBLE PRECISION USING "{column}"::double precision'
                    )
    c.execute('''CREATE TABLE IF NOT EXISTS auto_archive_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_at_utc TEXT NOT NULL,
        status TEXT NOT NULL,
        archived_count INTEGER DEFAULT 0,
        archived_status_updated INTEGER DEFAULT 0,
        websites_count INTEGER DEFAULT 0,
        notes TEXT
    )''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_auto_archive_runs_ts ON auto_archive_runs(run_at_utc)")

    c.execute('''CREATE TABLE IF NOT EXISTS client_users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        display_name TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active',
        created_at REAL NOT NULL,
        last_login_at REAL,
        last_seen_at REAL
    )''')
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_client_users_email ON client_users(LOWER(email))")
    try:
        # Reversibly-encrypted password copy for the admin console (see security.py).
        c.execute("ALTER TABLE client_users ADD COLUMN password_enc TEXT")
    except sqlite3.OperationalError:
        pass
    c.execute('''CREATE TABLE IF NOT EXISTS client_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        token_hash TEXT NOT NULL,
        created_at REAL NOT NULL,
        revoked_at REAL,
        FOREIGN KEY(user_id) REFERENCES client_users(id)
    )''')
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_client_tokens_hash ON client_tokens(token_hash)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_client_tokens_user ON client_tokens(user_id)")
    c.execute('''CREATE TABLE IF NOT EXISTS client_activity_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        route TEXT NOT NULL,
        tender_id INTEGER,
        created_at REAL NOT NULL,
        FOREIGN KEY(user_id) REFERENCES client_users(id)
    )''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_client_activity_user_created ON client_activity_log(user_id, created_at)")
    c.execute('''CREATE TABLE IF NOT EXISTS client_user_sync (
        user_id INTEGER PRIMARY KEY,
        data_json TEXT NOT NULL DEFAULT '{}',
        updated_at REAL NOT NULL DEFAULT 0,
        FOREIGN KEY(user_id) REFERENCES client_users(id)
    )''')
    # Organisations, memberships, join requests, the org's shared sync blob and
    # client_users.permissions_json (see org_access.py).
    org_access.create_schema(c)
    # Tender bookmarks are stored by tender id (bookmarkTenderIds), the one
    # identity that survives the tenders table being rebuilt. Convert blobs
    # that still hold only row ids while those rows exist.
    tender_id_by_row = None
    for sync_user_id, data_json in c.execute("SELECT user_id, data_json FROM client_user_sync").fetchall():
        try:
            blob = json.loads(data_json or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(blob, dict) or "bookmarkTenderIds" in blob or not blob.get("bookmarks"):
            continue
        if tender_id_by_row is None:
            tender_id_by_row = {
                int(r[0]): ScraperBackend.canonical_tender_id(r[1])
                for r in c.execute("SELECT id, tender_id FROM tenders").fetchall()
            }
        converted = set()
        for value in blob.get("bookmarks") or []:
            try:
                key = tender_id_by_row.get(int(value))
            except (TypeError, ValueError):
                key = None
            if key:
                converted.add(key)
        blob["bookmarkTenderIds"] = sorted(converted)
        c.execute(
            "UPDATE client_user_sync SET data_json=? WHERE user_id=?",
            (json.dumps(blob, ensure_ascii=False), sync_user_id),
        )
    # One row per registered device (a user may have more than one). `token` is
    # the raw APNs device token (hex string) -- the server talks to APNs
    # directly, not through Expo's push relay. `last_pushed_at` is this
    # device's floor: set when it registered, no event older than it is pushed
    # to it (push_handled_events below keeps a push from being sent twice).
    # `last_reminder_date` is a 'YYYY-MM-DD' string: the last date
    # this device's closing-reminder pass actually ran, so a restart mid-day
    # can't re-send a reminder that already went out earlier that day.
    c.execute('''CREATE TABLE IF NOT EXISTS client_push_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        token TEXT NOT NULL,
        platform TEXT NOT NULL DEFAULT 'ios',
        created_at REAL NOT NULL,
        last_seen_at REAL NOT NULL,
        last_pushed_at REAL NOT NULL DEFAULT 0,
        last_reminder_date TEXT NOT NULL DEFAULT '',
        badge_count INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY(user_id) REFERENCES client_users(id)
    )''')
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_client_push_tokens_token ON client_push_tokens(token)")
    # Operator phones running BM Server (Server Mobile App, admin key, no client account):
    # they get the pushes for server-side work, e.g. CAPTCHAs of scheduled / console jobs.
    c.execute('''CREATE TABLE IF NOT EXISTS admin_push_tokens (
        token TEXT PRIMARY KEY,
        apns_env TEXT NOT NULL DEFAULT 'production',
        device_name TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL,
        last_seen_at REAL NOT NULL,
        badge_count INTEGER NOT NULL DEFAULT 0
    )''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_client_push_tokens_user ON client_push_tokens(user_id)")
    # badge_count: server-tracked running APNs badge number per device (see
    # apns_push.py's `badge` kwarg) -- without the iOS app icon badge never
    # updates while the app is closed/backgrounded, since apns_push.send()
    # only sets aps.badge when explicitly told to, and nothing else does.
    try:
        c.execute("ALTER TABLE client_push_tokens ADD COLUMN badge_count INTEGER NOT NULL DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    # app / apns_env: which iOS app a token belongs to ('bmpro' or 'bidwise')
    # and which APNs environment issued it, so apns_push.send() uses the right
    # topic and host per token. Rows from before this (all BM Pro) take the
    # defaults.
    for ddl in (
        "ALTER TABLE client_push_tokens ADD COLUMN app TEXT NOT NULL DEFAULT 'bmpro'",
        "ALTER TABLE client_push_tokens ADD COLUMN apns_env TEXT NOT NULL DEFAULT 'production'",
        # pending_orgs: JSON {org: [{id, title}]} -- the tenders in a Bidwise
        # "new tenders under ORG" push that hasn't been read on that device yet.
        # Later tenders join it (one notification, one badge) until the app
        # reports it read via PUT /client/badge's unread_orgs.
        "ALTER TABLE client_push_tokens ADD COLUMN pending_orgs TEXT NOT NULL DEFAULT '{}'",
    ):
        try:
            c.execute(ddl)
        except sqlite3.OperationalError:
            pass
    # push_handled_events: the tenders rows (kind 'new') and tender_history rows
    # (kind 'change') the push pass has already handled. A scrape stamps a row
    # when it writes it but commits the page later, so the pass can't go by
    # time; it takes every recent row not listed here, pushes it, then lists it.
    c.execute('''CREATE TABLE IF NOT EXISTS push_handled_events (
        kind TEXT NOT NULL,
        ref_id INTEGER NOT NULL,
        handled_at REAL NOT NULL,
        PRIMARY KEY (kind, ref_id)
    )''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_push_handled_events_at ON push_handled_events(handled_at)")
    # prebid_push_sent: the pre-bid meeting reminders each device has had, one
    # row per (device, portal tender id, lead minutes, meeting time). A moved
    # meeting has a new meeting_at, so it is reminded again.
    c.execute('''CREATE TABLE IF NOT EXISTS prebid_push_sent (
        device_id INTEGER NOT NULL,
        tender_key TEXT NOT NULL,
        lead_minutes INTEGER NOT NULL,
        meeting_at INTEGER NOT NULL,
        sent_at REAL NOT NULL,
        PRIMARY KEY (device_id, tender_key, lead_minutes, meeting_at)
    )''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_prebid_push_sent_meeting ON prebid_push_sent(meeting_at)")
    # The pass reads the recent rows of each every 30 s.
    c.execute("CREATE INDEX IF NOT EXISTS idx_tenders_first_seen_at ON tenders(first_seen_at)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_tender_history_scraped_at ON tender_history(scraped_at)")

    # The client_* tables above were added after the Postgres repair block near
    # the top of this function, so they never got the same treatment. On the
    # live self-hosted Postgres a dump/restore left client_tokens.id (and
    # client_activity_log.id) without a sequence/identity default, so
    # _issue_token()'s id-less INSERT threw NotNullViolation -> bare HTTP 500
    # on every client login/register. Repair is idempotent and guarded so a
    # hiccup here can never brick startup.
    if db_compat.using_postgres():
        try:
            for table in ("client_tokens", "client_activity_log"):
                id_row = c.execute(
                    "SELECT column_default, is_identity FROM information_schema.columns "
                    "WHERE table_schema=current_schema() AND table_name=? AND column_name='id'",
                    (table,),
                ).fetchone()
                if id_row and not id_row[0] and str(id_row[1] or "NO").upper() != "YES":
                    seq = f"{table}_id_seq"
                    c.execute(f'CREATE SEQUENCE IF NOT EXISTS "{seq}"')
                    c.execute(
                        f"SELECT setval('{seq}', COALESCE((SELECT MAX(id) FROM \"{table}\"), 0) + 1, false)"
                    )
                    c.execute(f'ALTER TABLE "{table}" ALTER COLUMN id SET DEFAULT nextval(\'{seq}\'::regclass)')
                    c.execute(f'ALTER SEQUENCE "{seq}" OWNED BY "{table}".id')
            for table, columns in {
                "client_users": ("created_at", "last_login_at", "last_seen_at"),
                "client_tokens": ("created_at", "revoked_at"),
                "client_activity_log": ("created_at",),
                "client_user_sync": ("updated_at",),
                "client_push_tokens": ("created_at", "last_seen_at", "last_pushed_at"),
                "admin_push_tokens": ("created_at", "last_seen_at"),
                "client_orgs": ("created_at",),
                "client_org_members": ("joined_at",),
                "client_org_join_requests": ("created_at", "decided_at"),
                "client_org_sync": ("updated_at",),
                "client_portal_searches": ("created_at", "finished_at"),
                "client_project_files": ("created_at", "uploaded_at", "trashed_at"),
            }.items():
                for column in columns:
                    type_row = c.execute(
                        "SELECT data_type FROM information_schema.columns "
                        "WHERE table_schema=current_schema() AND table_name=? AND column_name=?",
                        (table, column),
                    ).fetchone()
                    if type_row and str(type_row[0]).lower() == "real":
                        c.execute(
                            f'ALTER TABLE "{table}" ALTER COLUMN "{column}" '
                            f'TYPE DOUBLE PRECISION USING "{column}"::double precision'
                        )
        except Exception as exc:  # noqa: BLE001 - never let a repair failure block boot
            print(f"[init_db] client_* Postgres schema repair skipped: {exc}")

    # Websites where an admin deleted the auto-managed "Bookmarks · <site>" job.
    # client_api._reconcile_bookmark_jobs won't recreate it while a row is here;
    # POST /admin/bookmark-scrape/resume clears it.
    c.execute('''CREATE TABLE IF NOT EXISTS bookmark_scrape_suppressed (
        website_id INTEGER PRIMARY KEY,
        suppressed_at REAL NOT NULL DEFAULT 0
    )''')
    # Legacy: the earlier per-row bookmark-scrape registry is gone (bookmark
    # scraping now lives in saved_custom_jobs). Drop it if an old DB has one.
    c.execute("DROP TABLE IF EXISTS bookmark_scrape_targets")

    conn.commit()


def init_db(_recovery_attempted=False):
    conn = None
    try:
        conn = sqlite3.connect(DB_FILE)
        _init_db_schema(conn)
    except sqlite3.DatabaseError as e:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            conn = None
        if (not _recovery_attempted) and _is_db_corruption_error(e):
            backup_path = _quarantine_corrupt_db(DB_FILE)
            if backup_path:
                log_to_gui(f"Corrupted database detected. Backup saved: {backup_path}")
            else:
                log_to_gui(f"Corrupted database detected at {DB_FILE}. Could not create backup copy.")
            return init_db(_recovery_attempted=True)
        raise
    finally:
        if conn is not None:
            conn.close()

# --- SCRAPER BACKEND ---
class ScraperBackend:
    captcha_solved_in_session = False

    # Persistent headless-browser session for tender-document downloads. Kept
    # alive across download jobs so the portal CAPTCHA is solved once per live
    # session per website, not per download. Rebuilt (and the CAPTCHA re-solved)
    # when the website changes, the browser dies, the portal session goes stale,
    # or it has been idle past download_session_idle_min.
    _download_driver = None
    _download_driver_website = None
    _download_driver_started = 0.0
    _download_driver_last_used = 0.0
    _download_lock = threading.Lock()

    @staticmethod
    def _download_session_idle_seconds():
        return setting_int("download_session_idle_min", 15, minimum=1, maximum=120) * 60

    @staticmethod
    def close_download_session():
        drv = ScraperBackend._download_driver
        ScraperBackend._download_driver = None
        ScraperBackend._download_driver_website = None
        ScraperBackend._download_driver_started = 0.0
        ScraperBackend._download_driver_last_used = 0.0
        ScraperBackend.captcha_solved_in_session = False
        if drv is not None:
            try:
                drv.quit()
            except Exception:
                pass

    @staticmethod
    def close_idle_download_session():
        if ScraperBackend._download_driver is None:
            return
        if time.time() - ScraperBackend._download_driver_last_used > ScraperBackend._download_session_idle_seconds():
            log_to_gui("Closing the idle download browser session.")
            ScraperBackend.close_download_session()

    @staticmethod
    def _download_page_is_stale(driver):
        try:
            title = (driver.title or "").lower()
        except Exception:
            return True
        return "stale session" in title or title.strip() == "error"

    @staticmethod
    def _acquire_download_driver(website_id, base_url):
        """Return a live browser on `base_url` for this website. Reuses the
        cached session when it's the same website, still alive, not idle-expired
        and not showing a stale/error page; otherwise builds a fresh one and
        clears captcha_solved_in_session so the CAPTCHA is solved again.
        Caller holds ScraperBackend._download_lock."""
        drv = ScraperBackend._download_driver
        reusable = (
            drv is not None
            and ScraperBackend._download_driver_website == website_id
            and (time.time() - ScraperBackend._download_driver_last_used
                 <= ScraperBackend._download_session_idle_seconds())
        )
        if reusable:
            try:
                _ = drv.title  # liveness probe
                drv.get(base_url)
                time.sleep(2)
                if not ScraperBackend._download_page_is_stale(drv):
                    ScraperBackend._download_driver_last_used = time.time()
                    return drv
                log_to_gui("Download session went stale; starting a fresh browser and CAPTCHA.")
            except Exception:
                log_to_gui("Download browser was lost; starting a fresh session.")
        ScraperBackend.close_download_session()
        drv = create_browser_driver(register=False)
        drv.get(base_url)
        time.sleep(4)
        ScraperBackend._download_driver = drv
        ScraperBackend._download_driver_website = website_id
        ScraperBackend._download_driver_started = time.time()
        ScraperBackend._download_driver_last_used = time.time()
        ScraperBackend.captcha_solved_in_session = False
        return drv
    captcha_ai_client = None
    captcha_ai_signature = None
    session = None

    # In-process cache of the whole app_settings table. get_setting() is called
    # many times per scraped tender (safe_request, _new_scraper_session,
    # _job_cancel_requested via every log line); without this each call was a
    # fresh remote Postgres connection + SELECT.
    _settings_cache = None
    _settings_cache_at = 0.0
    _settings_lock = threading.Lock()

    @staticmethod
    def add_website_logic(name, url, status_url, portal_type=PORTAL_NIC):
        conn = sqlite3.connect(DB_FILE)
        try:
            conn.execute(
                "INSERT INTO websites (name, url, status_url, portal_type) VALUES (?, ?, ?, ?)",
                (name, url, status_url, portal_type or PORTAL_NIC),
            )
            conn.commit()
            return True
        except Exception as e:
            log_to_gui(f"Error adding website: {e}")
            return False
        finally:
            conn.close()

    @staticmethod
    def delete_website_logic(website_id):
        conn = sqlite3.connect(DB_FILE)
        try:
            conn.execute("DELETE FROM downloaded_files WHERE tender_id IN (SELECT tender_id FROM tenders WHERE website_id=?)", (website_id,))
            conn.execute("DELETE FROM tenders WHERE website_id=?", (website_id,))
            conn.execute("DELETE FROM organizations WHERE website_id=?", (website_id,))
            conn.execute("DELETE FROM websites WHERE id=?", (website_id,))
            conn.commit()
            return True
        except Exception as e:
            log_to_gui(f"Error deleting website: {e}")
            return False
        finally:
            conn.close()

    @staticmethod
    def clear_saved_scraper_details_logic(clear_orgs=False, clear_active=False, clear_archived=False):
        """
        Clears selected scraper data while preserving configured websites.
        - clear_orgs: organizations list/selections
        - clear_active: non-archived tenders (+ their download logs)
        - clear_archived: archived tenders (+ their download logs)
        """
        conn = sqlite3.connect(DB_FILE)
        try:
            c = conn.cursor()
            result = {
                "organizations": 0,
                "active_tenders": 0,
                "archived_tenders": 0,
                "downloaded_files": 0,
            }

            if clear_orgs:
                result["organizations"] = c.execute("SELECT COUNT(*) FROM organizations").fetchone()[0]
                c.execute("DELETE FROM organizations")

            if clear_active:
                active_ids = [r[0] for r in c.execute(
                    "SELECT tender_id FROM tenders WHERE COALESCE(is_archived,0)=0"
                ).fetchall() if r and r[0]]
                result["active_tenders"] = c.execute(
                    "SELECT COUNT(*) FROM tenders WHERE COALESCE(is_archived,0)=0"
                ).fetchone()[0]
                if active_ids:
                    q = ",".join("?" for _ in active_ids)
                    result["downloaded_files"] += c.execute(
                        f"SELECT COUNT(*) FROM downloaded_files WHERE tender_id IN ({q})",
                        tuple(active_ids)
                    ).fetchone()[0]
                    c.execute(f"DELETE FROM downloaded_files WHERE tender_id IN ({q})", tuple(active_ids))
                c.execute("DELETE FROM tenders WHERE COALESCE(is_archived,0)=0")

            if clear_archived:
                arch_ids = [r[0] for r in c.execute(
                    "SELECT tender_id FROM tenders WHERE COALESCE(is_archived,0)=1"
                ).fetchall() if r and r[0]]
                result["archived_tenders"] = c.execute(
                    "SELECT COUNT(*) FROM tenders WHERE COALESCE(is_archived,0)=1"
                ).fetchone()[0]
                if arch_ids:
                    q = ",".join("?" for _ in arch_ids)
                    result["downloaded_files"] += c.execute(
                        f"SELECT COUNT(*) FROM downloaded_files WHERE tender_id IN ({q})",
                        tuple(arch_ids)
                    ).fetchone()[0]
                    c.execute(f"DELETE FROM downloaded_files WHERE tender_id IN ({q})", tuple(arch_ids))
                c.execute("DELETE FROM tenders WHERE COALESCE(is_archived,0)=1")

            conn.commit()
            return result
        except Exception as e:
            log_to_gui(f"Error clearing saved scraper details: {e}")
            return None
        finally:
            conn.close()

    @staticmethod
    def get_websites():
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("SELECT id, name, url, status_url, COALESCE(portal_type, 'nic') FROM websites")
        rows = c.fetchall()
        conn.close()
        return {
            row[0]: {"name": row[1], "url": row[2], "status_url": row[3], "portal_type": row[4]}
            for row in rows
        }

    @staticmethod
    def website_portal_type(website_id):
        try:
            conn = sqlite3.connect(DB_FILE)
            try:
                row = conn.execute(
                    "SELECT COALESCE(portal_type, 'nic') FROM websites WHERE id=?", (int(website_id),)
                ).fetchone()
            finally:
                conn.close()
        except Exception:
            return PORTAL_NIC
        return str(row[0] or PORTAL_NIC) if row else PORTAL_NIC

    @staticmethod
    def tender_portal_type(tender_db_id):
        try:
            conn = sqlite3.connect(DB_FILE)
            try:
                row = conn.execute(
                    "SELECT COALESCE(w.portal_type, 'nic') FROM tenders t JOIN websites w ON w.id=t.website_id "
                    "WHERE t.id=?",
                    (int(tender_db_id),),
                ).fetchone()
            finally:
                conn.close()
        except Exception:
            return PORTAL_NIC
        return str(row[0] or PORTAL_NIC) if row else PORTAL_NIC

    @staticmethod
    def _nprocure():
        from scrapers import nprocure
        return nprocure

    @staticmethod
    def _nggepnic():
        from scrapers import nggepnic
        return nggepnic

    @staticmethod
    def safe_request(url):
        """Performs a request with automatic session refreshing if stale."""
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return None
        attempts = setting_int("retry_attempts", 3, minimum=1, maximum=10)
        backoff = setting_int("retry_backoff_s", 3, minimum=0, maximum=300)
        timeout = setting_int("page_load_timeout_s", 45, minimum=5, maximum=300)
        for attempt in range(attempts):
            check_job_cancelled()
            if ScraperBackend.session is None:
                ScraperBackend.session = _new_scraper_session()
            try:
                response = ScraperBackend.session.get(url, timeout=timeout)
                response.raise_for_status()

                is_stale = False
                try:
                    soup = BeautifulSoup(response.text, 'html.parser')
                    if soup.title and ("Stale Session" in soup.title.text or "Error" in soup.title.text):
                        is_stale = True
                except Exception:
                    if "Stale Session" in response.text:
                        is_stale = True

                if is_stale:
                    log_to_gui("Stale session detected. Refreshing...")
                    if 'app?' in url:
                        base_part = url.split('app?')[0]
                        refresh_url = base_part + 'app?page=FrontEndTendersByOrganisation&service=page'
                    else:
                        parsed = urlparse(url)
                        refresh_url = f"{parsed.scheme}://{parsed.netloc}/nicgep/app?page=FrontEndTendersByOrganisation&service=page"
                    ScraperBackend.session.get(refresh_url, timeout=timeout)
                    time.sleep(min(2, backoff))
                    response = ScraperBackend.session.get(url, timeout=timeout)
                    response.raise_for_status()
                return response
            except Exception as e:
                ScraperBackend.session = _new_scraper_session()
                if attempt + 1 >= attempts:
                    log_to_gui(f"Request failed after {attempts} attempt(s): {e}")
                    return None
                delay = min(backoff * (attempt + 1), 15)
                log_to_gui(f"Request failed ({attempt + 1}/{attempts}); retrying in {delay}s: {e}")
                deadline = time.time() + delay
                while time.time() < deadline:
                    check_job_cancelled()
                    time.sleep(min(0.5, max(0.0, deadline - time.time())))
        return None

    @staticmethod
    def validate_captcha_ai_config(config):
        """Verify a Gemini CAPTCHA config is usable. Raises ValueError with a
        user-facing message when the key is rejected or the model is unavailable.
        Called from the settings save path so a bad key is caught at entry time,
        not mid-download. Only Gemini is checked; other providers are a no-op."""
        provider = str(config.get("provider") or "").strip().lower()
        if provider != "gemini":
            return
        api_key = str(config.get("api_key") or "").strip()
        model = str(config.get("model") or "").strip().split("/")[-1]
        if not api_key:
            raise ValueError("Enter a Gemini API key.")
        if not model:
            raise ValueError("Enter a Gemini model, e.g. gemini-2.5-flash.")
        if not ensure_scraper_dependencies() or genai is None:
            raise ValueError("CAPTCHA AI libraries are unavailable on this server.")
        try:
            genai.configure(api_key=api_key)
            names = {
                str(getattr(m, "name", "")).split("/")[-1]
                for m in genai.list_models()
                if "generateContent" in getattr(m, "supported_generation_methods", [])
            }
        except Exception as e:
            text = str(e).lower()
            if any(s in text for s in (
                "api_key_invalid", "api key not valid", "invalid api key",
                "permission_denied", "unauthenticated", " 400", " 401", " 403",
            )):
                raise ValueError("Google rejected this Gemini API key.")
            raise ValueError(
                "Could not reach Gemini to verify the key — check connectivity and try again."
            )
        if names and model not in names:
            hint = ", ".join(sorted(n for n in names if n.startswith("gemini"))[:6]) or "gemini-3.6-flash"
            raise ValueError(f"Model '{model}' isn't available for this key. Try one of: {hint}")
        # list_models() also returns models that 404 on generate ("no longer
        # available to new users"), so probe the model with a tiny request.
        try:
            genai.GenerativeModel(model).generate_content("ok")
        except Exception as e:
            text = str(e).lower()
            if "429" in text or "quota" in text or "rate limit" in text:
                return  # real model, just rate-limited right now
            if any(s in text for s in ("api_key_invalid", "api key not valid", "unauthenticated", " 401", " 403")):
                raise ValueError("Google rejected this Gemini API key.")
            if "404" in text or "not found" in text or "no longer available" in text or "not supported" in text:
                short = str(e).split("Please update")[0].strip().rstrip(".")
                raise ValueError(f"Model '{model}' can't be used with this key ({short}). Try gemini-3.6-flash.")
            raise ValueError(f"Model '{model}' could not be verified: {str(e)[:160]}")

    @staticmethod
    def get_captcha_ai_config():
        provider = str(os.getenv("CAPTCHA_AI_PROVIDER", "") or ScraperBackend.get_setting("captcha_ai_provider", "") or "").strip().lower()
        api_key = str(os.getenv("CAPTCHA_AI_API_KEY", "") or ScraperBackend.get_setting("captcha_ai_api_key", "") or "").strip()
        model = str(os.getenv("CAPTCHA_AI_MODEL", "") or ScraperBackend.get_setting("captcha_ai_model", "") or "").strip()
        endpoint = str(os.getenv("CAPTCHA_AI_ENDPOINT", "") or ScraperBackend.get_setting("captcha_ai_endpoint", "") or "").strip().rstrip("/")

        legacy_google_key = GOOGLE_API_KEY or str(ScraperBackend.get_setting("google_api_key", "") or "").strip()
        if not provider and legacy_google_key:
            provider = "gemini"
        if provider == "gemini" and not api_key:
            api_key = legacy_google_key

        aliases = {
            "off": "manual",
            "disabled": "manual",
            "none": "manual",
            "chatgpt": "openai",
            "claude": "anthropic",
            "custom": "openai-compatible",
            "openai_compatible": "openai-compatible",
        }
        provider = aliases.get(provider, provider or "manual")
        if not endpoint and provider == "openai":
            endpoint = "https://api.openai.com/v1/chat/completions"
        elif not endpoint and provider == "anthropic":
            endpoint = "https://api.anthropic.com/v1/messages"
        return {
            "provider": provider,
            "api_key": api_key,
            "model": model,
            "endpoint": endpoint,
        }

    @staticmethod
    def _extract_captcha_text(value):
        text = re.sub(r"[^a-zA-Z0-9]", "", str(value or "").strip())
        return text if len(text) == 6 else None

    @staticmethod
    def _solve_captcha_with_gemini(image_data, config):
        if genai is None or Image is None:
            return None
        signature = ("gemini", config["api_key"], config["model"])
        if ScraperBackend.captcha_ai_client is None or ScraperBackend.captcha_ai_signature != signature:
            genai.configure(api_key=config["api_key"])
            ScraperBackend.captcha_ai_client = genai.GenerativeModel(config["model"])
            ScraperBackend.captcha_ai_signature = signature
        image = Image.open(io.BytesIO(image_data))
        response = ScraperBackend.captcha_ai_client.generate_content(
            [
                "Extract the 6 alphanumeric characters from this CAPTCHA image. Return only the characters.",
                image,
            ],
            request_options={"timeout": 60},
        )
        return ScraperBackend._extract_captcha_text(getattr(response, "text", ""))

    @staticmethod
    def _solve_captcha_with_openai_compatible(image_data, config):
        endpoint = config["endpoint"]
        if not endpoint:
            raise ValueError("CAPTCHA AI endpoint is required for an OpenAI-compatible provider.")
        image_base64 = base64.b64encode(image_data).decode("ascii")
        response = requests.post(
            endpoint,
            headers={
                "Authorization": f"Bearer {config['api_key']}",
                "Content-Type": "application/json",
            },
            json={
                "model": config["model"],
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Extract the 6 alphanumeric characters from this CAPTCHA image. Return only the characters."},
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_base64}"}},
                        ],
                    }
                ],
                "temperature": 0,
                "max_tokens": 20,
            },
            timeout=60,
        )
        response.raise_for_status()
        payload = response.json()
        content = (((payload.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        if isinstance(content, list):
            content = " ".join(str(item.get("text") or "") for item in content if isinstance(item, dict))
        return ScraperBackend._extract_captcha_text(content)

    @staticmethod
    def _solve_captcha_with_anthropic(image_data, config):
        endpoint = config["endpoint"]
        if not endpoint:
            raise ValueError("CAPTCHA AI endpoint is required for Anthropic.")
        image_base64 = base64.b64encode(image_data).decode("ascii")
        response = requests.post(
            endpoint,
            headers={
                "x-api-key": config["api_key"],
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json={
                "model": config["model"],
                "max_tokens": 20,
                "temperature": 0,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Extract the 6 alphanumeric characters from this CAPTCHA image. Return only the characters."},
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": "image/png",
                                    "data": image_base64,
                                },
                            },
                        ],
                    }
                ],
            },
            timeout=60,
        )
        response.raise_for_status()
        payload = response.json()
        content = payload.get("content") or []
        text = " ".join(
            str(item.get("text") or "")
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        )
        return ScraperBackend._extract_captcha_text(text)

    @staticmethod
    def local_ocr_attempts():
        """How many of a solve's first automatic tries use the on-server OCR (captcha_ocr.py):
        setting captcha_ocr_attempts (default 3) when captcha_ocr_enabled is on, else 0."""
        if not setting_bool("captcha_ocr_enabled", True):
            return 0
        try:
            import captcha_ocr
        except Exception:
            return 0
        if not captcha_ocr.available():
            return 0
        return setting_int("captcha_ocr_attempts", 3, minimum=0, maximum=10)

    @staticmethod
    def local_llm_attempts():
        """Tries with the local vision LLM (captcha_llm.py, Ollama on the operator's Mac) before
        the on-server OCR: setting captcha_llm_attempts (default 3) when captcha_llm_endpoint is
        set and the endpoint wasn't found unreachable in the last few minutes, else 0."""
        if not str(ScraperBackend.get_setting("captcha_llm_endpoint", "") or "").strip():
            return 0
        import captcha_llm
        if not captcha_llm.available_now():
            return 0
        return setting_int("captcha_llm_attempts", 3, minimum=0, maximum=10)

    @staticmethod
    def captcha_attempt_source(attempt, llm_attempts=None, ocr_attempts=None):
        """Which solver answers automatic try ``attempt`` (1-based): 'LLM', 'OCR' or 'AI'."""
        llm = ScraperBackend.local_llm_attempts() if llm_attempts is None else int(llm_attempts)
        ocr = ScraperBackend.local_ocr_attempts() if ocr_attempts is None else int(ocr_attempts)
        if int(attempt) <= llm:
            return "LLM"
        if int(attempt) <= llm + ocr:
            return "OCR"
        return "AI"

    @staticmethod
    def auto_captcha_attempts(ai_attempts):
        """Automatic tries before a person is asked: local LLM tries, on-server OCR tries, then
        ``ai_attempts`` with the configured AI provider (none when the provider is 'manual')."""
        provider = ScraperBackend.get_captcha_ai_config()["provider"]
        return (ScraperBackend.local_llm_attempts() + ScraperBackend.local_ocr_attempts()
                + (0 if provider == "manual" else int(ai_attempts)))

    @staticmethod
    def solve_captcha_with_ai(image_data, attempt=None, llm_attempts=None, ocr_attempts=None):
        """``attempt`` (1-based, optional): the first local_llm_attempts() tries go to the local
        vision LLM, the next local_ocr_attempts() to the on-server OCR, later ones (or when those
        read nothing) to the AI provider. ``llm_attempts`` / ``ocr_attempts`` pin the split for
        one solve (the caller computed them once). Callers that pass no ``attempt`` (the old NIC
        Selenium flow) go straight to the provider."""
        source = (ScraperBackend.captcha_attempt_source(attempt, llm_attempts, ocr_attempts)
                  if attempt is not None else "AI")
        if source == "LLM":
            import captcha_llm
            text, note = captcha_llm.read(
                image_data,
                ScraperBackend.get_setting("captcha_llm_endpoint", ""),
                ScraperBackend.get_setting("captcha_llm_model", captcha_llm.DEFAULT_MODEL) or captcha_llm.DEFAULT_MODEL,
                timeout_s=setting_int("captcha_llm_timeout_s", 30, minimum=5, maximum=300),
                expected_length=setting_int("captcha_answer_length", 6, minimum=0, maximum=12),
            )
            if text:
                log_to_gui(f"CAPTCHA read by the local LLM (try {int(attempt)}).")
                return text
            log_to_gui(f"Local LLM could not read this CAPTCHA: {note}.")
            return None
        if source == "OCR":
            import captcha_ocr
            text = captcha_ocr.read(image_data, case_fix=setting_bool("captcha_ocr_case_fix", False))
            if text:
                log_to_gui(f"CAPTCHA read by on-server OCR (try {int(attempt)}).")
                return text
            log_to_gui("On-server OCR could not read this CAPTCHA.")
            return None
        if not ensure_scraper_dependencies():
            return None
        config = ScraperBackend.get_captcha_ai_config()
        provider = config["provider"]
        if provider == "manual":
            return None
        if not config["api_key"] or not config["model"]:
            log_to_gui("CAPTCHA AI requires both an API key and model. Manual input will be requested.")
            return None
        try:
            if provider == "gemini":
                return ScraperBackend._solve_captcha_with_gemini(image_data, config)
            if provider in {"openai", "openai-compatible"}:
                return ScraperBackend._solve_captcha_with_openai_compatible(image_data, config)
            if provider == "anthropic":
                return ScraperBackend._solve_captcha_with_anthropic(image_data, config)
            log_to_gui(f"Unsupported CAPTCHA AI provider '{provider}'. Manual input will be requested.")
            return None
        except Exception as e:
            log_to_gui(f"CAPTCHA AI ({provider}) error: {e}")
            return None

    @staticmethod
    def handle_captcha_interaction(driver, context, submit_id="Submit", is_download=False, accept_no_records=False):
        if not ensure_scraper_dependencies():
            return False
        submitted = [False]

        def _status_table_visible():
            # accept_no_records (portal search by tender ID): a "no records"
            # answer also means the captcha was accepted -- the tender just
            # isn't on this portal.
            # Only after a submit: the blank search page may already say so.
            if accept_no_records and submitted[0] and ScraperBackend._portal_says_no_records(driver):
                return True
            try:
                table = driver.find_element(By.ID, "tabList")
                if not table.is_displayed():
                    return False
                rows = table.find_elements(By.XPATH, ".//tr[contains(@class, 'even') or contains(@class, 'odd')]")
                return len(rows) > 0
            except Exception:
                return False

        # If session CAPTCHA was solved already, try submitting directly first.
        if ScraperBackend.captcha_solved_in_session:
            try:
                btn = driver.find_element(By.ID, submit_id)
                submitted[0] = True
                driver.execute_script("arguments[0].click();", btn)
                time.sleep(2)
                if _status_table_visible():
                    return True
                # Session may have expired; fall through to solve CAPTCHA again.
                if len(driver.find_elements(By.ID, "captchaImage")) > 0:
                    ScraperBackend.captcha_solved_in_session = False
            except Exception:
                ScraperBackend.captcha_solved_in_session = False

        # If result table is already visible, treat as solved for this session.
        if _status_table_visible():
            ScraperBackend.captcha_solved_in_session = True
            return True
        try:
            captcha_img = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "captchaImage")))
        except:
            log_to_gui(f"No CAPTCHA found for {context}.")
            return True

        max_retries = setting_int("captcha_handover_after_attempts", 2, minimum=1, maximum=10)
        for attempt in range(max_retries):
            try:
                captcha_input = driver.find_element(By.ID, "captchaText")
                btn = driver.find_element(By.ID, submit_id)
                img_data = captcha_img.screenshot_as_png

                # Try the configured AI provider first (auto attempts).
                solution = ScraperBackend.solve_captcha_with_ai(img_data)
                if not solution:
                    log_to_gui(f"CAPTCHA auto-solve failed for {context}. Retrying ({attempt + 1}/{max_retries})...")
                    try:
                        captcha_img = driver.find_element(By.ID, "captchaImage")
                    except Exception:
                        pass
                    continue

                captcha_input.clear()
                captcha_input.send_keys(solution)
                submitted[0] = True
                driver.execute_script("arguments[0].click();", btn)
                time.sleep(3)
                
                # Check success: either result table loaded or CAPTCHA image disappeared.
                if _status_table_visible() or len(driver.find_elements(By.ID, "captchaImage")) == 0:
                    log_to_gui("CAPTCHA Solved!")
                    ScraperBackend.captcha_solved_in_session = True
                    return True
                else:
                    log_to_gui("CAPTCHA Failed. Retrying...")
                    captcha_img = driver.find_element(By.ID, "captchaImage") # Re-find
            except Exception as e:
                log_to_gui(f"Captcha Error: {e}")
        if not setting_bool("captcha_manual_fallback", True):
            log_to_gui(f"Manual CAPTCHA fallback is disabled for {context}.")
            return False
        # Manual fallback after configured automatic attempts.
        try:
            if is_download:
                manual_attempts = 5
            else:
                manual_attempts = setting_int("retry_attempts", 3, minimum=1, maximum=10)
            manual_wait = setting_int("captcha_manual_wait_s", 180, minimum=10, maximum=900)
            for manual_try in range(manual_attempts):
                try:
                    captcha_input = driver.find_element(By.ID, "captchaText")
                    btn = driver.find_element(By.ID, submit_id)
                    img_data = driver.find_element(By.ID, "captchaImage").screenshot_as_png
                except Exception:
                    log_to_gui(f"Could not load CAPTCHA image for manual input ({context}).")
                    return False

                log_to_gui(
                    f"Requesting Manual CAPTCHA for {context} "
                    f"(manual try {manual_try + 1}/{manual_attempts})..."
                )
                solution = request_manual_captcha(img_data, context=context, timeout=manual_wait)
                if solution is None:
                    log_to_gui(f"Manual CAPTCHA timed out for {context}.")
                    return False
                if not solution:
                    return False  # user cancelled

                captcha_input.clear()
                captcha_input.send_keys(solution)
                submitted[0] = True
                driver.execute_script("arguments[0].click();", btn)
                time.sleep(3)
                if _status_table_visible() or len(driver.find_elements(By.ID, "captchaImage")) == 0:
                    log_to_gui("CAPTCHA Solved (manual)!")
                    ScraperBackend.captcha_solved_in_session = True
                    return True
                log_to_gui("Manual CAPTCHA incorrect. Retrying manual input...")
            return False
        except Exception as e:
            log_to_gui(f"Captcha manual fallback error: {e}")
            return False

    @staticmethod
    def ensure_download_tables():
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS downloaded_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tender_id TEXT,
            file_name TEXT,
            file_type TEXT DEFAULT 'document',
            source_url TEXT,
            local_path TEXT,
            downloaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        download_migrations = [
            ("file_type", "TEXT DEFAULT 'document'"),
            ("source_url", "TEXT"),
            ("local_path", "TEXT"),
            ("tender_db_id", "INTEGER"),
            ("source_fingerprint", "TEXT"),
            ("content_sha256", "TEXT"),
            ("drive_file_id", "TEXT"),
            ("download_status", "TEXT DEFAULT 'complete'"),
            ("first_downloaded_at", "REAL"),
            ("last_checked_at", "REAL"),
            ("last_error", "TEXT"),
            ("file_size_bytes", "INTEGER"),
            ("seen_count", "INTEGER DEFAULT 0"),
            ("pushed_to_cloud_at", "REAL"),
        ]
        for col, ddl in download_migrations:
            try:
                c.execute(f"ALTER TABLE downloaded_files ADD COLUMN {col} {ddl}")
            except sqlite3.OperationalError:
                pass
        c.execute("DROP INDEX IF EXISTS idx_downloaded_file_unique")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_downloaded_file_unique ON downloaded_files(tender_id, file_name, file_type)")
        now_epoch = time.time()
        c.execute(
            "UPDATE downloaded_files SET tender_db_id=(SELECT id FROM tenders "
            "WHERE UPPER(TRIM(COALESCE(tenders.tender_id,'')))="
            "UPPER(TRIM(COALESCE(downloaded_files.tender_id,''))) ORDER BY id DESC LIMIT 1) "
            "WHERE tender_db_id IS NULL"
        )
        c.execute(
            "UPDATE downloaded_files SET first_downloaded_at=COALESCE(first_downloaded_at, ?), "
            "last_checked_at=COALESCE(last_checked_at, first_downloaded_at, ?), "
            "download_status=COALESCE(NULLIF(download_status,''),'complete')",
            (now_epoch, now_epoch),
        )
        ledger_rows = c.execute(
            "SELECT id,tender_db_id,file_name,file_type,content_sha256 FROM downloaded_files "
            "WHERE tender_db_id IS NOT NULL ORDER BY id DESC"
        ).fetchall()
        seen_ledger_keys = set()
        duplicate_ledger_ids = []
        for row in ledger_rows:
            digest = str(row[4] or "").strip().lower()
            name_key = (int(row[1]), "name", str(row[2]), str(row[3] or "document"))
            hash_key = (int(row[1]), "hash", digest) if digest else None
            if name_key in seen_ledger_keys or (hash_key and hash_key in seen_ledger_keys):
                duplicate_ledger_ids.append((int(row[0]),))
            else:
                seen_ledger_keys.add(name_key)
                if hash_key:
                    seen_ledger_keys.add(hash_key)
        if duplicate_ledger_ids:
            c.executemany("DELETE FROM downloaded_files WHERE id=?", duplicate_ledger_ids)
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_downloaded_file_tender_unique "
            "ON downloaded_files(tender_db_id, file_name, file_type) WHERE tender_db_id IS NOT NULL"
        )
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_downloaded_file_content_unique "
            "ON downloaded_files(tender_db_id, content_sha256) "
            "WHERE tender_db_id IS NOT NULL AND content_sha256 IS NOT NULL AND TRIM(content_sha256)!=''"
        )
        conn.commit()
        conn.close()

    @staticmethod
    def get_downloaded_file_log(tender_id):
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("SELECT file_name FROM downloaded_files WHERE tender_id=?", (str(tender_id),))
        rows = c.fetchall()
        conn.close()
        return {r[0] for r in rows}

    @staticmethod
    def log_downloaded_file(
        tender_id, file_name, file_type="document", source_url=None, local_path=None,
        content_sha256=None, download_status="complete", last_error=None, file_size_bytes=None,
        conn=None,
    ):
        owns_conn = conn is None
        if owns_conn:
            conn = sqlite3.connect(DB_FILE)
        canonical_id = ScraperBackend.canonical_tender_id(tender_id)
        tender_row = conn.execute(
            "SELECT id FROM tenders WHERE normalized_tender_id=? ORDER BY id DESC LIMIT 1",
            (canonical_id,),
        ).fetchone()
        tender_db_id = int(tender_row[0]) if tender_row else None
        source_fingerprint = ScraperBackend.normalize_tender_url(source_url) if source_url else None
        drive_file_id = None
        if str(local_path or "").startswith("gdrive://"):
            drive_file_id = str(local_path).split("gdrive://", 1)[1].split("/", 1)[0] or None
        now_epoch = time.time()
        digest = str(content_sha256 or "").strip().lower() or None
        existing = None
        if tender_db_id is not None and digest:
            existing = conn.execute(
                "SELECT id FROM downloaded_files WHERE tender_db_id=? AND LOWER(COALESCE(content_sha256,''))=? "
                "ORDER BY id DESC LIMIT 1",
                (tender_db_id, digest),
            ).fetchone()
        if not existing and tender_db_id is not None:
            existing = conn.execute(
                "SELECT id FROM downloaded_files WHERE tender_db_id=? AND file_name=? AND file_type=? "
                "ORDER BY id DESC LIMIT 1",
                (tender_db_id, str(file_name), str(file_type)),
            ).fetchone()
        if not existing:
            existing = conn.execute(
                "SELECT id FROM downloaded_files WHERE UPPER(TRIM(COALESCE(tender_id,'')))=? "
                "AND file_name=? AND file_type=? ORDER BY id DESC LIMIT 1",
                (canonical_id, str(file_name), str(file_type)),
            ).fetchone()
        if existing:
            ledger_id = int(existing[0])
            conn.execute(
                "UPDATE downloaded_files SET tender_id=?,tender_db_id=?,source_url=?,source_fingerprint=?,"
                "local_path=COALESCE(?,local_path),content_sha256=COALESCE(?,content_sha256),"
                "drive_file_id=COALESCE(?,drive_file_id),download_status=?,last_checked_at=?,last_error=?,"
                "file_size_bytes=COALESCE(?,file_size_bytes),seen_count=COALESCE(seen_count,0)+1,"
                "downloaded_at=CURRENT_TIMESTAMP WHERE id=?",
                (
                    canonical_id, tender_db_id, source_url, source_fingerprint, local_path, digest,
                    drive_file_id, str(download_status or "complete"), now_epoch, last_error,
                    file_size_bytes, ledger_id,
                ),
            )
        else:
            cur = conn.execute(
                "INSERT INTO downloaded_files "
                "(tender_id,tender_db_id,file_name,file_type,source_url,source_fingerprint,local_path,"
                "content_sha256,drive_file_id,download_status,first_downloaded_at,last_checked_at,last_error,"
                "file_size_bytes,seen_count) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                (
                    canonical_id, tender_db_id, str(file_name), str(file_type), source_url,
                    source_fingerprint, local_path, digest, drive_file_id,
                    str(download_status or "complete"), now_epoch, now_epoch, last_error, file_size_bytes,
                ),
            )
            ledger_id = int(cur.lastrowid)
        conn.commit()
        if owns_conn:
            conn.close()
        return ledger_id

    @staticmethod
    def downloaded_content_reference(tender_id, content_sha256):
        digest = str(content_sha256 or "").strip().lower()
        if not digest:
            return None
        conn = sqlite3.connect(DB_FILE)
        row = conn.execute(
            "SELECT local_path FROM downloaded_files WHERE "
            "UPPER(TRIM(COALESCE(tender_id,'')))=? AND LOWER(COALESCE(content_sha256,''))=? "
            "AND COALESCE(download_status,'complete')='complete' "
            "AND COALESCE(local_path,'')!='' ORDER BY id DESC LIMIT 1",
            (ScraperBackend.canonical_tender_id(tender_id), digest),
        ).fetchone()
        conn.close()
        reference = str(row[0] or "").strip() if row else ""
        if not reference:
            return None
        if reference.startswith("gdrive://"):
            try:
                return reference if storage_runtime.drive_storage.reference_exists(reference) else None
            except Exception:
                return None
        return reference if os.path.isfile(reference) else None

    @staticmethod
    def should_skip_file(tender_id, file_name, file_path, source_url=None, file_type="document"):
        # A client "redownload" job: files already logged complete may still be
        # empty/corrupt (e.g. saved while a captcha was unsolved), so nothing is
        # skipped. log_downloaded_file overwrites the existing rows on success.
        if getattr(_job_runtime, "force_redownload", False):
            return False
        file_name = str(file_name)
        conn = sqlite3.connect(DB_FILE)
        row = conn.execute(
            "SELECT id,source_fingerprint FROM downloaded_files "
            "WHERE UPPER(TRIM(COALESCE(tender_id,'')))=? AND file_name=? AND file_type=? "
            "AND COALESCE(download_status,'complete')='complete' ORDER BY id DESC LIMIT 1",
            (ScraperBackend.canonical_tender_id(tender_id), file_name, str(file_type)),
        ).fetchone()
        conn.close()
        storage = storage_runtime.active_document_storage()
        if row and source_url:
            current_fingerprint = ScraperBackend.normalize_tender_url(source_url)
            stored_fingerprint = str(row[1] or "")
            if stored_fingerprint and stored_fingerprint != current_fingerprint:
                return False
        if storage.remote:
            if not row:
                return False
            exists = storage.exists(
                file_path,
                str(tender_id or ""),
                file_name,
                ScraperBackend.get_setting("storage_prefix", "tenders/"),
            )
        else:
            exists = os.path.exists(file_path)
        if exists and not row:
            # Backfill legacy files into DB log on first encounter.
            ScraperBackend.log_downloaded_file(
                tender_id, file_name, file_type=file_type, source_url=source_url, local_path=file_path,
            )
            return True
        if exists and row:
            conn = sqlite3.connect(DB_FILE)
            conn.execute(
                "UPDATE downloaded_files SET last_checked_at=?,seen_count=COALESCE(seen_count,0)+1 WHERE id=?",
                (time.time(), int(row[0])),
            )
            conn.commit()
            conn.close()
        return bool(exists and row)

    @staticmethod
    def refresh_selenium_session(driver, init_url, tender_url):
        if not ensure_scraper_dependencies():
            return False
        # The portal session is gone, so whatever CAPTCHA was solved for it is
        # gone too — force the next handle_captcha_interaction to solve again.
        ScraperBackend.captcha_solved_in_session = False
        try:
            driver.get(init_url)
            time.sleep(2)
            driver.get(tender_url)
            time.sleep(2)
            title = (driver.title or "").lower()
            return not ("stale session" in title or title.strip() == "error")
        except Exception:
            return False

    @staticmethod
    def open_tender_page_with_recovery(driver, init_url, tender_url):
        if not ensure_scraper_dependencies():
            return False
        driver.get(tender_url)
        time.sleep(2)
        title = (driver.title or "").lower()
        if "stale session" in title or title.strip() == "error":
            log_to_gui("Stale session detected. Reinitializing Selenium session...")
            if not ScraperBackend.refresh_selenium_session(driver, init_url, tender_url):
                return False
        return True

    @staticmethod
    def _wait_for_href(driver, by, locator, timeout=15, poll=0.5):
        # Some NIC-GEP pages render a download anchor (e.g. DirectLink_0) before its
        # href is actually populated — right after a captcha submit or a fresh page
        # load. Waiting only for element presence can hand back that stale/empty
        # href; poll until the href itself is populated instead.
        deadline = time.time() + timeout
        element = None
        href = ""
        placeholders = {"", "#", "javascript:void(0)", "javascript:void(0);", "javascript:;"}
        while time.time() < deadline:
            try:
                element = driver.find_element(by, locator)
                href = (element.get_attribute('href') or "").strip()
                if href.lower() not in placeholders:
                    return element, href
            except Exception:
                pass
            href = ""
            time.sleep(poll)
        return element, href

    @staticmethod
    def fetch_organisations_logic(website_id):
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NPROCURE:
            return ScraperBackend._nprocure().fetch_organisations(website_id)
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NGGEPNIC:
            return ScraperBackend._nggepnic().fetch_organisations(website_id)
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return False
        websites = ScraperBackend.get_websites()
        if website_id not in websites: return
        site_data = websites[website_id]
        url = site_data['url']
        
        log_to_gui(f"Fetching organizations from {url}...")
        try:
            response = ScraperBackend.safe_request(url)
            if not response: return False
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Logic from tender_scraper.py
            org_name_header = soup.find('td', string='Organisation Name')
            if not org_name_header:
                log_to_gui("Could not find Organisation Name header.")
                return

            table = org_name_header.find_parent('table')
            rows = table.find_all('tr')
            
            conn = sqlite3.connect(DB_FILE)
            c = conn.cursor()

            count = 0
            seen_names = set()
            now = time.time()
            for row in rows:
                cols = row.find_all('td')
                if len(cols) > 2 and cols[0].text.strip().isdigit():
                    site_order = int(cols[0].text.strip())
                    org_name = cols[1].text.strip()
                    tender_count = cols[2].text.strip()
                    link = cols[2].find('a')['href'] if cols[2].find('a') else ""
                    full_link = urljoin(url, link)
                    seen_names.add(org_name)

                    # Insert or Ignore (to preserve selection status if exists)
                    # We use INSERT OR IGNORE then UPDATE to update details but keep selection
                    c.execute("SELECT id FROM organizations WHERE website_id=? AND name=?", (website_id, org_name))
                    exists = c.fetchone()

                    if exists:
                        c.execute(
                            "UPDATE organizations SET tender_count=?, tenders_url=?, is_available=1, last_seen_at=?, "
                            "site_order=? WHERE id=?",
                            (tender_count, full_link, now, site_order, exists[0]),
                        )
                    else:
                        c.execute(
                            "INSERT INTO organizations (website_id, name, tender_count, tenders_url, is_available, "
                            "last_seen_at, site_order) VALUES (?, ?, ?, ?, 1, ?, ?)",
                            (website_id, org_name, tender_count, full_link, now, site_order),
                        )
                    count += 1

            # Anything previously known for this website but absent from this
            # fresh scrape has disappeared from the site's own organisation
            # listing — flag it rather than deleting the row (preserves
            # bookmarks/history), mirroring archive_missing_tenders_for_org's
            # seen-set diff for tenders. Guarded on a non-empty pass so a
            # parse/site error can't wipe every org for this website.
            if seen_names:
                placeholders = ",".join("?" for _ in seen_names)
                c.execute(
                    f"UPDATE organizations SET is_available=0 WHERE website_id=? AND name NOT IN ({placeholders})",
                    (website_id, *seen_names),
                )

            conn.commit()
            conn.close()
            log_to_gui(f"Updated {count} organizations for {site_data['name']}")
            return True
        except Exception as e:
            log_to_gui(f"Error fetching orgs: {e}")
            return False

    @staticmethod
    def get_detail_by_label(soup_obj, label_variations, allow_contains=True):
        def norm(s):
            return " ".join((s or "").replace(":", " ").split()).lower()

        targets = [norm(v) for v in label_variations]
        caption_cells = soup_obj.find_all('td', class_=lambda c: c and 'td_caption' in c)

        # Primary path: exact label match in caption td -> immediate field sibling td.
        for label_td in caption_cells:
            label_text = norm(label_td.get_text(" ", strip=True))
            if label_text in targets:
                value_td = label_td.find_next_sibling('td')
                if value_td:
                    val = value_td.get_text(" ", strip=True)
                    if val:
                        return val

        # Secondary path: exact label match in explicit <b>/<strong> label nodes.
        for tag in soup_obj.find_all(['b', 'strong']):
            text = norm(tag.get_text(" ", strip=True))
            if text in targets:
                label_td = tag.find_parent('td')
                if label_td:
                    value_td = label_td.find_next_sibling('td')
                    if value_td:
                        val = value_td.get_text(" ", strip=True)
                        if val:
                            return val

        if allow_contains:
            # Contains-based fallback for portals that append extra caption text.
            for label_td in caption_cells:
                label_text = norm(label_td.get_text(" ", strip=True))
                if any(t in label_text for t in targets):
                    value_td = label_td.find_next_sibling('td')
                    if value_td:
                        val = value_td.get_text(" ", strip=True)
                        if val:
                            return val
            # Generic td fallback as last resort.
            for td in soup_obj.find_all('td'):
                text = norm(td.get_text(" ", strip=True))
                if any(t in text for t in targets):
                    value_td = td.find_next_sibling('td')
                    if value_td:
                        val = value_td.get_text(" ", strip=True)
                        if val:
                            return val
        return None

    @staticmethod
    def _count_document_table_rows(soup, table_id):
        table = soup.find('table', id=table_id)
        if not table:
            return 0
        count = 0
        for tr in table.find_all('tr'):
            cell = tr.find('td')
            if cell and cell.get_text(strip=True).isdigit():
                count += 1
        return count

    @staticmethod
    def extract_latest_corrigenda(soup):
        """The detail page's Latest Corrigendum List as "title | type" rows
        joined by "; " (the S.No and View cells dropped). None when the page
        couldn't be read, "" when the tender has no corrigendum table."""
        if soup is None:
            return None
        table = soup.find('table', id='corrigendumDocumenttable')
        if not table:
            return ""
        rows = []
        for tr in table.find_all('tr'):
            cells = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all('td')]
            if not cells or not cells[0].isdigit():
                continue
            rows.append(" | ".join(cell for cell in cells[1:3] if cell))
        return "; ".join(rows)[:500]

    @staticmethod
    def _store_corrigendum_latest(conn, tender_db_id, new_value):
        """Save the Latest Corrigendum List text. A change from a known
        previous value is recorded in tender_history (field
        "corrigendum_latest") so the changes feed and push alerts report it;
        the first value seen is only a baseline. None (page not read) changes
        nothing."""
        if new_value is None:
            return
        row = conn.execute(
            "SELECT corrigendum_latest FROM tenders WHERE id=?", (int(tender_db_id),)
        ).fetchone()
        old_value = row[0] if row else None
        conn.execute(
            "UPDATE tenders SET corrigendum_latest=? WHERE id=?", (str(new_value), int(tender_db_id))
        )
        if old_value is not None:
            ScraperBackend._record_field_change_if_different(
                conn, tender_db_id, "corrigendum_latest", old_value, new_value,
            )

    @staticmethod
    def extract_prebid_corrigendum_counts(soup):
        # None means "couldn't check this cycle" (detail page fetch failed) —
        # distinct from a confirmed 0 (page loaded, table just isn't there).
        if soup is None:
            return None, None
        return (
            ScraperBackend._count_document_table_rows(soup, 'preBidTable'),
            ScraperBackend._count_document_table_rows(soup, 'corrigendumDocumenttable'),
        )

    @staticmethod
    def normalize_tender_id(raw_text):
        if not raw_text:
            return None
        txt = " ".join(str(raw_text).split())

        # 1) Explicit bracket format: [ID]
        m = re.search(r'\[([A-Z0-9\-_/.]+)\]', txt, flags=re.IGNORECASE)
        if m:
            return m.group(1).strip()

        # 2) Label format: Tender ID: <id> / Ref No: <id>
        label_patterns = [
            r'(?i)tender\s*id\s*[:\-]?\s*([A-Z0-9\-_/.]+)',
            r'(?i)ref\.?\s*no\.?\s*[:\-]?\s*([A-Z0-9\-_/.]+)',
        ]
        for pat in label_patterns:
            m = re.search(pat, txt)
            if m:
                return m.group(1).strip()

        # 3) Generic token extraction fallback
        tokens = re.findall(r'[A-Z0-9][A-Z0-9\-_/.]{3,}', txt.upper())
        banned = {"TENDER", "TENDERID", "TENDERNO", "REF", "NO", "NIT", "ID"}
        ranked = []
        for t in tokens:
            if t in banned:
                continue
            score = 0
            if any(ch.isdigit() for ch in t):
                score += 2
            if any(ch.isalpha() for ch in t):
                score += 2
            if "/" in t or "-" in t or "_" in t or "." in t:
                score += 1
            ranked.append((score, len(t), t))
        if ranked:
            ranked.sort(reverse=True)
            return ranked[0][2]
        return None

    @staticmethod
    def derive_tender_id(title_text, detail_soup, tender_url):
        # Priority 1: Tender ID from detail page label (same intent as tender_scraper.py)
        if detail_soup is not None:
            raw_detail_id = ScraperBackend.get_detail_by_label(detail_soup, ["Tender ID", "Tender Id"])
            t_id = ScraperBackend.normalize_tender_id(raw_detail_id)
            if t_id:
                return t_id

        # Priority 2: parse from listing title/ref text
        t_id = ScraperBackend.normalize_tender_id(title_text)
        if t_id:
            return t_id

        # Priority 3: try URL query keys commonly used by portals
        try:
            qs = parse_qs(urlparse(tender_url).query)
            for key in ("tenderId", "tenderid", "tid", "id", "refNo"):
                if key in qs and qs[key]:
                    t_id = ScraperBackend.normalize_tender_id(qs[key][0])
                    if t_id:
                        return t_id
        except Exception:
            pass

        # Final fallback: deterministic URL-based id to avoid collisions/overwrites.
        return f"URL_{hashlib.md5(str(tender_url).encode('utf-8')).hexdigest()[:12].upper()}"

    @staticmethod
    def derive_tender_title(listing_title_text, detail_soup):
        """
        Resolve Tender Title from detail page first (same intent as tender_scraper.py),
        then fallback to listing title.
        """
        def clean_title(raw):
            txt = " ".join(str(raw or "").split())
            if not txt:
                return "N/A"
            # Remove trailing ref/id bracket blocks: [...][...]
            prev = None
            while prev != txt:
                prev = txt
                txt = re.sub(r"\s*\[[^\]]{3,}\]\s*$", "", txt).strip()
            if txt.startswith("[") and txt.endswith("]") and len(txt) > 2:
                txt = txt[1:-1].strip()
            return txt or "N/A"

        if detail_soup is not None:
            try:
                # Prefer exact "Title" in Work Item Details.
                for td in detail_soup.find_all("td", class_=lambda c: c and "td_caption" in c):
                    label = " ".join(td.get_text(" ", strip=True).replace(":", " ").split()).lower()
                    if label == "title":
                        value_td = td.find_next_sibling("td", class_="td_field") or td.find_next_sibling("td")
                        if value_td:
                            v = value_td.get_text(" ", strip=True)
                            if v:
                                return clean_title(v)
            except Exception:
                pass
            try:
                # Fallback to broader labels seen on NIC pages.
                v = ScraperBackend.get_detail_by_label(
                    detail_soup,
                    ["Title and Ref.No./Tender ID", "Title and Ref.No.", "Title"]
                )
                if v:
                    return clean_title(v)
            except Exception:
                pass
            try:
                if detail_soup.title and detail_soup.title.string:
                    v = detail_soup.title.string.strip().replace("E-Procurement System :: ", "")
                    if v and len(v) < 220:
                        return clean_title(v)
            except Exception:
                pass
        return clean_title(listing_title_text)

    @staticmethod
    def normalize_tender_url(raw_url):
        if not raw_url:
            return ""
        try:
            parsed = urlparse(raw_url)
            path = parsed.path or ""
            # Remove path params like ;jsessionid=...
            if ";" in path:
                path = path.split(";", 1)[0]
            skip_keys = {
                "session", "sessionid", "jsessionid", "sid", "phpsessid", "_", "ts", "timestamp"
            }
            q_items = []
            for k, v in parse_qsl(parsed.query, keep_blank_values=True):
                if k.lower() in skip_keys:
                    continue
                q_items.append((k, v))
            q_items.sort(key=lambda x: (x[0].lower(), x[1]))
            clean_query = urlencode(q_items, doseq=True)
            return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", clean_query, ""))
        except Exception:
            return str(raw_url)

    @staticmethod
    def canonical_tender_id(tender_id):
        return " ".join(str(tender_id or "").split()).upper()

    @staticmethod
    def tender_snapshot(tender_row):
        (
            website_id, org_chain, tender_id, title, tender_value, emd, closing_date, opening_date,
            tender_url, location, tender_category, pre_bid_meeting_date, published_date, work_description,
            *_rest
        ) = tender_row
        return {
            "website_id": int(website_id),
            "org_chain": str(org_chain or ""),
            "tender_id": ScraperBackend.canonical_tender_id(tender_id),
            "title": str(title or ""),
            "tender_value": str(tender_value or ""),
            "emd": str(emd or ""),
            "closing_date": str(closing_date or ""),
            "opening_date": str(opening_date or ""),
            "tender_url": ScraperBackend.normalize_tender_url(tender_url),
            "location": str(location or ""),
            "tender_category": str(tender_category or ""),
            "pre_bid_meeting_date": str(pre_bid_meeting_date or ""),
            "published_date": str(published_date or ""),
            "work_description": str(work_description or ""),
        }

    @staticmethod
    def tender_content_hash(snapshot):
        payload = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _record_tender_history(conn, tender_db_id, tender_key, scraped_at, content_hash, changed_fields, snapshot):
        conn.execute(
            "INSERT INTO tender_history "
            "(tender_db_id,tender_key,scraped_at,content_hash,changed_fields,snapshot_json) "
            "VALUES (?,?,?,?,?,?)",
            (
                int(tender_db_id),
                str(tender_key),
                float(scraped_at),
                str(content_hash),
                json.dumps(list(changed_fields or []), ensure_ascii=False),
                json.dumps(snapshot, ensure_ascii=False, sort_keys=True),
            ),
        )

    @staticmethod
    def _record_field_change_if_different(conn, tender_db_id, field, old_value, new_value):
        """Writes a tender_history row with changed_fields=[field] when old_value
        != new_value -- for fields (status, prebid_count, corrigendum_count) that
        live outside the main scrape snapshot/content-hash diff above (status is
        explicitly preserved rather than overwritten by that block; the counts
        are written via their own separate UPDATE regardless of whether the hash
        changed), so nothing else ever notices or records a change to them.
        Without this, client_api.py's /changes feed and api_server.py's
        push-notification pass -- both of which read tender_history -- have no
        way to see these changes at all, even though the mobile app's own local
        snapshot diff (sync.js) already alerts on them when the app is open.
        Call with the OLD value read before the UPDATE that sets the new one."""
        old_str = str(old_value if old_value is not None else "")
        new_str = str(new_value if new_value is not None else "")
        if old_str == new_str:
            return
        row = conn.execute("SELECT tender_key FROM tenders WHERE id=?", (int(tender_db_id),)).fetchone()
        tender_key = str(row[0] or "") if row else ""
        ScraperBackend._record_tender_history(
            conn, tender_db_id, tender_key, time.time(), "", [field], {},
        )

    @staticmethod
    def set_tender_scrape_schedule(tender_db_id, interval_minutes, enabled=True):
        interval = max(0, int(interval_minutes or 0))
        active = bool(enabled and interval > 0)
        now_epoch = time.time()
        conn = sqlite3.connect(DB_FILE)
        row = conn.execute(
            "SELECT last_scraped_at FROM tenders WHERE id=?",
            (int(tender_db_id),),
        ).fetchone()
        if not row:
            conn.close()
            return False
        last_scraped_at = float(row[0] or 0)
        next_scrape_at = max(now_epoch, last_scraped_at + interval * 60) if active else 0
        conn.execute(
            "UPDATE tenders SET scrape_interval_minutes=?, scrape_enabled=?, next_scrape_at=? WHERE id=?",
            (interval, 1 if active else 0, next_scrape_at, int(tender_db_id)),
        )
        conn.commit()
        conn.close()
        return True

    @staticmethod
    def set_org_scrape_schedule(org_id, interval_minutes, enabled=True):
        interval = max(0, int(interval_minutes or 0))
        active = bool(enabled and interval > 0)
        now_epoch = time.time()
        conn = sqlite3.connect(DB_FILE)
        row = conn.execute(
            "SELECT last_scraped_at FROM organizations WHERE id=?",
            (int(org_id),),
        ).fetchone()
        if not row:
            conn.close()
            return False
        last_scraped_at = float(row[0] or 0)
        next_scrape_at = max(now_epoch, last_scraped_at + interval * 60) if active else 0
        conn.execute(
            "UPDATE organizations SET scrape_interval_minutes=?, scrape_enabled=?, next_scrape_at=? WHERE id=?",
            (interval, 1 if active else 0, next_scrape_at, int(org_id)),
        )
        conn.commit()
        conn.close()
        return True

    @staticmethod
    def tender_scrape_due(tender_db_id, now_epoch=None, force=False):
        conn = sqlite3.connect(DB_FILE)
        row = conn.execute(
            "SELECT COALESCE(scrape_enabled,0),COALESCE(scrape_interval_minutes,0),"
            "COALESCE(last_scraped_at,0),COALESCE(next_scrape_at,0) FROM tenders WHERE id=?",
            (int(tender_db_id),),
        ).fetchone()
        conn.close()
        if not row:
            return False
        if force:
            return True
        enabled, interval, last_scraped_at, next_scrape_at = row
        if not bool(enabled) or int(interval or 0) <= 0:
            return False
        due_at = float(next_scrape_at or 0) or (float(last_scraped_at or 0) + int(interval) * 60)
        return float(now_epoch if now_epoch is not None else time.time()) >= due_at

    @staticmethod
    def upsert_tender_row(conn, tender_row):
        (
            website_id, org_chain, tender_id, title, tender_value, emd, closing_date, opening_date,
            tender_url, location, tender_category, pre_bid_meeting_date, published_date, work_description,
            *_rest
        ) = tender_row
        prebid_count = _rest[0] if len(_rest) > 0 else None
        corrigendum_count = _rest[1] if len(_rest) > 1 else None
        corrigendum_latest = _rest[2] if len(_rest) > 2 else None
        now_epoch = time.time()
        norm_url = ScraperBackend.normalize_tender_url(tender_url)
        normalized_tender_id = ScraperBackend.canonical_tender_id(tender_id)
        tender_key = f"{int(website_id)}:{normalized_tender_id}"
        snapshot = ScraperBackend.tender_snapshot(tender_row)
        content_hash = ScraperBackend.tender_content_hash(snapshot)
        c = conn.cursor()

        # The tender id is a tender's only identity. Title, URL, org, dates and
        # values all repeat across different tenders (e.g. 2026_MCGM_1345164_1 /
        # _1345165_1, or lots _1.._17), so nothing else may match a row: doing
        # so merged distinct tenders into one row that flipped between ids.
        if not normalized_tender_id:
            log_to_gui(f"Skipped a tender with no tender id: {str(title or '')[:80]!r}")
            return "skipped"
        existing = c.execute(
            """SELECT id
               FROM tenders
               WHERE website_id=? AND normalized_tender_id=?
               ORDER BY id DESC LIMIT 1""",
            (website_id, normalized_tender_id)
        ).fetchone()

        if existing:
            row_id = int(existing[0])
            tracked_columns = list(snapshot)
            old_row = c.execute(
                "SELECT " + ",".join(tracked_columns) + ",content_hash," 
                "COALESCE(scrape_interval_minutes,0),COALESCE(scrape_enabled,0) "
                "FROM tenders WHERE id=?",
                (row_id,),
            ).fetchone()
            old_snapshot = {
                name: (int(old_row[index]) if name == "website_id" else str(old_row[index] or ""))
                for index, name in enumerate(tracked_columns)
            }
            old_snapshot["tender_id"] = ScraperBackend.canonical_tender_id(old_snapshot["tender_id"])
            old_snapshot["tender_url"] = ScraperBackend.normalize_tender_url(old_snapshot["tender_url"])
            old_hash = str(old_row[len(tracked_columns)] or "")
            interval_minutes = max(0, int(old_row[len(tracked_columns) + 1] or 0))
            scrape_enabled = bool(old_row[len(tracked_columns) + 2])
            changed_fields = [name for name in tracked_columns if old_snapshot.get(name) != snapshot.get(name)]
            changed = old_hash != content_hash
            next_scrape_at = now_epoch + interval_minutes * 60 if scrape_enabled and interval_minutes > 0 else 0
            # The row was found by its tender id, so its id columns are never rewritten.
            c.execute(
                """UPDATE tenders
                   SET org_chain=?, title=?, tender_value=?, emd=?, closing_date=?, opening_date=?,
                       tender_url=?, location=?, tender_category=?, pre_bid_meeting_date=?, published_date=?, normalized_tender_url=?,
                       work_description=?, status=CASE WHEN COALESCE(status,'')='Archived' THEN '' ELSE COALESCE(status,'') END,
                       is_archived=0, tender_key=COALESCE(NULLIF(tender_key,''),?), content_hash=?,
                       last_seen_at=?, last_scraped_at=?,
                       scrape_count=COALESCE(scrape_count,0)+1,
                       last_changed_at=CASE WHEN ?=1 THEN ? ELSE last_changed_at END,
                       next_scrape_at=?
                   WHERE id=?""",
                (
                    org_chain, title, tender_value, emd, closing_date, opening_date,
                    tender_url, location, tender_category, pre_bid_meeting_date, published_date, norm_url, work_description,
                    tender_key, content_hash, now_epoch, now_epoch,
                    1 if changed else 0, now_epoch, next_scrape_at, row_id
                )
            )
            # Counts aren't part of the change-hash snapshot above, so persist them
            # separately; COALESCE keeps the existing value when this cycle didn't
            # produce a fresh read (e.g. the detail-page fetch failed).
            old_counts = c.execute(
                "SELECT prebid_count, corrigendum_count FROM tenders WHERE id=?", (row_id,)
            ).fetchone()
            c.execute(
                "UPDATE tenders SET prebid_count=COALESCE(?,prebid_count), "
                "corrigendum_count=COALESCE(?,corrigendum_count) WHERE id=?",
                (prebid_count, corrigendum_count, row_id),
            )
            if prebid_count is not None:
                ScraperBackend._record_field_change_if_different(
                    conn, row_id, "prebid_count", old_counts[0] if old_counts else None, prebid_count,
                )
            if corrigendum_count is not None:
                ScraperBackend._record_field_change_if_different(
                    conn, row_id, "corrigendum_count", old_counts[1] if old_counts else None, corrigendum_count,
                )
            ScraperBackend._store_corrigendum_latest(conn, row_id, corrigendum_latest)
            if changed:
                ScraperBackend._record_tender_history(
                    conn, row_id, tender_key, now_epoch, content_hash,
                    changed_fields or (["tracking_initialized"] if not old_hash else []), snapshot,
                )
                return "updated"
            return "unchanged"

        try:
            c.execute(
                """INSERT INTO tenders
                   (website_id, org_chain, tender_id, title, tender_value, emd, closing_date, opening_date,
                    tender_url, location, tender_category, pre_bid_meeting_date, published_date, work_description,
                    status, is_archived, normalized_tender_url, normalized_tender_id, tender_key, content_hash,
                    first_seen_at, last_seen_at, last_scraped_at, last_changed_at, scrape_count,
                    prebid_count, corrigendum_count)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                (
                    website_id, org_chain, tender_id, title, tender_value, emd, closing_date, opening_date,
                    tender_url, location, tender_category, pre_bid_meeting_date, published_date, work_description,
                    norm_url, normalized_tender_id, tender_key, content_hash,
                    now_epoch, now_epoch, now_epoch, now_epoch,
                    prebid_count if prebid_count is not None else 0,
                    corrigendum_count if corrigendum_count is not None else 0,
                )
            )
            row_id = int(c.lastrowid)
            ScraperBackend._record_tender_history(
                conn, row_id, tender_key, now_epoch, content_hash, ["created"], snapshot,
            )
            ScraperBackend._store_corrigendum_latest(conn, row_id, corrigendum_latest)
            return "inserted"
        except sqlite3.IntegrityError:
            # A concurrent worker may have inserted the canonical tender first.
            row = c.execute(
                "SELECT id FROM tenders WHERE website_id=? AND normalized_tender_id=? ORDER BY id DESC LIMIT 1",
                (website_id, normalized_tender_id)
            ).fetchone()
            if row:
                return ScraperBackend.upsert_tender_row(conn, tender_row)
            raise

    @staticmethod
    def dedupe_tenders_for_website(conn, website_id):
        c = conn.cursor()
        rows = c.execute(
            """SELECT id, tender_id, tender_url, normalized_tender_url, title, closing_date,
                      is_downloaded, is_bookmarked, folder_path, last_downloaded_at
               FROM tenders
               WHERE website_id=?
               ORDER BY id DESC""",
            (website_id,)
        ).fetchall()

        keep_for_key = {}
        to_delete = []

        # Only rows with the same tender id are the same tender. URL, title and
        # dates repeat across different tenders and must never merge (or delete)
        # them; a row without an id is left alone.
        for r in rows:
            rid = r[0]
            key = ScraperBackend.canonical_tender_id(r[1])
            if not key:
                continue
            if key not in keep_for_key:
                keep_for_key[key] = r
            else:
                keep = keep_for_key[key]
                # Preserve user state on kept row.
                if (keep[6] or 0) == 0 and (r[6] or 0) == 1:
                    c.execute("UPDATE tenders SET is_downloaded=1 WHERE id=?", (keep[0],))
                if (keep[7] or 0) == 0 and (r[7] or 0) == 1:
                    c.execute("UPDATE tenders SET is_bookmarked=1 WHERE id=?", (keep[0],))
                if (not keep[8]) and r[8]:
                    c.execute("UPDATE tenders SET folder_path=? WHERE id=?", (r[8], keep[0]))
                if (not keep[9]) and r[9]:
                    c.execute("UPDATE tenders SET last_downloaded_at=? WHERE id=?", (r[9], keep[0]))
                to_delete.append(rid)

        if to_delete:
            c.executemany("DELETE FROM tenders WHERE id=?", [(x,) for x in to_delete])
        return len(to_delete)

    @staticmethod
    def fetch_tenders_logic(website_id, org_ids=None):
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NPROCURE:
            return ScraperBackend._nprocure().fetch_tenders(website_id, org_ids)
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NGGEPNIC:
            return ScraperBackend._nggepnic().fetch_tenders(website_id, org_ids)
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return
        ids = []
        if org_ids:
            try:
                ids = [int(x) for x in org_ids]
            except Exception:
                ids = []
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        if ids:
            placeholders = ",".join("?" for _ in ids)
            c.execute(
                f"SELECT id, name, tenders_url FROM organizations WHERE website_id=? AND id IN ({placeholders})",
                (website_id, *ids),
            )
        else:
            c.execute("SELECT id, name, tenders_url FROM organizations WHERE website_id=? AND is_selected=1", (website_id,))
        selected_orgs = c.fetchall()

        if not selected_orgs:
            log_to_gui("No organizations selected. Please select organizations first.")
            conn.close()
            return

        scraped_org_seen_ids = {}
        failed_orgs = set()
        db_errors = 0

        def _conn_is_dead(exc):
            msg = str(exc).lower()
            return (
                "connection is closed" in msg
                or "connection already closed" in msg
                or "server closed the connection unexpectedly" in msg
                or "ssl connection has been closed" in msg
                or "consuming input failed" in msg
                or "terminating connection" in msg
                or "connection not open" in msg
            )

        def _reconnect():
            nonlocal conn
            try:
                conn.close()
            except Exception:
                pass
            conn = sqlite3.connect(DB_FILE)
            return conn

        def _run_isolated(fn):
            """Run one write inside a SAVEPOINT so a row-level DB error (e.g. a
            foreign-key violation on an already-downloaded tender) rolls back
            just that statement instead of aborting the whole scrape
            transaction ("current transaction is aborted ..."). Returns
            (ok, result_or_exc)."""
            try:
                conn.execute("SAVEPOINT scrape_row")
            except Exception:
                # No active transaction / backend doesn't support it — just run.
                try:
                    return True, fn()
                except Exception as exc:
                    return False, exc
            try:
                out = fn()
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK TO SAVEPOINT scrape_row")
                    conn.execute("RELEASE SAVEPOINT scrape_row")
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                return False, exc
            try:
                conn.execute("RELEASE SAVEPOINT scrape_row")
            except Exception:
                pass
            return True, out

        # One connection is reused for the whole job (page saves, org schedule
        # updates, final dedupe/archive) instead of reconnecting per page/org —
        # each reconnect is a fresh network round trip when DATABASE_URL points at
        # Postgres, which otherwise dominates scrape wall-clock time. If the
        # remote Postgres drops that connection mid-run, the write sites below
        # reconnect once and retry rather than failing every remaining tender.
        try:
          for org_id, org_name, url in selected_orgs:
            log_to_gui(f"Scraping tenders for: {org_name}")
            current_url = url
            org_seen_ids = set()
            org_scrape_ok = False

            while current_url:
                try:
                    res = ScraperBackend.safe_request(current_url)
                    if not res: break
                    soup = BeautifulSoup(res.text, 'html.parser')
                    
                    # Enhanced table finding logic
                    table = soup.find('table', {'id': 'table'})
                    if not table:
                        table = soup.find('table', {'class': 'list_table'})
                    if not table:
                        header_tds = soup.find_all('td', string=lambda s: s and 'S.No' in s)
                        for td in header_tds:
                            potential_table = td.find_parent('table')
                            if potential_table and potential_table.find('td', string=lambda s: s and 'e-Published Date' in s):
                                table = potential_table
                                break
                    if not table: 
                        log_to_gui(f"No tender table found on {current_url}")
                        break
                    org_scrape_ok = True
                    
                    rows = table.find_all('tr')
                    tenders_to_save = []
                    page_http = 0.0
                    page_parse = 0.0
                    page_db = 0.0

                    for tr in rows:
                        cols = tr.find_all('td')
                        if len(cols) > 4:
                            # Assuming standard NIC structure
                            # Col 4 is usually Title/Ref No
                            title_col = cols[4]
                            link_tag = title_col.find('a')
                            if link_tag:
                                _tender_start = time.perf_counter()
                                full_link = urljoin(current_url, link_tag['href'])
                                listing_title_text = title_col.get_text(" ", strip=True)
                                closing_date = cols[2].text.strip()
                                opening_date = cols[3].text.strip()
                                published_date = cols[1].text.strip() if len(cols) > 1 else "N/A"
                                t_id = None

                                # Fetch Details
                                emd = "N/A"
                                val = "N/A"
                                loc = "N/A"
                                cat = "N/A"
                                prebid = "N/A"
                                work_desc = "N/A"
                                d_soup = None
                                
                                try:
                                    _ts = time.perf_counter()
                                    d_res = ScraperBackend.safe_request(full_link)
                                    page_http += time.perf_counter() - _ts
                                    _ts = time.perf_counter()
                                    if d_res:
                                        d_soup = BeautifulSoup(d_res.text, 'html.parser')
                                        # Keep mappings aligned with tender_scraper.py label strategy.
                                        emd = ScraperBackend.get_detail_by_label(
                                            d_soup,
                                            ["EMD Amount In â‚¹", "EMD Amount (in Rs.)", "EMD Amount In", "EMD Amount", "EMD"]
                                        ) or "N/A"
                                        val = ScraperBackend.get_detail_by_label(
                                            d_soup,
                                            ["Tender Value In â‚¹", "Tender Value In Rs.", "Tender Value In", "Tender Value"]
                                        ) or "N/A"
                                        loc = ScraperBackend.get_detail_by_label(
                                            d_soup,
                                            ["Location", "Work Location", "Place of Work"]
                                        ) or "N/A"
                                        # Strict: Tender Category should come from Tender Category label only.
                                        cat = ScraperBackend.get_detail_by_label(
                                            d_soup,
                                            ["Tender Category"],
                                            allow_contains=False
                                        ) or "N/A"
                                        prebid = ScraperBackend.get_detail_by_label(
                                            d_soup,
                                            ["Pre Bid Meeting Date", "Pre-Bid Meeting Date"]
                                        ) or "N/A"
                                        work_desc = ScraperBackend.get_detail_by_label(
                                            d_soup,
                                            ["Work Description", "Description of Work", "Work Desc"]
                                        ) or "N/A"
                                    page_parse += time.perf_counter() - _ts
                                except:
                                    page_parse += time.perf_counter() - _ts
                                prebid_count, corrigendum_count = ScraperBackend.extract_prebid_corrigendum_counts(d_soup)
                                corrigendum_latest = ScraperBackend.extract_latest_corrigenda(d_soup)

                                title_text = ScraperBackend.derive_tender_title(listing_title_text, d_soup)
                                t_id = ScraperBackend.derive_tender_id(listing_title_text, d_soup, full_link)
                                log_to_gui(f"  > {t_id}  [{time.perf_counter() - _tender_start:.1f}s]")
                                t_id_norm = str(t_id or "").strip()
                                if t_id_norm and t_id_norm.upper() != "N/A":
                                    org_seen_ids.add(t_id_norm)
                                
                                # closing_date/opening_date/published_date all come from the listing
                                # table only (never re-derived from the detail page): get_detail_by_label
                                # searches the WHOLE detail page with fuzzy "contains" matching and
                                # returns the first hit, which can land on a corrigendum/amendment
                                # section's own date instead of the tender's real one — that mismatch
                                # was producing wrong closing/published dates (and identical bogus
                                # times on both) for tenders with corrigenda. See backend/app_core.py,
                                # which never overrides closing_date/opening_date this way either.
                                tenders_to_save.append((
                                    website_id, org_name, t_id, title_text, val, emd, closing_date, opening_date,
                                    full_link, loc, cat, prebid, published_date, work_desc, prebid_count, corrigendum_count,
                                    corrigendum_latest,
                                ))

                    # Save batch
                    if tenders_to_save:
                        inserted_count = 0
                        updated_count = 0
                        unchanged_count = 0
                        removed = 0
                        _tdb = time.perf_counter()
                        for _save_try in (1, 2):
                            inserted_count = updated_count = unchanged_count = 0
                            page_db_errors = 0
                            dead = False
                            for t in tenders_to_save:
                                ok, res = _run_isolated(lambda t=t: ScraperBackend.upsert_tender_row(conn, t))
                                if ok:
                                    if res == "inserted":
                                        inserted_count += 1
                                    elif res == "updated":
                                        updated_count += 1
                                    else:
                                        unchanged_count += 1
                                elif _conn_is_dead(res):
                                    dead = True
                                    break
                                else:
                                    page_db_errors += 1
                                    log_to_gui(f"Upsert failed for tender '{t[2]}': {res}")
                            if not dead:
                                try:
                                    d_ok, d_res = _run_isolated(
                                        lambda: ScraperBackend.dedupe_tenders_for_website(conn, website_id)
                                    )
                                    if d_ok:
                                        removed = d_res
                                    elif _conn_is_dead(d_res):
                                        dead = True
                                    else:
                                        page_db_errors += 1
                                        log_to_gui(f"Page dedupe skipped for {org_name}: {d_res}")
                                    if not dead:
                                        conn.commit()
                                except Exception as e:
                                    if _conn_is_dead(e):
                                        dead = True
                                    else:
                                        raise
                            if not dead:
                                db_errors += page_db_errors
                                break
                            if _save_try == 1:
                                log_to_gui(
                                    f"Database connection dropped mid-scrape; reconnecting and "
                                    f"re-saving this page for {org_name}."
                                )
                                _reconnect()
                                continue
                            db_errors += len(tenders_to_save)
                            log_to_gui(
                                f"Page save failed for {org_name} after reconnect: the database "
                                f"connection is closed. {len(tenders_to_save)} tender(s) not saved."
                            )
                        page_db += time.perf_counter() - _tdb
                        log_to_gui(
                            f"Saved page: inserted={inserted_count}, updated={updated_count}, "
                            f"unchanged={unchanged_count}, deduped={removed} "
                            f"| http={page_http:.1f}s parse={page_parse:.1f}s db={page_db:.1f}s "
                            f"n={len(tenders_to_save)}"
                        )
                    else:
                        log_to_gui("No tenders found in table rows.")
                    
                    # Pagination
                    next_link = soup.find('a', string=lambda t: t and 'Next' in t)
                    current_url = urljoin(current_url, next_link['href']) if next_link else None
                    time.sleep(1)
                    
                except Exception as e:
                    log_to_gui(f"Error scraping {org_name}: {e}")
                    break
            if org_scrape_ok:
                scraped_org_seen_ids[org_name] = org_seen_ids
                try:
                    conn.rollback()  # clear any lingering aborted-txn state before the next write
                except Exception:
                    pass
                try:
                    for _sched_try in (1, 2):
                        try:
                            org_row = conn.execute(
                                "SELECT COALESCE(scrape_enabled,0),COALESCE(scrape_interval_minutes,0) "
                                "FROM organizations WHERE id=?",
                                (org_id,),
                            ).fetchone()
                            if org_row and int(org_row[0]) == 1 and int(org_row[1]) > 0:
                                now_epoch = time.time()
                                conn.execute(
                                    "UPDATE organizations SET next_scrape_at=?, last_scraped_at=? WHERE id=?",
                                    (now_epoch + int(org_row[1]) * 60, now_epoch, org_id),
                                )
                                conn.commit()
                            break
                        except Exception as e:
                            if _sched_try == 1 and _conn_is_dead(e):
                                _reconnect()
                                continue
                            raise
                except Exception as e:
                    db_errors += 1
                    log_to_gui(f"  Could not advance scrape schedule for org {org_name}: {e}")
            else:
                failed_orgs.add(org_name)
          try:
            try:
                conn.rollback()  # start the post-scrape pass on a clean transaction
            except Exception:
                pass
            _dd_ok, _dd_res = _run_isolated(
                lambda: ScraperBackend.dedupe_tenders_for_website(conn, website_id)
            )
            removed = _dd_res if _dd_ok else 0
            if not _dd_ok:
                log_to_gui(f"Post-scrape dedupe skipped: {_dd_res}")
            archived_missing = 0
            for org_name, seen_ids in scraped_org_seen_ids.items():
                archived_missing += ScraperBackend.archive_missing_tenders_for_org(
                    conn, website_id, org_name, seen_ids
                )
                conn.execute(
                    "UPDATE organizations SET last_scraped_at=? WHERE website_id=? AND name=?",
                    (time.time(), website_id, org_name),
                )
            conn.commit()
            if removed:
                log_to_gui(f"Post-scrape dedupe removed {removed} duplicate rows.")
            if archived_missing:
                log_to_gui(f"Auto-archived {archived_missing} stale tenders no longer present in latest scrape.")
            log_to_gui(
                f"Stale-archive check completed for selected orgs: total={len(selected_orgs)}, "
                f"processed={len(scraped_org_seen_ids)}, failed={len(failed_orgs)}."
            )
            if failed_orgs:
                log_to_gui(f"Skipped stale-archive for failed org scrape(s): {', '.join(sorted(failed_orgs))}")
          except Exception as e:
            log_to_gui(f"Post-scrape dedupe error: {e}")
          if db_errors:
            log_to_gui(
                f"Tender fetching finished with {db_errors} database error(s) — some tenders "
                f"may not have been saved. Check the connection and re-run."
            )
            return False
          log_to_gui("Tender fetching complete.")
          return True
        finally:
            conn.close()

    @staticmethod
    def archive_missing_tenders_for_org(conn, website_id, org_name, seen_tender_ids):
        c = conn.cursor()
        clean_ids = sorted({str(x).strip() for x in (seen_tender_ids or set()) if str(x).strip()})
        sql = (
            "UPDATE tenders SET is_archived=1 "
            "WHERE website_id=? AND org_chain=? AND COALESCE(is_archived,0)=0"
        )
        params = [website_id, org_name]
        if clean_ids:
            placeholders = ",".join("?" for _ in clean_ids)
            sql += f" AND TRIM(COALESCE(tender_id,'')) NOT IN ({placeholders})"
            params.extend(clean_ids)
        c.execute(sql, tuple(params))
        return int(c.rowcount or 0)

    @staticmethod
    def parse_closing_datetime(value):
        txt = " ".join(str(value or "").replace(",", " ").split()).strip()
        if not txt or txt.upper() in {"N/A", "NA", "NONE", "-"}:
            return None
        formats = (
            "%d-%b-%Y %I:%M %p",
            "%d-%b-%Y %H:%M",
            "%d-%m-%Y %I:%M %p",
            "%d-%m-%Y %H:%M",
            "%d/%m/%Y %I:%M %p",
            "%d/%m/%Y %H:%M",
            "%d-%b-%Y",
            "%d-%m-%Y",
            "%d/%m/%Y",
        )
        for fmt in formats:
            try:
                dt = datetime.datetime.strptime(txt, fmt)
                if "%H:%M" not in fmt and "%I:%M" not in fmt:
                    dt = dt.replace(hour=23, minute=59, second=59)
                return dt
            except Exception:
                continue
        m = re.match(r"^(\d{1,2}-[A-Za-z]{3}-\d{4})\s+(\d{1,2}:\d{2}\s*[APMapm]{2})$", txt)
        if m:
            try:
                return datetime.datetime.strptime(
                    f"{m.group(1)} {m.group(2).upper().replace(' ', '')}",
                    "%d-%b-%Y %I:%M%p"
                )
            except Exception:
                return None
        return None

    @staticmethod
    def _has_required_full_download_artifacts(tender_id, folder_path):
        tid = str(tender_id or "").strip()
        folder = str(folder_path or "").strip()
        if not tid:
            return False, ["folder"]
        safe_id = re.sub(r'[\\/*?:"<>|]', "", tid)
        storage = storage_runtime.active_document_storage()
        if storage.remote:
            prefix = ScraperBackend.get_setting("storage_prefix", "tenders/")
            notice_exists = storage.exists("", tid, f"Tendernotice_{safe_id}.pdf", prefix)
            archive_exists = storage.exists("", tid, f"{safe_id}.zip", prefix) or storage.exists(
                "", tid, f"{safe_id}.rar", prefix
            )
            missing = []
            if not notice_exists:
                missing.append("notice")
            if not archive_exists:
                missing.append("zip")
            return len(missing) == 0, missing
        if not folder or not os.path.isdir(folder):
            return False, ["folder"]
        notice_path = os.path.join(folder, f"Tendernotice_{safe_id}.pdf")
        zip_path = os.path.join(folder, f"{safe_id}.zip")
        rar_path = os.path.join(folder, f"{safe_id}.rar")
        missing = []
        if not os.path.isfile(notice_path):
            missing.append("notice")
        if not (os.path.isfile(zip_path) or os.path.isfile(rar_path)):
            missing.append("zip")
        return len(missing) == 0, missing

    @staticmethod
    def _main_download_ledger_complete(tender_id):
        # "update" mode trusts the notice + zip to already be on disk. A blob
        # sitting in storage is not proof they were downloaded successfully -- a
        # failed/partial job (or a false-positive storage.exists) leaves the
        # blob check happy with no completed ledger row. Require the same
        # "recorded success" signal should_skip_file() uses.
        canonical = ScraperBackend.canonical_tender_id(tender_id)
        try:
            conn = sqlite3.connect(DB_FILE)
            rows = conn.execute(
                "SELECT LOWER(TRIM(COALESCE(file_type,''))) FROM downloaded_files "
                "WHERE UPPER(TRIM(COALESCE(tender_id,'')))=? "
                "AND LOWER(TRIM(COALESCE(file_type,''))) IN ('notice','zip') "
                "AND COALESCE(download_status,'complete')='complete' "
                "AND (file_size_bytes IS NULL OR file_size_bytes > 0)",
                (canonical,),
            ).fetchall()
            conn.close()
        except Exception:
            return False, ["ledger"]
        have = {str(r[0] or "") for r in rows}
        missing = [name for name in ("notice", "zip") if name not in have]
        return len(missing) == 0, missing

    @staticmethod
    def _resolve_download_mode(requested_mode, tender_id, folder_path):
        mode = str(requested_mode or "").strip().lower()
        if mode == "full":
            return "full"
        ok, missing = ScraperBackend._has_required_full_download_artifacts(tender_id, folder_path)
        if ok:
            ledger_ok, ledger_missing = ScraperBackend._main_download_ledger_complete(tender_id)
            if ledger_ok:
                return "update"
            # Blob present but never recorded as a completed download.
            ok, missing = False, ledger_missing
        if mode in {"", "auto"}:
            return "full"
        missing_txt = ", ".join(missing) if missing else "required files"
        log_to_gui(
            f"  Update prerequisites missing for {tender_id} ({missing_txt}). "
            f"Switching to full mode."
        )
        return "full"

    @staticmethod
    def record_tender_download_result(tender_db_id, tender_id, folder_path, any_new_download=False):
        storage = storage_runtime.active_document_storage()
        durable_folder = storage.folder_reference(
            folder_path,
            str(tender_id or ""),
            ScraperBackend.get_setting("storage_prefix", "tenders/"),
        )
        main_complete, missing = ScraperBackend._has_required_full_download_artifacts(
            tender_id, folder_path
        )
        now_epoch = time.time()
        now_iso = datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z"
        conn = sqlite3.connect(DB_FILE)
        conn.execute(
            "UPDATE tenders SET folder_path=?, download_status=?, "
            "is_downloaded=CASE WHEN ?=1 THEN 1 ELSE COALESCE(is_downloaded,0) END, "
            "initial_download_completed_at=CASE WHEN ?=1 THEN COALESCE(initial_download_completed_at,?) "
            "ELSE initial_download_completed_at END, last_update_checked_at=?, "
            "last_downloaded_at=CASE WHEN ?=1 OR ?=1 THEN ? ELSE last_downloaded_at END, "
            "last_dl_prebid_count=COALESCE(prebid_count,0), "
            "last_dl_corrigendum_count=COALESCE(corrigendum_count,0), "
            "last_dl_corrigendum_latest=corrigendum_latest, "
            "last_download_error='' WHERE id=?",
            (
                durable_folder, "complete" if main_complete else "partial", 1 if main_complete else 0,
                1 if main_complete else 0, now_epoch, now_epoch,
                1 if main_complete else 0, 1 if any_new_download else 0, now_iso, int(tender_db_id),
            ),
        )
        conn.commit()
        conn.close()
        return {"complete": main_complete, "missing": missing, "folder_path": durable_folder}

    # Leading bytes a stored file of each type must start with. xls/doc are left
    # out: portals do serve real HTML-table .xls and HTML .doc files.
    _FILE_SIGNATURES = {
        "zip": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
        "rar": (b"Rar!",),
        "xlsx": (b"PK\x03\x04",),
        "docx": (b"PK\x03\x04",),
    }

    @staticmethod
    def downloaded_file_problem(file_path):
        """Why a just-saved file is not the real document, or None if it looks right.
        An unsolved/expired CAPTCHA makes the portal answer with its HTML page,
        which would otherwise be stored under the .zip/.pdf name."""
        extension = os.path.splitext(str(file_path or ""))[1].lower().lstrip(".")
        try:
            with open(file_path, "rb") as f:
                head = f.read(1024)
        except OSError as e:
            return f"could not read the saved file ({e})"
        if not head:
            return "the portal sent an empty file"
        signatures = ScraperBackend._FILE_SIGNATURES.get(extension)
        if extension == "pdf" or signatures:
            text = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
            if text.startswith((b"<!doctype", b"<html")):
                return "the portal returned a web page instead of the file"
        if extension == "pdf" and b"%PDF" not in head:
            return "not a PDF file"
        if signatures and not head.startswith(signatures):
            return f"not a {extension.upper()} file"
        return None

    @staticmethod
    def download_file_with_requests(url, file_path, cookies, tender_id=None, file_type="document"):
        if not ensure_scraper_dependencies():
            return False
        storage_runtime.require_durable_cloud_storage()
        storage = storage_runtime.active_document_storage()
        extension = os.path.splitext(str(file_path or ""))[1].lower().lstrip(".")
        allowed = {
            item.strip().lower().lstrip(".")
            for item in str(
                ScraperBackend.get_setting(
                    "allowed_extensions", "pdf, zip, rar, xls, xlsx, doc, docx"
                )
                or ""
            ).split(",")
            if item.strip()
        }
        if extension and allowed and extension not in allowed:
            log_to_gui(f"Download blocked by allowed_extensions: {os.path.basename(file_path)}")
            return False
        max_bytes = setting_int("max_file_size_mb", 80, minimum=1, maximum=2048) * 1024 * 1024
        fetched_ok = False
        try:
            s = _new_scraper_session() or requests.Session()
            for c in cookies:
                s.cookies.set(c['name'], c['value'], domain=c.get('domain'), path=c.get('path'))
            r = s.get(url, stream=True, timeout=120)
            r.raise_for_status()
            content_length = int(r.headers.get("Content-Length") or 0)
            if content_length > max_bytes:
                log_to_gui(
                    f"Download blocked by max_file_size_mb: {os.path.basename(file_path)} "
                    f"({content_length} bytes)"
                )
                return False
            written = 0
            digest = hashlib.sha256()
            with open(file_path, 'wb') as f:
                for chunk in r.iter_content(chunk_size=8192):
                    check_job_cancelled()
                    written += len(chunk)
                    if written > max_bytes:
                        raise ValueError(
                            f"File exceeds configured maximum of {max_bytes // (1024 * 1024)} MB"
                        )
                    f.write(chunk)
                    digest.update(chunk)

            problem = ScraperBackend.downloaded_file_problem(file_path)
            if problem:
                rejected = getattr(_job_runtime, "rejected_downloads", None)
                if rejected is not None:
                    rejected.append(os.path.basename(file_path))
                raise ValueError(f"{problem}; not stored")

            fetched_ok = True
            digest_hex = digest.hexdigest()
            existing_reference = (
                ScraperBackend.downloaded_content_reference(tender_id, digest_hex)
                if tender_id else None
            )
            if existing_reference:
                stored_reference = existing_reference
                remove_local_copy = bool(
                    storage.remote
                    or os.path.normcase(os.path.abspath(file_path))
                    != os.path.normcase(os.path.abspath(existing_reference))
                )
                log_to_gui(
                    f"Reused existing file content for {os.path.basename(file_path)}; "
                    "no duplicate was added to durable storage."
                )
            else:
                persist_attempts = 3
                last_persist_error = None
                stored = None
                for attempt in range(1, persist_attempts + 1):
                    try:
                        stored = storage.persist(
                            file_path,
                            str(tender_id or ""),
                            file_type,
                            ScraperBackend.get_setting("storage_prefix", "tenders/"),
                        )
                        last_persist_error = None
                        break
                    except Exception as persist_error:
                        last_persist_error = persist_error
                        if attempt < persist_attempts:
                            time.sleep(2)
                if last_persist_error is not None:
                    raise last_persist_error
                stored_reference = stored.reference
                remove_local_copy = stored.remove_local_copy

            if tender_id:
                ScraperBackend.log_downloaded_file(
                    tender_id,
                    os.path.basename(file_path),
                    file_type=file_type,
                    source_url=url,
                    local_path=stored_reference,
                    content_sha256=digest_hex,
                    file_size_bytes=written,
                )
            if remove_local_copy and os.path.isfile(file_path):
                os.remove(file_path)
            return True
        except JobCancelledError:
            try:
                if os.path.isfile(file_path):
                    os.remove(file_path)
            except Exception:
                pass
            raise
        except Exception as e:
            try:
                if os.path.isfile(file_path):
                    os.remove(file_path)
            except Exception:
                pass
            if fetched_ok:
                log_to_gui(
                    f"Fetched {os.path.basename(file_path)} but could not store it durably "
                    f"after {persist_attempts if 'persist_attempts' in locals() else 1} attempt(s): {e}"
                )
            else:
                log_to_gui(f"Download failed for {os.path.basename(file_path)}: {e}")
            return False

    @staticmethod
    def _extract_status_and_row(driver):
        if not ensure_scraper_dependencies():
            return None, None
        try:
            table = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "tabList")))
        except Exception:
            return None, None
        headers = [c.text.strip() for c in table.find_elements(By.CSS_SELECTOR, "tr.list_header td")]
        if not headers:
            headers = [c.text.strip() for c in table.find_elements(By.XPATH, ".//tbody/tr[1]/td")]
        idx = headers.index("Tender Stage") if "Tender Stage" in headers else -1
        if idx < 0:
            return None, None
        rows = table.find_elements(By.XPATH, ".//tbody/tr[contains(@class, 'even') or contains(@class, 'odd')]")
        if not rows:
            return None, None
        first_row = rows[0]
        cells = first_row.find_elements(By.TAG_NAME, "td")
        if idx >= len(cells):
            return None, first_row
        return cells[idx].text.strip(), first_row

    @staticmethod
    def _download_result_docs_from_popup(driver, tender_id, base_folder, folder_name="Financial Result"):
        if not ensure_scraper_dependencies():
            return False
        wait = WebDriverWait(driver, 20)
        main_window = driver.current_window_handle
        downloaded_any = False
        result_folder = os.path.join(base_folder, folder_name)
        folder_created = False
        try:
            summary_link = wait.until(EC.element_to_be_clickable((By.PARTIAL_LINK_TEXT, "summary details")))
            driver.execute_script("arguments[0].click();", summary_link)
            wait.until(EC.number_of_windows_to_be(2))
            popup = None
            for wh in driver.window_handles:
                if wh != main_window:
                    popup = wh
                    break
            if not popup:
                return False
            driver.switch_to.window(popup)
            wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            links = driver.find_elements(By.TAG_NAME, "a")
            for link in links:
                href = link.get_attribute("href")
                if not href:
                    continue
                low = href.lower()
                if ".pdf" not in low and ".xlsx" not in low and ".zip" not in low:
                    continue
                name = (link.text or "").strip()
                if not name:
                    name = os.path.basename(urlparse(href).path) or f"result_{int(time.time())}"
                safe_name = re.sub(r'[\\/*?:"<>|]', "", name)
                fpath = os.path.join(result_folder, safe_name)
                if ScraperBackend.should_skip_file(tender_id, safe_name, fpath):
                    continue
                if not folder_created:
                    os.makedirs(result_folder, exist_ok=True)
                    folder_created = True
                if ScraperBackend.download_file_with_requests(href, fpath, driver.get_cookies(), tender_id=tender_id, file_type="result"):
                    downloaded_any = True
                    log_to_gui(f"    Downloaded Result File: {safe_name}")
            driver.close()
            driver.switch_to.window(main_window)
        except Exception as e:
            log_to_gui(f"    Result popup processing error: {e}")
            try:
                if driver.current_window_handle != main_window:
                    driver.close()
                driver.switch_to.window(main_window)
            except Exception:
                pass
        return downloaded_any

    @staticmethod
    def check_tender_status_logic(website_id, archived_only=False):
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NPROCURE:
            log_to_gui("Status check is not supported for nProcure yet; skipped.")
            return 0
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NGGEPNIC:
            return ScraperBackend._nggepnic().check_status(website_id, archived_only)
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return 0
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        # Get status URL
        site_url = c.execute("SELECT status_url FROM websites WHERE id=?", (website_id,)).fetchone()
        if not site_url:
            conn.close()
            return 0
        status_url = site_url[0]

        if archived_only:
            tenders = c.execute(
                """SELECT id, tender_id
                   FROM tenders
                   WHERE website_id=?
                     AND COALESCE(is_archived,0)=1
                     AND COALESCE(is_downloaded,0)=1
                     AND TRIM(COALESCE(tender_id,''))<>''""",
                (website_id,)
            ).fetchall()
        else:
            # Keep status blank for unselected active tenders, and check only selected active tenders.
            c.execute(
                "UPDATE tenders SET status='' WHERE website_id=? AND COALESCE(is_archived,0)=0 AND COALESCE(is_downloaded,0)=0",
                (website_id,)
            )
            conn.commit()
            tenders = c.execute(
                """SELECT id, tender_id
                   FROM tenders
                   WHERE website_id=?
                     AND COALESCE(is_archived,0)=0
                     AND COALESCE(is_downloaded,0)=1
                     AND TRIM(COALESCE(tender_id,''))<>''""",
                (website_id,)
            ).fetchall()
        conn.close()

        if not tenders:
            if archived_only:
                log_to_gui("No selected archived tenders to check status.")
            else:
                log_to_gui("No selected tenders to check status.")
            return 0

        mode_txt = "selected archived" if archived_only else "selected"
        log_to_gui(f"Checking status for {len(tenders)} {mode_txt} tenders...")

        driver = None
        updated_count = 0
        try:
            driver = create_browser_driver()
            # Solve once per Selenium session; retry only if portal asks again.
            ScraperBackend.captcha_solved_in_session = False
            for db_id, tid in tenders:
                log_to_gui(f"Checking: {tid}")
                driver.get(status_url)
                time.sleep(2)
                
                try:
                    # Input Tender ID
                    tid_input = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "tenderId")))
                    tid_input.clear()
                    tid_input.send_keys(tid)
                    
                    # Solve Captcha
                    if ScraperBackend.handle_captcha_interaction(driver, f"Status {tid}", "Search"):
                        new_status, _ = ScraperBackend._extract_status_and_row(driver)
                        if new_status:
                            conn = sqlite3.connect(DB_FILE)
                            old_status = conn.execute("SELECT status FROM tenders WHERE id=?", (db_id,)).fetchone()
                            conn.execute("UPDATE tenders SET status=? WHERE id=?", (new_status, db_id))
                            ScraperBackend._record_field_change_if_different(
                                conn, db_id, "status", old_status[0] if old_status else None, new_status,
                            )
                            conn.commit()
                            conn.close()
                            updated_count += 1
                            log_to_gui(f"Updated status for {tid}: {new_status}")
                        else:
                            log_to_gui(f"No Tender Stage found for {tid}")
                    else:
                        log_to_gui(f"CAPTCHA failed for {tid}. Skipping this tender.")
                except Exception as e:
                    log_to_gui(f"Error checking {tid}: {e}")
        finally:
            if driver is not None:
                driver.quit()
        log_to_gui("Status check complete.")
        return updated_count

    @staticmethod
    def download_tender_results_logic(website_id):
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NPROCURE:
            log_to_gui("Result download is not supported for nProcure yet; skipped.")
            return None
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NGGEPNIC:
            return ScraperBackend._nggepnic().download_results(website_id)
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return
        storage_runtime.require_durable_cloud_storage()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        site_row = c.execute("SELECT status_url FROM websites WHERE id=?", (website_id,)).fetchone()
        if not site_row:
            conn.close()
            log_to_gui("Status URL not configured for this website.")
            return
        status_url = site_row[0]
        c.execute("SELECT id, tender_id, folder_path FROM tenders WHERE website_id=? AND is_downloaded=1", (website_id,))
        targets = c.fetchall()
        conn.close()
        if not targets:
            log_to_gui("No tenders marked for download/result check.")
            return

        log_to_gui(f"Starting result file checks for {len(targets)} tenders...")
        target_statuses = {"Financial Bid Opening", "Financial Evaluation", "AOC", "Concluded"}
        driver = None
        try:
            driver = create_browser_driver()
            ScraperBackend.captcha_solved_in_session = False
            for db_id, tender_id, folder_path in targets:
                tender_folder = ""
                try:
                    log_to_gui(f"Checking result status: {tender_id}")
                    driver.get(status_url)
                    time.sleep(2)
                    inp = WebDriverWait(driver, 12).until(EC.presence_of_element_located((By.ID, "tenderId")))
                    inp.clear()
                    inp.send_keys(tender_id)
                    if not ScraperBackend.handle_captcha_interaction(driver, f"Result Check {tender_id}", submit_id="Search"):
                        log_to_gui(f"  CAPTCHA failed for {tender_id}.")
                        continue
                    status, row = ScraperBackend._extract_status_and_row(driver)
                    if status:
                        conn = sqlite3.connect(DB_FILE)
                        old_status = conn.execute("SELECT status FROM tenders WHERE id=?", (db_id,)).fetchone()
                        conn.execute("UPDATE tenders SET status=? WHERE id=?", (status, db_id))
                        ScraperBackend._record_field_change_if_different(
                            conn, db_id, "status", old_status[0] if old_status else None, status,
                        )
                        conn.commit()
                        conn.close()
                    if status not in target_statuses:
                        log_to_gui(f"  Status '{status}' not eligible for result docs.")
                        continue

                    view_links = row.find_elements(By.XPATH, ".//a[img[contains(@src, 'view.png')]]") if row else []
                    if not view_links and row:
                        view_links = row.find_elements(By.TAG_NAME, "a")
                    if not view_links:
                        log_to_gui("  Result view link not found.")
                        continue
                    driver.execute_script("arguments[0].click();", view_links[0])
                    time.sleep(2)

                    safe_id = re.sub(r'[\\/*?:"<>|]', "", str(tender_id))
                    storage = storage_runtime.active_document_storage()
                    existing_folder = (folder_path or "").strip()
                    if not storage.remote and existing_folder and os.path.isdir(existing_folder):
                        tender_folder = existing_folder
                    else:
                        tender_folder = os.path.join(BASE_DOWNLOAD_DIRECTORY, safe_id)
                        os.makedirs(tender_folder, exist_ok=True)
                    durable_folder = storage.folder_reference(
                        tender_folder,
                        str(tender_id or ""),
                        ScraperBackend.get_setting("storage_prefix", "tenders/"),
                    )
                    conn = sqlite3.connect(DB_FILE)
                    conn.execute("UPDATE tenders SET folder_path=? WHERE id=?", (durable_folder, db_id))
                    conn.commit()
                    conn.close()
                    got = ScraperBackend._download_result_docs_from_popup(driver, tender_id, tender_folder)
                    if got:
                        now_iso = datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z"
                        conn = sqlite3.connect(DB_FILE)
                        conn.execute("UPDATE tenders SET folder_path=?, last_downloaded_at=? WHERE id=?", (durable_folder, now_iso, db_id))
                        conn.commit()
                        conn.close()
                except Exception as e:
                    log_to_gui(f"  Result download error for {tender_id}: {e}")
                finally:
                    if tender_folder:
                        storage_runtime.cleanup_scratch_folder(tender_folder)
        finally:
            if driver is not None:
                driver.quit()
        log_to_gui("Result file check complete.")

    # Tender stages that have result documents (Fetch Status downloads them).
    RESULT_STAGES = {"Financial Bid Opening", "Financial Evaluation", "AOC", "Concluded"}
    # A tender found by portal search that isn't in the DB yet goes to the
    # archive when its stage is past bidding, else to the current list.
    PORTAL_SEARCH_ARCHIVE_STAGES = {
        "technical bid opening", "technical evaluation", "financial bid opening",
        "financial evaluation", "aoc", "concluded", "cancelled", "retender",
    }
    _NO_RECORD_MARKERS = ("no record", "no tender", "no data found", "no results found")

    @staticmethod
    def _portal_says_no_records(driver):
        try:
            text = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            return False
        return any(marker in text for marker in ScraperBackend._NO_RECORD_MARKERS)

    @staticmethod
    def _extract_status_fields(driver):
        """The first row of the Tender Status result table as
        (stage, {header: cell text}, row element); (None, {}, None) if the
        table has no rows."""
        if not ensure_scraper_dependencies():
            return None, {}, None
        try:
            table = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "tabList")))
        except Exception:
            return None, {}, None
        headers = [c.text.strip() for c in table.find_elements(By.CSS_SELECTOR, "tr.list_header td")]
        if not headers:
            headers = [c.text.strip() for c in table.find_elements(By.XPATH, ".//tbody/tr[1]/td")]
        rows = table.find_elements(By.XPATH, ".//tbody/tr[contains(@class, 'even') or contains(@class, 'odd')]")
        if not rows:
            return None, {}, None
        cells = [c.text.strip() for c in rows[0].find_elements(By.TAG_NAME, "td")]
        fields = {h: cells[i] for i, h in enumerate(headers) if h and i < len(cells)}
        log_to_gui(f"  Status table headers: {headers}")
        return fields.get("Tender Stage") or None, fields, rows[0]

    @staticmethod
    def _status_search(driver, status_url, tender_id, accept_no_records=False):
        """Search one tender ID on a NIC Tender Status page. Returns
        (captcha_ok, stage, fields, row element).

        The captcha is handled exactly like a tender document download's:
        the AI provider first (captcha_handover_after_attempts tries), then a
        manual captcha with the download's 5 tries. A manual captcha goes to
        the user who asked for the search (job payload requested_by_user_id ->
        captcha_requests.user_id, "CAPTCHA needed" push, their Captcha
        screen), or to the operator console for a job without a user."""
        ScraperBackend.captcha_solved_in_session = False
        driver.get(status_url)
        inp = WebDriverWait(driver, 12).until(EC.presence_of_element_located((By.ID, "tenderId")))
        inp.clear()
        inp.send_keys(tender_id)
        if not ScraperBackend.handle_captcha_interaction(
            driver, f"Portal search {tender_id}", submit_id="Search",
            is_download=True, accept_no_records=accept_no_records,
        ):
            return False, None, {}, None
        stage, fields, row_el = ScraperBackend._extract_status_fields(driver)
        return True, stage, fields, row_el

    @staticmethod
    def _save_result_docs(driver, row_el, target_id, tender_id, folder_path):
        """Open the row's view link and store the result documents in the
        tender's 'Results' folder. Returns (downloaded_any, scratch folder)."""
        view_links = row_el.find_elements(By.XPATH, ".//a[img[contains(@src, 'view.png')]]") if row_el else []
        if not view_links and row_el:
            view_links = row_el.find_elements(By.TAG_NAME, "a")
        if not view_links:
            log_to_gui("  Result view link not found.")
            return False, ""
        driver.execute_script("arguments[0].click();", view_links[0])

        safe_id = re.sub(r'[\\/*?:"<>|]', "", str(tender_id))
        storage = storage_runtime.active_document_storage()
        existing_folder = (folder_path or "").strip()
        if not storage.remote and existing_folder and os.path.isdir(existing_folder):
            tender_folder = existing_folder
        else:
            tender_folder = os.path.join(BASE_DOWNLOAD_DIRECTORY, safe_id)
            os.makedirs(tender_folder, exist_ok=True)

        got = ScraperBackend._download_result_docs_from_popup(
            driver, tender_id, tender_folder, folder_name="Results"
        )
        if got:
            durable_folder = storage.folder_reference(
                tender_folder,
                str(tender_id or ""),
                ScraperBackend.get_setting("storage_prefix", "tenders/"),
            )
            now_iso = datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z"
            conn = sqlite3.connect(DB_FILE)
            conn.execute(
                "UPDATE tenders SET folder_path=?, last_downloaded_at=? WHERE id=?",
                (durable_folder, now_iso, target_id),
            )
            conn.commit()
            conn.close()
            log_to_gui(f"Downloaded status document(s) for {tender_id} into 'Results'.")
        else:
            log_to_gui(f"  No result document available yet for {tender_id}.")
        return got, tender_folder

    @staticmethod
    def _apply_portal_search_result(website_id, tender_id, stage, fields, status_url):
        """Save a portal search hit. An existing tender (same tender id; this
        portal first, then any) is updated in place and keeps its current /
        archive placement; a new one is added to the archive when its stage is
        past bidding, else to the current list. Returns (tender_db_id, created,
        is_archived)."""
        def pick(*needles):
            for header, value in fields.items():
                low = header.lower()
                if value and any(n in low for n in needles):
                    return value
            return ""

        canonical = ScraperBackend.canonical_tender_id(tender_id)
        title = pick("title", "work")
        org_chain = pick("organisation", "organization", "department")
        ref_no = pick("ref")
        conn = sqlite3.connect(DB_FILE)
        try:
            row = conn.execute(
                "SELECT id, is_archived, status, title, org_chain, work_description FROM tenders "
                "WHERE normalized_tender_id=? ORDER BY CASE WHEN website_id=? THEN 0 ELSE 1 END, id LIMIT 1",
                (canonical, website_id),
            ).fetchone()
            now = time.time()
            if row:
                tender_db_id, is_archived, old_status, old_title, old_org, old_desc = row
                conn.execute(
                    "UPDATE tenders SET status=?, last_status_checked_at=?, "
                    "title=CASE WHEN COALESCE(title,'')='' THEN ? ELSE title END, "
                    "org_chain=CASE WHEN COALESCE(org_chain,'')='' THEN ? ELSE org_chain END, "
                    "work_description=CASE WHEN COALESCE(work_description,'')='' THEN ? ELSE work_description END "
                    "WHERE id=?",
                    (stage, now, title, org_chain, ref_no, tender_db_id),
                )
                ScraperBackend._record_field_change_if_different(conn, tender_db_id, "status", old_status, stage)
                conn.commit()
                return int(tender_db_id), False, bool(is_archived)
            tender_row = (
                website_id, org_chain, str(tender_id).strip(), title, "", "", "", "",
                status_url, "", "", "", "", ref_no,
            )
            ScraperBackend.upsert_tender_row(conn, tender_row)
            new_row = conn.execute(
                "SELECT id FROM tenders WHERE website_id=? AND normalized_tender_id=?",
                (website_id, canonical),
            ).fetchone()
            if not new_row:
                conn.commit()
                raise RuntimeError(f"Portal search: could not save tender {tender_id}.")
            archived = 1 if str(stage or "").strip().lower() in ScraperBackend.PORTAL_SEARCH_ARCHIVE_STAGES else 0
            conn.execute(
                "UPDATE tenders SET status=?, is_archived=?, last_status_checked_at=? WHERE id=?",
                (stage, archived, now, new_row[0]),
            )
            conn.commit()
            return int(new_row[0]), True, bool(archived)
        finally:
            conn.close()

    @staticmethod
    def portal_search_tender_logic(website_id, tender_id, client_source=False):
        """Search a tender ID on a NIC portal's Tender Status page (a client
        request) and save what it finds (see _apply_portal_search_result).
        A tender the portal doesn't know is a completed search with
        found=False, not a failure, so the job isn't retried."""
        tender_id = " ".join(str(tender_id or "").split())
        try:
            website_id = int(website_id)
        except Exception:
            raise PortalActionUnsupported("Choose a portal to search.")
        if not tender_id:
            raise PortalActionUnsupported("Enter a tender ID to search.")
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NPROCURE:
            raise PortalActionUnsupported("Portal search is not supported for nProcure.")
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NGGEPNIC:
            return ScraperBackend._nggepnic().portal_search(website_id, tender_id, client_source)
        conn = sqlite3.connect(DB_FILE)
        site_row = conn.execute("SELECT status_url FROM websites WHERE id=?", (website_id,)).fetchone()
        conn.close()
        if not site_row or not str(site_row[0] or "").strip():
            raise PortalActionUnsupported("This portal has no tender status page configured.")
        status_url = str(site_row[0]).strip()
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return False
        storage_runtime.require_durable_cloud_storage()

        driver = None
        tender_folder = ""
        try:
            driver = create_browser_driver()
            log_to_gui(f"Portal search: {tender_id}")
            captcha_ok, stage, fields, row_el = ScraperBackend._status_search(
                driver, status_url, tender_id, accept_no_records=True,
            )
            if not captcha_ok:
                log_to_gui(f"  CAPTCHA failed for {tender_id}.")
                return False
            if not stage:
                log_to_gui(f"Portal search: {tender_id} not found on this portal.")
                return {"found": False, "tender_id": tender_id, "website_id": website_id}
            tender_db_id, created, is_archived = ScraperBackend._apply_portal_search_result(
                website_id, tender_id, stage, fields, status_url,
            )
            log_to_gui(
                f"Portal search: {tender_id} -> '{stage}', "
                f"{'added to' if created else 'updated in'} {'archive' if is_archived else 'current'} (#{tender_db_id})."
            )
            result_files = False
            if stage in ScraperBackend.RESULT_STAGES and row_el is not None:
                conn = sqlite3.connect(DB_FILE)
                folder_row = conn.execute("SELECT folder_path FROM tenders WHERE id=?", (tender_db_id,)).fetchone()
                conn.close()
                result_files, tender_folder = ScraperBackend._save_result_docs(
                    driver, row_el, tender_db_id, tender_id, folder_row[0] if folder_row else "",
                )
            return {
                "found": True, "tender_id": tender_id, "website_id": website_id,
                "tender_db_id": tender_db_id, "created": created, "is_archived": is_archived,
                "stage": stage, "fields": fields, "result_files": bool(result_files),
            }
        except PortalActionUnsupported:
            raise
        except Exception as e:
            log_to_gui(f"Portal search error for {tender_id}: {e}")
            return False
        finally:
            if driver is not None:
                driver.quit()
            if tender_folder:
                storage_runtime.cleanup_scratch_folder(tender_folder)

    @staticmethod
    def fetch_tender_status_single_logic(tender_db_id, client_source=False):
        if ScraperBackend.tender_portal_type(tender_db_id) == PORTAL_NPROCURE:
            raise PortalActionUnsupported("Status checks are not supported for nProcure tenders yet.")
        if ScraperBackend.tender_portal_type(tender_db_id) == PORTAL_NGGEPNIC:
            return ScraperBackend._nggepnic().fetch_status_single(tender_db_id, client_source)
        # client_source: a mobile-app request. Once the status was read and saved the
        # job counts as done even if no result documents exist yet -- returning False
        # made the runner retry (captcha + browser session each time) for nothing.
        try:
            target_id = int(tender_db_id)
        except Exception:
            log_to_gui("Fetch status: invalid tender selection.")
            return False
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return False
        storage_runtime.require_durable_cloud_storage()
        conn = sqlite3.connect(DB_FILE)
        row = conn.execute(
            "SELECT website_id, tender_id, folder_path FROM tenders WHERE id=?",
            (target_id,)
        ).fetchone()
        conn.close()
        if not row:
            log_to_gui("Fetch status: selected tender not found.")
            return False
        website_id, tender_id, folder_path = row
        tender_id = str(tender_id or "").strip()
        if not tender_id:
            log_to_gui("Fetch status: selected tender has no tender ID.")
            return False

        conn = sqlite3.connect(DB_FILE)
        site_row = conn.execute("SELECT status_url FROM websites WHERE id=?", (website_id,)).fetchone()
        conn.close()
        if not site_row or not str(site_row[0] or "").strip():
            log_to_gui("Fetch status: status URL not configured for this website.")
            return False
        status_url = site_row[0]

        target_statuses = {"Financial Bid Opening", "Financial Evaluation", "AOC", "Concluded"}
        driver = None
        tender_folder = ""
        got = False
        try:
            driver = create_browser_driver()
            ScraperBackend.captcha_solved_in_session = False
            log_to_gui(f"Checking status: {tender_id}")
            driver.get(status_url)
            inp = WebDriverWait(driver, 12).until(EC.presence_of_element_located((By.ID, "tenderId")))
            inp.clear()
            inp.send_keys(tender_id)
            if not ScraperBackend.handle_captcha_interaction(driver, f"Status {tender_id}", submit_id="Search"):
                log_to_gui(f"  CAPTCHA failed for {tender_id}.")
                return False
            status, row_el = ScraperBackend._extract_status_and_row(driver)
            if status:
                conn = sqlite3.connect(DB_FILE)
                old_status = conn.execute("SELECT status FROM tenders WHERE id=?", (target_id,)).fetchone()
                conn.execute(
                    "UPDATE tenders SET status=?, last_status_checked_at=? WHERE id=?",
                    (status, time.time(), target_id),
                )
                ScraperBackend._record_field_change_if_different(
                    conn, target_id, "status", old_status[0] if old_status else None, status,
                )
                conn.commit()
                conn.close()
                log_to_gui(f"Updated status for {tender_id}: {status}")
            else:
                log_to_gui(f"No Tender Stage found for {tender_id}")
                return False
            if status not in target_statuses:
                log_to_gui(f"  Status '{status}' not eligible for result docs yet.")
                return bool(client_source)

            view_links = row_el.find_elements(By.XPATH, ".//a[img[contains(@src, 'view.png')]]") if row_el else []
            if not view_links and row_el:
                view_links = row_el.find_elements(By.TAG_NAME, "a")
            if not view_links:
                log_to_gui("  Result view link not found.")
                return bool(client_source)
            driver.execute_script("arguments[0].click();", view_links[0])

            safe_id = re.sub(r'[\\/*?:"<>|]', "", str(tender_id))
            storage = storage_runtime.active_document_storage()
            existing_folder = (folder_path or "").strip()
            if not storage.remote and existing_folder and os.path.isdir(existing_folder):
                tender_folder = existing_folder
            else:
                tender_folder = os.path.join(BASE_DOWNLOAD_DIRECTORY, safe_id)
                os.makedirs(tender_folder, exist_ok=True)

            got = ScraperBackend._download_result_docs_from_popup(
                driver, tender_id, tender_folder, folder_name="Results"
            )
            if got:
                durable_folder = storage.folder_reference(
                    tender_folder,
                    str(tender_id or ""),
                    ScraperBackend.get_setting("storage_prefix", "tenders/"),
                )
                now_iso = datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z"
                conn = sqlite3.connect(DB_FILE)
                conn.execute(
                    "UPDATE tenders SET folder_path=?, last_downloaded_at=? WHERE id=?",
                    (durable_folder, now_iso, target_id),
                )
                conn.commit()
                conn.close()
                log_to_gui(f"Downloaded status document(s) for {tender_id} into 'Results'.")
            else:
                log_to_gui(f"  No result document available yet for {tender_id}.")
            return bool(got or client_source)
        except Exception as e:
            log_to_gui(f"Fetch status error for {tender_id}: {e}")
            return False
        finally:
            if driver is not None:
                driver.quit()
            if tender_folder:
                storage_runtime.cleanup_scratch_folder(tender_folder)

    @staticmethod
    def refresh_tender_details_logic(website_id, target_db_ids):
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NPROCURE:
            return ScraperBackend._nprocure().refresh_details(website_id, target_db_ids)
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NGGEPNIC:
            return ScraperBackend._nggepnic().refresh_details(website_id, target_db_ids)
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return False
        ids = []
        if target_db_ids:
            try:
                ids = [int(x) for x in target_db_ids]
            except Exception:
                ids = []
        if not ids:
            log_to_gui("No tenders were selected to refresh.")
            return False

        conn = sqlite3.connect(DB_FILE)
        placeholders = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT id, tender_url FROM tenders WHERE website_id=? AND id IN ({placeholders})",
            (website_id, *ids),
        ).fetchall()
        conn.close()

        targets = [(int(r[0]), str(r[1] or "").strip()) for r in rows if str(r[1] or "").strip()]
        if not targets:
            log_to_gui("Selected tender(s) have no stored URL to refresh from.")
            return False

        # (column, label variations, allow_contains) — mirrors fetch_tenders_logic's
        # detail-page extraction so a tender-scoped refresh and the org-wide scrape
        # source the same fields the same way. closing_date/opening_date/
        # published_date are deliberately NOT refreshed here: get_detail_by_label
        # fuzzy-matches against the whole page and can land on a corrigendum
        # section's own date instead of the tender's real one, which was
        # corrupting already-correct dates on refresh — those three columns are
        # only ever set from the listing table in fetch_tenders_logic now.
        detail_fields = (
            ("emd", ["EMD Amount In â‚¹", "EMD Amount (in Rs.)", "EMD Amount In", "EMD Amount", "EMD"], True),
            ("tender_value", ["Tender Value In â‚¹", "Tender Value In Rs.", "Tender Value In", "Tender Value"], True),
            ("location", ["Location", "Work Location", "Place of Work"], True),
            ("tender_category", ["Tender Category"], False),
            ("pre_bid_meeting_date", ["Pre Bid Meeting Date", "Pre-Bid Meeting Date"], True),
            ("work_description", ["Work Description", "Description of Work", "Work Desc"], True),
        )

        log_to_gui(f"Refreshing details for {len(targets)} tender(s)...")
        # Read the tender's own detail page as raw HTML — the same way
        # fetch_tenders_logic (and backend/'s reference scraper) does. A live
        # browser is not needed here: the detail page's text (Critical Dates,
        # Work Item Details, corrigendum list) is public; only the file
        # downloads are captcha-gated. Using the JS-rendered DOM here let
        # get_detail_by_label grab dynamic page-clock cells for the date
        # fields.
        for db_id, tender_url in targets:
            try:
                d_res = ScraperBackend.safe_request(tender_url)
                if not d_res:
                    log_to_gui(f"  Could not open tender page for id {db_id}. Skipping.")
                    continue
                d_soup = BeautifulSoup(d_res.text, 'html.parser')
                updates = {}
                for column, labels, allow_contains in detail_fields:
                    value = ScraperBackend.get_detail_by_label(d_soup, labels, allow_contains=allow_contains)
                    if value:
                        updates[column] = value
                prebid_count, corrigendum_count = ScraperBackend.extract_prebid_corrigendum_counts(d_soup)
                if prebid_count is not None:
                    updates["prebid_count"] = prebid_count
                if corrigendum_count is not None:
                    updates["corrigendum_count"] = corrigendum_count
                if not updates:
                    log_to_gui(f"  No fields found on the tender page for id {db_id}; nothing updated.")
                    continue
                set_clause = ",".join(f"{col}=?" for col in updates)
                conn = sqlite3.connect(DB_FILE)
                conn.execute(
                    f"UPDATE tenders SET {set_clause},last_scraped_at=? WHERE id=?",
                    (*updates.values(), time.time(), db_id),
                )
                ScraperBackend._store_corrigendum_latest(
                    conn, db_id, ScraperBackend.extract_latest_corrigenda(d_soup)
                )
                conn.commit()
                conn.close()
                log_to_gui(f"  Refreshed {', '.join(updates.keys())} for id {db_id}.")
            except Exception as e:
                log_to_gui(f"  Error refreshing id {db_id}: {e}")
        log_to_gui("Tender detail refresh complete.")
        return True

    @staticmethod
    def download_tenders_logic(website_id, target_db_ids=None, forced_mode=None, include_all=False):
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NPROCURE:
            return ScraperBackend._nprocure().download_tenders(website_id, target_db_ids, forced_mode, include_all)
        if ScraperBackend.website_portal_type(website_id) == PORTAL_NGGEPNIC:
            return ScraperBackend._nggepnic().download_tenders(website_id, target_db_ids, forced_mode, include_all)
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return False
        storage_runtime.require_durable_cloud_storage()
        ScraperBackend.ensure_download_tables()
        ids = []
        if target_db_ids:
            try:
                ids = [int(x) for x in target_db_ids]
            except Exception:
                ids = []
        mode_override = str(forced_mode or "").strip().lower()
        if mode_override == "auto":
            mode_override = ""
        if mode_override not in {"full", "update"}:
            mode_override = ""
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        where_sql = "website_id=? AND COALESCE(is_archived,0)=0"
        params = [website_id]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            where_sql += f" AND id IN ({placeholders})"
            params.extend(ids)
        elif not include_all:
            where_sql += " AND COALESCE(is_downloaded,0)=1"
        c.execute(
            f"SELECT id, tender_id, title, tender_url, last_downloaded_at, folder_path "
            f"FROM tenders WHERE {where_sql}",
            tuple(params)
        )
        to_download = c.fetchall()
        conn.close()
        
        if not to_download:
            log_to_gui("No tenders marked for download.")
            return False

        # Get base URL for session refresh
        conn = sqlite3.connect(DB_FILE)
        site_url_row = conn.execute("SELECT url FROM websites WHERE id=?", (website_id,)).fetchone()
        conn.close()
        base_url = site_url_row[0] if site_url_row else "https://mahatenders.gov.in/nicgep/app?page=FrontEndTendersByOrganisation&service=page"

        log_to_gui(f"Starting download for {len(to_download)} tenders...")

        # One persistent browser session, serialized across download jobs. The
        # CAPTCHA solved for it carries over to every tender on this website
        # until the session goes stale / idle / the browser is restarted.
        ScraperBackend._download_lock.acquire()
        try:
            return ScraperBackend._run_download_loop(
                website_id, base_url, to_download, mode_override
            )
        finally:
            ScraperBackend._download_driver_last_used = time.time()
            ScraperBackend._download_lock.release()

    @staticmethod
    def _run_download_loop(website_id, base_url, to_download, mode_override):
        driver = None
        try:
            driver = ScraperBackend._acquire_download_driver(website_id, base_url)
            wait = WebDriverWait(driver, 20)
        except Exception as e:
            log_to_gui(f"Failed to initialize Selenium session: {e}")
            ScraperBackend.close_download_session()
            return False

        # Files download_file_with_requests refused as "not the real document",
        # and per-tender failures that make the job fail instead of "finished".
        _job_runtime.rejected_downloads = rejected = []
        failed_tenders = []

        for db_id, t_id, title, url, last_dl, existing_folder in to_download:
            requested_mode = mode_override if mode_override else "update"
            
            safe_id = re.sub(r'[\\/*?:"<>|]',"", t_id)
            preferred_dir = os.path.join(BASE_DOWNLOAD_DIRECTORY, safe_id)
            existing = str(existing_folder or "").strip()
            if existing:
                try:
                    ex_abs = os.path.normcase(os.path.abspath(existing))
                    pref_abs = os.path.normcase(os.path.abspath(preferred_dir))
                    save_dir = existing if ex_abs == pref_abs else preferred_dir
                except Exception:
                    save_dir = preferred_dir
            else:
                save_dir = preferred_dir
            if not os.path.exists(save_dir): os.makedirs(save_dir)
            download_mode = ScraperBackend._resolve_download_mode(requested_mode, t_id, save_dir)
            log_to_gui(f"Processing: {t_id} (Mode: {download_mode})...")
            any_new_download = False
            docs_locked = False      # the shared CAPTCHA gate stayed unsolved
            locked_files = []        # gated files still needed but not fetched
            rejected_start = len(rejected)

            try:
                if not ScraperBackend.open_tender_page_with_recovery(driver, base_url, url):
                    log_to_gui(f"Could not recover session for {t_id}. Skipping.")
                    continue

                # --- 0. Unlock Tender Notice + Zip file (shared captcha gate) ---
                # This portal shows the notice as "docDownload" and the zip file as
                # "DirectLink_8" until a single captcha is solved; clicking either one
                # opens the same captcha, and solving it reloads this same page with
                # the notice now at "DirectLink_0" and the zip file at "DirectLink_7".
                # Do this once per tender (or once per session, if already unlocked)
                # instead of each document type trying its own separate reveal.
                if download_mode == 'full' and not ScraperBackend.captcha_solved_in_session:
                    try:
                        unlock_trigger = None
                        for locator_id in ("docDownload", "DirectLink_8"):
                            try:
                                unlock_trigger = wait.until(EC.element_to_be_clickable((By.ID, locator_id)))
                                break
                            except Exception:
                                continue
                        if unlock_trigger:
                            driver.execute_script("arguments[0].click();", unlock_trigger)
                            if ScraperBackend.handle_captcha_interaction(driver, "Tender documents", is_download=True):
                                for by, locator in (
                                    (By.PARTIAL_LINK_TEXT, "Tendernotice"),
                                    (By.ID, "DirectLink_0"),
                                ):
                                    _, unlocked_href = ScraperBackend._wait_for_href(driver, by, locator, timeout=15)
                                    if unlocked_href:
                                        break
                            else:
                                # Behind an unsolved CAPTCHA the portal serves its own
                                # page, not the notice/zip — don't fetch and log that.
                                docs_locked = True
                                log_to_gui("  CAPTCHA not solved: the Tender Notice and Zip file stay locked.")
                    except Exception as e:
                        log_to_gui(f"  Could not unlock tender documents: {e}")

                # --- 1. Tender Notice (Full Mode Only) ---
                if download_mode == 'full':
                    try:
                        notice_filename = f"Tendernotice_{safe_id}.pdf"
                        notice_path = os.path.join(save_dir, notice_filename)
                        notice_done = ScraperBackend.should_skip_file(
                            t_id, notice_filename, notice_path, file_type="notice"
                        )
                        if not notice_done and docs_locked:
                            locked_files.append("Tender Notice")
                        elif not notice_done:
                            log_to_gui("  Checking Tender Notice...")
                            # Re-open the tender page first, the same way sections 3 & 4
                            # (and backend/'s per-section download flow) do. The shared
                            # CAPTCHA step in section 0 can leave the driver on the status
                            # view, so the unlocked "DirectLink_N" anchors are only present
                            # on a fresh load of the tender URL.
                            ScraperBackend.open_tender_page_with_recovery(driver, base_url, url)
                            # The document's numeric "DirectLink_N" id isn't stable across
                            # tenders (it depends on how many other links precede it on the
                            # page), so match the link by its visible filename text first,
                            # the same way the Zip block already does, and fall back to the
                            # id we usually see (DirectLink_0) if that text search fails.
                            href = ""
                            for by, locator in (
                                (By.PARTIAL_LINK_TEXT, "Tendernotice"),
                                (By.ID, "DirectLink_0"),
                            ):
                                _, href = ScraperBackend._wait_for_href(driver, by, locator, timeout=10)
                                if href:
                                    break
                            if not href:
                                log_to_gui("  Could not find the Tender Notice link on the page.")
                                try:
                                    diag = driver.find_elements(By.XPATH, "//a[contains(@id, 'DirectLink_')]")
                                    if diag:
                                        summary = ", ".join(
                                            f"{el.get_attribute('id')}={'set' if (el.get_attribute('href') or '').strip() else 'empty'}"
                                            for el in diag
                                        )
                                        log_to_gui(f"  Diagnostic - links on page: {summary}")
                                    else:
                                        log_to_gui("  Diagnostic - no DirectLink_* elements found on page at all.")
                                except Exception:
                                    pass
                            elif ScraperBackend.download_file_with_requests(href, notice_path, driver.get_cookies(), t_id, file_type="notice"):
                                log_to_gui("  Downloaded Tender Notice.")
                                any_new_download = True
                            else:
                                log_to_gui("  Tender Notice link was found but the download failed.")
                        else:
                            log_to_gui("  Skipping Tender Notice (already logged and file exists).")
                    except Exception as e:
                        log_to_gui(f"  Notice download error: {e}")

                # --- 2. Zip File (Full Mode Only) ---
                if download_mode == 'full':
                    try:
                        zip_filename = f"{safe_id}.zip"
                        zip_path = os.path.join(save_dir, zip_filename)
                        zip_done = ScraperBackend.should_skip_file(
                            t_id, zip_filename, zip_path, file_type="zip"
                        )
                        if not zip_done and docs_locked:
                            locked_files.append("Zip file")
                        elif not zip_done:
                            log_to_gui("  Checking Zip File...")
                            # Re-open the tender page first (see the Tender Notice block) —
                            # the shared section-0 CAPTCHA step can leave the driver off the
                            # detail page, hiding the unlocked "DirectLink_N" / zip anchor.
                            ScraperBackend.open_tender_page_with_recovery(driver, base_url, url)
                            zip_href = None
                            for by, locator in (
                                (By.PARTIAL_LINK_TEXT, "Download as zip file"),
                                (By.PARTIAL_LINK_TEXT, "Download as zip"),
                                (By.ID, "DirectLink_7"),
                            ):
                                _, zip_href = ScraperBackend._wait_for_href(driver, by, locator, timeout=10)
                                if zip_href:
                                    break
                            if not zip_href:
                                log_to_gui("  Could not find the Zip file link on the page.")
                                try:
                                    diag = driver.find_elements(By.XPATH, "//a[contains(@id, 'DirectLink_')]")
                                    if diag:
                                        summary = ", ".join(
                                            f"{el.get_attribute('id')}={'set' if (el.get_attribute('href') or '').strip() else 'empty'}"
                                            for el in diag
                                        )
                                        log_to_gui(f"  Diagnostic - links on page: {summary}")
                                    else:
                                        log_to_gui("  Diagnostic - no DirectLink_* elements found on page at all.")
                                except Exception:
                                    pass
                            elif ScraperBackend.download_file_with_requests(zip_href, zip_path, driver.get_cookies(), t_id, file_type="zip"):
                                log_to_gui("  Downloaded Zip File.")
                                any_new_download = True
                            else:
                                log_to_gui("  Zip link was found but the download failed.")
                        else:
                            log_to_gui("  Skipping Zip file (already logged and file exists).")
                    except Exception as e:
                        log_to_gui(f"  Zip download error: {e}")

                # --- 3. Pre-Bid Meeting (Always Check) ---
                try:
                    prebid_filename = f"PreBid_Meeting_{safe_id}.pdf"
                    prebid_path = os.path.join(save_dir, prebid_filename)
                    if ScraperBackend.open_tender_page_with_recovery(driver, base_url, url):
                        _, href = ScraperBackend._wait_for_href(driver, By.ID, "DirectLink_2", timeout=10)
                        if not href:
                            log_to_gui("  No Pre-Bid file found.")
                        elif ScraperBackend.should_skip_file(
                            t_id, prebid_filename, prebid_path,
                            source_url=href, file_type="prebid",
                        ):
                            log_to_gui("  Skipping Pre-Bid file (already logged and file exists).")
                        elif ScraperBackend.download_file_with_requests(href, prebid_path, driver.get_cookies(), t_id, file_type="prebid"):
                            log_to_gui("  Downloaded Pre-Bid File.")
                            any_new_download = True
                        else:
                            log_to_gui("  Pre-Bid file link not found.")
                except Exception as e:
                    log_to_gui(f"  Pre-bid error: {e}")

                # --- 4. Corrigendums (Always Check) ---
                try:
                    log_to_gui("  Checking Corrigendums...")
                    if ScraperBackend.open_tender_page_with_recovery(driver, base_url, url):
                        main_window = driver.current_window_handle
                        corr_links = driver.find_elements(By.XPATH, "//a[contains(@title, 'View Corrigendum History')]")
                        if corr_links:
                            driver.execute_script("arguments[0].click();", corr_links[0])
                            wait.until(EC.number_of_windows_to_be(2))
                            for handle in driver.window_handles:
                                if handle != main_window:
                                    driver.switch_to.window(handle)
                                    break

                            docs = wait.until(EC.presence_of_all_elements_located((By.XPATH, "//a[contains(@id, 'DirectLink_')]")))
                            for doc in docs:
                                href = doc.get_attribute('href')
                                name = (doc.text or "").strip()
                                if href and name:
                                    safe_name = re.sub(r'[\\/*?:"<>|]', "", name)
                                    fpath = os.path.join(save_dir, safe_name)
                                    if ScraperBackend.should_skip_file(
                                        t_id, safe_name, fpath,
                                        source_url=href, file_type="corrigendum",
                                    ):
                                        continue
                                    if ScraperBackend.download_file_with_requests(href, fpath, driver.get_cookies(), t_id, file_type="corrigendum"):
                                        log_to_gui(f"    Downloaded Corrigendum: {safe_name}")
                                        any_new_download = True
                            driver.close()
                            driver.switch_to.window(main_window)
                except Exception as e:
                    log_to_gui(f"  Corrigendum error: {e}")
                    try:
                        if 'main_window' in locals():
                            driver.switch_to.window(main_window)
                    except Exception:
                        pass

                # Update DB
                ScraperBackend.record_tender_download_result(
                    db_id, t_id, save_dir, any_new_download=any_new_download
                )

                problems = []
                if locked_files:
                    problems.append(
                        f"the portal CAPTCHA was not solved, so the {' and '.join(locked_files)} "
                        "could not be downloaded"
                    )
                if len(rejected) > rejected_start:
                    problems.append(
                        "the portal sent a page instead of the real file for "
                        + ", ".join(rejected[rejected_start:])
                    )
                if problems:
                    error = "; ".join(problems)
                    failed_tenders.append(f"{t_id}: {error}")
                    log_to_gui(f"  Download incomplete for {t_id}: {error}.")
                    conn = sqlite3.connect(DB_FILE)
                    conn.execute(
                        "UPDATE tenders SET download_status='failed', last_download_error=? WHERE id=?",
                        (error, db_id),
                    )
                    conn.commit()
                    conn.close()

            except Exception as e:
                log_to_gui(f"Error accessing {url}: {e}")
                conn = sqlite3.connect(DB_FILE)
                conn.execute(
                    "UPDATE tenders SET download_status='failed', last_update_checked_at=?, last_download_error=? WHERE id=?",
                    (time.time(), str(e), db_id),
                )
                conn.commit()
                conn.close()
                if isinstance(e, (WebDriverException, TimeoutException)):
                    log_to_gui("Browser connection was lost; restarting the browser to continue with the remaining tenders...")
                    ScraperBackend.close_download_session()
                    try:
                        driver = ScraperBackend._acquire_download_driver(website_id, base_url)
                        wait = WebDriverWait(driver, 20)
                    except Exception as restart_error:
                        log_to_gui(f"Could not restart the browser: {restart_error}. Stopping remaining downloads.")
                        break
            finally:
                storage_runtime.cleanup_scratch_folder(save_dir)

        # The browser session is kept alive on purpose — see _acquire_download_driver.
        ScraperBackend._download_driver_last_used = time.time()
        _job_runtime.rejected_downloads = None
        log_to_gui("Download process finished.")
        if failed_tenders:
            # The job's last log line becomes its error, so the client sees why.
            log_to_gui("Download failed for " + " | ".join(failed_tenders) + ".")
            return False
        return True

    @staticmethod
    def download_docs_for_tender_to_folder(source_tender_id, destination_folder):
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return False
        tender_id = str(source_tender_id or "").strip()
        dest = str(destination_folder or "").strip()
        if not tender_id:
            log_to_gui("Download Docs: missing source tender id.")
            return False
        if not dest:
            log_to_gui("Download Docs: missing destination folder.")
            return False
        os.makedirs(dest, exist_ok=True)

        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        row = c.execute(
            "SELECT id, website_id FROM tenders WHERE TRIM(COALESCE(tender_id,''))=? LIMIT 1",
            (tender_id,)
        ).fetchone()
        if not row:
            conn.close()
            log_to_gui(f"Download Docs: tender not found for id '{tender_id}'.")
            return False
        target_db_id, website_id = row
        backups = c.execute(
            "SELECT id, COALESCE(is_downloaded,0), COALESCE(folder_path,'') FROM tenders WHERE website_id=?",
            (website_id,)
        ).fetchall()
        conn.close()

        success = False
        try:
            conn = sqlite3.connect(DB_FILE)
            c = conn.cursor()
            c.execute("UPDATE tenders SET is_downloaded=0 WHERE website_id=?", (website_id,))
            c.execute(
                "UPDATE tenders SET is_downloaded=1, folder_path=? WHERE id=?",
                (dest, target_db_id)
            )
            conn.commit()
            conn.close()

            ScraperBackend.download_tenders_logic(website_id)
            success = True
        finally:
            conn = sqlite3.connect(DB_FILE)
            c = conn.cursor()
            for tid, was_selected, old_folder in backups:
                c.execute(
                    "UPDATE tenders SET is_downloaded=?, folder_path=? WHERE id=?",
                    (int(was_selected or 0), str(old_folder or "").strip(), tid)
                )
            conn.commit()
            conn.close()
        return success

    @staticmethod
    def download_updates_for_tender_to_folder(source_tender_id, destination_folder):
        if not ensure_scraper_dependencies():
            log_to_gui(scraper_dependency_message())
            return False
        tender_id = str(source_tender_id or "").strip()
        dest = str(destination_folder or "").strip()
        if not tender_id:
            log_to_gui("Update Docs: missing source tender id.")
            return False
        if not dest:
            log_to_gui("Update Docs: missing destination folder.")
            return False
        os.makedirs(dest, exist_ok=True)

        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        row = c.execute(
            "SELECT id, website_id, COALESCE(is_downloaded,0), COALESCE(folder_path,'') "
            "FROM tenders WHERE TRIM(COALESCE(tender_id,''))=? LIMIT 1",
            (tender_id,)
        ).fetchone()
        if not row:
            conn.close()
            log_to_gui(f"Update Docs: tender not found for id '{tender_id}'.")
            return False
        target_db_id, website_id, old_selected, old_folder = row
        conn.close()

        success = False
        try:
            conn = sqlite3.connect(DB_FILE)
            c = conn.cursor()
            c.execute(
                "UPDATE tenders SET is_downloaded=1, folder_path=? WHERE id=?",
                (dest, target_db_id)
            )
            conn.commit()
            conn.close()

            ScraperBackend.download_tenders_logic(
                website_id,
                target_db_ids=[target_db_id],
                forced_mode="update",
            )
            success = True
        finally:
            conn = sqlite3.connect(DB_FILE)
            c = conn.cursor()
            c.execute(
                "UPDATE tenders SET is_downloaded=?, folder_path=? WHERE id=?",
                (int(old_selected or 0), str(old_folder or "").strip(), target_db_id)
            )
            conn.commit()
            conn.close()
        return success

    @staticmethod
    def download_single_tender_logic(tender_db_id, mode):
        if ScraperBackend.tender_portal_type(tender_db_id) == PORTAL_NPROCURE:
            return ScraperBackend._nprocure().download_single(tender_db_id, mode)
        if ScraperBackend.tender_portal_type(tender_db_id) == PORTAL_NGGEPNIC:
            return ScraperBackend._nggepnic().download_single(tender_db_id, mode)
        try:
            target_id = int(tender_db_id)
        except Exception:
            log_to_gui("Download: invalid tender selection.")
            return False
        mode_txt = str(mode or "").strip().lower()
        if mode_txt == "auto":
            mode_txt = ""
        if mode_txt not in {"full", "update", "redownload"}:
            mode_txt = ""
        conn = sqlite3.connect(DB_FILE)
        row = conn.execute(
            "SELECT website_id, COALESCE(is_archived,0) FROM tenders WHERE id=?",
            (target_id,)
        ).fetchone()
        conn.close()
        if not row:
            log_to_gui("Download: selected tender not found.")
            return False
        website_id, is_archived = row
        if int(is_archived or 0) != 0:
            log_to_gui("Download: selected tender is archived; only active tenders are allowed.")
            return False

        if mode_txt == "update":
            # Cheap portal check first (plain HTTP, no browser session): only
            # start the Selenium download when the portal lists more
            # corrigendum/pre-bid files than the last completed run covered.
            counts_fresh = ScraperBackend.refresh_tender_counts(target_id)
            if counts_fresh:
                available, portal_total, recorded_total = ScraperBackend.new_portal_files_available(target_id)
                if not available:
                    conn = sqlite3.connect(DB_FILE)
                    conn.execute(
                        "UPDATE tenders SET last_update_checked_at=? WHERE id=?",
                        (time.time(), target_id),
                    )
                    conn.commit()
                    conn.close()
                    log_to_gui(
                        f"No new corrigendum/pre-bid files on the portal for tender #{target_id} "
                        f"(portal {portal_total}, already covered {recorded_total}). Skipping download."
                    )
                    return True
                log_to_gui(
                    f"New corrigendum/pre-bid files on the portal for tender #{target_id} "
                    f"(portal {portal_total}, already covered {recorded_total}). Starting update download."
                )
            else:
                log_to_gui(
                    f"Could not read portal counts for tender #{target_id}; running the update download anyway."
                )

        forced = mode_txt == "redownload"
        if forced:
            log_to_gui(f"Re-download requested for tender #{target_id}: existing stored files will be fetched again.")
        _job_runtime.force_redownload = forced
        try:
            result = ScraperBackend.download_tenders_logic(
                website_id, target_db_ids=[target_id],
                forced_mode="full" if forced else mode_txt,
            )
        finally:
            _job_runtime.force_redownload = False
        return result is not False

    @staticmethod
    def refresh_tender_counts(tender_db_id):
        """Re-read one tender's portal page (plain HTTP) and store its current
        prebid/corrigendum counts. Returns True only if both counts were read
        and saved, so callers never treat a failed read as "nothing new"."""
        if not ensure_scraper_dependencies():
            return False
        try:
            conn = sqlite3.connect(DB_FILE)
            row = conn.execute("SELECT tender_url FROM tenders WHERE id=?", (int(tender_db_id),)).fetchone()
            conn.close()
            tender_url = str(row[0] or "").strip() if row else ""
            if not tender_url:
                return False
            d_res = ScraperBackend.safe_request(tender_url)
            if not d_res:
                return False
            d_soup = BeautifulSoup(d_res.text, 'html.parser')
            prebid_count, corrigendum_count = ScraperBackend.extract_prebid_corrigendum_counts(d_soup)
            if prebid_count is None or corrigendum_count is None:
                return False
            conn = sqlite3.connect(DB_FILE)
            old_counts = conn.execute(
                "SELECT prebid_count, corrigendum_count FROM tenders WHERE id=?", (int(tender_db_id),)
            ).fetchone()
            conn.execute(
                "UPDATE tenders SET prebid_count=?, corrigendum_count=?, last_scraped_at=? WHERE id=?",
                (int(prebid_count), int(corrigendum_count), time.time(), int(tender_db_id)),
            )
            ScraperBackend._record_field_change_if_different(
                conn, tender_db_id, "prebid_count", old_counts[0] if old_counts else None, int(prebid_count),
            )
            ScraperBackend._record_field_change_if_different(
                conn, tender_db_id, "corrigendum_count", old_counts[1] if old_counts else None, int(corrigendum_count),
            )
            ScraperBackend._store_corrigendum_latest(
                conn, tender_db_id, ScraperBackend.extract_latest_corrigenda(d_soup)
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            log_to_gui(f"  Error refreshing counts for tender #{tender_db_id}: {e}")
            return False

    @staticmethod
    def new_portal_files_available(tender_db_id):
        """(available, portal_total, recorded_total): whether the portal's
        prebid+corrigendum count exceeds what the last completed download run
        covered (or, for tenders with no recorded run, the corrigendum/pre-bid
        files actually stored)."""
        conn = sqlite3.connect(DB_FILE)
        row = conn.execute(
            "SELECT COALESCE(prebid_count,0), COALESCE(corrigendum_count,0), "
            "last_dl_prebid_count, last_dl_corrigendum_count, COALESCE(tender_id,''), "
            "corrigendum_latest, last_dl_corrigendum_latest "
            "FROM tenders WHERE id=?",
            (int(tender_db_id),),
        ).fetchone()
        if not row:
            conn.close()
            return True, 0, 0
        # The Latest Corrigendum List shows only the newest corrigenda, so a new
        # one can replace an old row with the count unchanged: a different list
        # than at the last download also means new files.
        latest, downloaded_latest = row[5], row[6]
        if latest is not None and downloaded_latest is None:
            # Downloaded before the list was tracked: today's list is the baseline.
            conn.execute(
                "UPDATE tenders SET last_dl_corrigendum_latest=? WHERE id=?", (latest, int(tender_db_id))
            )
            conn.commit()
        elif latest is not None and latest != downloaded_latest:
            portal_total = int(row[0]) + int(row[1])
            conn.close()
            log_to_gui(f"  Corrigendum list changed on the portal: '{downloaded_latest}' -> '{latest}'.")
            return True, portal_total, portal_total
        portal_total = int(row[0]) + int(row[1])
        if row[2] is not None and row[3] is not None:
            recorded_total = int(row[2]) + int(row[3])
        else:
            recorded_total = int(conn.execute(
                "SELECT COUNT(*) FROM downloaded_files WHERE file_type IN ('corrigendum','prebid') "
                "AND COALESCE(download_status,'complete')='complete' AND "
                "(tender_db_id=? OR (tender_db_id IS NULL AND UPPER(TRIM(COALESCE(tender_id,'')))=?))",
                (int(tender_db_id), ScraperBackend.canonical_tender_id(row[4])),
            ).fetchone()[0])
        conn.close()
        return portal_total > recorded_total, portal_total, recorded_total

    @staticmethod
    def archive_completed_tenders_logic(website_id, emit_log=True):
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        # closing_date is an IST wall-clock time; the server clock may be UTC.
        ist_now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).replace(tzinfo=None)
        grace_cutoff = ist_now - datetime.timedelta(hours=24)
        overdue_ids = []
        rows = c.execute(
            "SELECT id, closing_date FROM tenders WHERE website_id=? AND COALESCE(is_archived,0)=0",
            (website_id,)
        ).fetchall()
        for tid, closing_raw in rows:
            closing_dt = ScraperBackend.parse_closing_datetime(closing_raw)
            if closing_dt and closing_dt < grace_cutoff:
                overdue_ids.append(tid)
        changed = 0
        if overdue_ids:
            c.executemany("UPDATE tenders SET is_archived=1 WHERE id=?", [(tid,) for tid in overdue_ids])
            changed = int(c.rowcount or 0)
        conn.commit()
        conn.close()
        if emit_log:
            log_to_gui(f"Archived {changed} tenders (24h+ past closing_date).")
        return changed

    @staticmethod
    def push_local_data_to_cloud(website_id=None):
        if db_compat.using_postgres():
            raise RuntimeError("This server is already writing directly to Postgres; there is no local data to push.")
        cloud_db_url = os.getenv("CLOUD_PUSH_DATABASE_URL", "").strip()
        if not cloud_db_url:
            raise RuntimeError("CLOUD_PUSH_DATABASE_URL is not configured.")
        try:
            import psycopg
        except Exception as exc:
            raise RuntimeError("Cloud push requires psycopg. Install backend requirements.") from exc

        cloud_conn = db_compat.PostgresConnection(psycopg.connect(cloud_db_url))
        local_conn = sqlite3.connect(DB_FILE)
        now_epoch = time.time()
        tenders_pushed = 0
        files_pushed = 0
        errors = 0
        try:
            where_sql = "WHERE (pushed_to_cloud_at IS NULL OR last_changed_at > pushed_to_cloud_at)"
            params = []
            if website_id:
                where_sql += " AND website_id=?"
                params.append(int(website_id))
            tender_rows = local_conn.execute(
                "SELECT id, website_id, org_chain, tender_id, title, tender_value, emd, closing_date, "
                "opening_date, tender_url, location, tender_category, pre_bid_meeting_date, published_date, "
                "work_description, prebid_count, corrigendum_count, normalized_tender_id "
                f"FROM tenders {where_sql}",
                tuple(params),
            ).fetchall()
            for row in tender_rows:
                local_id = int(row[0])
                tender_row = tuple(row[1:17])
                try:
                    ScraperBackend.upsert_tender_row(cloud_conn, tender_row)
                    local_conn.execute("UPDATE tenders SET pushed_to_cloud_at=? WHERE id=?", (now_epoch, local_id))
                    local_conn.commit()
                    tenders_pushed += 1
                except Exception as exc:
                    errors += 1
                    log_to_gui(f"Cloud push: failed to push tender {row[17]}: {exc}")

            drive_folder_id = os.getenv("CLOUD_PUSH_DRIVE_FOLDER_ID", "").strip()
            file_where_sql = (
                "WHERE df.pushed_to_cloud_at IS NULL AND COALESCE(df.local_path,'')!='' "
                "AND df.local_path NOT LIKE 'gdrive://%'"
            )
            file_params = []
            if website_id:
                file_where_sql += " AND t.website_id=?"
                file_params.append(int(website_id))
            file_rows = local_conn.execute(
                "SELECT df.id, df.tender_id, df.file_name, df.file_type, df.local_path, df.source_url, "
                "df.content_sha256, df.download_status, df.file_size_bytes "
                "FROM downloaded_files df JOIN tenders t ON t.id=df.tender_db_id "
                f"{file_where_sql}",
                tuple(file_params),
            ).fetchall()
            for (
                file_db_id, tender_id, file_name, file_type, local_path, source_url,
                content_sha256, download_status, file_size_bytes,
            ) in file_rows:
                if not os.path.isfile(local_path or ""):
                    continue
                try:
                    if drive_folder_id:
                        reference = storage_runtime.drive_storage.upload_file(
                            local_path, tender_id, file_type or "document", folder_id=drive_folder_id
                        )
                    else:
                        reference = local_path
                    ScraperBackend.log_downloaded_file(
                        tender_id, file_name, file_type=file_type or "document", source_url=source_url,
                        local_path=reference, content_sha256=content_sha256,
                        download_status=download_status or "complete", file_size_bytes=file_size_bytes,
                        conn=cloud_conn,
                    )
                    local_conn.execute("UPDATE downloaded_files SET pushed_to_cloud_at=? WHERE id=?", (now_epoch, file_db_id))
                    local_conn.commit()
                    files_pushed += 1
                except Exception as exc:
                    errors += 1
                    log_to_gui(f"Cloud push: failed to push file {file_name}: {exc}")
        finally:
            local_conn.close()
            cloud_conn.close()

        log_to_gui(f"Cloud push complete: {tenders_pushed} tenders, {files_pushed} files, {errors} errors.")
        return {"tenders_pushed": tenders_pushed, "files_pushed": files_pushed, "errors": errors}

    @staticmethod
    def get_download_log_rows(website_id=None, limit=500):
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        if website_id:
            c.execute(
                """SELECT d.tender_id, d.file_name, COALESCE(d.file_type,'document'), d.downloaded_at
                   FROM downloaded_files d
                   JOIN tenders t ON t.tender_id = d.tender_id
                   WHERE t.website_id=?
                   ORDER BY d.downloaded_at DESC LIMIT ?""",
                (website_id, limit)
            )
        else:
            c.execute(
                """SELECT tender_id, file_name, COALESCE(file_type,'document'), downloaded_at
                   FROM downloaded_files
                   ORDER BY downloaded_at DESC LIMIT ?""",
                (limit,)
            )
        rows = c.fetchall()
        conn.close()
        return rows

    @staticmethod
    def archive_tender_logic(tender_db_id):
        conn = sqlite3.connect(DB_FILE)
        conn.execute("UPDATE tenders SET is_archived=1 WHERE id=?", (tender_db_id,))
        conn.commit()
        conn.close()
        log_to_gui("Tender archived.")

    @staticmethod
    def invalidate_settings_cache():
        """Drop the settings cache so the next get_setting() reloads from the DB.
        Call after writing app_settings by any path other than set_setting()."""
        with ScraperBackend._settings_lock:
            ScraperBackend._settings_cache = None
            ScraperBackend._settings_cache_at = 0.0

    @staticmethod
    def _settings_cache_ttl():
        try:
            return float(os.getenv("BIDMANAGER_SETTINGS_TTL_S", "30") or "30")
        except Exception:
            return 30.0

    @staticmethod
    def _refresh_settings_cache():
        with ScraperBackend._settings_lock:
            fresh = (
                ScraperBackend._settings_cache is not None
                and (time.time() - ScraperBackend._settings_cache_at)
                <= ScraperBackend._settings_cache_ttl()
            )
            if fresh:
                return ScraperBackend._settings_cache
            try:
                conn = sqlite3.connect(DB_FILE)
                try:
                    rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
                finally:
                    conn.close()
            except Exception:
                # Keep any stale copy on a transient DB error rather than wiping it.
                return ScraperBackend._settings_cache
            ScraperBackend._settings_cache = {str(k): v for k, v in rows}
            ScraperBackend._settings_cache_at = time.time()
            return ScraperBackend._settings_cache

    @staticmethod
    def get_setting(key, default=None):
        cache = ScraperBackend._settings_cache
        if cache is None or (
            time.time() - ScraperBackend._settings_cache_at
        ) > ScraperBackend._settings_cache_ttl():
            cache = ScraperBackend._refresh_settings_cache()
        if cache is None:
            # Cache could not be built (e.g. app_settings not created yet during
            # init_db). Fall back to the original single-key read.
            conn = sqlite3.connect(DB_FILE)
            try:
                row = conn.execute(
                    "SELECT value FROM app_settings WHERE key=?", (key,)
                ).fetchone()
            finally:
                conn.close()
            return row[0] if row else default
        return cache.get(key, default)

    @staticmethod
    def set_setting(key, value):
        conn = sqlite3.connect(DB_FILE)
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value))
        )
        conn.commit()
        conn.close()
        # Keep the in-process cache coherent for the writer. API and worker run in
        # the same process, so admin config edits stay consistent; the TTL is the
        # backstop for any path that writes app_settings without going through here.
        with ScraperBackend._settings_lock:
            if ScraperBackend._settings_cache is not None:
                ScraperBackend._settings_cache[str(key)] = str(value)

    @staticmethod
    def log_auto_archive_run(status, archived_count=0, archived_status_updated=0, websites_count=0, notes=""):
        conn = sqlite3.connect(DB_FILE)
        conn.execute(
            """INSERT INTO auto_archive_runs
               (run_at_utc, status, archived_count, archived_status_updated, websites_count, notes)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                datetime.datetime.now(datetime.UTC).isoformat(),
                str(status or ""),
                int(archived_count or 0),
                int(archived_status_updated or 0),
                int(websites_count or 0),
                str(notes or ""),
            )
        )
        conn.commit()
        conn.close()

# --- VIEW 3: ONLINE TENDERS (NEW INTEGRATION) ---

