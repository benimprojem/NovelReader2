"""Small, UI-independent helpers for large library views."""

LIBRARY_PAGE_SIZE = 200


def page_bounds(item_count, page, page_size=LIBRARY_PAGE_SIZE):
    """Return (page, start, end, page_count), clamping invalid page values."""
    page_size = max(1, int(page_size))
    item_count = max(0, int(item_count))
    page_count = max(1, (item_count + page_size - 1) // page_size)
    page = min(max(0, int(page)), page_count - 1)
    start = page * page_size
    return page, start, min(start + page_size, item_count), page_count
