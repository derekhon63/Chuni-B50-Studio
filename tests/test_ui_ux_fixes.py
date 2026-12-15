"""本輪 UI/UX 修復的回歸測試（精簡版；不啟動 NiceGUI、不碰真實存檔）。"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import shutil
import sys
import unittest
import uuid
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import clip_edit_ops, settings_ops  # noqa: E402
from core.contracts import NotReady  # noqa: E402
from ui_nicegui import api_edit, widgets  # noqa: E402
from ui_nicegui.pages import prepare_sources  # noqa: E402


class _Session:
    language = "zh-CN"
    root = APP_ROOT
    username = ""
    save_id = ""
    activity = ""

    def paths(self):
        return {"video_config": "video_configs.json"}

    def log(self, *_args, **_kwargs) -> None:
        return None


class PrepareSourceArgsTest(unittest.TestCase):
    """三個換源入口的參數數量都必須與 core 簽名一致。"""

    def test_apply_source_passes_three_args(self):
        calls = {}

        async def fake_run(_session, _label, fn, *args, **_kwargs):
            inspect.signature(fn).bind(*args)
            calls["args"] = args
            return {"ok": False, "result": None, "error": "stop"}

        with mock.patch.object(prepare_sources.widgets, "run_task", fake_run):
            asyncio.run(prepare_sources._apply_source(
                _Session(), {}, {"clip_id": "A"}, "label",
                settings_ops.set_video_source, {"id": "1"}, None))
        self.assertEqual(calls["args"], ({"video_config": "video_configs.json"}, "A",
                                         {"id": "1"}))

    def test_local_adapters_insert_main_section(self):
        paths = {"video_config": "x"}
        with mock.patch.object(prepare_sources.clip_edit_ops, "set_video_url",
                               return_value={}) as called:
            prepare_sources._set_video_url(paths, "A", "url")
        called.assert_called_once_with(paths, "main", "A", "url")
        with mock.patch.object(prepare_sources.clip_edit_ops, "set_video_file",
                               return_value={}) as called:
            prepare_sources._set_video_file(paths, "A", "path")
        called.assert_called_once_with(paths, "main", "A", "path")


class OverlayRevTest(unittest.TestCase):
    """`update_overlay` 寫入成功後，EditSession.overlay_rev 必須遞增。"""

    def setUp(self) -> None:
        self.root = os.path.join(APP_ROOT, "_tmp",
                                 f"test_ui_ux_fixes_{uuid.uuid4().hex}")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        save_dir = os.path.join(self.root, "tester", "20260101_120000")
        os.makedirs(save_dir)
        self.overlay = os.path.join(save_dir, "ov.png")
        with open(self.overlay, "wb") as handle:
            handle.write(b"\x89PNG\r\n\x1a\n")
        config = {
            "intro": [{"id": "intro_1", "duration": 5, "text": ""}],
            "main": [{
                "id": "Best_1", "clip_id": "Best_1", "song_name": "曲", "artist": "a",
                "level_index": 3, "score": 1, "main_image": "", "video": "",
                "duration": 8, "start": 0, "end": 8, "text": "",
                "overlay_images": [{"id": "ov_1", "path": self.overlay,
                                    "x": 0.5, "y": 0.5, "scale": 0.25, "opacity": 1.0}],
            }],
            "ending": [{"id": "ending_1", "duration": 5, "text": ""}],
        }
        with open(os.path.join(save_dir, "video_configs.json"), "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False)
        self.session = api_edit.EditSession(root=self.root)
        self.assertEqual(self.session.select_save("tester", "20260101_120000"), True)

    def _move(self, **patch):
        event = {"type": "update_overlay", "section": "main", "clip_id": "Best_1",
                 "overlay_id": "ov_1"}
        event.update(patch)
        return api_edit._update_overlay(self.session, event)

    def test_rev_starts_at_zero_and_increments_only_on_success(self):
        self.assertEqual(self.session.overlay_rev, 0)
        self.assertTrue(self._move(x=0.6)["ok"])
        self.assertEqual(self.session.overlay_rev, 1)
        self.assertTrue(self._move(y=0.4, scale=0.5)["ok"])
        self.assertEqual(self.session.overlay_rev, 2)

    def test_failed_update_does_not_increment(self):
        with self.assertRaises(Exception):
            self._move(overlay_id="ov_missing")
        self.assertEqual(self.session.overlay_rev, 0)


class RunTaskDeadPageTest(unittest.TestCase):
    """頁面已釋放時，run_task 的例外分支不得再碰 ui。"""

    def _run(self, exc):
        async def boom(*_args, **_kwargs):
            raise exc

        with mock.patch.object(widgets, "ui_alive", return_value=False), \
                mock.patch.object(widgets.run, "io_bound", boom), \
                mock.patch.object(widgets, "notify_exception") as notify_exc, \
                mock.patch.object(widgets.ui, "notify") as notify:
            result = asyncio.run(widgets.run_task(_Session(), "task", lambda: None))
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"])
        notify_exc.assert_not_called()
        notify.assert_not_called()

    def test_not_ready_does_not_notify_dead_page(self):
        self._run(NotReady("not ready"))

    def test_unexpected_error_does_not_notify_dead_page(self):
        self._run(RuntimeError("boom"))


class StaticContractTest(unittest.TestCase):
    def _read(self, *parts):
        with open(os.path.join(APP_ROOT, *parts), "r", encoding="utf-8") as handle:
            return handle.read()

    def test_app_configures_utf8_stdio_without_reconfigure_requirement(self):
        source = self._read("app.py")
        for token in ("_force_utf8_stdio", "sys.stdout", "sys.stderr",
                      'encoding="utf-8"', 'errors="replace"',
                      'getattr(stream, "reconfigure", None)'):
            self.assertIn(token, source)

    def test_player_mute_and_timeline_group_contracts(self):
        player_js = self._read("web", "components", "player.js")
        self.assertIn("id=\"pl-mute\"", self._read("ui_nicegui", "pages", "edit_player.py"))
        self.assertIn("state.muted", player_js)
        self.assertIn("video.muted", player_js)
        self.assertIn("'KeyM'", player_js)
        self.assertIn(".nle-v2-group[data-sec=", self._read("web", "components", "timeline.js"))
        self.assertIn("window.__chugenToast", self._read("ui_nicegui", "pages", "edit.py"))


if __name__ == "__main__":
    unittest.main()
