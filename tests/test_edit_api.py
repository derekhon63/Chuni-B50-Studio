"""`/api/edit/*` 事件端點測試（標準庫 unittest + FastAPI TestClient，不必啟動 NiceGUI）。

原則：
- 全部在 `tempfile` 裡造 `b30_datas/<user>/<saveid>/video_configs.json`，透過
  `EditSession(root=暫存目錄)` 注入，不碰真實存檔，也不改 `core.paths.DATA_ROOT`。
- 覆蓋整條鏈路：GET state → POST 事件 → `video_configs.json` 真的變 → 回應 payload 跟著變。
- 失敗類事件（未知 type／索引超界／沒選存檔）只驗 `ok=false` 與原檔不動。

跑法（在應用根，用專案自己的 .venv）：
    $env:PYTHONIOENCODING='utf-8'
    .venv\\Scripts\\python.exe -m unittest discover -s tests -p "test_edit_api.py" -v
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app_ui.edit_api import EditSession, build_edit_router  # noqa: E402

USER = "tester"
SAVE_ID = "20260101_120000"

INTRO_PATH = os.path.join(APP_ROOT, "web", "components", "timeline.html")
CSS_PATH = os.path.join(APP_ROOT, "web", "components", "timeline.css")
JS_PATH = os.path.join(APP_ROOT, "web", "components", "timeline.js")


# ---------------------------------------------------------------- 測試資料


def _oped_page(section: str, duration: int, text: str = "") -> dict:
    return {
        "id": f"{section}_1",
        "duration": duration,
        "text": text,
        "bg_page": False,
        "no_overlay": False,
        "no_sound": False,
    }


def _main_clip(clip_id: str, start: int, duration: int, text: str = "", text_segments=None) -> dict:
    clip = {
        "id": clip_id,
        "clip_id": clip_id,
        "song_name": f"曲 {clip_id}",
        "artist": "曲師",
        "level_index": 3,
        "score": 1009000,
        "main_image": "",
        "video": "",
        "duration": duration,
        "start": start,
        "end": start + duration,
        "text": text,
    }
    if text_segments is not None:
        clip["text_segments"] = text_segments
    return clip


def _make_config() -> dict:
    """intro 1 頁、main 3 段（刻意不是 N→B 順序，才驗得到 sort）、ending 1 頁。"""
    return {
        "intro": [_oped_page("intro", 5, "片頭")],
        "main": [
            _main_clip("Best_1", 2, 8, "最佳"),
            _main_clip(
                "New_1",
                3,
                12,
                "第一",
                text_segments=[
                    {"start": 0, "end": 5, "text": "甲"},
                    {"start": 5, "end": 12, "text": "乙"},
                ],
            ),
            _main_clip("New_2", 0, 10, "第二"),
        ],
        "ending": [_oped_page("ending", 7, "片尾")],
    }


def _main_clip_ids(config: dict) -> list:
    return [str(c.get("clip_id") or "") for c in config.get("main") or []]


class EditApiTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.save_dir = os.path.join(self.root, USER, SAVE_ID)
        os.makedirs(self.save_dir)
        self.config_path = os.path.join(self.save_dir, "video_configs.json")
        self._write_config(_make_config())
        self.session = EditSession(root=self.root)
        self.session.select_save(USER, SAVE_ID)
        self.client = self._make_client(self.session)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # --- helpers ---------------------------------------------------------
    def _make_client(self, session: EditSession) -> TestClient:
        app = FastAPI()
        app.include_router(build_edit_router(session))
        return TestClient(app)

    def _write_config(self, config: dict) -> None:
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=4)

    def _read_config(self) -> dict:
        with open(self.config_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _get_state(self) -> dict:
        response = self.client.get("/api/edit/state")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _post(self, event: dict):
        response = self.client.post("/api/edit/event", json=event)
        # 事件端點一律 HTTP 200：ok=false 走 body，不走 4xx。
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()


# ---------------------------------------------------------------- GET state


class StateTest(EditApiTestBase):
    def test_get_state_returns_payload(self):
        data = self._get_state()
        self.assertTrue(data["ok"], data)
        payload = data["payload"]
        self.assertEqual(len(payload["intro"]), 1)
        self.assertEqual(len(payload["main"]), 3)
        self.assertEqual(len(payload["ending"]), 1)
        self.assertEqual(payload["sel_section"], "main")
        self.assertEqual(payload["sel_idx"], 0)
        self.assertEqual(payload["sel_text_seg_idx"], 0)
        self.assertIn("ts", payload)
        # 文字分段也照舊版序列化進 payload。
        self.assertEqual(payload["main"][1]["text_segments"][1]["text_preview"], "乙")

    def test_get_state_without_save_is_not_ready(self):
        client = self._make_client(EditSession(root=self.root))
        response = client.get("/api/edit/state")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["ok"])
        self.assertFalse(data["ready"])
        self.assertTrue(data["message"])


# ---------------------------------------------------------------- 選取事件


class SelectionTest(EditApiTestBase):
    def test_select_event_changes_selection(self):
        data = self._post({"type": "select", "section": "intro", "idx": 0})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["payload"]["sel_section"], "intro")
        self.assertEqual(data["payload"]["sel_idx"], 0)

        data = self._post({"type": "select", "section": "main", "idx": 2})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["payload"]["sel_section"], "main")
        self.assertEqual(data["payload"]["sel_idx"], 2)
        # 選取只改 UI 狀態，不應該寫檔。
        self.assertEqual(self._read_config(), _make_config())
        # GET state 要看到同一個選取。
        self.assertEqual(self._get_state()["payload"]["sel_idx"], 2)

    def test_select_text_seg_event(self):
        self._post({"type": "select", "section": "main", "idx": 1})
        data = self._post(
            {"type": "select_text_seg", "section": "main", "idx": 1, "seg_idx": 1}
        )
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["payload"]["sel_text_seg_idx"], 1)
        self.assertEqual(data["payload"]["sel_idx"], 1)


# ---------------------------------------------------------------- 變更事件


class MutationTest(EditApiTestBase):
    def test_resize_persists_and_payload_updates(self):
        data = self._post({"type": "resize", "section": "main", "idx": 0, "duration": 20})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["payload"]["main"][0]["duration"], 20)
        disk = self._read_config()
        self.assertEqual(disk["main"][0]["duration"], 20)
        self.assertEqual(disk["main"][0]["end"], disk["main"][0]["start"] + 20)

        # 片頭頁只有 duration 欄位，也要能改。
        data = self._post({"type": "resize", "section": "intro", "idx": 0, "duration": 9})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["payload"]["intro"][0]["duration"], 9)
        self.assertEqual(self._read_config()["intro"][0]["duration"], 9)

    def test_move_left_accepts_explicit_target(self):
        # timeline.js 只送 {type}，但端點也接受事件自帶 section/idx，方便離線腳本。
        data = self._post({"type": "move_left", "section": "main", "idx": 2})
        self.assertTrue(data["ok"], data)
        self.assertEqual(_main_clip_ids(self._read_config()), ["Best_1", "New_2", "New_1"])

    def test_move_left_and_right_change_order(self):
        self._post({"type": "select", "section": "main", "idx": 1})  # New_1
        expected_after_left = ["New_1", "Best_1", "New_2"]
        data = self._post({"type": "move_left"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(_main_clip_ids(self._read_config()), expected_after_left)
        self.assertEqual(data["payload"]["sel_idx"], 0)

        data = self._post({"type": "move_right"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(_main_clip_ids(self._read_config()), ["Best_1", "New_1", "New_2"])
        self.assertEqual(data["payload"]["sel_idx"], 1)

    def test_delete_removes_clip(self):
        self._post({"type": "select", "section": "main", "idx": 0})
        data = self._post({"type": "delete"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(len(data["payload"]["main"]), 2)
        self.assertEqual(_main_clip_ids(self._read_config()), ["New_1", "New_2"])

    def test_add_intro_adds_page(self):
        data = self._post({"type": "add_intro"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(len(data["payload"]["intro"]), 2)
        self.assertEqual(len(self._read_config()["intro"]), 2)
        self.assertEqual(data["payload"]["sel_section"], "intro")
        self.assertEqual(data["payload"]["sel_idx"], 1)

    def test_add_ending_adds_page(self):
        data = self._post({"type": "add_ending"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(len(self._read_config()["ending"]), 2)

    def test_sort_countdown_reorders_main(self):
        data = self._post({"type": "sort_countdown"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(_main_clip_ids(self._read_config()), ["New_2", "New_1", "Best_1"])
        labels = [it["label"] for it in data["payload"]["main"]]
        self.assertEqual(labels, ["曲 New_2", "曲 New_1", "曲 Best_1"])

    def test_split_clip_increases_segment_count(self):
        self._post({"type": "select", "section": "main", "idx": 0})  # Best_1, 8s
        data = self._post({"type": "split_clip", "offset_sec": 3})
        self.assertTrue(data["ok"], data)
        self.assertEqual(len(data["payload"]["main"]), 4)
        disk = self._read_config()
        self.assertEqual(len(disk["main"]), 4)
        self.assertEqual(disk["main"][0]["duration"], 3)
        self.assertEqual(disk["main"][1]["duration"], 5)
        self.assertTrue(disk["main"][1]["clip_id"].startswith("Best_1_p"))
        # 剪開後選取後半段。
        self.assertEqual(data["payload"]["sel_idx"], 1)


# ---------------------------------------------------------------- set_trim（播放器設點）


class SetTrimTest(EditApiTestBase):
    """`set_trim` 只動 main 的 start/end，整數秒寫回，且不重設文字分段選取。"""

    def _main(self, idx: int) -> dict:
        return self._read_config()["main"][idx]

    def test_set_in_normal(self):
        data = self._post({"type": "set_trim", "which": "in", "time": 4.4,
                           "section": "main", "idx": 2})  # New_2: 0–10
        self.assertTrue(data["ok"], data)
        clip = self._main(2)
        self.assertEqual((clip["start"], clip["end"], clip["duration"]), (4, 10, 6))
        self.assertEqual(data["payload"]["main"][2]["duration"], 6)
        self.assertEqual(data["payload"]["sel_section"], "main")
        self.assertEqual(data["payload"]["sel_idx"], 2)

    def test_set_out_normal(self):
        data = self._post({"type": "set_trim", "which": "out", "time": 9.6,
                           "section": "main", "idx": 1})  # New_1: 3–15
        self.assertTrue(data["ok"], data)
        clip = self._main(1)
        self.assertEqual((clip["start"], clip["end"], clip["duration"]), (3, 10, 7))

    def test_in_past_out_pushes_out_one_second(self):
        data = self._post({"type": "set_trim", "which": "in", "time": 25,
                           "section": "main", "idx": 2})  # New_2: 0–10
        self.assertTrue(data["ok"], data)
        clip = self._main(2)
        self.assertEqual((clip["start"], clip["end"], clip["duration"]), (25, 26, 1))

    def test_out_before_in_pulls_in_back(self):
        data = self._post({"type": "set_trim", "which": "out", "time": 2,
                           "section": "main", "idx": 1})  # New_1: 3–15
        self.assertTrue(data["ok"], data)
        clip = self._main(1)
        self.assertEqual((clip["start"], clip["end"], clip["duration"]), (1, 2, 1))

    def test_video_duration_caps_in_point(self):
        # Best_1: 2–10；time 夾到 20 → 入點 20 推過出點 → 出點 21 超過片長 → 退成 19–20。
        data = self._post({"type": "set_trim", "which": "in", "time": 99,
                           "video_duration": 20, "section": "main", "idx": 0})
        self.assertTrue(data["ok"], data)
        clip = self._main(0)
        self.assertEqual((clip["start"], clip["end"], clip["duration"]), (19, 20, 1))

    def test_video_duration_caps_out_point(self):
        data = self._post({"type": "set_trim", "which": "out", "time": 99,
                           "video_duration": 6.4, "section": "main", "idx": 0})
        self.assertTrue(data["ok"], data)
        clip = self._main(0)
        self.assertEqual((clip["start"], clip["end"], clip["duration"]), (2, 6, 4))

    def test_out_at_video_end_rounds_down(self):
        # Best_1: 2–10；time 夾到 119.699，四捨五入會變 120，必須收在 floor(119.699)=119。
        data = self._post({"type": "set_trim", "which": "out", "time": 200,
                           "video_duration": 119.699, "section": "main", "idx": 0})
        self.assertTrue(data["ok"], data)
        clip = self._main(0)
        self.assertEqual((clip["start"], clip["end"], clip["duration"]), (2, 119, 117))
        self.assertEqual(data["payload"]["main"][0]["duration"], 117)

    def test_invalid_video_duration_is_ignored(self):
        data = self._post({"type": "set_trim", "which": "in", "time": 25,
                           "video_duration": "abc", "section": "main", "idx": 2})
        self.assertTrue(data["ok"], data)
        clip = self._main(2)
        self.assertEqual((clip["start"], clip["end"]), (25, 26))

    def test_zero_time_is_accepted(self):
        data = self._post({"type": "set_trim", "which": "in", "time": 0,
                           "section": "main", "idx": 1})  # New_1: 3–15
        self.assertTrue(data["ok"], data)
        clip = self._main(1)
        self.assertEqual((clip["start"], clip["end"], clip["duration"]), (0, 15, 15))

    def test_falls_back_to_current_selection(self):
        self._post({"type": "select", "section": "main", "idx": 1})
        data = self._post({"type": "set_trim", "which": "in", "time": 5})
        self.assertTrue(data["ok"], data)
        self.assertEqual(self._main(1)["start"], 5)

    def test_keeps_text_segment_selection(self):
        self._post({"type": "select", "section": "main", "idx": 1})
        self._post({"type": "select_text_seg", "section": "main", "idx": 1, "seg_idx": 1})
        data = self._post({"type": "set_trim", "which": "out", "time": 12})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["payload"]["sel_text_seg_idx"], 1)

    def test_rejects_intro_and_ending(self):
        before = self._read_config()
        for section in ("intro", "ending"):
            with self.subTest(section=section):
                data = self._post({"type": "set_trim", "which": "in", "time": 3,
                                   "section": section, "idx": 0})
                self.assertFalse(data["ok"])
                self.assertIn("不能設出入點", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_rejects_bad_which_and_time(self):
        before = self._read_config()
        cases = (
            ({"which": "middle", "time": 3}, "which"),
            ({"which": "in"}, "time"),
            ({"which": "in", "time": "abc"}, "time"),
            ({"which": "in", "time": -1}, "time"),
            ({"which": "in", "time": True}, "time"),
        )
        for patch, keyword in cases:
            event = {"type": "set_trim", "section": "main", "idx": 0}
            event.update(patch)
            with self.subTest(patch=patch):
                data = self._post(event)
                self.assertFalse(data["ok"])
                self.assertIn(keyword, data["message"])
        self.assertEqual(self._read_config(), before)

    def test_rejects_out_of_range_index(self):
        before = self._read_config()
        data = self._post({"type": "set_trim", "which": "in", "time": 3,
                           "section": "main", "idx": 99})
        self.assertFalse(data["ok"])
        self.assertIn("超界", data["message"])
        self.assertEqual(self._read_config(), before)


class EventRosterTest(unittest.TestCase):
    def test_all_eleven_original_events_plus_set_trim(self):
        """事件表只新增 set_trim；既有的 9 種變更事件與 2 種選取事件一個都不能掉。"""
        from core import timeline_commands

        self.assertEqual(
            set(timeline_commands.MUTATING_EVENTS),
            {"move_left", "move_right", "delete", "resize", "reorder", "add_intro",
             "add_ending", "sort_countdown", "split_clip", "set_trim"},
        )
        self.assertEqual(set(timeline_commands.SELECT_EVENTS),
                         {"select", "select_text_seg"})


# ---------------------------------------------------------------- 失敗路徑


class FailureTest(EditApiTestBase):
    def test_unknown_event_returns_ok_false_without_touching_file(self):
        before = self._read_config()
        data = self._post({"type": "bogus_event"})
        self.assertFalse(data["ok"])
        self.assertIn("未知事件", data["message"])
        self.assertIn("bogus_event", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_out_of_range_resize_keeps_original_file(self):
        before = self._read_config()
        data = self._post({"type": "resize", "section": "main", "idx": 99, "duration": 5})
        self.assertFalse(data["ok"])
        self.assertIn("超界", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_post_without_save_returns_ok_false(self):
        client = self._make_client(EditSession(root=self.root))
        response = client.post("/api/edit/event", json={"type": "move_left"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["ok"])
        self.assertTrue(data["message"])

    def test_empty_body_returns_ok_false(self):
        response = self.client.post("/api/edit/event", json={})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["ok"])

    def test_dispatch_failure_restores_selection(self):
        # 索引超界失敗後，session 的選取要回到失敗前（失敗＝狀態不變）。
        self._post({"type": "select", "section": "main", "idx": 2})
        self._post({"type": "resize", "section": "main", "idx": 99, "duration": 5})
        self.assertEqual(
            (self.session.section, self.session.idx),
            ("main", 2),
        )


# ---------------------------------------------------------------- 前端資產


class WebAssetTest(unittest.TestCase):
    def test_timeline_html_matches_js_template(self):
        """JS 內的 TEMPLATE_HTML 是執行時真源，timeline.html 必須與它逐字一致。"""
        with open(INTRO_PATH, "r", encoding="utf-8") as f:
            html = f.read()
        with open(JS_PATH, "r", encoding="utf-8") as f:
            js = f.read()
        match = re.search(r"const TEMPLATE_HTML = `(.*?)`;", js, re.S)
        self.assertIsNotNone(match, "timeline.js 找不到 TEMPLATE_HTML 常數")
        self.assertEqual(match.group(1), html)

    def test_timeline_css_is_scoped_to_shell(self):
        """NiceGUI 沒有 isolate_styles：CSS 每個選擇器都必須包在 #nle-shell 之下。"""
        with open(CSS_PATH, "r", encoding="utf-8") as f:
            css = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
        bad = []
        for selector_group in re.findall(r"([^{}]+)\{", css):
            for selector in selector_group.split(","):
                selector = selector.strip()
                if selector and not selector.startswith("#nle-shell"):
                    bad.append(selector)
        self.assertEqual(bad, [], "timeline.css 有未隔離的選擇器")

    def test_timeline_js_has_no_export_default(self):
        with open(JS_PATH, "r", encoding="utf-8") as f:
            js = f.read()
        self.assertNotIn("export default", js)
        self.assertIn("window.chugenTimeline", js)
        for name in ("mount", "emit", "update"):
            self.assertIn(f"{name}: {name}", js)


if __name__ == "__main__":
    unittest.main()
