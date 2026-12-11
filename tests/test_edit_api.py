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
                if selector and not (selector.startswith("#nle-shell")
                                     or selector.startswith("body.body--dark #nle-shell")):
                    bad.append(selector)
        self.assertEqual(bad, [], "timeline.css 有未隔離的選擇器")

    def test_timeline_js_has_no_export_default(self):
        with open(JS_PATH, "r", encoding="utf-8") as f:
            js = f.read()
        self.assertNotIn("export default", js)
        self.assertIn("window.chugenTimeline", js)
        for name in ("mount", "emit", "update"):
            self.assertIn(f"{name}: {name}", js)


# ---------------------------------------------------------------- RTE 回寫（Step 2）
#
# `POST /api/edit/text` 與 `POST /api/edit/style`：富文本編輯器（web/components/rich_text.js）
# 的 change／style payload 直接打這兩條。舊的 app_ui 測試一字不動，這裡改 import
# `ui_nicegui.api_edit`（新家），暫存存檔的造法與斷言口徑沿用上面的 EditApiTestBase。

from core import settings_ops  # noqa: E402
from ui_nicegui import api_edit as ui_edit  # noqa: E402


def _make_customization() -> dict:
    """一份「已經套過模板」的樣式檔：用來驗「沒 patch 到的鍵不被洗掉」。"""
    return {
        "themes": "mmj",
        "darkness": -0.1,
        "styleConfig": {
            "content": {"font": "SOURCEHANSANSSC-BOLD.OTF", "size": 29,
                        "stroke": {"enable": False, "width": 0, "color": "#000000"}},
            "intro": {"font": "SOURCEHANSANSSC-BOLD.OTF", "size": 44,
                      "stroke": {"enable": True, "width": 2}},
        },
        "layoutConfig": {
            "content": {"AlignConfig": {"horizontal": "left", "vertical": "top"}},
            "intro": {"AlignConfig": {"horizontal": "center", "vertical": "center"}},
        },
    }


