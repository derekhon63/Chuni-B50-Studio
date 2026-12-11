"""i18n 雙語詞檔與 UI 偏好持久化的契約測試。"""
from __future__ import annotations

import os
import re
import unittest
import uuid

from core import settings_ops
from ui_nicegui import i18n
from ui_nicegui.locales import zh_cn, zh_tw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP_ROOT = os.path.join(ROOT, "_tmp")
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class MessageCatalogTest(unittest.TestCase):
    def test_key_sets_are_identical(self):
        cn_keys = set(zh_cn.MESSAGES)
        tw_keys = set(zh_tw.MESSAGES)
        self.assertEqual(cn_keys - tw_keys, set(), "繁體詞檔缺少鍵")
        self.assertEqual(tw_keys - cn_keys, set(), "簡體詞檔缺少鍵")

    def test_format_placeholders_are_symmetric(self):
        mismatched = []
        for key in sorted(set(zh_cn.MESSAGES) & set(zh_tw.MESSAGES)):
            cn = set(PLACEHOLDER.findall(zh_cn.MESSAGES[key]))
            tw = set(PLACEHOLDER.findall(zh_tw.MESSAGES[key]))
            if cn != tw:
                mismatched.append(f"{key}: {sorted(cn)} != {sorted(tw)}")
        self.assertEqual(mismatched, [], "同一個鍵的 {var} 佔位符必須對稱")

    def test_every_message_is_non_empty(self):
        empty = [key for key, value in zh_cn.MESSAGES.items() if not str(value).strip()]
        empty += [key for key, value in zh_tw.MESSAGES.items() if not str(value).strip()]
        self.assertEqual(empty, [], "詞檔不允許空字串")

    def test_default_language_and_normalization(self):
        self.assertEqual(i18n.DEFAULT_LANG, "zh-CN")
        self.assertEqual(i18n.normalize_lang(None), "zh-CN")
        self.assertEqual(i18n.normalize_lang("zh_CN"), "zh-CN")
        self.assertEqual(i18n.normalize_lang("zh-Hans"), "zh-CN")
        self.assertEqual(i18n.normalize_lang("zh-tw"), "zh-TW")
        self.assertEqual(i18n.normalize_lang("zh-Hant"), "zh-TW")
        self.assertEqual(i18n.normalize_lang("fr"), "zh-CN")

    def test_translation_and_js_subset(self):
        self.assertEqual(i18n.t("shell.stage.save", "zh-CN"), "存档")
        self.assertEqual(i18n.t("shell.stage.save", "zh-TW"), "存檔")
        self.assertEqual(i18n.t("does.not.exist", "zh-TW"), "does.not.exist")
        text = i18n.t("status.saves", "zh-TW", count=3)
        self.assertIn("3", text)
        js = i18n.js_messages("zh-TW")
        self.assertTrue(js)
        self.assertTrue(all(key.startswith("js.") for key in js))


class UiPrefsTest(unittest.TestCase):
    def setUp(self):
        os.makedirs(TMP_ROOT, exist_ok=True)
        self.path = os.path.join(
            TMP_ROOT, f"test_i18n_{os.getpid()}_{uuid.uuid4().hex}.yaml")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if os.path.exists(self.path):
            os.remove(self.path)

    def _write(self, text: str):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_missing_file_returns_defaults(self):
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-CN", "theme_mode": "auto"})

    def test_round_trip_preserves_comments_and_other_keys(self):
        self._write(
            "# 檔頭註解\n"
            "DOWNLOADER: yt-dlp\n"
            "ui:\n"
            "  language: zh-TW  # 保留這行註解\n"
            "  theme_mode: dark\n"
            "  extra: keep\n"
            "DATA_ROOT: ../chu-gen\n")
        saved = settings_ops.save_ui_prefs(language="zh-CN", config_path=self.path)
        self.assertEqual(saved, {"language": "zh-CN", "theme_mode": "dark"})
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-CN", "theme_mode": "dark"})
        with open(self.path, "r", encoding="utf-8") as handle:
            text = handle.read()
        for expected in ("# 檔頭註解", "# 保留這行註解", "extra: keep",
                         "DOWNLOADER: yt-dlp", "DATA_ROOT: ../chu-gen"):
            self.assertIn(expected, text)

    def test_invalid_values_fall_back(self):
        self._write("ui:\n  language: en-US\n  theme_mode: sepia\n")
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-CN", "theme_mode": "auto"})

    def test_save_invalid_values_normalizes(self):
        saved = settings_ops.save_ui_prefs(language="en-US", theme_mode="sepia",
                                           config_path=self.path)
        self.assertEqual(saved, {"language": "zh-CN", "theme_mode": "auto"})
        self.assertEqual(settings_ops.read_ui_prefs(self.path), saved)

    def test_partial_save_keeps_other_field(self):
        settings_ops.save_ui_prefs(language="zh-TW", theme_mode="light",
                                   config_path=self.path)
        settings_ops.save_ui_prefs(theme_mode="dark", config_path=self.path)
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-TW", "theme_mode": "dark"})

    def test_save_creates_missing_file_with_ui_section(self):
        settings_ops.save_ui_prefs(language="zh-TW", config_path=self.path)
        self.assertTrue(os.path.isfile(self.path))
        self.assertEqual(settings_ops.read_ui_prefs(self.path),
                         {"language": "zh-TW", "theme_mode": "auto"})

    def test_broken_yaml_is_not_overwritten(self):
        self._write("ui: [broken\n")
        with self.assertRaises(Exception):
            settings_ops.save_ui_prefs(language="zh-TW", config_path=self.path)
        with open(self.path, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "ui: [broken\n")


if __name__ == "__main__":
    unittest.main()
