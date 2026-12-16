"""背景下載失敗提示的契約測試：去重與 Bot 報錯中文化（純函式，不起 UI）。"""
from __future__ import annotations

import ast
import os
import unittest

from ui_nicegui import i18n
from ui_nicegui.pages import edit_insert_panel as panel
from ui_nicegui.locales import zh_cn, zh_tw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PANEL_FILE = os.path.join(ROOT, "ui_nicegui", "pages", "edit_insert_panel.py")


def _job(error="", log_message=None):
    job = {"status": "failed", "error": error, "log": []}
    if log_message is not None:
        job["log"] = [{"message": log_message}]
    return job


class BackgroundFailureDedupTest(unittest.TestCase):
    def test_same_error_and_log_with_fixed_prefix_shows_once(self):
        text, css, done = panel._bg_job_view(
            _job("boom", "背景下載失敗：boom"), "zh-CN")
        self.assertTrue(done)
        self.assertEqual(css, "wb-err")
        self.assertEqual(text.count("boom"), 1)
        self.assertNotIn("日志末条", text)
        self.assertEqual(text, "下载失败：boom")

    def test_same_error_and_log_exact_shows_once(self):
        text, _css, _done = panel._bg_job_view(_job("boom", "boom"), "zh-TW")
        self.assertEqual(text.count("boom"), 1)
        self.assertNotIn("日誌末條", text)

    def test_containment_either_direction_shows_once(self):
        cases = [
            ("boom happened", "boom"),
            ("boom", "背景下載失敗：boom happened"),
            ("背景下載失敗：boom", "boom"),
        ]
        for error, log_message in cases:
            with self.subTest(error=error, log=log_message):
                text, _css, _done = panel._bg_job_view(
                    _job(error, log_message), "zh-CN")
                self.assertEqual(text.count("boom"), 1)
                self.assertNotIn("日志末条", text)

    def test_extra_log_info_is_appended(self):
        text, _css, _done = panel._bg_job_view(
            _job("boom", "背景下載失敗：附加線索"), "zh-CN")
        self.assertIn("下载失败：boom", text)
        self.assertIn("附加線索", text)
        self.assertIn("日志末条", text)

    def test_empty_log_does_not_append_placeholder(self):
        text, _css, _done = panel._bg_job_view(_job("boom"), "zh-TW")
        self.assertEqual(text, "下載失敗：boom")


class YoutubeBotMessageTest(unittest.TestCase):
    BOT_MESSAGES = (
        "Sign in to confirm you're not a bot",
        "ERROR: Sign in to confirm you\u2019re not a bot. Use --cookies",
        "SIGN IN TO CONFIRM YOU'RE NOT A BOT",
    )

    def test_bot_error_translated_for_straight_and_curly_quotes(self):
        for message in self.BOT_MESSAGES:
            for lang in ("zh-CN", "zh-TW"):
                with self.subTest(message=message, lang=lang):
                    text, _css, _done = panel._bg_job_view(
                        _job(message, f"背景下載失敗：{message}"), lang)
                    self.assertNotIn("Sign in", text)
                    self.assertNotIn("confirm", text)
                    self.assertIn("YouTube", text)
                    self.assertIn("Bot", text)

    def test_bot_message_in_log_only_is_also_translated(self):
        text, _css, _done = panel._bg_job_view(
            _job("其他錯誤", "Sign in to confirm you\u2019re not a bot"),
            "zh-TW")
        self.assertNotIn("其他錯誤", text)
        self.assertEqual(text, i18n.t("edit.bg.youtube_bot", "zh-TW"))
        self.assertIn("Cookie", text)

    def test_bot_locale_messages_exist_and_differ(self):
        self.assertIn("edit.bg.youtube_bot", zh_cn.MESSAGES)
        self.assertIn("edit.bg.youtube_bot", zh_tw.MESSAGES)
        self.assertNotEqual(zh_cn.MESSAGES["edit.bg.youtube_bot"],
                            zh_tw.MESSAGES["edit.bg.youtube_bot"])

    def test_public_symbols_and_page_line_limit_preserved(self):
        for name in (
            "BG_POLL_SECONDS", "INSERT_MODE_OPTIONS", "after_insert",
            "background_status_block", "diff_label", "do_insert", "float_or",
            "insert_error_text", "insert_form", "insert_handler",
            "insert_mode_of", "insert_mode_select", "int_or", "pick_changed",
            "record_label", "record_picker", "save_dir_of", "save_paths",
            "selected_index", "song_label", "sync_insert_state",
            "template_finish",
        ):
            self.assertTrue(hasattr(panel, name), name)
        with open(PANEL_FILE, "r", encoding="utf-8") as handle:
            source = handle.read()
        self.assertLessEqual(len(source.splitlines()), 400)
        ast.parse(source)


if __name__ == "__main__":
    unittest.main()
