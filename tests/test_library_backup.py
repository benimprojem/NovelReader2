import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import core.library_backup as backup_module


class LibraryBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.novels = self.data / "novels"
        self.index = self.data / "library.json"
        self.backups = self.data / "backups"
        self.novels.mkdir(parents=True)
        self.index.write_text(json.dumps({"novels": [{"folder": "one"}]}), encoding="utf-8")
        (self.novels / "one").mkdir()
        (self.novels / "one" / "metadata.json").write_text('{"title":"Original"}', encoding="utf-8")
        (self.novels / "one" / "chapter_1.txt").write_text("Original chapter text", encoding="utf-8")
        self.patches = [
            patch.object(backup_module, "DATA_DIR", self.data),
            patch.object(backup_module, "NOVELS_DIR", self.novels),
            patch.object(backup_module, "INDEX_FILE", self.index),
            patch.object(backup_module, "BACKUP_DIR", self.backups),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def test_timestamped_backup_and_selected_restore_with_safety_copy(self):
        first = backup_module.create_library_backup()
        self.assertIn("backup_", first["name"])
        self.assertRegex(first["name"], r"backup_records_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}.*\.zip")

        (self.novels / "one" / "metadata.json").write_text('{"title":"Changed"}', encoding="utf-8")
        second = backup_module.create_library_backup()
        self.assertNotEqual(first["name"], second["name"])
        items = backup_module.list_library_backups()
        self.assertEqual(len(items), 2)
        self.assertTrue(all(item["valid"] for item in items))

        result = backup_module.restore_library_backup(first["path"])
        restored = json.loads((self.novels / "one" / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(restored["title"], "Original")
        self.assertTrue(Path(result["safety_backup"]).is_file())
        self.assertEqual(len(backup_module.list_library_backups()), 3)

    def test_record_and_content_backups_are_separate_and_restore_only_their_scope(self):
        records = backup_module.create_library_backup("records")
        with zipfile.ZipFile(records["path"], "r") as archive:
            names = set(archive.namelist())
        self.assertIn("library.json", names)
        self.assertIn("novels/one/metadata.json", names)
        self.assertNotIn("novels/one/chapter_1.txt", names)

        contents = backup_module.create_library_backup("content")
        with zipfile.ZipFile(contents["path"], "r") as archive:
            names = set(archive.namelist())
        self.assertIn("novels/one/chapter_1.txt", names)
        self.assertNotIn("novels/one/metadata.json", names)
        self.assertNotIn("library.json", names)

        (self.novels / "one" / "chapter_1.txt").write_text("Changed chapter text", encoding="utf-8")
        (self.novels / "one" / "chapter_2.txt").write_text("Later chapter", encoding="utf-8")
        (self.novels / "one" / "metadata.json").write_text('{"title":"Changed metadata"}', encoding="utf-8")
        backup_module.restore_library_backup(contents["path"])
        self.assertEqual((self.novels / "one" / "chapter_1.txt").read_text(encoding="utf-8"), "Original chapter text")
        self.assertFalse((self.novels / "one" / "chapter_2.txt").exists())
        self.assertEqual(json.loads((self.novels / "one" / "metadata.json").read_text(encoding="utf-8"))["title"], "Changed metadata")

        backup_module.restore_library_backup(records["path"])
        self.assertEqual(json.loads((self.novels / "one" / "metadata.json").read_text(encoding="utf-8"))["title"], "Original")
        self.assertEqual((self.novels / "one" / "chapter_1.txt").read_text(encoding="utf-8"), "Original chapter text")

    def test_corrupt_archive_is_rejected_before_live_data_changes(self):
        backup = backup_module.create_library_backup()
        with zipfile.ZipFile(backup["path"], "a") as archive:
            archive.writestr("novels/one/metadata.json", '{"title":"Tampered"}')
        before = (self.novels / "one" / "metadata.json").read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            backup_module.restore_library_backup(backup["path"])
        self.assertEqual((self.novels / "one" / "metadata.json").read_text(encoding="utf-8"), before)

    def test_archive_path_traversal_is_rejected(self):
        self.backups.mkdir(parents=True, exist_ok=True)
        path = self.backups / "backup_unsafe.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"format_version": 1, "backup_type": "records", "files": [
                {"path": "../outside.txt", "size": 1, "sha256": "0" * 64}
            ]}))
            archive.writestr("../outside.txt", "x")
        with self.assertRaises(ValueError):
            backup_module.restore_library_backup(path)


if __name__ == "__main__":
    unittest.main()
