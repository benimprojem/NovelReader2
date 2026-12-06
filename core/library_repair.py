"""Conservative, user-selected repairs for NovelReader library records.

Only derived counters and verified existing download-file flags are repairable.
Missing files, translations, orphan files and ambiguous records remain report-only.
"""
import json
from datetime import datetime, timezone

from .library import DATA_DIR, NOVELS_DIR, INDEX_FILE, _LIBRARY_LOCK, _read_json, _write_json
from .library_audit import audit_library
from .library_backup import create_library_backup

HISTORY_FILE = DATA_DIR / "repair_history.jsonl"
_ALLOWED_CODES = {"COUNT_MISMATCH_METADATA", "COUNT_MISMATCH_INDEX"}
_ALLOWED_FIELDS = {"downloaded_chapter_count", "translated_chapter_count"}
_FLAG_CODE = "FILE_WITHOUT_DOWNLOADED_FLAG"


def _atomic_restore(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".repair-rollback")
    temp.write_bytes(raw)
    temp.replace(path)


def _chapter_container(raw):
    if isinstance(raw, list):
        return raw, lambda rows: rows
    if isinstance(raw, dict) and isinstance(raw.get("chapters"), list):
        return raw["chapters"], lambda rows: {**raw, "chapters": rows}
    if isinstance(raw, dict) and isinstance(raw.get("items"), list):
        return raw["items"], lambda rows: {**raw, "items": rows}
    raise ValueError("Bölüm kayıtları geçerli bir liste değil.")


