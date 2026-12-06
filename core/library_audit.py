"""Read-only consistency audit for NovelReader's local library.

This module deliberately does not repair, migrate, or delete data. It reports
issues so a later repair workflow can require explicit user confirmation.
"""
import json
from pathlib import Path

from .library import DATA_DIR, NOVELS_DIR, INDEX_FILE


def _json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "missing"
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, str(exc)


def _safe_local_path(folder, relative):
    if not isinstance(relative, str) or not relative.strip():
        return None
    root = folder.resolve()
    path = (folder / relative).resolve()
    if path == root or root not in path.parents:
        return None
    return path


def audit_library():
    """Return a non-mutating audit report for index, metadata, chapters and files."""
    issues = []
    novels = []
    index, error = _json(INDEX_FILE)
    if error:
        issues.append({"code": "INDEX_MISSING" if error == "missing" else "INDEX_INVALID",
                      "path": str(INDEX_FILE), "detail": error})
        indexed = []
    elif not isinstance(index, dict) or not isinstance(index.get("novels"), list):
        issues.append({"code": "INDEX_INVALID", "path": str(INDEX_FILE),
                      "detail": "library.json must contain a novels list"})
        indexed = []
    else:
        indexed = [x for x in index["novels"] if isinstance(x, dict)]

    indexed_folders = {str(x.get("folder") or "") for x in indexed}
    if not NOVELS_DIR.is_dir():
        issues.append({"code": "NOVELS_DIR_MISSING", "path": str(NOVELS_DIR), "detail": "novel directory missing"})
        folders = []
    else:
        folders = sorted(p for p in NOVELS_DIR.iterdir() if p.is_dir())

    for folder in folders:
        metadata_path = folder / "metadata.json"
        chapters_path = folder / "chapters.json"
        metadata, meta_error = _json(metadata_path)
        raw, chapter_error = _json(chapters_path)
        if meta_error:
            issues.append({"code": "METADATA_MISSING" if meta_error == "missing" else "METADATA_INVALID",
                          "folder": folder.name, "path": str(metadata_path), "detail": meta_error})
            metadata = {}
        if chapter_error:
            issues.append({"code": "CHAPTERS_MISSING" if chapter_error == "missing" else "CHAPTERS_INVALID",
                          "folder": folder.name, "path": str(chapters_path), "detail": chapter_error})
            chapters = []
        elif isinstance(raw, list):
            chapters = raw
        elif isinstance(raw, dict) and isinstance(raw.get("chapters", raw.get("items")), list):
            chapters = raw.get("chapters", raw.get("items"))
        else:
            chapters = []
            issues.append({"code": "CHAPTERS_INVALID", "folder": folder.name,
                          "path": str(chapters_path), "detail": "chapter data must be a list or contain chapters list"})
        chapters = [x for x in chapters if isinstance(x, dict)]

        indexed_record = next((x for x in indexed if x.get("folder") == folder.name), None)
        if indexed_record is None:
            issues.append({"code": "NOVEL_NOT_INDEXED", "folder": folder.name,
                          "path": str(INDEX_FILE), "detail": "novel folder has no library index entry"})

        downloaded = translated = 0
        referenced_originals = set()
        referenced_translations = set()
        for chapter in chapters:
            label = str(chapter.get("title") or chapter.get("chapter_id") or "unknown")
            is_info = bool(chapter.get("is_info_page") or chapter.get("chapter_number") == 0)
            local_file = chapter.get("local_file")
            translated_file = chapter.get("translated_file")
            if chapter.get("downloaded"):
                path = _safe_local_path(folder, local_file)
                if path is None:
                    issues.append({"code": "INVALID_LOCAL_PATH", "folder": folder.name,
                                  "chapter": label, "detail": str(local_file)})
                else:
                    referenced_originals.add(path)
                    if not path.is_file():
                        issues.append({"code": "DOWNLOADED_FILE_MISSING", "folder": folder.name,
                                      "chapter": label, "path": str(path), "detail": "record marked downloaded but file is missing"})
                    elif path.stat().st_size == 0:
                        issues.append({"code": "DOWNLOADED_FILE_EMPTY", "folder": folder.name,
                                      "chapter": label, "path": str(path), "detail": "downloaded file is empty"})
                    else:
                        downloaded += 1
            elif local_file:
                path = _safe_local_path(folder, local_file)
                if path and path.is_file():
                    if path.stat().st_size > 0:
                        issues.append({"code": "FILE_WITHOUT_DOWNLOADED_FLAG", "folder": folder.name,
                                      "chapter": label, "chapter_id": chapter.get("chapter_id"),
                                      "local_file": local_file, "path": str(path),
                                      "detail": "file exists but record is not marked downloaded"})
                    else:
                        issues.append({"code": "LOCAL_FILE_EMPTY_WITHOUT_FLAG", "folder": folder.name,
                                      "chapter": label, "path": str(path),
                                      "detail": "local file is empty and record is not marked downloaded"})

            if translated_file:
                path = _safe_local_path(folder, translated_file)
                if path is None:
                    issues.append({"code": "INVALID_TRANSLATION_PATH", "folder": folder.name,
                                  "chapter": label, "detail": str(translated_file)})
                else:
                    referenced_translations.add(path)
                    exists = path.is_file()
                    status = chapter.get("translation_status", "translated" if chapter.get("translated") else "")
                    if chapter.get("translated") and not exists:
                        issues.append({"code": "TRANSLATION_FILE_MISSING", "folder": folder.name,
                                      "chapter": label, "path": str(path), "detail": "translation flagged but file missing"})
                    elif exists and not chapter.get("translated"):
                        issues.append({"code": "TRANSLATION_FILE_WITHOUT_FLAG", "folder": folder.name,
                                      "chapter": label, "path": str(path), "detail": "translation file exists but record is not marked translated"})
                    elif exists and path.stat().st_size == 0:
                        issues.append({"code": "TRANSLATION_FILE_EMPTY", "folder": folder.name,
                                      "chapter": label, "path": str(path), "detail": "translation file is empty"})
                    elif exists and status == "translated" and chapter.get("translated"):
                        translated += 1
                    elif exists and status == "fallback_original":
                        issues.append({"code": "FALLBACK_NOT_TRANSLATION", "folder": folder.name,
                                      "chapter": label, "path": str(path), "detail": "fallback original text is not counted as translated"})
            elif chapter.get("translated") and not is_info:
                candidate = folder / "translated" / f"{chapter.get('chapter_id')}.txt"
                if not candidate.is_file():
                    issues.append({"code": "TRANSLATION_FILE_UNRESOLVED", "folder": folder.name,
                                  "chapter": label, "detail": "translated flag has no resolvable translation file"})
                elif candidate.stat().st_size == 0:
                    issues.append({"code": "TRANSLATION_FILE_EMPTY", "folder": folder.name,
                                  "chapter": label, "path": str(candidate), "detail": "translation file is empty"})
                elif chapter.get("translation_status", "translated") == "translated":
                    translated += 1
                    referenced_translations.add(candidate.resolve())

        actual_downloaded = downloaded
        actual_translated = translated
        for key, actual in (("downloaded_chapter_count", actual_downloaded),
                             ("translated_chapter_count", actual_translated)):
            saved = metadata.get(key)
            if saved is not None and saved != actual:
                issues.append({"code": "COUNT_MISMATCH_METADATA", "folder": folder.name,
                              "field": key, "saved": saved, "actual": actual,
                              "detail": f"{key}: saved={saved}, actual={actual}"})
            if indexed_record and indexed_record.get(key) is not None and indexed_record.get(key) != actual:
                issues.append({"code": "COUNT_MISMATCH_INDEX", "folder": folder.name,
                              "field": key, "saved": indexed_record.get(key), "actual": actual,
                              "detail": f"{key}: index={indexed_record.get(key)}, actual={actual}"})

        for subdir, referenced, code in (("chapters", referenced_originals, "ORPHAN_ORIGINAL_FILE"),
                                          ("translated", referenced_translations, "ORPHAN_TRANSLATION_FILE")):
            root = folder / subdir
            if root.is_dir():
                for file_path in root.glob("*.txt"):
                    if file_path.resolve() not in referenced:
                        issues.append({"code": code, "folder": folder.name, "path": str(file_path),
                                      "detail": "file has no matching chapter reference"})

        novels.append({"folder": folder.name, "title": metadata.get("title", folder.name),
                       "downloaded": actual_downloaded, "translated": actual_translated,
                       "chapter_records": len(chapters)})

    for entry in indexed:
        name = str(entry.get("folder") or "")
        if name and name not in {p.name for p in folders}:
            issues.append({"code": "INDEX_FOLDER_MISSING", "folder": name,
                          "path": str(INDEX_FILE), "detail": "index entry points to missing novel folder"})

    return {"novels_checked": len(folders), "issues": issues, "novels": novels,
            "issue_count": len(issues), "read_only": True}
