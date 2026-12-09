"""剪輯清單存檔層入口：列片段、換順序、改起止秒、換本機檔、貼連結換源。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import clip_edit_ops, timeline_ops as TLO  # noqa: E402
from core.contracts import CoreError  # noqa: E402


def main_clip(clip_id: str, start: int, duration: int) -> dict:
    return {
        "id": clip_id, "clip_id": clip_id, "song_name": f"曲 {clip_id}",
        "artist": "曲師", "level_cn": 14.0, "level_jp": 14.1, "level_int": 14.2,
        "level": 14.0, "level_next": 14.1, "level_index": 3, "score": 1009000,
        "rating": 15.0, "full_combo": "fullcombo", "full_chain": None,
        "main_image": "", "full_image": None, "video": "",
        "duration": duration, "start": start, "end": start + duration, "text": "",
    }


def oped_page(section: str, duration: int) -> dict:
    return {"id": f"{section}_1", "duration": duration, "text": "",
            "bg_page": False, "no_overlay": False, "no_sound": False}


def make_config() -> dict:
    return {
        "intro": [oped_page("intro", 5)],
        "main": [main_clip("Best_1", 0, 10), main_clip("Best_2", 3, 12),
                 main_clip("Best_3", 2, 8)],
        "ending": [oped_page("ending", 7)],
    }


class ClipEditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_path = os.path.join(self.tmp.name, "video_configs.json")
        TLO.save_video_config(self.config_path, make_config())
        self.paths = {"video_config": self.config_path}

    def load(self) -> dict:
        with open(self.config_path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def test_list_clips(self):
        clips = clip_edit_ops.list_clips(self.paths, "main")
        self.assertEqual([c["clip_id"] for c in clips], ["Best_1", "Best_2", "Best_3"])
        self.assertEqual(clips[0]["name"], "曲 Best_1")
        self.assertEqual(clips[0]["duration"], 10)

    def test_list_invalid_section(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.list_clips(self.paths, "chorus")
        self.assertEqual(ctx.exception.code, "section_invalid")

    def test_move_and_persist(self):
        result = clip_edit_ops.move_clip(self.paths, "main", "Best_3", -1)
        self.assertEqual(result["index"], 1)
        self.assertEqual([c["clip_id"] for c in self.load()["main"]],
                         ["Best_1", "Best_3", "Best_2"])

    def test_set_range_and_persist(self):
        result = clip_edit_ops.set_range(self.paths, "main", "Best_2",
                                         start=4, end=9)
        self.assertEqual((result["start"], result["end"], result["duration"]), (4, 9, 5))
        saved = [c for c in self.load()["main"] if c["clip_id"] == "Best_2"][0]
        self.assertEqual((saved["start"], saved["end"]), (4, 9))

    def test_list_clips_intro_and_ending_use_id(self):
        """片頭／片尾只有 `id`（OpEdClip），清單的 clip_id 要回退成它，不能是空字串。"""
        intro = clip_edit_ops.list_clips(self.paths, "intro")
        ending = clip_edit_ops.list_clips(self.paths, "ending")
        self.assertEqual([c["clip_id"] for c in intro], ["intro_1"])
        self.assertEqual([c["clip_id"] for c in ending], ["ending_1"])
        self.assertEqual(intro[0]["duration"], 5)
        self.assertEqual(ending[0]["duration"], 7)

    def test_set_range_intro_and_ending_persist(self):
        """三軌都要能用同一個 clip_id 入口改時長，且真的寫回檔案。"""
        intro = clip_edit_ops.set_range(self.paths, "intro", "intro_1", duration=8)
        ending = clip_edit_ops.set_range(self.paths, "ending", "ending_1", duration=12)
        self.assertEqual((intro["clip_id"], intro["duration"]), ("intro_1", 8))
        self.assertEqual((ending["clip_id"], ending["duration"]), ("ending_1", 12))
        saved = self.load()
        self.assertEqual(saved["intro"][0]["duration"], 8)
        self.assertEqual(saved["ending"][0]["duration"], 12)
        # main 軌行為不變（沒被這輪改動波及）
        self.assertEqual(saved["main"][0]["duration"], 10)

    def test_set_range_oped_rejects_start_only(self):
        """intro／ending 沒有 start/end 欄位，只給 start 要擋下來（不靜默寫入）。"""
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.set_range(self.paths, "intro", "intro_1", start=0, end=5)
        self.assertEqual(ctx.exception.code, "no_change")
        self.assertEqual(self.load()["intro"][0]["duration"], 5)

    def test_set_range_oped_invalid_duration(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.set_range(self.paths, "ending", "ending_1", duration=0)
        self.assertEqual(ctx.exception.code, "invalid_duration")
        self.assertEqual(self.load()["ending"][0]["duration"], 7)

    def test_set_range_oped_unknown_id(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.set_range(self.paths, "intro", "intro_9", duration=5)
        self.assertEqual(ctx.exception.code, "clip_not_found")

    def test_set_range_oped_invalid_section(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.set_range(self.paths, "chorus", "intro_1", duration=5)
        self.assertEqual(ctx.exception.code, "section_invalid")

    def test_set_video_file(self):
        video = os.path.join(self.tmp.name, "song.mp4")
        with open(video, "wb") as handle:
            handle.write(b"0")
        result = clip_edit_ops.set_video_file(self.paths, "main", "Best_1", video)
        self.assertEqual(result["video"], os.path.abspath(video))
        self.assertEqual(self.load()["main"][0]["video"], os.path.abspath(video))

    def test_set_video_url_downloads_then_sets(self):
        video = os.path.join(self.tmp.name, "downloaded.mp4")
        with open(video, "wb") as handle:
            handle.write(b"0")
        fake = {"path": video, "platform": "youtube", "video_id": "abc123xyz",
                "url": "https://youtu.be/abc123xyz"}
        with mock.patch("core.video_source_ops.download_url", return_value=fake):
            result = clip_edit_ops.set_video_url(
                self.paths, "main", "Best_2", "https://youtu.be/abc123xyz")
        self.assertEqual(result["platform"], "youtube")
        self.assertEqual(result["video"], os.path.abspath(video))

    def test_set_video_url_checks_clip_before_download(self):
        with mock.patch("core.video_source_ops.download_url") as downloader:
            with self.assertRaises(CoreError) as ctx:
                clip_edit_ops.set_video_url(self.paths, "main", "Nope",
                                            "https://youtu.be/abc123xyz")
        self.assertEqual(ctx.exception.code, "clip_not_found")
        downloader.assert_not_called()

    def test_missing_config_path(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.list_clips({}, "main")
        self.assertEqual(ctx.exception.code, "save_paths_invalid")


if __name__ == "__main__":
    unittest.main()
