"""已插入素材管理面板（`edit_inserted_panel`）的契約測試（純函式／回呼，不啟 NiceGUI）。"""
from __future__ import annotations

import ast
import asyncio
import os
import unittest
from unittest import mock

from core import timeline_commands, timeline_ops
from ui_nicegui import i18n
from ui_nicegui.pages import edit_insert_panel, edit_inserted_panel as panel
from ui_nicegui.locales import zh_cn, zh_tw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PANEL_FILE = os.path.join(ROOT, "ui_nicegui", "pages", "edit_inserted_panel.py")
INSERT_PANEL_FILE = os.path.join(ROOT, "ui_nicegui", "pages", "edit_insert_panel.py")


class _FakeSession:
    save_id = "save-1"
    language = "zh-TW"

    def __init__(self):
        self.logs = []
        self.section = "main"
        self.idx = 0

    def paths(self):
        return {"video_config": "x/video_configs.json"}

    def log(self, text, level="info"):
        self.logs.append((level, text))


class _FakeDialog:
    def __init__(self):
        self.opened = None

    def open(self, **kwargs):
        self.opened = kwargs


class _FakeBlock:
    def __init__(self):
        self.refreshed = 0

    def refresh(self):
        self.refreshed += 1


class InsertedPanelContractTest(unittest.TestCase):
    def test_module_boundaries_and_split_line_limit(self):
        with open(PANEL_FILE, "r", encoding="utf-8") as handle:
            source = handle.read()
        self.assertLessEqual(len(source.splitlines()), 400)
        ast.parse(source)
        with open(INSERT_PANEL_FILE, "r", encoding="utf-8") as handle:
            insert_lines = len(handle.read().splitlines())
        self.assertLess(insert_lines, 300, "edit_insert_panel 應顯著低於 400 行")
        for name in ("background_status_block", "inserted_management_block",
                     "BG_POLL_SECONDS"):
            self.assertTrue(hasattr(panel, name), name)
        for name in ("background_status_block", "_watch_bg_notify", "_bg_job_view",
                     "BG_POLL_SECONDS"):
            self.assertTrue(hasattr(edit_insert_panel, name), name)

    def test_status_and_kind_labels_localized(self):
        self.assertEqual(panel._kind_label({"kind": "transition"}, "zh-TW"),
                         i18n.t("edit.inserted.kind.transition", "zh-TW"))
        self.assertIn(i18n.t("edit.inserted.status.failed", "zh-CN"),
                      panel._status_text({"status": "failed", "error_summary": "boom"},
                                         "zh-CN"))
        for key in ("edit.bg.retry", "edit.inserted.title", "edit.inserted.locate",
                    "edit.inserted.redownload", "edit.inserted.delete",
                    "edit.inserted.kind.song", "edit.inserted.status.ready"):
            self.assertIn(key, zh_cn.MESSAGES)
            self.assertIn(key, zh_tw.MESSAGES)


class RetryCallbackTest(unittest.TestCase):
    def test_bg_retry_restarts_job_and_rearms_notification(self):
        session = _FakeSession()
        state = {"insert_bg": {"save_id": "save-1", "clip_id": "Other_1",
                               "job_id": "save-1:Other_1"},
                 "insert_bg_watched": {"save-1:Other_1"},
                 "insert_bg_notified": {("save-1:Other_1", "t1", "failed", False)}}
        block = _FakeBlock()
        job = {"job_id": "save-1:Other_1", "clip_id": "Other_1",
               "status": "pending", "error": "", "log": [], "synced": False}

        async def fake_run(_session, _label, fn, *args, **_kwargs):
            self.assertIs(fn, timeline_ops.restart_inserted_clip_download)
            self.assertEqual(args, ({"video_config": "x/video_configs.json"}, "Other_1"))
            return {"ok": True, "result": job, "error": ""}

        with mock.patch.object(panel.widgets, "run_task", side_effect=fake_run), \
             mock.patch.object(panel.widgets, "notify_safe", return_value=True) as notify, \
             mock.patch.object(panel.widgets, "ui_alive", return_value=True), \
             mock.patch.object(panel.ui, "timer") as timer:
            callback = panel._bg_retry(session, state,
                                       dict(state["insert_bg"]), block)
            asyncio.run(callback())

        self.assertEqual(state["insert_bg"]["clip_id"], "Other_1")
        self.assertEqual(state["insert_bg"]["job_id"], "save-1:Other_1")
        self.assertEqual(block.refreshed, 1)
        self.assertTrue(notify.called)
        self.assertTrue(timer.called, "重新下載後要接回全域通知監聽")
        self.assertNotIn(("save-1:Other_1", "t1", "failed", False),
                         state["insert_bg_notified"])


class InsertedActionTest(unittest.TestCase):
    def test_locate_selects_clip_and_loads_player(self):
        session = _FakeSession()
        state = {"section": "main", "idx": 0, "clips": [1]}
        refreshes = []

        async def fake_refresh():
            refreshes.append(True)

        with mock.patch.object(panel.widgets, "ui_alive", return_value=True), \
             mock.patch.object(panel.ui, "run_javascript") as js:
            callback = panel._locate_handler(
                session, state, {"index": 3}, fake_refresh)
            asyncio.run(callback())

        self.assertEqual(state["idx"], 3)
        self.assertEqual(session.idx, 3)
        self.assertEqual(state["clips"], [])
        self.assertEqual(refreshes, [True])
        self.assertIn("chugenLoadPlayer", js.call_args.args[0])
        self.assertIn("3", js.call_args.args[0])

    def test_delete_confirm_uses_core_delete_and_refreshes(self):
        session = _FakeSession()
        state = {"section": "main", "idx": 2, "clips": [1, 2, 3]}
        refreshes = []
        result = {"ok": True, "result": {"index": 1, "remaining": 2}, "error": ""}

        async def fake_refresh():
            refreshes.append(True)

        async def fake_run(_session, _label, fn, *args, **_kwargs):
            self.assertIs(fn, timeline_commands.delete_clip_by_id)
            self.assertEqual(args, ({"video_config": "x/video_configs.json"}, "Other_1"))
            return result

        with mock.patch.object(panel.widgets, "run_task", side_effect=fake_run), \
             mock.patch.object(panel.widgets, "notify_safe", return_value=True), \
             mock.patch.object(panel.status, "forget") as forget, \
             mock.patch.object(panel.timeline_ops,
                               "dismiss_background_download_job") as dismiss:
            dialog = _FakeDialog()
            opener = panel._delete_handler(
                session, state, {"clip_id": "Other_1", "song_name": "加曲"},
                dialog, fake_refresh)
            opener()
            self.assertIn("Other_1", dialog.opened["title"] + dialog.opened["body"])
            outcome = asyncio.run(dialog.opened["on_confirm"]())

        self.assertTrue(outcome)
        self.assertEqual(state["idx"], 1)
        self.assertEqual(session.idx, 1)
        self.assertEqual(refreshes, [True])
        self.assertTrue(dismiss.called)
        self.assertTrue(forget.called)
        self.assertTrue(session.logs)


if __name__ == "__main__":
    unittest.main()
