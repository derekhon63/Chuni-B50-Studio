"""core/danger_ops.py 的契約測試（UI_TODO T1／T6／T8／T9／T10）。

一律走 tempfile＋mock，**不碰真實 `_data`**：
- `core.paths.DATA_ROOT` 在 setUp 內指到暫存資料根（照 `tests/test_preview.py` 的既有手法）；
- `danger_ops._cache_index_file` 指到暫存目錄（避免測試清掉真實 `cache/video_cache_index.json`）；
- 存檔根 `root=self.save_root`（暫存目錄下的 `b30_datas`）由測試自己傳入。
"""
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

from core import clip_edit_ops, danger_ops, paths, save_index, save_state, timeline_ops  # noqa: E402
from core.contracts import CoreError  # noqa: E402

SAVE_ID = "20261211_120000"


def main_clip(clip_id: str = "Best_1", *, video: str = "", main_image: str = "") -> dict:
    """最小合法 main 片段（欄位與 tests/test_clip_edit_ops.py 的 fixture 同源）。"""
    return {
        "id": clip_id, "clip_id": clip_id, "song_name": f"曲 {clip_id}",
        "artist": "曲師", "level_cn": 14.0, "level_jp": 14.1, "level_int": 14.2,
        "level": 14.0, "level_next": 14.1, "level_index": 3, "score": 1009000,
        "rating": 15.0, "full_combo": "fullcombo", "full_chain": None,
        "main_image": main_image, "full_image": None, "video": video,
        "duration": 10, "start": 0, "end": 10, "text": "",
    }


def oped_page(section: str, duration: int) -> dict:
    return {"id": f"{section}_1", "duration": duration, "text": "",
            "bg_page": False, "no_overlay": False, "no_sound": False}


def make_config(*, video: str = "", main_image: str = "",
                clip_id: str = "Best_1") -> dict:
    return {
        "intro": [oped_page("intro", 5)],
        "main": [main_clip(clip_id, video=video, main_image=main_image)],
        "ending": [oped_page("ending", 7)],
    }


class DangerOpsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="danger_ops_ut_")
        self.addCleanup(self.tmp.cleanup)
        self.data_root = os.path.join(self.tmp.name, "data")
        os.makedirs(self.data_root, exist_ok=True)
        # 資料根換到暫存目錄：所有 resolve_data_path／護欄都只看這裡
        self._patch(sys.modules["core.paths"], "DATA_ROOT", self.data_root)
        # 下載快取索引換到暫存目錄：clear_downloads 不會清到真實 cache/
        self.cache_index = os.path.join(self.tmp.name, "app_cache", "video_cache_index.json")
        self._patch(danger_ops, "_cache_index_file", lambda: self.cache_index)
        self.save_root = os.path.join(self.data_root, "b30_datas")

    # ---------------------------------------------------------------- 小工具
    def _patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_save(self, username: str = "player", save_id: str = SAVE_ID) -> dict:
        save_dir = paths.get_user_version_dir(username, save_id, self.save_root)
        os.makedirs(save_dir, exist_ok=True)
        return paths.get_data_paths(username, save_id, self.save_root)

    def write_file(self, path: str, data=b"x") -> str:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def config_with_video(self, save_paths: dict, video: str) -> dict:
        timeline_ops.save_video_config(save_paths["video_config"], make_config(video=video))
        return save_paths

    def load_config(self, save_paths: dict) -> dict:
        return timeline_ops.load_video_config(save_paths["video_config"])

    # ---------------------------------------------------------------- T1 刪除存檔
    def test_delete_save_invalid_save_id(self):
        with self.assertRaises(CoreError) as ctx:
            danger_ops.delete_save("player", "not-a-save-id", root=self.save_root)
        self.assertEqual(ctx.exception.code, "invalid_save_id")

    def test_delete_save_not_found(self):
        os.makedirs(os.path.join(self.save_root, "player"), exist_ok=True)  # 基目錄在、存檔不在
        with self.assertRaises(CoreError) as ctx:
            danger_ops.delete_save("player", SAVE_ID, root=self.save_root)
        self.assertEqual(ctx.exception.code, "save_not_found")

    def test_delete_save_blocked_while_running(self):
        save_paths = self.make_save()
        save_state.begin_run(save_paths, "cards", total=50)
        with self.assertRaises(CoreError) as ctx:
            danger_ops.delete_save("player", SAVE_ID, root=self.save_root)
        self.assertEqual(ctx.exception.code, "save_running")
        self.assertIn("生成中", str(ctx.exception))
        self.assertTrue(os.path.isdir(os.path.dirname(save_paths["meta_file"])))

    def test_delete_save_removes_only_version_dir_and_clears_anchor(self):
        doomed = self.make_save(save_id=SAVE_ID)
        sibling = self.make_save(save_id="20261210_120000")
        self.write_file(os.path.join(doomed["image_dir"], "background", "Best_1.png"), b"png")
        save_index.remember_last_save("player", SAVE_ID, root=self.save_root)

        result = danger_ops.delete_save("player", SAVE_ID, root=self.save_root)

        self.assertTrue(result["removed"])
        self.assertEqual(result["username"], "player")
        self.assertEqual(result["save_id"], SAVE_ID)
        self.assertIsInstance(result["paths"], dict)
        self.assertFalse(os.path.exists(os.path.dirname(doomed["meta_file"])))
        # 玩家基目錄不能被刪、其他存檔不能被波及
        self.assertTrue(os.path.isdir(os.path.join(self.save_root, "player")))
        self.assertTrue(os.path.isdir(os.path.dirname(sibling["meta_file"])))
        # 錨點若指向被刪存檔要清掉
        self.assertEqual(save_index.load_last_save(self.save_root), {})
        self.assertTrue(result["last_save_cleared"])

    # ---------------------------------------------------------------- T10 刪除單一影片
    def test_delete_clip_video_ok_keeps_config_video_and_flips_exists(self):
        rel_video = os.path.join(paths.DOWNLOADS_DIR, "1-MASTER.mp4")
        abs_video = os.path.join(self.data_root, rel_video)
        self.write_file(abs_video, b"video")
        save_paths = self.config_with_video(self.make_save(), rel_video)

        before = clip_edit_ops.list_clips(save_paths, "main")
        self.assertTrue(before[0]["video_exists"])

        result = danger_ops.delete_clip_video(save_paths, "main", "Best_1")

        self.assertTrue(result["ok"])
        self.assertEqual(result["error"], "")
        self.assertEqual(os.path.normcase(result["path"]), os.path.normcase(os.path.realpath(abs_video)))
        self.assertFalse(os.path.exists(abs_video))
        # 硬需求：video 欄位保留（舊版刻意不清，讓「重新配源」有線索）
        self.assertEqual(self.load_config(save_paths)["main"][0]["video"], rel_video)
        after = clip_edit_ops.list_clips(save_paths, "main")
        self.assertFalse(after[0]["video_exists"])

    def test_delete_clip_video_refuses_outside_data_root(self):
        outside = self.write_file(os.path.join(self.tmp.name, "outside", "evil.mp4"), b"video")
        save_paths = self.config_with_video(self.make_save(), outside)

        result = danger_ops.delete_clip_video(save_paths, "main", "Best_1")

        self.assertFalse(result["ok"])
        self.assertIn("DATA_ROOT", result["error"])
        self.assertTrue(os.path.isfile(outside))
        self.assertEqual(self.load_config(save_paths)["main"][0]["video"], outside)

    def test_delete_clip_video_refuses_save_output_dir(self):
        save_paths = self.make_save()
        inside_output = self.write_file(
            os.path.join(save_paths["output_video_dir"], "player_Best50.mp4"), b"mp4")
        save_paths = self.config_with_video(save_paths, inside_output)

        result = danger_ops.delete_clip_video(save_paths, "main", "Best_1")

        self.assertFalse(result["ok"])
        self.assertIn("存檔產物", result["error"])
        self.assertTrue(os.path.isfile(inside_output))

    def test_delete_clip_video_refuses_config_file(self):
        save_paths = self.make_save()
        timeline_ops.save_video_config(save_paths["video_config"], make_config(video=""))
        # 手動把 video 指向同目錄的 video_configs.json（存在且非資料根外，但必須被檔名護欄擋下）
        config = self.load_config(save_paths)
        config["main"][0]["video"] = save_paths["video_config"]
        timeline_ops.save_video_config(save_paths["video_config"], config)

        result = danger_ops.delete_clip_video(save_paths, "main", "Best_1")

        self.assertFalse(result["ok"])
        self.assertIn("不是影片檔", result["error"])
        self.assertTrue(os.path.isfile(save_paths["video_config"]))

    def test_delete_clip_video_missing_file(self):
        rel_video = os.path.join(paths.DOWNLOADS_DIR, "nope.mp4")
        save_paths = self.config_with_video(self.make_save(), rel_video)

        result = danger_ops.delete_clip_video(save_paths, "main", "Best_1")

        self.assertFalse(result["ok"])
        self.assertIn("找不到", result["error"])
        self.assertTrue(result["path"])
        self.assertEqual(self.load_config(save_paths)["main"][0]["video"], rel_video)

    def test_delete_clip_video_empty_video(self):
        save_paths = self.config_with_video(self.make_save(), "")

        result = danger_ops.delete_clip_video(save_paths, "main", "Best_1")

        self.assertFalse(result["ok"])
        self.assertIn("video 欄位是空的", result["error"])

    def test_delete_clip_video_missing_config_returns_error_not_raises(self):
        save_paths = self.make_save()
        result = danger_ops.delete_clip_video(save_paths, "main", "Best_1")
        self.assertFalse(result["ok"])
        self.assertIn("找不到剪輯配置檔", result["error"])

    # ---------------------------------------------------------------- T6 重指卡片路徑
    def test_relink_main_image_paths_uses_card_image_path_and_reports_missing(self):
        from core import card_jobs

        save_paths = self.make_save()
        background = os.path.join(save_paths["image_dir"], "background")
        first_png = self.write_file(os.path.join(background, "Best_1.png"), b"png")
        config = make_config(main_image="b30_datas\\player\\old\\images\\Best_1_0.png")
        config["main"].append(main_clip("Best_2",
                                        main_image="b30_datas\\player\\old\\Best_2_0.png"))
        timeline_ops.save_video_config(save_paths["video_config"], config)

        with mock.patch.object(card_jobs, "card_image_path",
                               wraps=card_jobs.card_image_path) as spy:
            result = danger_ops.relink_main_image_paths(save_paths)

        self.assertEqual(spy.call_count, 2)  # 一律用 card_image_path 重算，不自拼舊檔名
        self.assertEqual(result["updated"], 2)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(len(result["missing_files"]), 1)
        self.assertTrue(result["missing_files"][0].endswith("Best_2.png"))
        self.assertIsInstance(result["warnings"], list)

        saved = {c["clip_id"]: c["main_image"] for c in self.load_config(save_paths)["main"]}
        expected_first = os.path.normpath(os.path.relpath(first_png, self.data_root))
        self.assertEqual(os.path.normcase(saved["Best_1"]), os.path.normcase(expected_first))
        self.assertNotIn("_0.png", saved["Best_1"])  # 舊的 {id}_{order}.png 規則不能再出現
        self.assertTrue(saved["Best_2"].endswith(os.path.join("background", "Best_2.png")))
        # 寫回後同步 manifest
        manifest = os.path.join(os.path.dirname(save_paths["meta_file"]), "save_manifest.json")
        self.assertTrue(os.path.isfile(manifest))

    def test_relink_missing_video_config_raises_video_config_missing(self):
        save_paths = self.make_save()
        with self.assertRaises(CoreError) as ctx:
            danger_ops.relink_main_image_paths(save_paths)
        self.assertEqual(ctx.exception.code, "video_config_missing")

    # ---------------------------------------------------------------- T8 刪除剪輯配置
    def test_delete_video_config_removes_single_file_only(self):
        save_paths = self.make_save()
        config_file = self.write_file(save_paths["video_config"],
                                      json.dumps({"intro": [], "main": [], "ending": []}).encode())
        data_file = self.write_file(save_paths["data_file"], b"keep")
        background = self.write_file(
            os.path.join(save_paths["image_dir"], "background", "Best_1.png"), b"png")
        output_video = self.write_file(
            os.path.join(save_paths["output_video_dir"], "out.mp4"), b"mp4")

        result = danger_ops.delete_video_config(save_paths)

        self.assertTrue(result["deleted"])
        self.assertEqual(os.path.normcase(result["path"]),
                         os.path.normcase(os.path.abspath(config_file)))
        self.assertFalse(os.path.exists(config_file))
        for path in (data_file, background, output_video):
            self.assertTrue(os.path.isfile(path), f"不該被刪：{path}")
        # 刪後要 refresh_manifest
        manifest = os.path.join(os.path.dirname(save_paths["meta_file"]), "save_manifest.json")
        self.assertTrue(os.path.isfile(manifest))

    def test_delete_video_config_missing_raises(self):
        save_paths = self.make_save()
        with self.assertRaises(CoreError) as ctx:
            danger_ops.delete_video_config(save_paths)
        self.assertEqual(ctx.exception.code, "video_config_missing")

    # ---------------------------------------------------------------- T9 下載暫存
    def downloads_dir(self) -> str:
        return os.path.join(self.data_root, paths.DOWNLOADS_DIR)

    def test_inspect_downloads_counts_files_and_skips_subdirs(self):
        downloads = self.downloads_dir()
        self.write_file(os.path.join(downloads, "1-MASTER.mp4"), b"abc")
        self.write_file(os.path.join(downloads, "2-EXPERT.mp4"), b"de")
        self.write_file(os.path.join(downloads, "nested", "keep.mp4"), b"keep")

        result = danger_ops.inspect_downloads()

        self.assertEqual(result["files"], 2)
        self.assertEqual(result["bytes"], 5)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(os.path.normcase(result["path"]), os.path.normcase(downloads))

    def test_clear_downloads_skips_subdirs_and_keeps_save_artifacts(self):
        downloads = self.downloads_dir()
        first = self.write_file(os.path.join(downloads, "1-MASTER.mp4"), b"abc")
        second = self.write_file(os.path.join(downloads, "2-EXPERT.mp4"), b"de")
        nested = self.write_file(os.path.join(downloads, "nested", "keep.mp4"), b"keep")
        # 存檔產物：絕不能被下載暫存清理波及
        save_paths = self.make_save()
        output_video = self.write_file(
            os.path.join(save_paths["output_video_dir"], "out.mp4"), b"mp4")
        background = self.write_file(
            os.path.join(save_paths["image_dir"], "background", "Best_1.png"), b"png")
        config_file = self.write_file(save_paths["video_config"], b'{"main": []}')
        # 先放一份舊快取索引，驗證清空後格式仍是空物件
        os.makedirs(os.path.dirname(self.cache_index), exist_ok=True)
        paths.save_config(self.cache_index, {"1-MASTER": {"video_id": "abc", "p_index": 0}})

        result = danger_ops.clear_downloads()

        self.assertEqual(result["deleted"], 2)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["skipped_names"], ["nested"])
        self.assertEqual(result["bytes_freed"], 5)
        self.assertEqual(result["failed"], [])
        self.assertTrue(result["index_cleared"])
        self.assertFalse(os.path.exists(first))
        self.assertFalse(os.path.exists(second))
        # 子目錄保留、目錄本身不被 rmtree
        self.assertTrue(os.path.isdir(downloads))
        self.assertTrue(os.path.isfile(nested))
        for path in (output_video, background, config_file):
            self.assertTrue(os.path.isfile(path), f"不該被刪：{path}")
        with open(self.cache_index, "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), {})

    def test_clear_downloads_missing_dir_is_noop(self):
        result = danger_ops.clear_downloads()
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["bytes_freed"], 0)
        self.assertEqual(result["skipped"], 0)

    def test_is_within_rejects_root_itself(self):
        self.assertFalse(danger_ops._is_within(self.data_root, self.data_root))
        child = os.path.join(self.data_root, "videos", "downloads", "a.mp4")
        self.assertTrue(danger_ops._is_within(child, self.data_root))


if __name__ == "__main__":
    unittest.main()
