"""`/media` 路由用的檔案大小查詢（app_ui 不准自己 stat，統一走 core）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import media  # noqa: E402


class FileSizeTest(unittest.TestCase):
    def test_size_of_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.bin")
            with open(path, "wb") as handle:
                handle.write(b"12345")
            self.assertEqual(media.file_size(path), 5)

    def test_missing_or_directory_is_none(self):
        self.assertIsNone(media.file_size(""))
        self.assertIsNone(media.file_size("Z:/nope/none.bin"))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(media.file_size(tmp))


if __name__ == "__main__":
    unittest.main()
