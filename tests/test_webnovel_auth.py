import sys
import unittest
from unittest.mock import patch

from core import webnovel_auth


class FakeKeyring:
    value = None

    @classmethod
    def set_password(cls, service, username, value):
        cls.value = (service, username, value)

    @classmethod
    def get_password(cls, service, username):
        if cls.value and cls.value[:2] == (service, username):
            return cls.value[2]
        return None


class WebNovelAuthTests(unittest.TestCase):
    def test_cookie_session_is_stored_and_loaded_through_keyring(self):
        cookies = [{
            "name": "_csrfToken",
            "value": "test-token",
            "domain": ".webnovel.com",
            "path": "/",
        }]
        with patch.dict(sys.modules, {"keyring": FakeKeyring}):
            webnovel_auth._save_cookies(cookies)
            self.assertEqual(webnovel_auth.load_saved_cookies(), cookies)

    def test_missing_saved_session_returns_empty_list(self):
        FakeKeyring.value = None
        with patch.dict(sys.modules, {"keyring": FakeKeyring}):
            self.assertEqual(webnovel_auth.load_saved_cookies(), [])

    def test_scraper_applies_saved_webnovel_cookies(self):
        from core.scraper import SiteScraper
        cookies = [{
            "name": "_csrfToken", "value": "csrf-test",
            "domain": ".webnovel.com", "path": "/",
        }]
        with patch.object(webnovel_auth, "load_saved_cookies", return_value=cookies):
            scraper = SiteScraper({"id": "webnovel", "adapter": "webnovel"})
        self.assertEqual(scraper.session.cookies.get("_csrfToken"), "csrf-test")


    def test_extension_bridge_accepts_one_time_cookie_transfer(self):
        import json
        import threading
        import requests

        FakeKeyring.value = None
        completed = threading.Event()
        cookies = [{
            "name": "session", "value": "extension-session",
            "domain": ".webnovel.com", "path": "/",
        }]

        def transfer(info):
            response = requests.post(
                f"http://127.0.0.1:{info['port']}/webnovel-cookies",
                headers={"X-NovelReader-Token": info["token"]},
                json={"cookies": cookies},
                timeout=2,
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["ok"])

        with patch.dict(sys.modules, {"keyring": FakeKeyring}):
            webnovel_auth._capture_with_extension(completed, transfer, timeout=3)
            self.assertEqual(webnovel_auth.load_saved_cookies(), cookies)


if __name__ == "__main__":
    unittest.main()
