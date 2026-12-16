"""背景下載失敗提示的契約測試：去重與 Bot 報錯中文化（純函式，不起 UI）。"""
from __future__ import annotations

import ast
import os
import unittest
from unittest import mock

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
        self.assertNotIn("Cookie", text)

    def test_crawler_simplified_bot_message_is_localized_for_zh_tw(self):
        crawler_msg = (
            "[YouTube] 错误: 下载【盟月】失败: h9_PDKEap-U 下载失败："
            "YouTube 触发人机验证（Bot 检测），请稍后重试"
        )
        text, css, done = panel._bg_job_view(
            _job(crawler_msg, f"背景下載失敗：{crawler_msg}"), "zh-TW")
        self.assertTrue(done)
        self.assertEqual(css, "wb-err")
        self.assertEqual(text, i18n.t("edit.bg.youtube_bot", "zh-TW"))
        self.assertNotIn("触发", text)
        self.assertIn("觸發", text)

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


class _FakeSession:
    save_id = "save-1"
    language = "zh-CN"

    def __init__(self):
        self.logs = []

    def log(self, text, level="info"):
        self.logs.append((level, text))


class _FakeLabel:
    def classes(self, *_args, **_kwargs):
        return self


class BackgroundReloadNotifyTest(unittest.TestCase):
    def _run_case(self, final_status, error="", synced=True, log=None):
        session = _FakeSession()
        state = {"insert_bg": None}
        running = {"job_id": "save-1:c1", "clip_id": "c1", "status": "running",
                   "error": "", "log": [], "started_at": "t1", "synced": False}
        final = dict(running, status=final_status, error=error, synced=synced,
                     log=list(log or []))
        jobs = [dict(running)]
        timers = []
        notified = []

        def fake_timer(interval, callback, once=False):
            timers.append(callback)

        def fake_notify(message, **kwargs):
            notified.append((message, kwargs))

        def fake_refreshable(fn):
            fn.refresh = lambda: fn()
            return fn

        with mock.patch.object(
                panel.timeline_ops, "get_background_download_jobs",
                side_effect=lambda _sid: [dict(job) for job in jobs]), \
             mock.patch.object(panel.widgets, "ui_alive", return_value=True), \
             mock.patch.object(panel.ui, "timer", side_effect=fake_timer), \
             mock.patch.object(panel.ui, "notify", side_effect=fake_notify), \
             mock.patch.object(panel.ui, "refreshable", side_effect=fake_refreshable), \
             mock.patch.object(panel.ui, "label", side_effect=lambda *a, **k: _FakeLabel()):
            panel.background_status_block(session, state, lambda: None)
            watchers = [cb for cb in timers
                        if getattr(cb, "__name__", "") == "on_check"]
            self.assertEqual(len(watchers), 1, "重載接回在跑任務要裝上通知監聽")
            panel.background_status_block(session, state, lambda: None)
            panel._watch_bg_notify(session, state, dict(state["insert_bg"]))
            watchers = [cb for cb in timers
                        if getattr(cb, "__name__", "") == "on_check"]
            self.assertEqual(len(watchers), 1, "同一任務不可重複開監聽")
            jobs[:] = [dict(final)]
            watchers[0]()
            watchers[0]()
        return session, notified, timers

    def test_reloaded_running_job_failure_notifies_and_logs_once(self):
        session, notified, timers = self._run_case("failed", "boom")
        self.assertEqual(len(notified), 1)
        message, kwargs = notified[0]
        self.assertIn("c1", message)
        self.assertIn("boom", message)
        self.assertEqual(kwargs["type"], "negative")
        self.assertTrue(kwargs["close_button"])
        self.assertEqual(kwargs["timeout"], 0)
        self.assertEqual(len(session.logs), 1)
        level, text = session.logs[0]
        self.assertEqual(level, "error")
        self.assertEqual(text, message)
        self.assertEqual(
            len([cb for cb in timers if getattr(cb, "__name__", "") == "on_check"]), 1)

    def test_reloaded_running_job_success_notifies_and_logs_once(self):
        session, notified, _timers = self._run_case("ok")
        self.assertEqual(len(notified), 1)
        _message, kwargs = notified[0]
        self.assertEqual(kwargs["type"], "positive")
        self.assertTrue(kwargs["close_button"])
        self.assertEqual(kwargs["timeout"], 5000)
        self.assertEqual(len(session.logs), 1)
        self.assertEqual(session.logs[0][0], "ok")

    def test_reloaded_running_job_unsynced_warns_and_sticks(self):
        session, notified, _timers = self._run_case(
            "ok", synced=False, log=[{"message": "寫入權限不足"}])
        self.assertEqual(len(notified), 1)
        message, kwargs = notified[0]
        self.assertIn("寫入權限不足", message)
        self.assertEqual(kwargs["type"], "warning")
        self.assertTrue(kwargs["close_button"])
        self.assertEqual(kwargs["timeout"], 0)
        self.assertEqual(len(session.logs), 1)
        self.assertEqual(session.logs[0][0], "warn")


if __name__ == "__main__":
    unittest.main()
