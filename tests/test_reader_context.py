import unittest
from types import SimpleNamespace

from app import NovelReaderApp


class ReaderContextTests(unittest.TestCase):
    @staticmethod
    def _chapter(number, downloaded=True):
        return {
            "chapter_id": f"chapter-{number}",
            "source_url": f"https://example.test/chapter-{number}",
            "title": f"Chapter {number}",
            "downloaded": downloaded,
        }

    def _app(self):
        app = NovelReaderApp.__new__(NovelReaderApp)
        app.active_folder = "novel-being-downloaded"
        app.active_chapters = [self._chapter(1), self._chapter(2)]
        app.reader_folder = "novel-being-read"
        app.reader_chapters = [self._chapter(1), self._chapter(2), self._chapter(3)]
        app.current_reading_folder = "novel-being-read"
        app.current_reading_key = app._chapter_identity(app.reader_chapters[0])
        app.reader_title = SimpleNamespace(get=lambda: "Chapter 1 — Kaynak metin (çeviri yok)")
        app.chapter_tree = SimpleNamespace(
            selection_set=lambda *_args: self.fail("Other novel's chapter tree must not be changed"),
            focus=lambda *_args: self.fail("Other novel's chapter tree must not be changed"),
            see=lambda *_args: self.fail("Other novel's chapter tree must not be changed"),
        )
        return app

    def test_download_selection_does_not_change_novel_list_context(self):
        app = self._app()
        app.download_selected_folder = None
        app.download_tree = SimpleNamespace(selection=lambda: ("novel-being-downloaded",))
        app.library = SimpleNamespace(get_metadata=lambda _folder: {"title": "Download target"})
        app.status_var = SimpleNamespace(set=lambda _value: None)
        app.novel_tree = SimpleNamespace(
            selection_set=lambda *_args: self.fail("Downloads selection must not change Novel List selection")
        )
        app._select_download_novel()
        self.assertEqual(app.download_selected_folder, "novel-being-downloaded")
        self.assertEqual(app.active_folder, "novel-being-downloaded")
        self.assertEqual(app.reader_folder, "novel-being-read")

    def test_reader_index_uses_reader_novel_not_active_list_selection(self):
        app = self._app()
        self.assertEqual(app._current_chapter_index(), 0)

    def test_reader_navigation_uses_reader_chapters_and_keeps_other_tree_untouched(self):
        app = self._app()
        calls = []
        app.read_chapter = lambda chapter, **kwargs: calls.append((chapter, kwargs))
        app.navigate_chapter(1)
        self.assertEqual(len(calls), 1)
        chapter, kwargs = calls[0]
        self.assertEqual(chapter["chapter_id"], "chapter-2")
        self.assertEqual(kwargs["folder"], "novel-being-read")


if __name__ == "__main__":
    unittest.main()