def repair_selected_count_mismatches(selected_issues):
    """Apply only explicitly selected, freshly revalidated repairs."""
    if not isinstance(selected_issues, list) or not selected_issues:
        raise ValueError("Onarılacak en az bir sorun seçilmelidir.")

    requested_counts, requested_flags, seen = [], [], set()
    for item in selected_issues:
        if not isinstance(item, dict):
            raise ValueError("Onarım seçimi geçersiz.")
        code, folder = item.get("code"), item.get("folder")
        if not isinstance(folder, str) or not folder:
            raise ValueError("Roman klasörü geçersiz.")
        if code in _ALLOWED_CODES:
            field = item.get("field")
            if field not in _ALLOWED_FIELDS:
                raise ValueError("Sayaç alanı geçersiz.")
            key = (code, folder, field)
            target = requested_counts
        elif code == _FLAG_CODE:
            chapter_id, local_file = item.get("chapter_id"), item.get("local_file")
            if not isinstance(local_file, str) or not local_file.strip():
                raise ValueError("Bölüm dosyası yolu bulunamadı.")
            key = (code, folder, str(chapter_id or ""), local_file)
            target = requested_flags
        else:
            raise ValueError("Bu sorun türü otomatik onarıma uygun değil.")
        if key not in seen:
            seen.add(key)
            target.append(key)

    with _LIBRARY_LOCK:
        report = audit_library()
        fresh_issues = report["issues"]
        current_counts = {
            (x.get("code"), x.get("folder"), x.get("field")): x
            for x in fresh_issues if x.get("code") in _ALLOWED_CODES
        }
        current_flags = {
            (x.get("code"), x.get("folder"), str(x.get("chapter_id") or ""), x.get("local_file")): x
            for x in fresh_issues if x.get("code") == _FLAG_CODE
        }
        if any(key not in current_counts for key in requested_counts):
            raise ValueError("Seçilen sayaç sorunlarından bazıları artık mevcut değil. Yeniden denetleyin.")
        if any(key not in current_flags for key in requested_flags):
            raise ValueError("Seçilen dosya/işaret uyuşmazlıklarından bazıları artık mevcut değil. Yeniden denetleyin.")

        updates = {}
        history_rows = []
        affected_flag_folders = {}
        for code, folder_name, field in requested_counts:
            folder = (NOVELS_DIR / folder_name).resolve()
            root = NOVELS_DIR.resolve()
            if folder == root or root not in folder.parents or folder.parent != root:
                raise ValueError(f"Güvenli olmayan roman klasörü: {folder_name}")
            target = folder / "metadata.json" if code == "COUNT_MISMATCH_METADATA" else INDEX_FILE
            record = updates.get(target)
            if record is None:
                record = _read_json(target, None)
            if not isinstance(record, dict):
                raise ValueError(f"Onarım için geçerli JSON kayıt bulunamadı: {target}")
            issue = current_counts[(code, folder_name, field)]
            actual = issue.get("actual")
            if not isinstance(actual, int) or actual < 0:
                raise ValueError("Hesaplanan sayaç değeri geçersiz.")
            if code == "COUNT_MISMATCH_METADATA":
                before = record.get(field)
                record[field] = actual
            else:
                entries = record.get("novels")
                matches = [x for x in entries if isinstance(x, dict) and x.get("folder") == folder_name] if isinstance(entries, list) else []
                if len(matches) != 1:
                    raise ValueError(f"Index içinde {folder_name} için tekil kayıt bulunamadı.")
                before = matches[0].get(field)
                matches[0][field] = actual
            updates[target] = record
            history_rows.append({"code": code, "folder": folder_name, "field": field,
                                 "before": before, "after": actual})

        for code, folder_name, chapter_id, local_file in requested_flags:
            folder = (NOVELS_DIR / folder_name).resolve()
            root = NOVELS_DIR.resolve()
            if folder == root or root not in folder.parents or folder.parent != root:
                raise ValueError(f"Güvenli olmayan roman klasörü: {folder_name}")
            candidate = (folder / local_file).resolve()
            if candidate == folder or folder not in candidate.parents or not candidate.is_file() or candidate.stat().st_size == 0:
                raise ValueError("Bölüm dosyası güvenli, mevcut ve boş olmayan bir dosya değil.")
            chapters_path = folder / "chapters.json"
            raw = updates.get(chapters_path)
            if raw is None:
                raw = _read_json(chapters_path, None)
            rows, rebuild = _chapter_container(raw)
            matches = [row for row in rows if isinstance(row, dict)
                       and str(row.get("chapter_id") or "") == chapter_id
                       and row.get("local_file") == local_file]
            if len(matches) != 1 or matches[0].get("downloaded"):
                raise ValueError("Bölüm kaydı tekil değil veya artık indirilmiş olarak işaretli.")
            matches[0]["downloaded"] = True
            updates[chapters_path] = rebuild(rows)
            affected_flag_folders[folder_name] = True
            history_rows.append({"code": code, "folder": folder_name,
                                 "chapter_id": chapter_id, "local_file": local_file,
                                 "before": False, "after": True})

        # A verified downloaded flag changes the derived count. Keep the
        # corresponding metadata/index counters synchronized in the same transaction.
        novel_counts = {x["folder"]: x for x in report["novels"]}
        for folder_name in affected_flag_folders:
            actual = novel_counts[folder_name]["downloaded"] + sum(
                1 for key in requested_flags if key[1] == folder_name
            )
            folder = NOVELS_DIR / folder_name
            metadata_path = folder / "metadata.json"
            metadata = updates.get(metadata_path) or _read_json(metadata_path, None)
            if not isinstance(metadata, dict):
                raise ValueError("Sayaç eşitlemesi için metadata kaydı geçerli değil.")
            before = metadata.get("downloaded_chapter_count")
            metadata["downloaded_chapter_count"] = actual
            updates[metadata_path] = metadata
            history_rows.append({"code": "SYNC_METADATA_COUNTER", "folder": folder_name,
                                 "field": "downloaded_chapter_count", "before": before, "after": actual})

            index = updates.get(INDEX_FILE) or _read_json(INDEX_FILE, None)
            entries = index.get("novels") if isinstance(index, dict) else None
            matches = [x for x in entries if isinstance(x, dict) and x.get("folder") == folder_name] if isinstance(entries, list) else []
            if len(matches) != 1:
                raise ValueError(f"Index içinde {folder_name} için tekil kayıt bulunamadı.")
            before = matches[0].get("downloaded_chapter_count")
            matches[0]["downloaded_chapter_count"] = actual
            updates[INDEX_FILE] = index
            history_rows.append({"code": "SYNC_INDEX_COUNTER", "folder": folder_name,
                                 "field": "downloaded_chapter_count", "before": before, "after": actual})

        originals = {path: path.read_bytes() for path in updates}
        safety = create_library_backup("records")
        try:
            for path, value in updates.items():
                _write_json(path, value)
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "operation": "selected_library_repairs",
                "safety_backup": safety["path"],
                "changes": history_rows,
            }
            HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            with HISTORY_FILE.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False) + "\\n")
        except Exception:
            for path, raw in originals.items():
                _atomic_restore(path, raw)
            raise

        return {"repaired": len(history_rows), "changes": history_rows,
                "safety_backup": safety["path"], "history_file": str(HISTORY_FILE)}