class RteApiTestBase(EditApiTestBase):
    """同一份暫存存檔，但是打 `ui_nicegui.api_edit` 的 router（新端點在新家）。"""

    def _make_client(self, session) -> TestClient:
        app = FastAPI()
        app.include_router(ui_edit.build_edit_router(session))
        return TestClient(app)

    def setUp(self) -> None:
        super().setUp()
        self.session = ui_edit.EditSession(root=self.root)
        self.session.select_save(USER, SAVE_ID)
        self.client = self._make_client(self.session)
        self.style_path = os.path.join(self.save_dir, "customization.json")

    # --- helpers ---------------------------------------------------------
    def _post_text(self, payload):
        response = self.client.post("/api/edit/text", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _post_style(self, payload):
        response = self.client.post("/api/edit/style", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _write_style(self, data: dict) -> None:
        with open(self.style_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=4)

    def _read_style(self) -> dict:
        with open(self.style_path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def _read_style_text(self) -> str:
        with open(self.style_path, "r", encoding="utf-8") as handle:
            return handle.read()

    def _client_without_save(self) -> TestClient:
        return self._make_client(ui_edit.EditSession(root=self.root))


# ---------------------------------------------------------------- POST /api/edit/text


class TextEndpointTest(RteApiTestBase):
    def test_single_segment_text_writes_disk(self):
        data = self._post_text({"section": "main", "clip_id": "Best_1", "text": "新文案"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["result"]["clip_id"], "Best_1")
        self.assertEqual(data["result"]["section"], "main")
        self.assertEqual(data["result"]["text"], "新文案")
        self.assertEqual(data["result"]["text_segments"][0]["text"], "新文案")
        disk = self._read_config()
        self.assertEqual(disk["main"][0]["text"], "新文案")
        # 只動被指定的那一段。
        self.assertEqual(disk["main"][1]["text_segments"][0]["text"], "甲")
        self.assertEqual(disk["main"][2]["text"], "第二")

    def test_multi_segment_text_touches_only_selected_segment(self):
        data = self._post_text({"section": "main", "clip_id": "New_1",
                                "text": "乙改", "seg_idx": 1})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["result"]["text_segments"][1]["text"], "乙改")
        disk = self._read_config()
        self.assertEqual(disk["main"][1]["text_segments"][0]["text"], "甲")
        self.assertEqual(disk["main"][1]["text_segments"][1]["text"], "乙改")
        # 存檔的 `text` 是「第一段摘要」，必須同步成第一段（不是被改的第二段）。
        self.assertEqual(disk["main"][1]["text"], "甲")
        self.assertEqual(disk["main"][0]["text"], "最佳")

    def test_empty_text_clears_segment(self):
        data = self._post_text({"section": "main", "clip_id": "Best_1", "text": ""})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["result"]["text"], "")
        self.assertEqual(self._read_config()["main"][0]["text"], "")
        # 多段模式的某一段也能清空，另一段不動。
        data = self._post_text({"section": "main", "clip_id": "New_1",
                                "text": "", "seg_idx": 0})
        self.assertTrue(data["ok"], data)
        disk = self._read_config()
        self.assertEqual(disk["main"][1]["text_segments"][0]["text"], "")
        self.assertEqual(disk["main"][1]["text_segments"][1]["text"], "乙")
        self.assertEqual(disk["main"][1]["text"], "")

    def test_intro_and_ending_text_writes_disk(self):
        data = self._post_text({"section": "intro", "clip_id": "intro_1", "text": "新片頭"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(self._read_config()["intro"][0]["text"], "新片頭")
        data = self._post_text({"section": "ending", "clip_id": "ending_1", "text": "新片尾"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(self._read_config()["ending"][0]["text"], "新片尾")

    def test_empty_or_unknown_clip_id_is_rejected(self):
        before = self._read_config()
        for payload in ({"clip_id": "", "text": "x"}, {"clip_id": "   ", "text": "x"},
                        {"text": "x"}, {"clip_id": 123, "text": "x"}):
            with self.subTest(payload=payload):
                data = self._post_text(payload)
                self.assertFalse(data["ok"])
                self.assertIn("片段", data["message"])
        data = self._post_text({"clip_id": "NoSuch", "text": "x"})
        self.assertFalse(data["ok"])
        self.assertIn("找不到", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_seg_idx_out_of_range_is_rejected(self):
        before = self._read_config()
        # New_1 只有 2 段；Best_1 是單段模式（只接受 0）。
        for clip_id, seg_idx in (("New_1", 2), ("New_1", 9), ("New_1", -1), ("Best_1", 1)):
            with self.subTest(clip_id=clip_id, seg_idx=seg_idx):
                data = self._post_text({"section": "main", "clip_id": clip_id,
                                        "text": "x", "seg_idx": seg_idx})
                self.assertFalse(data["ok"])
                self.assertIn("分段索引", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_non_string_text_is_rejected(self):
        before = self._read_config()
        for value in (123, None, ["a"], True, {"t": "x"}):
            with self.subTest(value=value):
                data = self._post_text({"clip_id": "Best_1", "text": value})
                self.assertFalse(data["ok"])
                self.assertIn("文字", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_non_int_seg_idx_is_rejected(self):
        before = self._read_config()
        for value in ("1", 1.5, True, None, ["1"]):
            with self.subTest(value=value):
                data = self._post_text({"clip_id": "New_1", "text": "x", "seg_idx": value})
                self.assertFalse(data["ok"])
                self.assertIn("分段索引", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_invalid_section_is_rejected(self):
        before = self._read_config()
        data = self._post_text({"section": "bogus", "clip_id": "Best_1", "text": "x"})
        self.assertFalse(data["ok"])
        self.assertIn("main", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_without_save_returns_ok_false(self):
        client = self._client_without_save()
        response = client.post("/api/edit/text",
                               json={"clip_id": "Best_1", "text": "x"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["ok"])
        self.assertIn("存檔", data["message"])


# ---------------------------------------------------------------- POST /api/edit/style


class StyleEndpointTest(RteApiTestBase):
    def _font(self) -> str:
        fonts = settings_ops.available_fonts()
        self.assertTrue(fonts, "assets/fonts 下沒有字體檔，字體類斷言無法進行")
        return fonts[0]

    def test_font_name_and_size_write_disk_and_keep_other_keys(self):
        self._write_style(_make_customization())
        font = self._font()
        data = self._post_style({"section": "main", "font_name": font, "font_size": 32})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["ignored"], [])
        self.assertEqual(data["result"]["styleConfig"]["content"]["size"], 32)

        stored = self._read_style()
        content = stored["styleConfig"]["content"]
        self.assertEqual(content["size"], 32)
        self.assertEqual(content["font"], font)
        # 沒 patch 到的樣式鍵一個都不能被洗掉。
        self.assertEqual(content["stroke"]["enable"], False)
        self.assertEqual(content["stroke"]["width"], 0)
        self.assertEqual(content["stroke"]["color"], "#000000")
        self.assertEqual(stored["layoutConfig"]["content"]["AlignConfig"],
                         {"horizontal": "left", "vertical": "top"})
        self.assertEqual(stored["styleConfig"]["intro"]["size"], 44)
        self.assertEqual(stored["darkness"], -0.1)
        # 寫入會把 themes 標成 custom_（解鎖自訂樣式）。
        self.assertEqual(stored["themes"], "custom_mmj")

    def test_section_defaults_to_main(self):
        self._write_style(_make_customization())
        data = self._post_style({"font_size": 31})
        self.assertTrue(data["ok"], data)
        self.assertEqual(self._read_style()["styleConfig"]["content"]["size"], 31)
        self.assertEqual(self._read_style()["styleConfig"]["intro"]["size"], 44)

    def test_intro_section_writes_intro_key(self):
        self._write_style(_make_customization())
        data = self._post_style({"section": "intro", "font_size": 50,
                                 "horizontal_align": "right"})
        self.assertTrue(data["ok"], data)
        stored = self._read_style()
        self.assertEqual(stored["styleConfig"]["intro"]["size"], 50)
        self.assertEqual(stored["layoutConfig"]["intro"]["AlignConfig"]["horizontal"], "right")
        # content 段不動。
        self.assertEqual(stored["styleConfig"]["content"]["size"], 29)
        self.assertEqual(stored["layoutConfig"]["content"]["AlignConfig"]["horizontal"], "left")

    def test_unsupported_keys_are_reported_and_not_written(self):
        self._write_style(_make_customization())
        data = self._post_style({"font_size": 33, "color": "#ff0000", "line_spacing": 8})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["ignored"], ["color", "line_spacing"])
        stored = self._read_style()
        self.assertEqual(stored["styleConfig"]["content"]["size"], 33)
        text = self._read_style_text().lower()
        self.assertNotIn("#ff0000", text)
        self.assertNotIn("line_spacing", text)
        self.assertNotIn("linespacing", text)
        # 原本就在的 stroke.color 不能被這次寫入動到（也不能被當成「新顏色」）。
        self.assertEqual(stored["styleConfig"]["content"]["stroke"]["color"], "#000000")

    def test_single_unsupported_key_is_rejected(self):
        self._write_style(_make_customization())
        before = self._read_style_text()
        data = self._post_style({"color": "#00ff00"})
        self.assertFalse(data["ok"])
        self.assertIn("樣式", data["message"])
        self.assertEqual(self._read_style_text(), before)

    def test_unknown_extra_keys_are_ignored_not_fatal(self):
        # 前端若整包 payload 一起送（含 type／nonce），支援的鍵照寫，其餘列進 ignored。
        self._write_style(_make_customization())
        data = self._post_style({"font_size": 30, "type": "style", "nonce": "abc"})
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["ignored"], ["nonce", "type"])
        self.assertEqual(self._read_style()["styleConfig"]["content"]["size"], 30)

    def test_out_of_range_font_size_is_rejected_by_core(self):
        self._write_style(_make_customization())
        before = self._read_style_text()
        for patch in ({"font_size": 999}, {"font_size": 1}, {"stroke_width": 99}):
            with self.subTest(patch=patch):
                data = self._post_style(patch)
                self.assertFalse(data["ok"])
                self.assertTrue(data["message"])
                self.assertEqual(self._read_style_text(), before)

    def test_invalid_style_values_report_core_message(self):
        self._write_style(_make_customization())
        before = self._read_style_text()
        cases = ({"font_size": "abc"}, {"stroke_enable": "yes"},
                 {"horizontal_align": "middle"}, {"font_name": "nonexistent.ttf"})
        for patch in cases:
            with self.subTest(patch=patch):
                data = self._post_style(patch)
                self.assertFalse(data["ok"])
                self.assertTrue(data["message"])
            self.assertEqual(self._read_style_text(), before)

    def test_without_customization_file_returns_human_message(self):
        self.assertFalse(os.path.exists(self.style_path))
        data = self._post_style({"font_size": 30})
        self.assertFalse(data["ok"])
        self.assertIn("樣式檔", data["message"])
        # 不自己補一份預設檔。
        self.assertFalse(os.path.exists(self.style_path))

    def test_without_save_returns_ok_false(self):
        client = self._client_without_save()
        response = client.post("/api/edit/style", json={"font_size": 30})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["ok"])
        self.assertIn("存檔", data["message"])

    def test_empty_body_is_rejected(self):
        self._write_style(_make_customization())
        before = self._read_style_text()
        for payload in ({}, {"section": "main"}):
            with self.subTest(payload=payload):
                data = self._post_style(payload)
                self.assertFalse(data["ok"])
                self.assertIn("樣式", data["message"])
        self.assertEqual(self._read_style_text(), before)


class RteBodyShapeTest(RteApiTestBase):
    """body 不是 JSON 物件：兩條新端點都回 HTTP 200 + ok=false（不是 4xx／422）。"""

    def test_non_object_body_is_rejected(self):
        before = self._read_config()
        for path in ("/api/edit/text", "/api/edit/style"):
            for payload in (["not", "an", "object"], "text", 42, None):
                with self.subTest(path=path, payload=payload):
                    response = self.client.post(path, json=payload)
                    self.assertEqual(response.status_code, 200, response.text)
                    data = response.json()
                    self.assertFalse(data["ok"])
                    self.assertTrue(data["message"])
        self.assertEqual(self._read_config(), before)


# ---------------------------------------------------------------- 播放器事件（Step 1）
#
# 舊播放器（`utils/NlePlayerComponent.py` 的 `_PLAYER_JS`）五種 action：update_overlay／
# select_overlay／sync_clip／set_trim／select_step。這裡只測 v2 端點的新契約：
# `update_overlay` 的 body 用 `clip_id` + `overlay_id`（不是舊的 `id`），數值欄位可只給部分；
# `select_overlay`／`select_step` 沒有 core 入口，必須明確回 `todo=true` 而不是靜默成功。


def _overlay(overlay_id: str, path: str, x: float, y: float,
             scale: float, opacity: float) -> dict:
    return {"id": overlay_id, "path": path, "x": x, "y": y,
            "scale": scale, "opacity": opacity}


def _make_overlay_config(overlay_a: str, overlay_b: str) -> dict:
    """Best_1 放兩張貼圖、New_2 放一張：用來驗「只動目標、其他不動」。"""
    config = _make_config()
    config["main"][0]["overlay_images"] = [
        _overlay("ov_aaaa1111", overlay_a, 0.5, 0.5, 0.3, 0.7),
        _overlay("ov_bbbb2222", overlay_b, 0.2, 0.8, 0.25, 1.0),
    ]
    config["main"][2]["overlay_images"] = [
        _overlay("ov_cccc3333", overlay_a, 0.1, 0.1, 0.2, 1.0),
    ]
    return config


class OverlayEventTest(RteApiTestBase):
    """`update_overlay`：讀 detail 補完整六鍵 → core upsert 落盤。"""

    def setUp(self) -> None:
        super().setUp()
        # 貼圖檔要真的存在：core 的 `_normalize_overlay` 會 resolve path 並檢查 isfile。
        self.overlay_a = os.path.join(self.save_dir, "ov_a.png")
        self.overlay_b = os.path.join(self.save_dir, "ov_b.png")
        for path in (self.overlay_a, self.overlay_b):
            with open(path, "wb") as handle:
                handle.write(b"\x89PNG\r\n\x1a\n")
        self._write_config(_make_overlay_config(self.overlay_a, self.overlay_b))
        self.before = self._read_config()

    def _overlays(self, section: str = "main", idx: int = 0) -> list:
        return self._read_config()[section][idx]["overlay_images"]

    def _post_overlay(self, **patch):
        event = {"type": "update_overlay", "section": "main", "clip_id": "Best_1"}
        event.update(patch)
        return self._post(event)

    def test_update_overlay_x_y_scale_persists_and_keeps_rest(self):
        data = self._post_overlay(overlay_id="ov_aaaa1111", x=0.11, y=0.22, scale=0.44)
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["result"]["clip_id"], "Best_1")
        self.assertEqual(data["result"]["overlay_id"], "ov_aaaa1111")
        self.assertEqual([ov["id"] for ov in data["result"]["overlay_images"]],
                         ["ov_aaaa1111", "ov_bbbb2222"])

        changed = self._overlays()[0]
        self.assertAlmostEqual(changed["x"], 0.11)
        self.assertAlmostEqual(changed["y"], 0.22)
        self.assertAlmostEqual(changed["scale"], 0.44)
        # 沒給的欄位保留原值，path 用存檔裡的原值（不是 body 的）。
        self.assertAlmostEqual(changed["opacity"], 0.7)
        self.assertEqual(changed["path"], self.overlay_a)
        self.assertEqual(changed["id"], "ov_aaaa1111")
        # 其他貼圖、其他片段一個都不能動。
        self.assertEqual(self._overlays()[1], self.before["main"][0]["overlay_images"][1])
        self.assertEqual(self._read_config()["main"][2], self.before["main"][2])

    def test_update_overlay_single_field_keeps_other_fields(self):
        data = self._post_overlay(overlay_id="ov_aaaa1111", x=0.9)
        self.assertTrue(data["ok"], data)
        changed = self._overlays()[0]
        self.assertAlmostEqual(changed["x"], 0.9)
        self.assertAlmostEqual(changed["y"], 0.5)
        self.assertAlmostEqual(changed["scale"], 0.3)
        self.assertAlmostEqual(changed["opacity"], 0.7)
        self.assertEqual(changed["path"], self.overlay_a)

    def test_unknown_overlay_id_keeps_file(self):
        data = self._post_overlay(overlay_id="ov_does_not_exist", x=0.3)
        self.assertFalse(data["ok"])
        self.assertIn("找不到貼圖", data["message"])
        self.assertEqual(self._read_config(), self.before)

    def test_missing_ids_are_rejected_without_touching_file(self):
        cases = (
            ({"overlay_id": "ov_aaaa1111", "x": 0.3}, "clip_id"),
            ({"clip_id": "Best_1", "x": 0.3}, "overlay_id"),
            ({"clip_id": "   ", "overlay_id": "ov_aaaa1111", "x": 0.3}, "clip_id"),
            ({"overlay_id": "   ", "clip_id": "Best_1", "x": 0.3}, "overlay_id"),
        )
        for patch, keyword in cases:
            event = {"type": "update_overlay", "section": "main"}
            event.update(patch)
            with self.subTest(patch=patch):
                data = self._post(event)
                self.assertFalse(data["ok"])
                self.assertIn(keyword, data["message"])
        self.assertEqual(self._read_config(), self.before)

    def test_invalid_numbers_are_rejected_without_touching_file(self):
        bad_values = ("0.5", True, ["0.5"], {"v": 1})
        for key in ("x", "y", "scale", "opacity"):
            for value in bad_values:
                with self.subTest(key=key, value=value):
                    data = self._post_overlay(overlay_id="ov_aaaa1111",
                                              **{key: value})
                    self.assertFalse(data["ok"])
                    self.assertIn(key, data["message"])
        self.assertEqual(self._read_config(), self.before)

    def test_non_finite_numbers_are_rejected_without_touching_file(self):
        # httpx 的 json= 會用 allow_nan=False 擋掉 NaN／inf，所以直接送原始 JSON 文字：
        # 伺服器端 json.loads 收得下 NaN／Infinity，這裡驗 api_edit 自己把它擋成人話。
        for key in ("x", "y", "scale", "opacity"):
            for literal in ("NaN", "Infinity", "-Infinity"):
                with self.subTest(key=key, literal=literal):
                    body = ('{"type":"update_overlay","section":"main",'
                            '"clip_id":"Best_1","overlay_id":"ov_aaaa1111",'
                            f'"{key}":{literal}}}')
                    response = self.client.post(
                        "/api/edit/event", content=body,
                        headers={"Content-Type": "application/json"})
                    self.assertEqual(response.status_code, 200, response.text)
                    data = response.json()
                    self.assertFalse(data["ok"])
                    self.assertIn(key, data["message"])
        self.assertEqual(self._read_config(), self.before)

    def test_no_numeric_field_is_rejected(self):
        data = self._post_overlay(overlay_id="ov_aaaa1111")
        self.assertFalse(data["ok"])
        self.assertIn("至少", data["message"])
        self.assertEqual(self._read_config(), self.before)

    def test_unknown_clip_id_keeps_file(self):
        data = self._post_overlay(clip_id="NoSuch", overlay_id="ov_aaaa1111", x=0.3)
        self.assertFalse(data["ok"])
        self.assertTrue(data["message"])
        self.assertEqual(self._read_config(), self.before)

    def test_without_save_returns_ok_false(self):
        client = self._client_without_save()
        response = client.post("/api/edit/event", json={
            "type": "update_overlay", "section": "main", "clip_id": "Best_1",
            "overlay_id": "ov_aaaa1111", "x": 0.3,
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["ok"])
        self.assertIn("存檔", data["message"])


class PlayerTodoEventTest(RteApiTestBase):
    """`select_overlay`／`select_step`：core 沒有入口 → ok=false + todo=true，且不寫檔。"""

    def test_select_overlay_reports_todo(self):
        before = self._read_config()
        data = self._post({"type": "select_overlay", "id": "ov_aaaa1111"})
        self.assertFalse(data["ok"])
        self.assertTrue(data.get("todo"))
        self.assertIn("入口", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_select_step_reports_todo(self):
        before = self._read_config()
        for delta in (-1, 1):
            with self.subTest(delta=delta):
                data = self._post({"type": "select_step", "delta": delta})
                self.assertFalse(data["ok"])
                self.assertTrue(data.get("todo"))
                self.assertIn("入口", data["message"])
        self.assertEqual(self._read_config(), before)

    def test_unknown_event_still_goes_to_core(self):
        data = self._post({"type": "bogus_event"})
        self.assertFalse(data["ok"])
        self.assertFalse(data.get("todo", False))
        self.assertIn("未知事件", data["message"])


if __name__ == "__main__":
    unittest.main()
