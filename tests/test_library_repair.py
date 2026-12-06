import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core.library_audit as audit_module
import core.library_backup as backup_module
import core.library_repair as repair_module


class LibraryRepairTests(unittest.TestCase):
    def _fixture(self, temp):
        root = Path(temp)
        data = root / "data"
        novels = data / "novels"
        folder = novels / "site_1"
        (folder / "chapters").mkdir(parents=True)
        (folder / "chapters" / "c1.txt").write_text("original chapter", encoding="utf-8")
        (folder / "metadata.json").write_text(json.dumps({
            "title": "Example", "downloaded_chapter_count": 9,
            "translated_chapter_count": 0,
        }), encoding="utf-8")
        (folder / "chapters.json").write_text(json.dumps({"chapters": [{
            "chapter_id": "c1", "downloaded": True, "local_file": "chapters/c1.txt",
            "translated": False,
        }]}), encoding="utf-8")
        (data / "library.json").write_text(json.dumps({"version": 1, "novels": [{
            "folder": "site_1", "downloaded_chapter_count": 7,
            "translated_chapter_count": 0,
        }]}), encoding="utf-8")
        return data, novels, folder

    def _patch_paths(self, data, novels):
        return (
            patch.object(audit_module, "DATA_DIR", data),
            patch.object(audit_module, "NOVELS_DIR", novels),
            patch.object(audit_module, "INDEX_FILE", data / "library.json"),
            patch.object(repair_module, "DATA_DIR", data),
            patch.object(repair_module, "NOVELS_DIR", novels),
            patch.object(repair_module, "INDEX_FILE", data / "library.json"),
            patch.object(repair_module, "HISTORY_FILE", data / "repair_history.jsonl"),
            patch.object(backup_module, "DATA_DIR", data),
            patch.object(backup_module, "NOVELS_DIR", novels),
            patch.object(backup_module, "INDEX_FILE", data / "library.json"),
            patch.object(backup_module, "BACKUP_DIR", data / "backups"),
        )

    def test_repairs_only_selected_counters_and_keeps_content_untouched(self):
        with tempfile.TemporaryDirectory() as temp:
            data, novels, folder = self._fixture(temp)
            contexts = self._patch_paths(data, novels)
            with contexts[0], contexts[1], contexts[2], contexts[3], contexts[4], contexts[5], contexts[6], contexts[7], contexts[8], contexts[9], contexts[10]:
                report = audit_module.audit_library()
                selected = [issue for issue in report["issues"]
                            if issue["code"] in ("COUNT_MISMATCH_METADATA", "COUNT_MISMATCH_INDEX")
                            and issue["field"] == "downloaded_chapter_count"]
                result = repair_module.repair_selected_count_mismatches(selected)
                metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
                index = json.loads((data / "library.json").read_text(encoding="utf-8"))
                self.assertEqual(metadata["downloaded_chapter_count"], 1)
                self.assertEqual(index["novels"][0]["downloaded_chapter_count"], 1)
                self.assertEqual(metadata["translated_chapter_count"], 0)
                self.assertEqual((folder / "chapters" / "c1.txt").read_text(encoding="utf-8"), "original chapter")
                self.assertEqual(result["repaired"], 2)
                self.assertTrue(Path(result["safety_backup"]).is_file())
                self.assertTrue(Path(result["history_file"]).is_file())

    def test_repairs_selected_existing_download_file_flag_and_syncs_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            data, novels, folder = self._fixture(temp)
            chapters_path = folder / "chapters.json"
            chapters = json.loads(chapters_path.read_text(encoding="utf-8"))
            chapters["chapters"][0]["downloaded"] = False
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")
            metadata_path = folder / "metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["downloaded_chapter_count"] = 0
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
            index_path = data / "library.json"
            index = json.loads(index_path.read_text(encoding="utf-8"))
            index["novels"][0]["downloaded_chapter_count"] = 0
            index_path.write_text(json.dumps(index), encoding="utf-8")
            contexts = self._patch_paths(data, novels)
            with contexts[0], contexts[1], contexts[2], contexts[3], contexts[4], contexts[5], contexts[6], contexts[7], contexts[8], contexts[9], contexts[10]:
                report = audit_module.audit_library()
                selected = [issue for issue in report["issues"]
                            if issue["code"] == "FILE_WITHOUT_DOWNLOADED_FLAG"]
                self.assertEqual(len(selected), 1)
                result = repair_module.repair_selected_count_mismatches(selected)
                repaired_chapters = json.loads(chapters_path.read_text(encoding="utf-8"))
                repaired_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                repaired_index = json.loads(index_path.read_text(encoding="utf-8"))
                self.assertTrue(repaired_chapters["chapters"][0]["downloaded"])
                self.assertEqual(repaired_metadata["downloaded_chapter_count"], 1)
                self.assertEqual(repaired_index["novels"][0]["downloaded_chapter_count"], 1)
                self.assertTrue(Path(result["safety_backup"]).is_file())
                self.assertEqual((folder / "chapters" / "c1.txt").read_text(encoding="utf-8"), "original chapter")

    def test_empty_local_file_is_not_offered_as_safe_download_flag_repair(self):
        with tempfile.TemporaryDirectory() as temp:
            data, novels, folder = self._fixture(temp)
            (folder / "chapters" / "c1.txt").write_text("", encoding="utf-8")
            chapters_path = folder / "chapters.json"
            chapters = json.loads(chapters_path.read_text(encoding="utf-8"))
            chapters["chapters"][0]["downloaded"] = False
            chapters_path.write_text(json.dumps(chapters), encoding="utf-8")
            contexts = self._patch_paths(data, novels)
            with contexts[0], contexts[1], contexts[2], contexts[3], contexts[4], contexts[5], contexts[6], contexts[7], contexts[8], contexts[9], contexts[10]:
                report = audit_module.audit_library()
                codes = {issue["code"] for issue in report["issues"]}
                self.assertIn("LOCAL_FILE_EMPTY_WITHOUT_FLAG", codes)
                self.assertNotIn("FILE_WITHOUT_DOWNLOADED_FLAG", codes)

    def test_refuses_non_counter_repairs(self):
        with tempfile.TemporaryDirectory() as temp:
            data, novels, _folder = self._fixture(temp)
            contexts = self._patch_paths(data, novels)
            with contexts[0], contexts[1], contexts[2], contexts[3], contexts[4], contexts[5], contexts[6], contexts[7], contexts[8], contexts[9], contexts[10]:
                with self.assertRaises(ValueError):
                    repair_module.repair_selected_count_mismatches([{
                        "code": "DOWNLOADED_FILE_MISSING", "folder": "site_1",
                        "field": "downloaded_chapter_count",
                    }])


if __name__ == "__main__":
    unittest.main()
