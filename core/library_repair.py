"""Conservative, user-selected repairs for NovelReader library records.

Only derived downloaded/translated counters are repairable here. Ambiguous
record/file conflicts, orphan files and missing content are report-only.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from .library import DATA_DIR, NOVELS_DIR, INDEX_FILE, _LIBRARY_LOCK, _read_json, _write_json
from .library_audit import audit_library
from .library_backup import create_library_backup

HISTORY_FILE = DATA_DIR / "repair_history.jsonl"
_ALLOWED_CODES = {
    "COUNT_MISMATCH_METADATA": ("metadata",),
    "COUNT_MISMATCH_INDEX": ("index",),
}
_ALLOWED_FIELDS = {"downloaded_chapter_count", "translated_chapter_count"}


def _atomic_restore(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".repair-rollback")
    temp.write_bytes(raw)
    temp.replace(path)


def repair_selected_count_mismatches(selected_issues):
    """Repair only explicitly selected counter mismatches after a fresh audit."""
    if not isinstance(selected_issues, list) or not selected_issues:
        raise ValueError("Onarılacak en az bir sorun seçilmelidir.")

    requested = []
    seen = set()
    for item in selected_issues:
        if not isinstance(item, dict):
            raise ValueError("Onarım seçimi geçersiz.")
        code, folder, field = item.get("code"), item.get("folder"), item.get("field")
        if code not in _ALLOWED_CODES or field not in _ALLOWED_FIELDS or not isinstance(folder, str) or not folder:
            raise ValueError("Yalnızca indirilen/çevrilen sayaç uyuşmazlıkları onarılabilir.")
        key = (code, folder, field)
        if key not in seen:
            seen.add(key)
            requested.append(key)

    with _LIBRARY_LOCK:
        fresh = audit_library()
        current = {}
        for issue in fresh["issues"]:
            key = (issue.get("code"), issue.get("folder"), issue.get("field"))
            if key in seen:
                current[key] = issue
        stale = [key for key in requested if key not in current]
        if stale:
            raise ValueError("Seçilen sorunlardan bazıları artık mevcut değil. Lütfen kütüphaneyi yeniden denetleyin.")

        updates = {}
        for code, folder_name, field in requested:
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
            issue = current[(code, folder_name, field)]
            actual = issue.get("actual")
            if not isinstance(actual, int) or actual < 0:
                raise ValueError("Hesaplanan sayaç değeri geçersiz.")
            if code == "COUNT_MISMATCH_METADATA":
                if field not in record:
                    raise ValueError(f"Metadata alanı bulunamadı: {field}")
                record[field] = actual
                updates[target] = record
            else:
                entries = record.get("novels")
                if not isinstance(entries, list):
                    raise ValueError("library.json novels listesi geçersiz.")
                matches = [entry for entry in entries if isinstance(entry, dict) and entry.get("folder") == folder_name]
                if len(matches) != 1:
                    raise ValueError(f"Index içinde {folder_name} için tekil kayıt bulunamadı.")
                matches[0][field] = actual
                updates[target] = record

        # Capture original bytes and make the small records-scope safety backup
        # before changing any JSON. No novel text is copied.
        originals = {path: path.read_bytes() for path in updates}
        safety = create_library_backup("records")
        history_rows = []
        try:
            for code, folder_name, field in requested:
                target = (NOVELS_DIR / folder_name / "metadata.json") if code == "COUNT_MISMATCH_METADATA" else INDEX_FILE
                before_record = json.loads(originals[target].decode("utf-8"))
                if code == "COUNT_MISMATCH_METADATA":
                    before = before_record[field]
                else:
                    before = next(x[field] for x in before_record["novels"] if x.get("folder") == folder_name)
                after = current[(code, folder_name, field)]["actual"]
                history_rows.append({
                    "code": code, "folder": folder_name, "field": field,
                    "before": before, "after": after,
                })
            for path, value in updates.items():
                _write_json(path, value)
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "operation": "repair_counters",
                "safety_backup": safety["path"],
                "changes": history_rows,
            }
            HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            with HISTORY_FILE.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            for path, raw in originals.items():
                _atomic_restore(path, raw)
            raise

        return {
            "repaired": len(history_rows),
            "changes": history_rows,
            "safety_backup": safety["path"],
            "history_file": str(HISTORY_FILE),
        }
