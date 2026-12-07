"""WebNovel browser sign-in and secure session-cookie handoff.

The user's password is entered only on WebNovel's own page in a dedicated
Chrome profile. Session cookies are stored in the operating system credential
vault and are never written to the project files.
"""
import json
import time

from .library import DATA_DIR

_KEYRING_SERVICE = "NovelReader2"
_KEYRING_USER = "webnovel-session"
_PROFILE_DIR = DATA_DIR / "webnovel_chrome_profile"
_COOKIE_URL = "https://www.webnovel.com"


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
        # Missing credential backend or no prior sign-in: anonymous access remains
        # available for chapters that do not require an account.
        return []


def _save_cookies(cookies):
    try:
        import keyring
    except ImportError as exc:
        raise RuntimeError(
            "Güvenli oturum saklama bileşeni bulunamadı. "
            "requirements.txt dosyasını yeniden kurun."
        ) from exc
    keyring.set_password(_KEYRING_SERVICE, _KEYRING_USER,
                         json.dumps(cookies, ensure_ascii=False))


def run_login_browser(completed_event, ready_callback):
    """Launch a dedicated visible Chrome profile and wait for the user to confirm.

    The browser stays open while the user signs in. The app's
    'Girişi tamamla / kaydet' button releases completed_event.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "WebNovel giriş penceresi için Playwright kurulu değil. "
            "requirements.txt dosyasını yeniden kurun."
        ) from exc

    _PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        try:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(_PROFILE_DIR),
                channel="chrome",
                headless=False,
                viewport=None,
            )
        except Exception as exc:
            raise RuntimeError(
                "Chrome açılamadı. Google Chrome'un kurulu olduğundan emin olun "
                "ve açık NovelReader2 WebNovel giriş penceresi olmadığını kontrol edin. "
                f"Ayrıntı: {exc}"
            ) from exc

        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(_COOKIE_URL, wait_until="domcontentloaded", timeout=60000)
            ready_callback()

            while not completed_event.wait(0.25):
                try:
                    if not context.pages or all(item.is_closed() for item in context.pages):
                        raise RuntimeError(
                            "WebNovel giriş penceresi kapatıldı. Giriş işlemini yeniden başlatın."
                        )
                except Exception as exc:
                    if isinstance(exc, RuntimeError):
                        raise
                    raise RuntimeError(
                        "WebNovel giriş penceresi beklenmedik şekilde kapandı."
                    ) from exc

            cookies = context.cookies([_COOKIE_URL])
            cookies = [cookie for cookie in cookies
                       if "webnovel.com" in str(cookie.get("domain", "")).lower()]
            if not cookies:
                raise RuntimeError(
                    "WebNovel oturum çerezleri bulunamadı. Chrome penceresinde "
                    "hesabınıza giriş yaptıktan sonra tekrar deneyin."
                )
            _save_cookies(cookies)
        finally:
            try:
                context.close()
            except Exception:
                pass
