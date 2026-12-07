import unittest
from types import SimpleNamespace

from core.adapters.webnovel import WebNovelAdapter


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, payload):
        self.payload = payload
        self.cookies = SimpleNamespace(get=lambda _key, _default="": "")
        self.calls = []
        self.status_code = 200

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse(self.payload, self.status_code)


class FakeScraper:
    timeout = 10

    def __init__(self, payload):
        self.config = {
            "id": "webnovel",
            "name": "WebNovel",
            "endpoints": {"chapter_content": "https://www.webnovel.com/go/pcm/chapter/getContent"},
            "selectors": {"chapter_title": [".cha-tit"], "chapter_content": [".cha-words"]},
            "chapter_discovery": {},
        }
        self.session = FakeSession(payload)
        self.html = "<html><head><title>Example Novel</title></head><body><h1>Example Novel</h1></body></html>"

    def fetch(self, _url):
        return self.html

    @staticmethod
    def _clean_reader_content(node):
        return "\\n\\n".join(node.stripped_strings)

    @staticmethod
    def _find_next_chapter_url(soup, page_url, base_url, _discovery):
        from urllib.parse import urljoin
        link = soup.select_one("a[rel='next']")
        return urljoin(page_url, link.get("href")) if link else ""

    def _first_value(self, _soup, key, _url):
        return "Example Novel" if key == "title" else ""

    def _all_values(self, _soup, _key):
        return []

    def _extract_publication_status(self, _soup):
        return "unknown", ""

    @staticmethod
    def _reported_total(_text):
        return 12


class WebNovelAdapterTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "code": 0,
            "data": {
                "chapterInfo": {
                    "chapterId": "91352590196994454",
                    "chapterName": "Bakım Ustası",
                    "chapterIndex": 1,
                    "contents": [{"content": "<p>Bu bir test bölümüdür.</p><p>" + ("Hikâye metni " * 12) + "</p>"}],
                    "nextChapterId": "91352590196994455",
                    "nextChapterName": "İlk Görev",
                }
            },
        }
        self.scraper = FakeScraper(self.payload)
        self.adapter = WebNovelAdapter(self.scraper)

    def test_extracts_book_and_chapter_ids_from_turkish_url(self):
        url = "https://www.webnovel.com/tr/book/terk-edilmi%C5%9F_33997830900387205/b%C3%B6l%C3%BCm-1_91352590196994454"
        self.assertEqual(self.adapter._ids(url), ("33997830900387205", "91352590196994454"))

    def test_fetch_chapter_reads_json_content_and_next_id(self):
        url = "https://www.webnovel.com/tr/book/example_33997830900387205/chapter-1_91352590196994454"
        result = self.adapter.fetch_chapter(url, "https://www.webnovel.com/tr/book/example_33997830900387205")
        self.assertEqual(result["title"], "Bakım Ustası")
        self.assertIn("Hikâye metni", result["content"])
        self.assertTrue(result["next_url"].endswith("_91352590196994455"))
        self.assertEqual(self.scraper.session.calls[0][1]["params"]["bookId"], "33997830900387205")

    def test_fetch_next_chapter_url_uses_api_next_chapter_id(self):
        url = "https://www.webnovel.com/tr/book/example_33997830900387205/chapter-1_91352590196994454"
        result = self.adapter.fetch_next_chapter_url(url, "https://www.webnovel.com/tr/book/example_33997830900387205")
        self.assertTrue(result.endswith("_91352590196994455"))


    def test_fetch_chapter_falls_back_to_html_when_api_fails(self):
        self.scraper.session.payload = {"code": -1, "msg": "temporarily unavailable"}
        self.scraper.html = (
            "<html><body><h1 class='cha-tit'>HTML bölüm</h1>"
            "<div class='cha-words'><p>" + ("HTML hikâye metni " * 8) + "</p></div>"
            "<a rel='next' href='chapter-2_91352590196994455'>Next</a></body></html>"
        )
        result = self.adapter.fetch_chapter(
            "https://www.webnovel.com/tr/book/example_33997830900387205/chapter-1_91352590196994454",
            "https://www.webnovel.com/tr/book/example_33997830900387205",
        )
        self.assertIn("HTML hikâye metni", result["content"])
        self.assertTrue(result["next_url"].endswith("_91352590196994455"))

    def test_next_chapter_falls_back_to_html_when_api_fails(self):
        self.scraper.session.payload = {"code": -1, "msg": "temporarily unavailable"}
        self.scraper.html = (
            "<html><body><a rel='next' href='chapter-2_91352590196994455'>Next</a></body></html>"
        )
        result = self.adapter.fetch_next_chapter_url(
            "https://www.webnovel.com/tr/book/example_33997830900387205/chapter-1_91352590196994454",
            "https://www.webnovel.com/tr/book/example_33997830900387205",
        )
        self.assertTrue(result.endswith("_91352590196994455"))

    def test_api_reports_login_required_for_forbidden_response(self):
        self.scraper.session.status_code = 403
        with self.assertRaisesRegex(ValueError, "oturum açılmasını"):
            self.adapter._api_get(
                "chapter_content", {"bookId": "1", "chapterId": "2"},
                "https://www.webnovel.com/tr/book/example_1/chapter-1_2",
            )

    def test_fetch_novel_keeps_entered_chapter_as_start(self):
        url = "https://www.webnovel.com/tr/book/example_33997830900387205/chapter-1_91352590196994454"
        metadata, chapters = self.adapter.fetch_novel(url)
        self.assertEqual(metadata["webnovel_book_id"], "33997830900387205")
        self.assertEqual(metadata["site_chapter_count"], 12)
        self.assertEqual(metadata["start_chapter_url"], url)
        self.assertEqual(len(chapters), 1)
        self.assertEqual(chapters[0]["source_url"], url)


if __name__ == "__main__":
    unittest.main()
