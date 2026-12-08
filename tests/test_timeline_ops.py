"""core/timeline_ops.py 的離線單元測試（標準庫 unittest，不需 pytest）。

原則：
- 一律用純 dict 造小時間軸（intro 1 段、main 3 段、ending 1 段），不讀真實存檔。
- load/save 只在 tempfile 目錄造一份 video_configs.json，跑完就刪；不碰 b30_datas/。
- 被改成 P2 樁的函式只驗「丟 NotReady」與 docstring 標記，不執行任何 I/O 或網路。

跑法（在應用根，用專案自己的 .venv）：
    $env:PYTHONIOENCODING='utf-8'
    .venv\\Scripts\\python.exe -m unittest discover -s tests -p "test_timeline_ops.py" -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import timeline_ops as TLO  # noqa: E402
from core.contracts import CoreError, NotReady  # noqa: E402


# ---------------------------------------------------------------- 測試資料


def oped_page(section: str, order: int, duration: int, text: str = "") -> dict:
    """片頭/片尾的一頁（欄位形狀照 video_configs.json）。"""
    return {
        "id": f"{section}_{order}",
        "duration": duration,
        "text": text,
        "bg_page": False,
        "no_overlay": False,
        "no_sound": False,
    }


def main_clip(clip_id: str, start: int, duration: int, text: str = "") -> dict:
    """主曲目的一段（影片入出點 + 文字）。"""
    return {
        "id": clip_id,
        "clip_id": clip_id,
        "song_name": f"曲 {clip_id}",
        "artist": "曲師",
        "level_cn": 14.0,
        "level_jp": 14.1,
        "level_int": 14.2,
        "level": 14.0,
        "level_next": 14.1,
        "level_index": 3,
        "score": 1009000,
        "rating": 15.0,
        "full_combo": "fullcombo",
        "full_chain": None,
        "main_image": "",
        "full_image": None,
        "video": "",
        "duration": duration,
        "start": start,
        "end": start + duration,
        "text": text,
    }


def make_video_config() -> dict:
    """intro 5 秒 + main 10/12/8 秒 + ending 7 秒 = 總長 42 秒。"""
    return {
        "intro": [oped_page("intro", 1, 5)],
        "main": [
            main_clip("New_1", 0, 10, "第一段"),
            main_clip("New_2", 3, 12, "第二段"),
            main_clip("Best_1", 2, 8, "第三段"),
        ],
        "ending": [oped_page("ending", 1, 7)],
    }


class OpedSectionTest(unittest.TestCase):
    def test_ensure_oped_sections_fills_missing_keys(self):
        cfg = {}
        returned = TLO.ensure_oped_sections(cfg)
        self.assertIs(returned, cfg)
        self.assertEqual([p["id"] for p in cfg["intro"]], ["intro_1"])
        self.assertEqual(cfg["intro"][0]["duration"], 10)
        self.assertEqual([p["id"] for p in cfg["ending"]], ["ending_1"])
        self.assertEqual(cfg["main"], [])

    def test_ensure_oped_sections_renumbers_and_keeps_existing(self):
        cfg = {"intro": [{"id": "x", "duration": 3}, {"id": "y", "duration": 4}]}
        TLO.ensure_oped_sections(cfg)
        self.assertEqual([p["id"] for p in cfg["intro"]], ["intro_1", "intro_2"])
        self.assertEqual([p["duration"] for p in cfg["intro"]], [3, 4])
        # 不是 dict 就原樣回傳（不炸）
        self.assertEqual(TLO.ensure_oped_sections(None), None)

    def test_apply_oped_markers(self):
        item = {"text": "[静音] 片頭文字"}
        TLO.apply_oped_markers(item)
        self.assertTrue(item["no_sound"])
        self.assertFalse(item["no_overlay"])
        self.assertEqual(item["text"], "[静音] 片頭文字")  # 標記保留在原文，不上圖

        both = {"text": "[无底图,静音]", "no_sound": False, "no_overlay": False}
        TLO.apply_oped_markers(both)
        self.assertTrue(both["no_sound"])
        self.assertTrue(both["no_overlay"])

        plain = {"text": "普通文字"}
        TLO.apply_oped_markers(plain)
        self.assertNotIn("no_sound", plain)  # 沒有標記就不新增欄位
        self.assertNotIn("no_overlay", plain)

    def test_add_oped_page(self):
        cfg = make_video_config()
        new_idx = TLO.add_oped_page(cfg, "intro", duration=8, text="[静音]")
        self.assertEqual(new_idx, 1)
        self.assertEqual(len(cfg["intro"]), 2)
        self.assertEqual([p["id"] for p in cfg["intro"]], ["intro_1", "intro_2"])
        self.assertEqual(cfg["intro"][1]["duration"], 8)
        self.assertTrue(cfg["intro"][1]["no_sound"])

        inserted = TLO.add_oped_page(cfg, "intro", insert_at=0, duration=6, text="最前")
        self.assertEqual(inserted, 0)
        self.assertEqual(len(cfg["intro"]), 3)
        self.assertEqual([p["id"] for p in cfg["intro"]], ["intro_1", "intro_2", "intro_3"])
        self.assertEqual(cfg["intro"][0]["text"], "最前")
        self.assertEqual(cfg["intro"][0]["duration"], 6)

    def test_delete_oped_page(self):
        cfg = make_video_config()
        TLO.add_oped_page(cfg, "intro", duration=9, text="第二頁")
        self.assertEqual(len(cfg["intro"]), 2)
        self.assertEqual(TLO.delete_oped_page(cfg, "intro", 0), 0)
        self.assertEqual(len(cfg["intro"]), 1)
        self.assertEqual(cfg["intro"][0]["id"], "intro_1")
        # 至少保留 1 頁：最後一頁刪不掉
        self.assertEqual(TLO.delete_oped_page(cfg, "intro", 0), 0)
        self.assertEqual(len(cfg["intro"]), 1)

    def test_move_oped_page(self):
        cfg = {
            "intro": [
                oped_page("intro", 1, 5, "A"),
                oped_page("intro", 2, 5, "B"),
                oped_page("intro", 3, 5, "C"),
            ],
            "main": [],
        }
        self.assertEqual(TLO.move_oped_page(cfg, "intro", 0, 1), 1)
        self.assertEqual([p["text"] for p in cfg["intro"]], ["B", "A", "C"])
        self.assertEqual([p["id"] for p in cfg["intro"]], ["intro_1", "intro_2", "intro_3"])
        # 越界的移動不動，回原索引
        self.assertEqual(TLO.move_oped_page(cfg, "intro", 0, -1), 0)
        self.assertEqual([p["text"] for p in cfg["intro"]], ["B", "A", "C"])


class MainClipTest(unittest.TestCase):
    def test_move_main_clip(self):
        cfg = make_video_config()
        self.assertEqual(TLO.move_main_clip(cfg, 0, 1), 1)
        self.assertEqual([c["clip_id"] for c in cfg["main"]], ["New_2", "New_1", "Best_1"])
        # 越界 / 移到頭尾外面：不動，回原索引
        self.assertEqual(TLO.move_main_clip(cfg, 0, -1), 0)
        self.assertEqual(TLO.move_main_clip(cfg, 99, 1), 99)
        self.assertEqual([c["clip_id"] for c in cfg["main"]], ["New_2", "New_1", "Best_1"])

    def test_delete_main_clip(self):
        cfg = make_video_config()
        self.assertEqual(TLO.delete_main_clip(cfg, 1), 1)
        self.assertEqual([c["clip_id"] for c in cfg["main"]], ["New_1", "Best_1"])
        # 越界刪除不改變內容，回安全索引
        self.assertEqual(TLO.delete_main_clip(cfg, 99), 1)
        self.assertEqual(len(cfg["main"]), 2)

    def test_delete_last_main_clip_returns_zero(self):
        cfg = {"intro": [], "main": [main_clip("Only_1", 0, 5)], "ending": []}
        self.assertEqual(TLO.delete_main_clip(cfg, 0), 0)
        self.assertEqual(cfg["main"], [])

    def test_add_main_clip_dedupes_clip_id(self):
        cfg = make_video_config()
        new_idx = TLO.add_main_clip(cfg, main_clip("New_2", 0, 5))
        self.assertEqual(new_idx, 3)
        self.assertEqual(len(cfg["main"]), 4)
        self.assertEqual(cfg["main"][3]["clip_id"], "New_2_2")

        inserted = TLO.add_main_clip(cfg, main_clip("Other_1", 0, 5), insert_at=1)
        self.assertEqual(inserted, 1)
        self.assertEqual(cfg["main"][1]["clip_id"], "Other_1")

    def test_reorder_section_clip(self):
        cfg = make_video_config()
        self.assertEqual(TLO.reorder_section_clip(cfg, "main", 0, 2), 2)
        self.assertEqual([c["clip_id"] for c in cfg["main"]], ["New_2", "Best_1", "New_1"])
        # 片頭段重排要重編 id
        cfg["intro"] = [
            oped_page("intro", 1, 5, "A"),
            oped_page("intro", 2, 5, "B"),
            oped_page("intro", 3, 5, "C"),
        ]
        self.assertEqual(TLO.reorder_section_clip(cfg, "intro", 0, 2), 2)
        self.assertEqual([p["text"] for p in cfg["intro"]], ["B", "C", "A"])
        self.assertEqual([p["id"] for p in cfg["intro"]], ["intro_1", "intro_2", "intro_3"])

    def test_resize_section_clip_main_keeps_start_and_recomputes_end(self):
        cfg = make_video_config()
        self.assertEqual(TLO.resize_section_clip(cfg, "main", 1, 6), 6)
        self.assertEqual(cfg["main"][1]["start"], 3)
        self.assertEqual(cfg["main"][1]["duration"], 6)
        self.assertEqual(cfg["main"][1]["end"], 9)
        # main 上限 180、下限 1
        self.assertEqual(TLO.resize_section_clip(cfg, "main", 0, 999), 180)
        self.assertEqual(TLO.resize_section_clip(cfg, "main", 0, 0), 1)

    def test_resize_section_clip_oped_caps(self):
        cfg = make_video_config()
        self.assertEqual(TLO.resize_section_clip(cfg, "intro", 0, 12), 12)
        self.assertEqual(cfg["intro"][0]["duration"], 12)
        self.assertNotIn("start", cfg["intro"][0])  # 片頭段沒有 start/end
        self.assertEqual(TLO.resize_section_clip(cfg, "intro", 0, 999), 60)
        # 越界回 0，不改內容
        self.assertEqual(TLO.resize_section_clip(cfg, "ending", 5, 10), 0)
        self.assertEqual(cfg["ending"][0]["duration"], 7)


class TextSegmentTest(unittest.TestCase):
    def test_split_clip_text_segment_then_split_again(self):
        cfg = make_video_config()
        item = cfg["main"][0]  # duration 10, text 第一段
        self.assertEqual(TLO.split_clip_text_segment(cfg, "main", 0, 0), 1)
        self.assertEqual(
            item["text_segments"],
            [{"start": 0, "end": 5, "text": "第一段"}, {"start": 5, "end": 10, "text": ""}],
        )
        self.assertEqual(item["text"], "第一段")
        # 從第二段（5~10）再切：應切成 5~7 / 7~10，回傳新段索引 2
        self.assertEqual(TLO.split_clip_text_segment(cfg, "main", 0, 1), 2)
        self.assertEqual(len(item["text_segments"]), 3)
        self.assertEqual(item["text_segments"][1], {"start": 5, "end": 7, "text": ""})
        self.assertEqual(item["text_segments"][2], {"start": 7, "end": 10, "text": ""})

    def test_delete_clip_text_segment_merges_ranges(self):
        cfg = make_video_config()
        item = cfg["main"][0]
        TLO.split_clip_text_segment(cfg, "main", 0, 0)
        TLO.split_clip_text_segment(cfg, "main", 0, 1)
        self.assertEqual(len(item["text_segments"]), 3)
        # 刪中間那段：區間併回前一段，回傳前一段索引
        self.assertEqual(TLO.delete_clip_text_segment(cfg, "main", 0, 1), 0)
        self.assertEqual(
            item["text_segments"],
            [{"start": 0, "end": 7, "text": "第一段"}, {"start": 7, "end": 10, "text": ""}],
        )
        self.assertEqual(item["text"], "第一段")
        # 再刪到只剩 1 段：退回單段模式（text_segments 移除）
        self.assertEqual(TLO.delete_clip_text_segment(cfg, "main", 0, 1), 0)
        self.assertNotIn("text_segments", item)
        self.assertEqual(item["text"], "第一段")

    def test_delete_clip_text_segment_without_segments_is_noop(self):
        cfg = make_video_config()
        self.assertEqual(TLO.delete_clip_text_segment(cfg, "main", 0, 0), 0)
        self.assertNotIn("text_segments", cfg["main"][0])

    def test_split_timeline_clip_main(self):
        cfg = make_video_config()
        new_idx = TLO.split_timeline_clip(cfg, "main", 0, split_offset=4)
        self.assertEqual(new_idx, 1)
        self.assertEqual(len(cfg["main"]), 4)
        left, right = cfg["main"][0], cfg["main"][1]
        self.assertEqual((left["start"], left["duration"], left["end"]), (0, 4, 4))
        self.assertEqual(right["clip_id"], "New_1_p2")  # 拆出來的那半段帶 _p2 後綴
        self.assertEqual((right["start"], right["duration"], right["end"]), (4, 6, 10))
        self.assertIsNone(right["full_image"])
        self.assertEqual(right["text"], "")  # 沒有 text_segments 時後半段文字留空

    def test_split_timeline_clip_oped(self):
        cfg = make_video_config()
        new_idx = TLO.split_timeline_clip(cfg, "intro", 0, split_offset=2)
        self.assertEqual(new_idx, 1)
        self.assertEqual([p["id"] for p in cfg["intro"]], ["intro_1", "intro_2"])
        self.assertEqual([p["duration"] for p in cfg["intro"]], [2, 3])

    def test_split_timeline_clip_too_short(self):
        cfg = {"intro": [], "main": [main_clip("Tiny_1", 0, 1)], "ending": []}
        with self.assertRaises(ValueError):
            TLO.split_timeline_clip(cfg, "main", 0)


class SortAndSummaryTest(unittest.TestCase):
    def test_sort_main_clips_countdown(self):
        clips = [
            {"clip_id": "New_2"},
            {"clip_id": "Best_3"},
            {"clip_id": "Trans_1"},
            {"clip_id": "New_1"},
            {"clip_id": "New_1_p2"},
            {"clip_id": "Best_1"},
            {"clip_id": "New_5", "is_transition": True},
        ]
        ordered = [c["clip_id"] for c in TLO.sort_main_clips_countdown(clips)]
        # N20 -> N1 -> B30 -> B1；過渡片段按原相對順序排最後
        self.assertEqual(
            ordered,
            ["New_2", "New_1", "New_1_p2", "Best_3", "Best_1", "Trans_1", "New_5"],
        )
        self.assertEqual(len(TLO.sort_main_clips_countdown(clips)), len(clips))

    def test_calc_timeline_summary(self):
        summary = TLO.calc_timeline_summary(make_video_config())
        self.assertEqual(
            summary,
            {"intro_count": 1, "main_count": 3, "ending_count": 1, "total_seconds": 42},
        )
        empty = TLO.calc_timeline_summary({})
        self.assertEqual(empty["total_seconds"], 0)
        self.assertEqual(empty["main_count"], 0)


class SetClipRangeTest(unittest.TestCase):
    def test_only_duration_changes_duration_only(self):
        cfg = make_video_config()
        changed = TLO.set_clip_range(cfg, "main", 0, duration=6)
        self.assertIs(changed, cfg["main"][0])  # 回傳的就是改後那個 dict
        self.assertEqual(changed["duration"], 6)
        self.assertEqual(changed["start"], 0)  # 只給 duration：start/end 不動
        self.assertEqual(changed["end"], 10)

    def test_start_end_derives_duration(self):
        cfg = make_video_config()
        changed = TLO.set_clip_range(cfg, "main", 1, start=2, end=7)
        self.assertEqual((changed["start"], changed["end"], changed["duration"]), (2, 7, 5))

    def test_start_end_with_duration_uses_duration(self):
        cfg = make_video_config()
        changed = TLO.set_clip_range(cfg, "main", 1, start=2, end=7, duration=9)
        self.assertEqual((changed["start"], changed["end"], changed["duration"]), (2, 7, 9))

    def test_only_start_keeps_existing_end(self):
        cfg = make_video_config()  # main[1] 是 start=3, end=15
        changed = TLO.set_clip_range(cfg, "main", 1, start=5)
        self.assertEqual((changed["start"], changed["end"], changed["duration"]), (5, 15, 10))

    def test_opeds_only_take_duration(self):
        cfg = make_video_config()
        changed = TLO.set_clip_range(cfg, "ending", 0, duration=12, start=1, end=2)
        self.assertEqual(changed["duration"], 12)
        self.assertNotIn("start", changed)
        self.assertNotIn("end", changed)
        # 只給 start/end（沒有 duration）→ 片頭/片尾沒有這種欄位，等於沒改
        with self.assertRaises(CoreError) as ctx:
            TLO.set_clip_range(make_video_config(), "intro", 0, start=1, end=2)
        self.assertEqual(ctx.exception.code, "no_change")

    def test_index_out_of_range(self):
        for idx in (3, -1, 99):
            with self.assertRaises(CoreError) as ctx:
                TLO.set_clip_range(make_video_config(), "main", idx, duration=5)
            self.assertEqual(ctx.exception.code, "index_out_of_range")
        with self.assertRaises(CoreError) as ctx:
            TLO.set_clip_range(make_video_config(), "main", "abc", duration=5)
        self.assertEqual(ctx.exception.code, "index_out_of_range")

    def test_no_change_when_nothing_given(self):
        with self.assertRaises(CoreError) as ctx:
            TLO.set_clip_range(make_video_config(), "main", 0)
        self.assertEqual(ctx.exception.code, "no_change")

    def test_invalid_ranges(self):
        for start, end in ((5, 5), (6, 5), (-1, 3)):
            with self.assertRaises(CoreError) as ctx:
                TLO.set_clip_range(make_video_config(), "main", 0, start=start, end=end)
            self.assertEqual(ctx.exception.code, "invalid_range")
        with self.assertRaises(CoreError) as ctx:
            TLO.set_clip_range(make_video_config(), "main", 0, duration=0)
        self.assertEqual(ctx.exception.code, "invalid_duration")


class VideoConfigFileTest(unittest.TestCase):
    def test_load_video_config_fills_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "video_configs.json")
            raw = make_video_config()
            raw.pop("ending")  # 模擬舊存檔缺 ending
            with open(path, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=4)

            loaded = TLO.load_video_config(path)
            self.assertEqual(sorted(loaded), ["ending", "intro", "main"])
            self.assertEqual(len(loaded["main"]), 3)
            self.assertEqual(loaded["ending"][0]["id"], "ending_1")

    def test_save_then_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "video_configs.json")
            raw = make_video_config()
            raw.pop("ending")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=4)

            loaded = TLO.load_video_config(path)
            TLO.set_clip_range(loaded, "main", 0, start=1, end=9)
            TLO.save_video_config(path, loaded)

            with open(path, "r", encoding="utf-8") as f:
                on_disk = json.load(f)
            self.assertEqual(on_disk, loaded)  # 寫回的就是剛改的那份（含補齊的 ending）
            self.assertEqual(TLO.load_video_config(path), loaded)

    def test_missing_file_raises_core_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(CoreError) as ctx:
                TLO.load_video_config(os.path.join(tmp, "nope.json"))
            self.assertEqual(ctx.exception.code, "video_config_missing")

    def test_corrupt_file_raises_core_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "video_configs.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{ not json")
            with self.assertRaises(CoreError) as ctx:
                TLO.load_video_config(path)
            self.assertEqual(ctx.exception.code, "video_config_invalid")

    def test_non_object_root_raises_core_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "video_configs.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump([1, 2, 3], f)
            with self.assertRaises(CoreError) as ctx:
                TLO.load_video_config(path)
            self.assertEqual(ctx.exception.code, "video_config_invalid")


class TransitionImportTest(unittest.TestCase):
    """import_transition_video 沒依賴已刪除模組（只用 os / ffmpeg subprocess / core.paths），
    所以它是保留可跑的，不是 P2 樁：這裡只驗入口參數檢查，不真的碰檔案或 ffmpeg。"""

    def test_requires_source_or_uploaded_bytes(self):
        with self.assertRaises(ValueError):
            TLO.import_transition_video("過渡", "transitions")
        with self.assertRaises(ValueError):
            TLO.import_transition_video("過渡", "transitions", src_path="", uploaded_bytes=None)


class P2StubTest(unittest.TestCase):
    """依賴已刪除模組的函式：保留簽名，改成丟 NotReady，docstring 第一行標 P2 待遷移。"""

    def test_create_b30_template_clip_is_not_ready(self):
        with self.assertRaises(NotReady):
            TLO.create_b30_template_clip({}, {}, "images", "videos")

    def test_background_download_functions_are_not_ready(self):
        with self.assertRaises(NotReady):
            TLO.start_background_clip_download("s", "c", {}, "", "", {})
        with self.assertRaises(NotReady):
            TLO.get_background_download_jobs("s")
        with self.assertRaises(NotReady):
            TLO.mark_background_download_synced("s", "c")
        with self.assertRaises(NotReady):
            TLO.dismiss_background_download_job("s", "c")

    def test_stub_docstrings_are_marked(self):
        for func in (
            TLO.create_b30_template_clip,
            TLO.start_background_clip_download,
            TLO.get_background_download_jobs,
            TLO.mark_background_download_synced,
            TLO.dismiss_background_download_job,
        ):
            self.assertTrue(
                (func.__doc__ or "").startswith("P2 待遷移"),
                f"{func.__name__} 的 docstring 第一行沒有標 P2 待遷移",
            )


if __name__ == "__main__":
    unittest.main()
