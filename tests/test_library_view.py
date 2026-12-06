import unittest

from core.library_view import LIBRARY_PAGE_SIZE, page_bounds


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
        self.assertEqual(page_bounds(5, 0, 0), (0, 0, 5, 1))

    def test_default_page_size(self):
        self.assertEqual(LIBRARY_PAGE_SIZE, 200)


if __name__ == "__main__":
    unittest.main()
