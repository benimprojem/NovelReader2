import re
from datetime import datetime, timezone
from urllib.parse import quote, urlparse

from bs4 import BeautifulSoup

from ..scraper import canonical_url, stable_id


class WebNovelAdapter:
    """WebNovel reader adapter using its chapter JSON endpoint.

    The website's reader appends chapters as the user scrolls. We follow the same
    chapter sequence through the site's JSON endpoint instead of simulating a
    browser scroll for every download.
    """

    def __init__(self, scraper):
        self.scraper = scraper
        self.config = scraper.config
        self.session = scraper.session
        self.endpoints = self.config.get("endpoints", {})

    @staticmethod
    def _ids(url):
        path = urlparse(url).path
        parts = [part for part in path.split("/") if part]
        book_match = re.search(r"_(\d+)$", parts[-2]) if len(parts) >= 2 else None
        chapter_match = re.search(r"_(\d+)$", parts[-1]) if parts else None
        if not book_match or not chapter_match:
            raise ValueError("WebNovel adresinden roman/bölüm kimlikleri okunamadı. Bölüm URL'sini kontrol edin.")
        return book_match.group(1), chapter_match.group(1)

    @staticmethod
    def _chapter_url(base_url, chapter_id, chapter_name=""):
        slug = re.sub(r"[^\w]+", "-", str(chapter_name or "chapter").strip(), flags=re.UNICODE).strip("-").lower()
        slug = quote(slug[:100] or "chapter", safe="-_")
        return canonical_url(f"{base_url.rstrip('/')}/{slug}_{chapter_id}")

    def _api_get(self, endpoint, params, referer):
        url = self.endpoints.get(endpoint)
        if not url:
            raise ValueError(f"WebNovel yapılandırmasında '{endpoint}' API adresi eksik.")
        headers = {
            "Referer": referer,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/plain, */*",
        }
        response = self.session.get(url, params=params, headers=headers, timeout=self.scraper.timeout)
        if getattr(response, "status_code", 200) in (401, 403):
            raise ValueError(
                "WebNovel bu bölüm için oturum açılmasını istiyor. "
                "Downloads sekmesinden 'Giriş penceresini aç' seçeneğiyle giriş yapıp oturumu kaydedin."
            )
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise ValueError("WebNovel API JSON yerine farklı bir yanıt döndürdü; erişim engeli veya sayfa değişikliği olabilir.") from exc
        if not isinstance(payload, dict):
            raise ValueError("WebNovel API yanıt biçimi beklenenden farklı.")
        if payload.get("code") not in (None, 0, "0"):
            message = str(payload.get("msg") or payload.get("message") or "WebNovel API isteği başarısız.")
            if any(term in message.casefold() for term in
                   ("login", "sign in", "not logged", "unauthorized", "csrf", "giriş")):
                raise ValueError(
                    "WebNovel bu bölüm için oturum açılmasını istiyor. "
                    "Downloads sekmesinden giriş penceresini açıp oturumu kaydedin. "
                    f"Site yanıtı: {message}"
                )
            raise ValueError(message)
        return payload

    def _chapter_info(self, book_id, chapter_id, referer):
        params = {
            "_csrfToken": self.session.cookies.get("_csrfToken", ""),
            "bookId": book_id,
            "chapterId": chapter_id,
            "encryptType": 3,
        }
        payload = self._api_get("chapter_content", params, referer)
        data = payload.get("data") or {}
        chapter = data.get("chapterInfo") or data.get("chapter") or {}
        if not isinstance(chapter, dict):
            raise ValueError("WebNovel bölüm yanıtında chapterInfo bulunamadı.")
        return chapter

    @staticmethod
    def _content_text(contents):
        if isinstance(contents, str):
            source = contents
        elif isinstance(contents, list):
            pieces = []
            for item in contents:
                if isinstance(item, str):
                    pieces.append(item)
                elif isinstance(item, dict):
                    pieces.append(str(item.get("content") or item.get("text") or item.get("html") or ""))
            source = "\n".join(pieces)
        else:
            source = ""
        soup = BeautifulSoup(source, "html.parser")
        text = "\n\n".join(line.strip() for line in soup.stripped_strings if line.strip())
        if not text:
            text = re.sub(r"<[^>]+>", "", source).strip()
        return text

    def fetch_novel(self, url):
        entered_url = canonical_url(url)
        book_id, chapter_id = self._ids(entered_url)
        parsed = urlparse(entered_url)
        parts = [part for part in parsed.path.split("/") if part]
        base_path = "/" + "/".join(parts[:-1])
        base_url = f"{parsed.scheme}://{parsed.netloc}{base_path}"
        html = self.scraper.fetch(base_url)
        soup = BeautifulSoup(html, "html.parser")
        selectors = self.config.get("selectors", {})
        title = self.scraper._first_value(soup, "title", base_url)
        if not title:
            title = parts[-2].rsplit("_", 1)[0].replace("-", " ").title()
        description = self.scraper._first_value(soup, "description", base_url)
        author = self.scraper._first_value(soup, "author", base_url)
        cover = self.scraper._first_value(soup, "cover", base_url)
        genres = self.scraper._all_values(soup, "genres")
        status, status_text = self.scraper._extract_publication_status(soup)
        total = self.scraper._reported_total(soup.get_text(" ", strip=True))
        chapter_name = self.scraper._first_value(soup, "chapter_title", entered_url)
        if not chapter_name:
            chapter_name = "Bölüm 1"
        chapter_items = [{
            "chapter_id": stable_id(entered_url),
            "title": chapter_name,
            "source_url": entered_url,
            "source_order": 0,
            "downloaded": False,
            "site_chapter_id": chapter_id,
        }]
        metadata = {
            "site_id": self.config["id"],
            "site_name": self.config["name"],
            "novel_id": stable_id(self.config["id"] + "|" + base_url),
            "source_url": base_url,
            "source_page_url": base_url,
            "start_chapter_url": entered_url,
            "title": title,
            "publication_status": status,
            "publication_status_text": status_text,
            "cover_url": cover,
            "description": description,
            "author": author,
            "genres": genres,
            "site_chapter_count": total or 0,
            "discovered_chapter_count": 1,
            "chapter_discovery_warning": "",
            "downloaded_chapter_count": 0,
            "webnovel_book_id": book_id,
            "metadata_updated_at": datetime.now(timezone.utc).isoformat(),
            "metadata_record": True,
        }
        return metadata, chapter_items

    def _fetch_html_chapter(self, chapter_url, base_url):
        """Fallback for free chapters when the JSON endpoint is unavailable."""
        html = self.scraper.fetch(chapter_url)
        soup = BeautifulSoup(html, "html.parser")
        title = self.scraper._first_value(soup, "chapter_title", chapter_url)
        content = ""
        for selector in self.config.get("selectors", {}).get("chapter_content", []):
            try:
                nodes = soup.select(selector)
            except Exception:
                nodes = []
            for node in nodes:
                candidate = self.scraper._clean_reader_content(node)
                if len(candidate) > len(content):
                    content = candidate
                if len(content) >= 40:
                    break
            if len(content) >= 40:
                break
        if len(content) < 40:
            raise ValueError("WebNovel HTML okuyucusunda bölüm metni bulunamadı.")
        next_url = self.scraper._find_next_chapter_url(
            soup, chapter_url, base_url, self.config.get("chapter_discovery", {})
        )
        return {
            "title": title or "Bölüm",
            "source_url": chapter_url,
            "content": content,
            "next_url": next_url,
            "downloaded_at": datetime.now(timezone.utc).isoformat(),
        }

    def fetch_chapter(self, chapter_url, base_url=None):
        book_id, chapter_id = self._ids(chapter_url)
        base_url = base_url or self.scraper._novel_base(chapter_url)
        try:
            chapter = self._chapter_info(book_id, chapter_id, chapter_url)
            title = str(chapter.get("chapterName") or chapter.get("name") or "")
            content = self._content_text(chapter.get("contents") or chapter.get("content"))
            if content and len(content) >= 40:
                next_id = str(chapter.get("nextChapterId") or "")
                next_url = self._chapter_url(base_url, next_id, chapter.get("nextChapterName")) if next_id and next_id != "0" else ""
                return {
                    "title": title or f"Bölüm {chapter.get('chapterIndex', '')}".strip(),
                    "source_url": chapter_url,
                    "content": content,
                    "next_url": next_url,
                    "downloaded_at": datetime.now(timezone.utc).isoformat(),
                }
            api_error = ValueError(
                "WebNovel API yanıtında kullanılabilir bölüm metni yok. "
                "Bölüm oturum açma gerektiriyorsa Downloads sekmesinden WebNovel girişini tamamlayın."
            )
        except Exception as exc:
            api_error = exc

        # Some sessions cannot use the JSON endpoint, while the free chapter may
        # still be readable from the normal HTML page. Keep the API as primary.
        try:
            return self._fetch_html_chapter(chapter_url, base_url)
        except Exception as html_error:
            raise ValueError(
                f"WebNovel bölümü API ve HTML üzerinden alınamadı. API: {api_error}; HTML: {html_error}"
            ) from api_error

    def fetch_next_chapter_url(self, chapter_url, base_url):
        book_id, chapter_id = self._ids(chapter_url)
        try:
            chapter = self._chapter_info(book_id, chapter_id, chapter_url)
            next_id = str(chapter.get("nextChapterId") or "")
            if not next_id or next_id == "0":
                return ""
            return self._chapter_url(base_url, next_id, chapter.get("nextChapterName"))
        except Exception as api_error:
            # Resume operations also need a fallback when the API is blocked.
            try:
                html = self.scraper.fetch(chapter_url)
                soup = BeautifulSoup(html, "html.parser")
                next_url = self.scraper._find_next_chapter_url(
                    soup, chapter_url, base_url, self.config.get("chapter_discovery", {})
                )
            except Exception as html_error:
                raise ValueError(
                    f"WebNovel sonraki bölüm adresi API ve HTML üzerinden alınamadı. "
                    f"API: {api_error}; HTML: {html_error}"
                ) from api_error
            if not next_url and "oturum" in str(api_error).casefold():
                raise ValueError(str(api_error)) from api_error
            return next_url
