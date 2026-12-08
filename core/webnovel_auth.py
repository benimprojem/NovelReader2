"""Capture WebNovel cookies from an existing Chrome session.

Preferred path: attach to an already-running Chrome DevTools endpoint.
Fallback: a user-installed Chrome extension sends only WebNovel cookies to a
short-lived loopback HTTP server protected by a random one-time token.
"""
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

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
            "Güvenli oturum saklama bileşeni bulunamadı. requirements.txt dosyasını yeniden kurun."
        ) from exc
    clean = [
        item for item in cookies
        if isinstance(item, dict) and item.get("name") and item.get("value")
        and (
            str(item.get("domain", "")).lower().lstrip(".") == "webnovel.com"
            or str(item.get("domain", "")).lower().lstrip(".").endswith(".webnovel.com")
        )
    ]
    if not clean:
        raise RuntimeError("Aktarılan veride WebNovel çerezi bulunamadı.")
    keyring.set_password(_KEYRING_SERVICE, _KEYRING_USER, json.dumps(clean, ensure_ascii=False))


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
    return None


def _capture_with_extension(completed_event, ready_callback, timeout=300):
    """Receive cookies from the companion extension over a one-time local endpoint."""
    state = {"saved": False, "error": None}
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def _cors(self):
            origin = self.headers.get("Origin", "")
            if origin.startswith("chrome-extension://"):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-NovelReader-Token")
            self.end_headers()

        def do_POST(self):
            if self.path != "/webnovel-cookies" or not secrets.compare_digest(
                self.headers.get("X-NovelReader-Token", ""), token
            ):
                self.send_error(403)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 2_000_000:
                    raise ValueError("Geçersiz aktarım boyutu.")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                cookies = payload.get("cookies", []) if isinstance(payload, dict) else []
                _save_cookies(cookies)
                state["saved"] = True
                body = b'{"ok":true,"message":"WebNovel oturumu kaydedildi."}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self._cors()
                self.end_headers()
                self.wfile.write(body)
                completed_event.set()
            except Exception as exc:
                state["error"] = str(exc)
                body = json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self._cors()
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.timeout = 0.5
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="NovelReader-CookieBridge")
    thread.start()
    try:
        ready_callback({
            "mode": "extension",
            "port": server.server_address[1],
            "token": token,
        })
        deadline = time.monotonic() + timeout
        while not completed_event.is_set() and time.monotonic() < deadline:
            if state["error"]:
                raise RuntimeError(state["error"])
            time.sleep(0.2)
        if not state["saved"]:
            raise RuntimeError(
                "Chrome eklentisinden oturum aktarımı zaman aşımına uğradı. "
                "WebNovel sekmesinde oturumunuz açıkken eklentinin 'Oturumu aktar' düğmesine basın."
            )
    finally:
        server.shutdown()
        server.server_close()


def run_login_browser(completed_event, ready_callback):
    """Use CDP if available; otherwise wait for the companion extension transfer."""
    endpoint = _find_existing_debug_endpoint()
    if not endpoint:
        _capture_with_extension(completed_event, ready_callback)
        return

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _capture_with_extension(completed_event, ready_callback)
        return

    try:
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
                        "Açık Chrome'da WebNovel sekmesi bulunamadı. "
                        "Önce aynı Chrome penceresinde WebNovel'i açıp giriş yapın."
                    )
                ready_callback({"mode": "cdp"})
                while not completed_event.wait(0.25):
                    if not any(not page.is_closed() for page in context.pages):
                        raise RuntimeError("Chrome penceresi kapatıldı; oturum alınamadı.")
                cookies = context.cookies([_COOKIE_URL])
                _save_cookies(cookies)
            finally:
                # Disconnect only. The user's Chrome process and tabs remain untouched.
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception:
        # CDP may be present but inaccessible; offer extension transfer instead.
        completed_event.clear()
        _capture_with_extension(completed_event, ready_callback)
