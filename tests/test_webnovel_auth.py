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


if __name__ == "__main__":
    unittest.main()
