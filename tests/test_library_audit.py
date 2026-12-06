import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core.library_audit as audit_module


class LibraryAuditTests(unittest.TestCase):
    def test_audit_reports_missing_files_and_stale_counts_without_mutating(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            novels = data / "novels"
            folder = novels / "test_novel"
            folder.mkdir(parents=True)
            (data / "library.json").write_text(json.dumps({"novels": [{
                "folder": "test_novel", "downloaded_chapter_count": 8,
                "translated_chapter_count": 3}]}), encoding="utf-8")
            (folder / "metadata.json").write_text(json.dumps({
                "title": "Test", "downloaded_chapter_count": 8,
                "translated_chapter_count": 3}), encoding="utf-8")
            (folder / "chapters").mkdir()
            (folder / "translated").mkdir()
            (folder / "chapters" / "c1.txt").write_text("original", encoding="utf-8")
            (folder / "translated" / "c1.txt").write_text("translated", encoding="utf-8")
            (folder / "chapters.json").write_text(json.dumps({"chapters": [
                {"chapter_id": "c1", "title": "Chapter 1", "downloaded": True,
                 "local_file": "chapters/c1.txt", "translated": True,
                 "translated_file": "translated/c1.txt", "translation_status": "translated"},
                {"chapter_id": "c2", "title": "Chapter 2", "downloaded": True,
                 "local_file": "chapters/missing.txt", "translated": True,
                 "translated_file": "translated/missing.txt", "translation_status": "translated"},
                {"chapter_id": "c3", "title": "Chapter 3", "downloaded": True,
                 "local_file": "chapters/c3.txt", "translated": True,
                 "translated_file": "translated/c3.txt", "translation_status": "fallback_original"}
            ]}), encoding="utf-8")
            before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
            with patch.object(audit_module, "DATA_DIR", data), patch.object(audit_module, "NOVELS_DIR", novels), patch.object(audit_module, "INDEX_FILE", data / "library.json"):
                report = audit_module.audit_library()
            codes = {x["code"] for x in report["issues"]}
            self.assertTrue(report["read_only"])
            self.assertIn("DOWNLOADED_FILE_MISSING", codes)
            self.assertIn("TRANSLATION_FILE_MISSING", codes)
            self.assertIn("COUNT_MISMATCH_METADATA", codes)
            self.assertIn("FALLBACK_NOT_TRANSLATION", codes)
            self.assertEqual(report["novels"][0]["downloaded"], 1)
            self.assertEqual(report["novels"][0]["translated"], 1)
            after = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
            self.assertEqual(before, after)

    def test_audit_reports_orphan_files_and_path_escape(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            novels = data / "novels"
            folder = novels / "novel"
            (folder / "chapters").mkdir(parents=True)
            (folder / "chapters" / "orphan.txt").write_text("text", encoding="utf-8")
            (folder / "metadata.json").write_text("{}", encoding="utf-8")
            (folder / "chapters.json").write_text(json.dumps({"chapters": [
                {"chapter_id": "x", "downloaded": True, "local_file": "../outside.txt"}
            ]}), encoding="utf-8")
            (data).mkdir(exist_ok=True)
            (data / "library.json").write_text(json.dumps({"novels": []}), encoding="utf-8")
            with patch.object(audit_module, "DATA_DIR", data), patch.object(audit_module, "NOVELS_DIR", novels), patch.object(audit_module, "INDEX_FILE", data / "library.json"):
                report = audit_module.audit_library()
            codes = {x["code"] for x in report["issues"]}
            self.assertIn("INVALID_LOCAL_PATH", codes)
            self.assertIn("ORPHAN_ORIGINAL_FILE", codes)


if __name__ == "__main__":
    unittest.main()
