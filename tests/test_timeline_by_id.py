"""clip_id 入口的契約測試：排序、起止秒、換本機影片檔，以及存檔層的換源入口。

為什麼要這一組：時間軸拖曳的事件軸仍是索引；對外（UI 清單、CLI、之後的自動化）用穩定的
clip_id 指同一段。這裡測的就是「id → 目前索引」的解析與四個入口，防止有人把索引直接
寫回對外介面（那會在列表一變就指到別段）。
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

from core import settings_ops  # noqa: E402
from core import timeline_ops as TLO  # noqa: E402
from core.contracts import CoreError  # noqa: E402


def oped_page(section: str, order: int, duration: int) -> dict:
    return {
        "id": f"{section}_{order}",
        "duration": duration,
        "text": "",
        "bg_page": False,
        "no_overlay": False,
        "no_sound": False,
    }


def main_clip(clip_id: str, start: int, duration: int) -> dict:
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
        "text": "",
    }


def make_config() -> dict:
    return {
        "intro": [oped_page("intro", 1, 5)],
        "main": [main_clip("Best_1", 0, 10), main_clip("Best_2", 3, 12),
                 main_clip("Best_3", 2, 8)],
        "ending": [oped_page("ending", 1, 7)],
    }


class FindClipTest(unittest.TestCase):
    def test_find_by_id(self):
        config = make_config()
        self.assertEqual(TLO.find_clip_index(config, "main", "Best_2"), 1)
        self.assertEqual(TLO.get_clip_by_id(config, "main", "Best_2")["song_name"],
                         "曲 Best_2")

    def test_unknown_clip_and_section_raise(self):
        config = make_config()
        with self.assertRaises(CoreError) as ctx:
            TLO.find_clip_index(config, "main", "Nope")
        self.assertEqual(ctx.exception.code, "clip_not_found")
        with self.assertRaises(CoreError) as ctx:
            TLO.find_clip_index(config, "chorus", "Best_1")
        self.assertEqual(ctx.exception.code, "section_invalid")


class MoveByIdTest(unittest.TestCase):
    def test_move_down_and_up(self):
        config = make_config()
        new_index = TLO.move_clip_by_id(config, "main", "Best_1", 1)
        self.assertEqual(new_index, 1)
        self.assertEqual([c["clip_id"] for c in config["main"]],
                         ["Best_2", "Best_1", "Best_3"])
        TLO.move_clip_by_id(config, "main", "Best_1", -1)
        self.assertEqual([c["clip_id"] for c in config["main"]],
                         ["Best_1", "Best_2", "Best_3"])

    def test_boundary_is_noop(self):
        config = make_config()
        self.assertEqual(TLO.move_clip_by_id(config, "main", "Best_1", -1), 0)
        self.assertEqual(TLO.move_clip_by_id(config, "main", "Best_3", 5), 2)
        self.assertEqual([c["clip_id"] for c in config["main"]],
                         ["Best_1", "Best_2", "Best_3"])

    def test_invalid_delta(self):
        with self.assertRaises(CoreError) as ctx:
            TLO.move_clip_by_id(make_config(), "main", "Best_1", "abc")
        self.assertEqual(ctx.exception.code, "invalid_delta")


class RangeByIdTest(unittest.TestCase):
    def test_set_start_end(self):
        config = make_config()
        changed = TLO.set_clip_range_by_id(config, "main", "Best_2",
                                           start=4, end=10)
        self.assertEqual((changed["start"], changed["end"], changed["duration"]),
                         (4, 10, 6))

    def test_invalid_range(self):
        config = make_config()
        with self.assertRaises(CoreError) as ctx:
            TLO.set_clip_range_by_id(config, "main", "Best_2", start=9, end=3)
        self.assertEqual(ctx.exception.code, "invalid_range")

    def test_unknown_clip(self):
        with self.assertRaises(CoreError):
            TLO.set_clip_range_by_id(make_config(), "main", "Nope", duration=5)


class SetVideoTest(unittest.TestCase):
    def test_sets_absolute_local_path(self):
        config = make_config()
        with tempfile.TemporaryDirectory() as tmp:
            video = os.path.join(tmp, "clip.mp4")
            with open(video, "wb") as handle:
                handle.write(b"0")
            item = TLO.set_clip_video(config, "main", "Best_1", video)
        self.assertEqual(item["video"], os.path.abspath(video))

    def test_missing_file_is_rejected(self):
        with self.assertRaises(CoreError) as ctx:
            TLO.set_clip_video(make_config(), "main", "Best_1", "Z:/nope/not_here.mp4")
        self.assertEqual(ctx.exception.code, "video_path_missing")

    def test_empty_path_is_rejected(self):
        with self.assertRaises(CoreError) as ctx:
            TLO.set_clip_video(make_config(), "main", "Best_1", "  ")
        self.assertEqual(ctx.exception.code, "video_path_invalid")


class SetLocalVideoTest(unittest.TestCase):
    """存檔層入口：讀寫 video_configs.json，UI 只傳 clip_id 與路徑。"""

    def test_updates_video_config_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = os.path.join(tmp, "video_configs.json")
            video = os.path.join(tmp, "song.mp4")
            with open(video, "wb") as handle:
                handle.write(b"0")
            TLO.save_video_config(config_path, make_config())

            result = settings_ops.set_local_video({"video_config": config_path},
                                                  "Best_2", video)

            self.assertEqual(result["clip_id"], "Best_2")
            with open(config_path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            clip = [c for c in saved["main"] if c["clip_id"] == "Best_2"][0]
            self.assertEqual(clip["video"], os.path.abspath(video))

    def test_missing_paths_raise(self):
        with self.assertRaises(CoreError) as ctx:
            settings_ops.set_local_video({}, "Best_1", "")
        self.assertEqual(ctx.exception.code, "save_paths_invalid")


if __name__ == "__main__":
    unittest.main()
