import unittest
from unittest.mock import patch

import app


class OperationGuardTests(unittest.TestCase):
    def make_app(self):
        instance = app.NovelReaderApp.__new__(app.NovelReaderApp)
        instance.download_running = False
        instance.translate_running = False
        instance._library_backup_running = False
        instance._library_restore_running = False
        instance._library_repair_running = False
        return instance

    def test_translation_can_start_while_download_is_running(self):
        instance = self.make_app()
        instance.download_running = True
        with patch("app.messagebox.showwarning") as warning:
            self.assertFalse(instance._library_operation_blocked(operation="translation"))
            warning.assert_not_called()

    def test_library_backup_guard_still_blocks_during_download(self):
        instance = self.make_app()
        instance.download_running = True
        with patch("app.messagebox.showwarning"):
            self.assertTrue(instance._library_operation_blocked())

    def test_translation_is_blocked_during_backup_restore_or_repair(self):
        for flag in ("_library_backup_running", "_library_restore_running", "_library_repair_running"):
            instance = self.make_app()
            setattr(instance, flag, True)
            with self.subTest(flag=flag), patch("app.messagebox.showwarning"):
                self.assertTrue(instance._library_operation_blocked(operation="translation"))


if __name__ == "__main__":
    unittest.main()
