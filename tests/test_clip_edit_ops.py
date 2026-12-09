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
from core.contracts import CoreError, NotReady  # noqa: E402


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


def make_rich_config() -> dict:
    """測試用存檔：單段文案的曲目／兩段文案的曲目／三段文案的曲目＋有字的片頭。"""
    return {
        "intro": [{"id": "intro_1", "duration": 6, "text": "片頭文案",
                   "bg_page": False, "no_overlay": False, "no_sound": False}],
        "main": [
            dict(main_clip("Best_1", 0, 10), text="單段文案"),
            dict(main_clip("Best_2", 3, 12), text="第一段",
                 text_segments=[{"start": 0, "end": 6, "text": "第一段"},
                                {"start": 6, "end": 12, "text": "第二段"}]),
            dict(main_clip("Best_3", 2, 8), text="第一段",
                 text_segments=[{"start": 0, "end": 3, "text": "第一段"},
                                {"start": 3, "end": 6, "text": "第二段"},
                                {"start": 6, "end": 8, "text": "第三段"}]),
        ],
        "ending": [oped_page("ending", 6)],
    }


class ClipInspectorTest(unittest.TestCase):
    """文案／分段／貼圖／單段評論圖的存檔層入口。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.config_path = os.path.join(self.root, "video_configs.json")
        TLO.save_video_config(self.config_path, make_rich_config())
        self.paths = {
            "video_config": self.config_path,
            "image_dir": os.path.join(self.root, "images"),
            # 故意指向不存在路徑：load_style_config 讀不到就退預設樣式，不該炸
            "custom_style": os.path.join(self.root, "customization.json"),
        }

    def load(self) -> dict:
        with open(self.config_path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def item(self, section: str, clip_id: str) -> dict:
        for clip in self.load()[section]:
            if str(clip.get("clip_id") or clip.get("id")) == clip_id:
                return clip
        raise AssertionError(f"{section} 找不到 {clip_id}")

    def make_image(self, name: str = "sticker.png") -> str:
        path = os.path.join(self.root, name)
        with open(path, "wb") as handle:
            handle.write(b"\x89PNG\r\n\x1a\n")
        return path

    # ------------------------------------------------------------ get_clip_detail
    def test_get_clip_detail_single_segment(self):
        detail = clip_edit_ops.get_clip_detail(self.paths, "main", "Best_1")
        self.assertEqual(detail["clip_id"], "Best_1")
        self.assertEqual(detail["section"], "main")
        self.assertEqual(detail["text"], "單段文案")
        # 單段模式也回一項正規化分段（UI 不必分兩套）
        self.assertEqual(detail["text_segments"],
                         [{"start": 0, "end": 10, "text": "單段文案"}])
        self.assertEqual(detail["overlay_images"], [])
        self.assertEqual((detail["start"], detail["end"], detail["duration"]), (0, 10, 10))
        self.assertEqual(detail["video"], "")

    def test_get_clip_detail_multi_segment_and_oped(self):
        detail = clip_edit_ops.get_clip_detail(self.paths, "main", "Best_2")
        self.assertEqual([s["text"] for s in detail["text_segments"]],
                         ["第一段", "第二段"])
        self.assertEqual([(s["start"], s["end"]) for s in detail["text_segments"]],
                         [(0, 6), (6, 12)])
        intro = clip_edit_ops.get_clip_detail(self.paths, "intro", "intro_1")
        self.assertEqual((intro["clip_id"], intro["duration"]), ("intro_1", 6))
        self.assertEqual(intro["text_segments"][0]["text"], "片頭文案")

    def test_get_clip_detail_errors(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.get_clip_detail(self.paths, "main", "Nope")
        self.assertEqual(ctx.exception.code, "clip_not_found")
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.get_clip_detail(self.paths, "chorus", "Best_1")
        self.assertEqual(ctx.exception.code, "section_invalid")

    # ------------------------------------------------------------ set_clip_text
    def test_set_clip_text_single_mode_persists(self):
        result = clip_edit_ops.set_clip_text(self.paths, "main", "Best_1", "新文案")
        self.assertEqual(result["text"], "新文案")
        self.assertEqual(result["text_segments"],
                         [{"start": 0, "end": 10, "text": "新文案"}])
        saved = self.item("main", "Best_1")
        self.assertEqual(saved["text"], "新文案")
        # 單段模式不可以憑空升級成多段
        self.assertNotIn("text_segments", saved)

    def test_set_clip_text_single_mode_seg_zero_is_whole(self):
        result = clip_edit_ops.set_clip_text(self.paths, "main", "Best_1", "整段",
                                             seg_idx=0)
        self.assertEqual(result["text"], "整段")
        self.assertNotIn("text_segments", self.item("main", "Best_1"))

    def test_set_clip_text_oped_syncs_markers(self):
        clip_edit_ops.set_clip_text(self.paths, "intro", "intro_1", "[静音]片頭")
        saved = self.item("intro", "intro_1")
        self.assertEqual(saved["text"], "[静音]片頭")
        self.assertTrue(saved["no_sound"])
        self.assertFalse(saved["no_overlay"])

    def test_set_clip_text_multi_mode(self):
        clip_edit_ops.set_clip_text(self.paths, "main", "Best_2", "改第二段", seg_idx=1)
        saved = self.item("main", "Best_2")
        self.assertEqual(saved["text_segments"][1]["text"], "改第二段")
        # item["text"] 永遠同步成第一段（清單／預覽讀它）
        self.assertEqual(saved["text"], "第一段")
        result = clip_edit_ops.set_clip_text(self.paths, "main", "Best_2", "第一段改")
        self.assertEqual(result["text_segments"][0]["text"], "第一段改")
        self.assertEqual(self.item("main", "Best_2")["text"], "第一段改")

    def test_set_clip_text_segment_out_of_range(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.set_clip_text(self.paths, "main", "Best_2", "x", seg_idx=2)
        self.assertEqual(ctx.exception.code, "segment_out_of_range")
        # 單段模式只有第 0 段
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.set_clip_text(self.paths, "main", "Best_1", "x", seg_idx=1)
        self.assertEqual(ctx.exception.code, "segment_out_of_range")
        self.assertEqual(self.item("main", "Best_1")["text"], "單段文案")

    # ------------------------------------------------------------ 分段拆／刪
    def test_split_text_segment(self):
        result = clip_edit_ops.split_text_segment(self.paths, "main", "Best_1", 0)
        self.assertEqual(result["seg_idx"], 1)
        self.assertEqual(len(result["text_segments"]), 2)
        saved = self.item("main", "Best_1")
        self.assertEqual([s["text"] for s in saved["text_segments"]], ["單段文案", ""])
        self.assertEqual(saved["text"], "單段文案")

    def test_split_text_segment_unknown_clip(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.split_text_segment(self.paths, "main", "Nope", 0)
        self.assertEqual(ctx.exception.code, "clip_not_found")

    def test_delete_text_segment(self):
        result = clip_edit_ops.delete_text_segment(self.paths, "main", "Best_3", 1)
        self.assertEqual(result["seg_idx"], 0)
        self.assertEqual([s["text"] for s in result["text_segments"]],
                         ["第一段", "第三段"])
        # 中間那段被刪掉的時間要併回前一段，不能留時間空洞
        self.assertEqual((result["text_segments"][0]["start"],
                          result["text_segments"][0]["end"]), (0, 6))
        self.assertEqual(self.item("main", "Best_3")["text"], "第一段")

    def test_delete_text_segment_falls_back_to_single_mode(self):
        clip_edit_ops.delete_text_segment(self.paths, "main", "Best_2", 1)
        saved = self.item("main", "Best_2")
        self.assertNotIn("text_segments", saved)
        self.assertEqual(saved["text"], "第一段")

    # ------------------------------------------------------------ 貼圖圖層
    def test_upsert_overlay_image_defaults_and_id(self):
        image = self.make_image()
        result = clip_edit_ops.upsert_overlay_image(
            self.paths, "main", "Best_1", {"path": image, "note": "UI 暫存欄位"})
        overlay_id = result["overlay_id"]
        self.assertTrue(overlay_id.startswith("ov_"))
        self.assertEqual(len(overlay_id), len("ov_") + 8)
        saved = self.item("main", "Best_1")["overlay_images"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(set(saved[0]), {"id", "path", "x", "y", "scale", "opacity"})
        self.assertEqual((saved[0]["x"], saved[0]["y"]), (0.5, 0.5))
        self.assertEqual(saved[0]["scale"], 0.25)
        self.assertEqual(saved[0]["opacity"], 1.0)
        # 存檔外的檔案只能存絕對路徑
        self.assertEqual(saved[0]["path"], os.path.abspath(image))
        self.assertEqual(result["overlay_images"], saved)

    def test_upsert_overlay_image_clamps_out_of_range(self):
        image = self.make_image()
        result = clip_edit_ops.upsert_overlay_image(
            self.paths, "main", "Best_1",
            {"path": image, "x": 5, "y": -2, "opacity": 9, "scale": 0})
        saved = self.item("main", "Best_1")["overlay_images"][0]
        self.assertEqual((saved["x"], saved["y"]), (1.0, 0.0))
        self.assertEqual(saved["opacity"], 1.0)
        self.assertTrue(0.01 < saved["scale"] <= 2.0)
        clip_edit_ops.upsert_overlay_image(
            self.paths, "main", "Best_1",
            {"id": result["overlay_id"], "path": image, "scale": 99})
        self.assertEqual(
            self.item("main", "Best_1")["overlay_images"][0]["scale"], 2.0)

    def test_upsert_overlay_image_overwrites_same_id(self):
        image = self.make_image()
        clip_edit_ops.upsert_overlay_image(
            self.paths, "main", "Best_1",
            {"id": "ov_fixed", "path": image, "x": 0.2})
        clip_edit_ops.upsert_overlay_image(
            self.paths, "main", "Best_1",
            {"id": "ov_fixed", "path": image, "x": 0.7})
        saved = self.item("main", "Best_1")["overlay_images"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["x"], 0.7)

    def test_upsert_overlay_image_missing_file(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.upsert_overlay_image(
                self.paths, "main", "Best_1",
                {"path": os.path.join(self.root, "nope.png")})
        self.assertEqual(ctx.exception.code, "overlay_path_missing")
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.upsert_overlay_image(self.paths, "main", "Best_1", {"path": ""})
        self.assertEqual(ctx.exception.code, "overlay_path_missing")

    def test_upsert_overlay_image_invalid_number(self):
        image = self.make_image()
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.upsert_overlay_image(
                self.paths, "main", "Best_1", {"path": image, "x": "0.5"})
        self.assertEqual(ctx.exception.code, "overlay_invalid")
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.upsert_overlay_image(
                self.paths, "main", "Best_1", {"path": image, "scale": "big"})
        self.assertEqual(ctx.exception.code, "overlay_invalid")

    def test_delete_overlay_image(self):
        image = self.make_image()
        added = clip_edit_ops.upsert_overlay_image(
            self.paths, "main", "Best_1", {"path": image})
        result = clip_edit_ops.delete_overlay_image(
            self.paths, "main", "Best_1", added["overlay_id"])
        self.assertEqual(result["overlay_images"], [])
        self.assertEqual(self.item("main", "Best_1")["overlay_images"], [])

    def test_delete_overlay_image_not_found(self):
        with self.assertRaises(CoreError) as ctx:
            clip_edit_ops.delete_overlay_image(self.paths, "main", "Best_1", "ov_gone")
        self.assertEqual(ctx.exception.code, "overlay_not_found")

    # ------------------------------------------------------------ 單段評論圖
    def _render(self, section: str, clip_id: str, seg_idx: int = 0) -> dict:
        return clip_edit_ops.render_clip_comment_image(
            self.paths, section, clip_id, seg_idx=seg_idx)

    def assert_png(self, path: str, name: str) -> None:
        self.assertTrue(os.path.isabs(path))
        self.assertEqual(os.path.basename(path), name)
        self.assertEqual(os.path.dirname(path),
                         os.path.join(self.paths["image_dir"], "text"))
        self.assertTrue(os.path.isfile(path))
        self.assertGreater(os.path.getsize(path), 0)

    def test_render_comment_image_single_segment(self):
        result = self._render("main", "Best_1")
        self.assertEqual((result["clip_id"], result["section"], result["seg_idx"]),
                         ("Best_1", "main", 0))
        # 與 image_utils.render_all_images 同一個落檔位置與檔名
        self.assert_png(result["path"], "Best_1.png")
        self.assertGreater(result["width"], 0)
        self.assertGreater(result["height"], 0)

    def test_render_comment_image_multi_segment(self):
        result = self._render("main", "Best_2", 1)
        self.assertEqual(result["seg_idx"], 1)
        self.assert_png(result["path"], "Best_2__seg1.png")
        with self.assertRaises(CoreError) as ctx:
            self._render("main", "Best_2", 2)
        self.assertEqual(ctx.exception.code, "segment_out_of_range")

    def test_render_comment_image_oped(self):
        result = self._render("intro", "intro_1")
        self.assert_png(result["path"], "intro_1.png")

    def test_render_comment_image_empty_text_not_ready(self):
        with self.assertRaises(NotReady):
            self._render("ending", "ending_1")
        clip_edit_ops.set_clip_text(self.paths, "ending", "ending_1", "[静音]")
        with self.assertRaises(NotReady):
            self._render("ending", "ending_1")
        # 不可留下 0 位元組廢圖
        text_dir = os.path.join(self.paths["image_dir"], "text")
        self.assertFalse(os.path.exists(os.path.join(text_dir, "ending_1.png")))

    def test_render_comment_image_invalid_section(self):
        with self.assertRaises(CoreError) as ctx:
            self._render("chorus", "Best_1")
        self.assertEqual(ctx.exception.code, "section_invalid")


if __name__ == "__main__":
    unittest.main()
