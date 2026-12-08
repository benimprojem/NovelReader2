"""Reuse an already-running Chrome WebNovel session through CDP when enabled."""
import json
import time
from urllib.parse import urlparse

from .library import DATA_DIR

_KEYRING_SERVICE = "NovelReader2"
_KEYRING_USER = "webnovel-session"
_COOKIE_URL = "https://www.webnovel.com/"
_DEBUG_PORTS = (9222, 9223, 9224, 9225)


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
            if isinstance(item, dict) and item.get("name") and item.get("value")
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


def _find_existing_debug_endpoint():
    """Find a Chrome instance that was started with remote debugging enabled."""
    import requests

    for port in _DEBUG_PORTS:
        endpoint = f"http://127.0.0.1:{port}"
        try:
            response = requests.get(f"{endpoint}/json/version", timeout=0.6)
            if response.ok and "webSocketDebuggerUrl" in response.json():
                return endpoint
        except (requests.RequestException, ValueError):
            continue
    raise RuntimeError(
        "Açık Chrome oturumuna erişilemiyor. Chrome uzaktan hata ayıklama "
        "bağlantısı etkin başlatılmamış. Chrome'u kapatıp tekrar açmadan mevcut "
        "oturuma bağlanmak mümkün değil. Sonraki açılışta Chrome'u "
        "--remote-debugging-port=9222 parametresiyle başlatın; ardından WebNovel "
        "girişini normal Chrome'da yapıp burada 'Girişi tamamla / kaydet' düğmesine basın."
    )


def run_login_browser(completed_event, ready_callback):
    """Attach to the user's existing Chrome; never launch or close a browser."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Chrome oturumunu okumak için Playwright kurulu değil. "
            "requirements.txt dosyasını yeniden kurun."
        ) from exc

    endpoint = _find_existing_debug_endpoint()
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(endpoint, timeout=5000)
        try:
            if not browser.contexts:
                raise RuntimeError("Açık Chrome oturumunda tarayıcı profili bulunamadı.")
            context = browser.contexts[0]
            pages = [page for page in context.pages if not page.is_closed()]
            webnovel_pages = [
                page for page in pages
                if urlparse(page.url).hostname
                and urlparse(page.url).hostname.lower().endswith("webnovel.com")
            ]
            if not webnovel_pages:
                raise RuntimeError(
                    "Açık Chrome'da WebNovel sekmesi bulunamadı. Önce aynı Chrome "
                    "penceresinde WebNovel'i açıp hesabınıza giriş yapın."
                )
            ready_callback()
            while not completed_event.wait(0.25):
                if not any(not page.is_closed() for page in context.pages):
                    raise RuntimeError("Chrome penceresi kapatıldı; oturum alınamadı.")

            cookies = context.cookies([_COOKIE_URL])
            cookies = [
                cookie for cookie in cookies
                if "webnovel.com" in str(cookie.get("domain", "")).lower()
            ]
            if not cookies:
                raise RuntimeError(
                    "WebNovel oturum çerezleri bulunamadı. Hesabınızın açık olduğundan emin olun."
                )
            _save_cookies(cookies)
        finally:
            # Disconnect only. The user's Chrome process and tabs remain untouched.
            try:
                browser.close()
            except Exception:
                pass
