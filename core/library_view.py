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


def build_novel_search_index(entries):
    """Build a compact case-folded lookup string for each novel folder."""
    fields = ("title", "author", "site_name", "site_id", "folder")
    return {
        str(item.get("folder") or ""): " ".join(
            str(item.get(field) or "") for field in fields
        ).casefold()
        for item in entries if item.get("folder")
    }


def find_next_novel_match(entries, search_index, query, current_folder=None):
    """Find the next matching folder, wrapping once without allocating a copy."""
    query = str(query or "").strip().casefold()
    if not query or not entries:
        return None

    start = 0
    if current_folder:
        for index, item in enumerate(entries):
            if item.get("folder") == current_folder:
                start = index + 1
                break

    count = len(entries)
    for offset in range(count):
        item = entries[(start + offset) % count]
        folder = str(item.get("folder") or "")
        if folder and query in search_index.get(folder, ""):
            return folder
    return None
