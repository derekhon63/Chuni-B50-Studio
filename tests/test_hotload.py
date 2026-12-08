"""熱載入工具的回歸測試：改了檔案，下一次 load_fresh 就拿到新內容。

守的是 2026-12-08 的實際事故：設定面板放在 utils/ 被 Python 模組快取住，
改完程式、頁面刷新仍是舊畫面，使用者以為「根本沒改」。熱載入修好後用這條測試釘住。
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.hotload import load_fresh  # noqa: E402


class HotloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.file = self.dir / "panel.py"
        self.file.write_text("VALUE = 'v1'\n\ndef render():\n    return VALUE\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_reloads_changed_source(self):
        first = load_fresh("panel.py", root=str(self.dir))
        self.assertEqual(first.render(), "v1")
        # 模擬「改完存檔」：同一個路徑換內容，不重啟任何東西
        self.file.write_text("VALUE = 'v2'\n\ndef render():\n    return VALUE\n", encoding="utf-8")
        second = load_fresh("panel.py", root=str(self.dir))
        self.assertEqual(second.render(), "v2", "改了檔案卻還是舊內容＝熱載入失效")

    def test_fresh_module_is_not_shared_state(self):
        first = load_fresh("panel.py", root=str(self.dir))
        second = load_fresh("panel.py", root=str(self.dir))
        self.assertIsNot(first, second, "兩次載入拿到同一個模組物件，代表走了快取")

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            load_fresh("nope.py", root=str(self.dir))

    def test_real_panel_is_loadable(self):
        module = load_fresh("st_pages/_settings_panel.py", root=str(ROOT))
        self.assertTrue(callable(module.render_settings_panel))
        self.assertTrue(callable(module.settings_dialog))


if __name__ == "__main__":
    unittest.main(verbosity=2)
