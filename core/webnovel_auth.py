"""WebNovel browser sign-in and secure session-cookie handoff.

Launch an ordinary Chrome process (not Playwright's automated browser launcher),
then attach over Chrome DevTools Protocol solely to capture WebNovel cookies.
This keeps Google OAuth popups and redirects in a normal browser environment.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

from .library import DATA_DIR

_KEYRING_SERVICE = "NovelReader2"
_KEYRING_USER = "webnovel-session"
_PROFILE_DIR = DATA_DIR / "webnovel_chrome_profile"
_COOKIE_URL = "https://www.webnovel.com/"
_LOGIN_URL = "https://www.webnovel.com/"
_DEVTOOLS_FILE = "DevToolsActivePort"


def load_saved_cookies():
    """Return previously captured WebNovel cookies from the OS credential vault."""
    try:
        import keyring
        raw = keyring.get_password(_KEYRING_SERVICE, _KEYRING_USER)
        if not raw:
            return []
        cookies = json.loads(raw)
        if not isinstance(cookies, list):
            return []
        now = time.time()
        return [
            item for item in cookies
            if isinstance(item, dict)
            and item.get("name") and item.get("value")
            and (not item.get("expires") or float(item.get("expires", 0)) < 0
                 or float(item.get("expires", 0)) > now)
        ]
    except Exception:
        return []


def _save_cookies(cookies):
    try:
        import keyring
    except ImportError as exc:
        raise RuntimeError(
            "Güvenli oturum saklama bileşeni bulunamadı. "
            "requirements.txt dosyasını yeniden kurun."
        ) from exc
    keyring.set_password(
        _KEYRING_SERVICE, _KEYRING_USER,
        json.dumps(cookies, ensure_ascii=False),
    )


def _find_chrome():
    """Find a normal installed Chrome executable; do not use Playwright Chromium."""
    candidates = [
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
    ]
    if os.name == "nt":
        candidates.extend([
            os.path.expandvars(r"%PROGRAMFILES%\\Google\\Chrome\\Application\\chrome.exe"),
            os.path.expandvars(r"%PROGRAMFILES(X86)%\\Google\\Chrome\\Application\\chrome.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe"),
        ])
    elif os.name == "darwin":
        candidates.append(
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        )
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
    raise RuntimeError(
        "Google Chrome bulunamadı. Lütfen Google Chrome'u kurun; "
        "WebNovel oturum penceresi için normal Chrome gerekir."
    )


def _wait_for_devtools(profile_dir, process, timeout=30):
    """Wait for Chrome's ephemeral remote-debugging port announcement."""
    endpoint_file = profile_dir / _DEVTOOLS_FILE
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                "Chrome giriş penceresi beklenmedik şekilde kapandı. "
                "Açık bir NovelReader2 WebNovel giriş penceresi varsa kapatıp yeniden deneyin."
            )
        try:
            lines = endpoint_file.read_text(encoding="utf-8").splitlines()
            if len(lines) >= 2 and lines[0].strip().isdigit():
                return int(lines[0].strip())
        except (OSError, ValueError):
            pass
        time.sleep(0.2)
    raise RuntimeError(
        "Chrome uzaktan bağlantı noktası başlatılamadı. "
        "Açık giriş pencerelerini kapatıp yeniden deneyin."
    )


def run_login_browser(completed_event, ready_callback):
    """Open normal Chrome, attach over CDP, and save WebNovel cookies after confirmation."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "WebNovel giriş penceresi için Playwright kurulu değil. "
            "requirements.txt dosyasını yeniden kurun."
        ) from exc

    chrome = _find_chrome()
    _PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    # Clear stale DevTools metadata only; never remove the browser profile or cookies.
    try:
        (_PROFILE_DIR / _DEVTOOLS_FILE).unlink()
    except FileNotFoundError:
        pass

    command = [
        chrome,
        f"--user-data-dir={_PROFILE_DIR}",
        "--remote-debugging-port=0",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        _LOGIN_URL,
    ]
    process = subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    browser = None
    try:
        port = _wait_for_devtools(_PROFILE_DIR, process)
        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(
                f"http://127.0.0.1:{port}",
                timeout=15000,
            )
            if not browser.contexts:
                raise RuntimeError("Chrome WebNovel profili başlatıldı ancak tarayıcı bağlamı bulunamadı.")
            context = browser.contexts[0]
            page = context.pages[0] if context.pages else context.new_page()
            if page.url in ("about:blank", "chrome://newtab/"):
                page.goto(_LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
            ready_callback()

            while not completed_event.wait(0.25):
                if process.poll() is not None or not context.pages:
                    raise RuntimeError(
                        "WebNovel giriş penceresi kapatıldı. Giriş işlemini yeniden başlatın."
                    )

            # Google OAuth may use a popup. The user should complete the redirect
            # back to WebNovel before pressing the save button.
            pages = [item for item in context.pages if not item.is_closed()]
            webnovel_pages = [
                item for item in pages
                if urlparse(item.url).hostname
                and urlparse(item.url).hostname.lower().endswith("webnovel.com")
            ]
            if not webnovel_pages:
                raise RuntimeError(
                    "Giriş WebNovel'e geri dönmedi. Google/başka sağlayıcı penceresindeki "
                    "işlemi tamamlayıp WebNovel sayfasına döndükten sonra kaydet düğmesine basın."
                )
            cookies = context.cookies([_COOKIE_URL])
            cookies = [
                cookie for cookie in cookies
                if "webnovel.com" in str(cookie.get("domain", "")).lower()
            ]
            if not cookies:
                raise RuntimeError(
                    "WebNovel çerezleri bulunamadı. WebNovel hesabınıza giriş yaptığınızdan "
                    "emin olup tekrar deneyin."
                )
            _save_cookies(cookies)
    finally:
        # browser.close() disconnects/ends the CDP browser connection and closes
        # the dedicated Chrome instance; its persistent profile remains on disk.
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=5)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
