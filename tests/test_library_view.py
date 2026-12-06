import unittest

from core.library_view import (
    LIBRARY_PAGE_SIZE,
    build_novel_search_index,
    find_next_novel_match,
    page_bounds,
)


class LibraryViewTests(unittest.TestCase):
    def test_empty_library_has_one_empty_page(self):
        self.assertEqual(page_bounds(0, 0), (0, 0, 0, 1))

    def test_page_bounds_cover_items_without_overlap(self):
        self.assertEqual(page_bounds(450, 0), (0, 0, 200, 3))
        self.assertEqual(page_bounds(450, 1), (1, 200, 400, 3))
        self.assertEqual(page_bounds(450, 2), (2, 400, 450, 3))

    def test_page_is_clamped_after_library_shrinks(self):
        self.assertEqual(page_bounds(205, 9), (1, 200, 205, 2))

    def test_page_size_is_always_positive(self):
        self.assertEqual(page_bounds(5, 0, 0), (0, 0, 1, 5))

    def test_default_page_size(self):
        self.assertEqual(LIBRARY_PAGE_SIZE, 200)

    def test_search_index_covers_title_author_site_and_folder(self):
        entries = [{
            "folder": "novel_1",
            "title": "The Example",
            "author": "Jane Doe",
            "site_name": "FreeWebNovel",
            "site_id": "fwn",
        }]
        index = build_novel_search_index(entries)
        for query in ("example", "JANE", "freewebnovel", "novel_1"):
            self.assertIn(query.casefold(), index["novel_1"])

    def test_search_finds_matches_after_current_item_across_pages(self):
        entries = [
            {"folder": f"novel_{number}", "title": title}
            for number, title in enumerate(("Alpha", "Beta", "Gamma", "Beta Two"))
        ]
        index = build_novel_search_index(entries)
        self.assertEqual(find_next_novel_match(entries, index, "beta", "novel_1"), "novel_3")

    def test_search_wraps_to_first_match(self):
        entries = [
            {"folder": "one", "title": "Match One"},
            {"folder": "two", "title": "Other"},
            {"folder": "three", "title": "Match Three"},
        ]
        index = build_novel_search_index(entries)
        self.assertEqual(find_next_novel_match(entries, index, "match", "three"), "one")

    def test_search_returns_none_for_empty_or_missing_query(self):
        entries = [{"folder": "one", "title": "Alpha"}]
        index = build_novel_search_index(entries)
        self.assertIsNone(find_next_novel_match(entries, index, ""))
        self.assertIsNone(find_next_novel_match(entries, index, "missing"))


if __name__ == "__main__":
    unittest.main()
