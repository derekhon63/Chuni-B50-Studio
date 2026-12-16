"""`core.data_utils` 的離線契約測試（資料層，不連網、不碰真實存檔／真實曲庫）。

被測的是 2026-12-09 由凍結倉庫搬進來的資料層（`core/data_utils.py`）。這裡只驗
「拔掉 UI 之後仍然成立的契約」，契約以原始碼與 docstring 為準：

1. `load_config_with_types`／`save_config_with_types`：失敗一律 raise `CoreError`，
   不再回 `[]`／`False`；"寫入時 NaN→null"與"讀取時型別還原"分工照舊。
2. `save_song_data`：只回 `(data, message)`，不再碰 session；落盤內容與回傳一致。
3. `gen_video_config`：`on_warning` 回呼、`main` 的 N20→B30 倒序、素材路徑格式。
4. `merge_b50_data`：同鍵保留舊 `video_info_*`；長度不一致直接回新資料。
5. `sort_video_files`：數字排序（不是字典序）與格式守門。
6. `cn_filter_assets`／`cn_filter_options`：回傳形狀；曲庫缺失回空不炸。
7. 重新導出：`video_clip_name`／`cn_version_titles` 必須是同一函式物件，不重複實作。
8. 架構守門：AST 掃本檔，禁 import streamlit／nicegui／utils。

所有檔案讀寫都在 tempfile 裡，跑完清掉；會讀曲庫／版本表的路徑常數與函式用 mock 固定，
不依賴本機 `global_config.yaml` 指向的資料根。
"""
from __future__ import annotations

import ast
import contextlib
import inspect
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import core.data_utils as data_utils
import core.music_meta as music_meta
import core.page_utils as page_utils
import core.paths as paths
import core.video_cache as video_cache
import core.sheet_constant_sync as sheet_constant_sync
from core.contracts import CoreError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_UTILS_FILE = os.path.join(ROOT, "core", "data_utils.py")
FORBIDDEN = {"streamlit", "nicegui", "utils"}


@contextlib.contextmanager
def _workspace_temp_dir(prefix):
    os.makedirs(os.path.join(ROOT, "_tmp"), exist_ok=True)
    path = os.path.join(ROOT, "_tmp", f"{prefix}{os.getpid()}_{os.urandom(4).hex()}")
    os.makedirs(path)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@contextlib.contextmanager
def _temp_data_root(prefix):
    """把 cwd 切到工作區 _tmp 的獨立資料根，讓相對的 music_datasets/* 不碰真實資料。"""
    with _workspace_temp_dir(prefix) as base:
        os.makedirs(os.path.join(base, "music_datasets"), exist_ok=True)
        old = os.getcwd()
        os.chdir(base)
        try:
            yield base
        finally:
            os.chdir(old)


class _FakeResponse:
    def __init__(self, body, status=200):
        if isinstance(body, str):
            body = body.encode("utf-8")
        elif not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self._body = body
        self.status = status

    def read(self):
        return self._body

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _write_json(file_path, payload):
    with open(file_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return file_path


def _write_bytes(file_path, data=b"not-empty"):
    with open(file_path, "wb") as handle:
        handle.write(data)
    return file_path


class ConfigTypesTest(unittest.TestCase):
    """load/save_config_with_types：型別轉換、NaN→null、失敗必拋 CoreError。"""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="datautils_config_")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)

    def _path(self, name="config.json"):
        return os.path.join(self._tmp, name)

    def test_save_then_load_round_trip_coerces_types(self):
        path = self._path()
        source = [{
            "id": "7",
            "score": "990000",
            "level_index": "3",
            # 讀取端負責把字串還原成浮點；寫入端刻意不做型別轉換
            "rating": "16.25",
            "level_next": "13.75",
            "song_name": 123,
            "artist": "Y",
            "clip_id": "New_7",
            "play_count": "4",
            # 舊存檔的 levels 要由 load_config_with_types 拆成三個標量欄位
            "levels": {"CN": 13.5, "JP": 14.0},
        }]

        self.assertTrue(data_utils.save_config_with_types(path, source))
        self.assertTrue(os.path.isfile(path))

        loaded = data_utils.load_config_with_types(path)
        self.assertIsInstance(loaded, list)
        self.assertEqual(len(loaded), 1)
        record = loaded[0]

        self.assertIsInstance(record["id"], int)
        self.assertEqual(record["id"], 7)
        self.assertIsInstance(record["score"], int)
        self.assertEqual(record["score"], 990000)
        self.assertIsInstance(record["level_index"], int)
        self.assertEqual(record["level_index"], 3)
        self.assertIsInstance(record["rating"], float)
        self.assertEqual(record["rating"], 16.25)
        self.assertIsInstance(record["level_next"], float)
        self.assertEqual(record["level_next"], 13.75)
        self.assertIsInstance(record["song_name"], str)
        self.assertEqual(record["song_name"], "123")
        self.assertIsInstance(record["play_count"], int)
        self.assertEqual(record["play_count"], 4)

        # levels 被拆開後不再留在記錄裡；三服欄位由舊 levels 補齊
        self.assertNotIn("levels", record)
        self.assertEqual(record["level_cn"], 13.5)
        self.assertEqual(record["level_jp"], 14.0)
        self.assertIsNone(record["level_int"])

        # 寫入端不應改動呼叫方資料
        self.assertEqual(source[0]["levels"], {"CN": 13.5, "JP": 14.0})
        self.assertEqual(source[0]["id"], "7")

    def test_save_turns_nan_into_json_null(self):
        path = self._path("nan.json")
        self.assertTrue(data_utils.save_config_with_types(path, [{
            "id": 1,
            "score": 100,
            "play_count": float("nan"),
            "full_combo": float("nan"),
        }]))

        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("NaN", text)
        self.assertIn('"play_count": null', text)
        self.assertIn('"full_combo": null', text)

        # 讀回時 null 要落成 None，而不是 0 或字串
        loaded = data_utils.load_config_with_types(path)
        self.assertIsNone(loaded[0]["play_count"])
        self.assertIsNone(loaded[0]["full_combo"])
        self.assertEqual(loaded[0]["score"], 100)

    def test_load_bad_json_raises_load_config_failed(self):
        path = self._path("broken.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("这不是 JSON {")
        # 舊契約失敗回 []；新契約必須拋，讓呼叫方接不到空清單
        with self.assertRaises(CoreError) as caught:
            data_utils.load_config_with_types(path)
        self.assertEqual(caught.exception.code, "load_config_failed")
        self.assertIn("加载数据失败", caught.exception.message)

    def test_load_missing_path_raises_load_config_failed(self):
        missing = os.path.join(self._tmp, "no_such_dir", "config.json")
        with self.assertRaises(CoreError) as caught:
            data_utils.load_config_with_types(missing)
        self.assertEqual(caught.exception.code, "load_config_failed")

    def test_save_bad_path_raises_save_config_failed(self):
        # 父目錄不存在 => 寫不進去，必須拋而不是回 False
        target = os.path.join(self._tmp, "no_such_dir", "config.json")
        with self.assertRaises(CoreError) as caught:
            data_utils.save_config_with_types(target, [{"id": 1}])
        self.assertEqual(caught.exception.code, "save_config_failed")
        self.assertIn("保存数据失败", caught.exception.message)
        self.assertFalse(os.path.exists(target))


class SaveSongDataTest(unittest.TestCase):
    """save_song_data：只回 (data, message)，落盤不碰 session。"""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="datautils_save_song_")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)

    def _paths(self, name="b30_config.json"):
        return {"data_file": os.path.join(self._tmp, name)}

    def test_returns_data_and_message_and_persists(self):
        data = [{
            "id": 1,
            "level_index": 3,
            "song_name": "Alpha",
            "artist": "A",
            "score": 990000,
            "rating": 16.25,
            "levels": {"CN": 13.5, "JP": 14.0},
        }]
        save_paths = self._paths()

        # should_rerun 保留只為簽名相容，傳 False 也要能落盤（沒有 rerun 可做）
        returned, message = data_utils.save_song_data(data, save_paths, "保存成功", should_rerun=False)

        self.assertIs(returned, data)
        self.assertEqual(message, "保存成功")
        self.assertTrue(os.path.isfile(save_paths["data_file"]))

        on_disk = paths.load_config(save_paths["data_file"])
        self.assertEqual(on_disk, returned)
        # 落盤前已把舊 levels 拆成標量欄位
        self.assertNotIn("levels", on_disk[0])
        self.assertEqual(on_disk[0]["level_cn"], 13.5)
        self.assertEqual(on_disk[0]["level_jp"], 14.0)
        # 回傳的資料本身也被 migrate 過（呼叫方拿到的是可再編輯的形狀）
        self.assertEqual(returned[0]["level_cn"], 13.5)

    def test_signature_keeps_should_rerun_for_compat(self):
        parameters = inspect.signature(data_utils.save_song_data).parameters
        self.assertIn("should_rerun", parameters)
        self.assertIs(parameters["should_rerun"].default, True)

    def test_write_failure_raises_save_config_failed(self):
        save_paths = {"data_file": os.path.join(self._tmp, "no_such_dir", "b30_config.json")}
        with self.assertRaises(CoreError) as caught:
            data_utils.save_song_data([{"id": 1}], save_paths, "保存成功")
        self.assertEqual(caught.exception.code, "save_config_failed")


class GenVideoConfigTest(unittest.TestCase):
    """gen_video_config：on_warning 回呼、main 順序、素材路徑與寫盤。"""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="datautils_video_cfg_")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.images = self._mkdir("images")
        self.videos = self._mkdir("videos")
        self.output = os.path.join(self._tmp, "video_configs.json")
        # 第一首素材齊全；第二首刻意缺圖、缺影片
        _write_bytes(os.path.join(self.images, "New_10.png"))
        _write_bytes(os.path.join(self.videos, "1001-MASTER.mp4"))

    def _mkdir(self, name):
        path = os.path.join(self._tmp, name)
        os.makedirs(path, exist_ok=True)
        return path

    @staticmethod
    def _song(song_id, clip_id, level_index=3):
        return {
            "id": song_id,
            "clip_id": clip_id,
            "song_name": f"Song{song_id}",
            "artist": "Artist",
            "level": 13.5,
            "level_next": 13.8,
            "level_cn": 13.5,
            "level_jp": 14.0,
            "level_int": None,
            "level_index": level_index,
            "score": 1000000,
            "rating": 16.5,
            "full_combo": "fullcombo",
            "full_chain": None,
        }

    def test_main_order_paths_and_warnings(self):
        # 輸入故意打亂；輸出應是 N20 → B30 倒序（New 組在 Best 組之前）
        songs = [self._song(1002, "Best_2"), self._song(1001, "New_10")]
        warnings = []

        config = data_utils.gen_video_config(
            songs, self.images, self.videos, self.output,
            clip_start_interval=(3, 8), clip_play_time=10,
            default_comment_placeholders=False,
            on_warning=warnings.append,
        )

        self.assertEqual(set(config), {"intro", "ending", "main"})
        self.assertEqual(len(config["intro"]), 1)
        self.assertEqual(len(config["ending"]), 1)
        self.assertEqual(len(config["main"]), 2)
        self.assertEqual([clip["id"] for clip in config["main"]], [1001, 1002])

        with_artifacts, without_artifacts = config["main"]
        self.assertEqual(with_artifacts["clip_id"], "New_10")
        self.assertEqual(with_artifacts["main_image"],
                         os.path.normpath(os.path.join(self.images, "New_10.png")))
        self.assertEqual(with_artifacts["video"],
                         os.path.normpath(os.path.join(self.videos, "1001-MASTER.mp4")))
        self.assertIsNone(with_artifacts["full_image"])
        self.assertEqual(with_artifacts["level"], 13.5)
        self.assertEqual(with_artifacts["level_next"], 14.0)
        self.assertEqual(with_artifacts["level_index"], 3)
        self.assertEqual(with_artifacts["duration"], 10)
        self.assertEqual(with_artifacts["end"], with_artifacts["start"] + 10)
        self.assertGreaterEqual(with_artifacts["start"], 3)
        self.assertLessEqual(with_artifacts["start"], 8)
        self.assertEqual(with_artifacts["text"], "")

        # 缺檔的兩條路徑要落成空字串（下游靠空字串判缺素材）
        self.assertEqual(without_artifacts["main_image"], "")
        self.assertEqual(without_artifacts["video"], "")

        # 缺檔警告走 on_warning，不再碰 UI
        self.assertEqual(warnings, [
            "图片不存在: Best_2.png",
            "视频不存在: 1002-MASTER.mp4",
        ])

        # 回傳的 config 已寫進 output_file，內容一致
        self.assertTrue(os.path.isfile(self.output))
        self.assertEqual(paths.load_config(self.output), config)

    def test_without_warning_callback_logs_and_does_not_raise(self):
        songs = [self._song(1001, "New_10"), self._song(1002, "Best_2")]
        captured = io.StringIO()
        with redirect_stdout(captured):
            config = data_utils.gen_video_config(
                songs, self.images, self.videos, self.output, None, None, None)
        self.assertEqual(len(config["main"]), 2)
        log = captured.getvalue()
        self.assertIn("[!] 图片不存在: Best_2.png", log)
        self.assertIn("[!] 视频不存在: 1002-MASTER.mp4", log)

    def test_relative_material_paths_keep_relative_form(self):
        # 素材路徑是 join 出來的字串（存檔格式照舊），不強制轉絕對路徑
        with mock.patch.object(data_utils, "is_artifact_valid", return_value=True):
            config = data_utils.gen_video_config(
                [self._song(1001, "New_10")], "imgs", "vids", self.output,
                (3, 8), 10, False)
        main = config["main"][0]
        self.assertEqual(main["main_image"], os.path.normpath(os.path.join("imgs", "New_10.png")))
        self.assertFalse(os.path.isabs(main["main_image"]))
        self.assertEqual(main["video"], os.path.normpath(os.path.join("vids", "1001-MASTER.mp4")))
        self.assertFalse(os.path.isabs(main["video"]))

    def test_inverted_interval_normalized_and_placeholder_text(self):
        with mock.patch.object(data_utils, "is_artifact_valid", return_value=True):
            config = data_utils.gen_video_config(
                [self._song(1001, "New_10")], self.images, self.videos, self.output,
                clip_start_interval=(9, 4), clip_play_time=7,
                default_comment_placeholders=True)
        main = config["main"][0]
        # 起點區間反了就退化成單點（(4, 4)），不是拋錯
        self.assertEqual(main["start"], 4)
        self.assertEqual(main["duration"], 7)
        self.assertEqual(main["end"], 11)
        self.assertEqual(config["intro"][0]["text"], "【请填写前言部分】")
        self.assertEqual(config["ending"][0]["text"], "【请填写后记部分】")
        self.assertEqual(main["text"], "【请填写 Best50 评价（不支持显示 Emoji）】")


class MergeB50DataTest(unittest.TestCase):
    """merge_b50_data：同鍵保留舊影片資訊，長度不一致回新資料。"""

    def test_same_key_keeps_old_video_info_but_new_basic_info(self):
        new_data = [{"id": 1, "level_index": 3, "song_name": "Alpha", "score": 100}]
        old_match = {"video_id": "v1", "p_index": 1, "source": "bilibili"}
        old_list = [{"video_id": "v1", "p_index": 1}]
        old_data = [{"id": 1, "level_index": 3, "song_name": "Alpha", "score": 90,
                     "video_info_list": old_list, "video_info_match": old_match}]

        merged, update_count = data_utils.merge_b50_data(new_data, old_data)

        self.assertEqual(len(merged), 1)
        # 基本資訊用新的
        self.assertEqual(merged[0]["score"], 100)
        # 影片相關沿用舊的
        self.assertEqual(merged[0]["video_info_list"], old_list)
        self.assertEqual(merged[0]["video_info_match"], old_match)
        # 記錄有變化 => 算 1 條更新
        self.assertEqual(update_count, 1)

    def test_identical_records_report_zero_updates(self):
        old_data = [{"id": 1, "level_index": 3, "song_name": "Alpha", "score": 100,
                     "video_info_list": [{"video_id": "v1"}],
                     "video_info_match": {"video_id": "v1"}}]
        new_data = [{"id": 1, "level_index": 3, "song_name": "Alpha", "score": 100}]

        merged, update_count = data_utils.merge_b50_data(new_data, old_data)

        self.assertEqual(merged, old_data)
        self.assertEqual(update_count, 0)

    def test_length_mismatch_returns_new_data(self):
        new_data = [{"id": 1, "level_index": 3, "score": 100},
                    {"id": 2, "level_index": 4, "score": 200}]
        old_data = [{"id": 1, "level_index": 3, "score": 90,
                     "video_info_list": [{"video_id": "v1"}],
                     "video_info_match": {"video_id": "v1"}}]

        merged, update_count = data_utils.merge_b50_data(new_data, old_data)

        self.assertIs(merged, new_data)
        self.assertEqual(update_count, 0)
        # 走「整份換新」時不會混入舊影片欄位
        for record in merged:
            self.assertNotIn("video_info_match", record)

    def test_unmatched_key_gets_empty_video_fields(self):
        new_data = [{"id": 2, "level_index": 3, "song_name": "Beta", "score": 100}]
        old_data = [{"id": 1, "level_index": 3, "song_name": "Alpha", "score": 90,
                     "video_info_list": [{"video_id": "v1"}],
                     "video_info_match": {"video_id": "v1"}}]

        merged, update_count = data_utils.merge_b50_data(new_data, old_data)

        self.assertEqual(merged[0]["video_info_list"], [])
        self.assertEqual(merged[0]["video_info_match"], {})
        self.assertEqual(update_count, 1)


class SortVideoFilesTest(unittest.TestCase):
    """sort_video_files：'數字_描述.mp4' 的數字排序與格式守門。"""

    def test_sorts_numerically_not_lexicographically(self):
        # 字典序會排成 10, 11, 9；數字序要排成 9, 10, 11
        files = ["10_b.mp4", "11_c.mp4", "9_a.mp4"]
        self.assertEqual(data_utils.sort_video_files(files),
                         ["9_a.mp4", "10_b.mp4", "11_c.mp4"])

    def test_shuffled_consecutive_files(self):
        files = ["3_c.mp4", "1_a.mp4", "2_b.mp4"]
        self.assertEqual(data_utils.sort_video_files(files),
                         ["1_a.mp4", "2_b.mp4", "3_c.mp4"])

    def test_invalid_names_are_skipped(self):
        # 中間那個沒有數字開頭 => 跳過；剩下的編號仍連續
        files = ["1_a.mp4", "x_b.mp4", "2_c.mp4"]
        self.assertEqual(data_utils.sort_video_files(files), ["1_a.mp4", "2_c.mp4"])

    def test_no_valid_file_raises(self):
        with self.assertRaises(ValueError) as caught:
            data_utils.sort_video_files(["a.mp4", "b_1.txt", "2_副本.mp4"])
        self.assertIn("没有找到任何符合格式的视频文件", str(caught.exception))

    def test_gap_in_numbers_raises(self):
        with self.assertRaises(ValueError) as caught:
            data_utils.sort_video_files(["1_a.mp4", "3_c.mp4"])
        self.assertIn("不连续", str(caught.exception))


TITLES = {22000: "CHUNITHM LUMINOUS", 23000: "CHUNITHM VERSE"}

LXNS_SONGS = [
    {"id": 1, "title": "Alpha", "artist": "A", "genre": "ORIGINAL", "version": 22000,
     "aliases": ["アルファ"],
     "difficulties": [{"difficulty": 2, "level": "13+", "note_designer": "ND1"}]},
    {"id": 2, "title": "Beta", "artist": "B", "genre": "VARIETY", "version": 23000,
     "difficulties": [{"difficulty": 3, "level": "14", "note_designer": "ND2"}]},
]

FISH_MUSIC = [
    {"id": 11, "basic_info": {"artist": "FA", "genre": "FG", "from": "CHUNITHM VERSE"},
     "charts": [{"charter": "C0"}]},
    {"id": 12, "basic_info": {"artist": "FB", "genre": "OG", "from": "CHUNITHM LUMINOUS"},
     "charts": []},
]


class CnFilterTest(unittest.TestCase):
    """cn_filter_assets／cn_filter_options：用假曲庫驗形狀；缺檔回空不炸。"""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="datautils_cn_filter_")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.songs_path = _write_json(os.path.join(self._tmp, "all_music_infos.json"), LXNS_SONGS)
        self.fish_path = _write_json(os.path.join(self._tmp, "fish_music_data.json"), FISH_MUSIC)
        self.latest_path = _write_json(os.path.join(self._tmp, "fish_latest_version.json"),
                                       {"version": ["CHUNITHM VERSE"]})
        self._patchers = []
        # 曲庫路徑與版本表都固定在 temp 假資料上，不讀本機 music_datasets
        self._patch(data_utils, "music_info_path", self.songs_path)
        self._patch(data_utils, "fish_music_info_path", self.fish_path)
        self._patch(data_utils, "fish_latest_version_path", self.latest_path)
        self._patch(data_utils, "cn_version_titles", lambda: dict(TITLES))

    def tearDown(self) -> None:
        for patcher in reversed(self._patchers):
            patcher.stop()

    def _patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self._patchers.append(patcher)

    def _use_missing_library(self):
        self._patch(data_utils, "music_info_path",
                    os.path.join(self._tmp, "missing", "all_music_infos.json"))
        self._patch(data_utils, "fish_music_info_path",
                    os.path.join(self._tmp, "missing", "fish_music_data.json"))
        self._patch(data_utils, "fish_latest_version_path",
                    os.path.join(self._tmp, "missing", "fish_latest_version.json"))
        self._patch(data_utils, "cn_version_titles", lambda: {})

    def test_lxns_assets_shape(self):
        assets = data_utils.cn_filter_assets("lxns")
        self.assertEqual(set(assets), {
            "song_index", "alias_index", "new_versions", "new_versions_ahead",
            "version_titles", "new_versions_authoritative"})
        self.assertEqual(sorted(assets["song_index"]), [1, 2])
        self.assertEqual(assets["alias_index"], {1: ["アルファ"], 2: []})
        # 新曲版本逐檔跟水魚 latest_version 對齊（不是猜最高兩檔）
        self.assertEqual(assets["new_versions"], [23000])
        self.assertEqual(assets["new_versions_ahead"], [])
        self.assertTrue(assets["new_versions_authoritative"])
        self.assertEqual(assets["version_titles"], TITLES)

    def test_lxns_options_shape(self):
        options = data_utils.cn_filter_options("lxns", data_utils.cn_filter_assets("lxns"))
        self.assertEqual(options["genre"], ["ORIGINAL", "VARIETY"])
        self.assertEqual(options["artist"], ["A", "B"])
        self.assertEqual(options["charter"], ["ND1", "ND2"])
        # 版本按"代"分組（22000/23000 各成一代），選中後再由 UI 展開成檔位
        self.assertEqual(options["version"], [22, 23])
        self.assertEqual(options["version_members"], {22: [22000], 23: [23000]})
        self.assertEqual(options["version_flat"], [22000, 23000])
        self.assertEqual(options["version_labels"], TITLES)
        # 代號 -> 顯示標籤（單一成員時只放標題，不加"（含 …）"後綴）
        self.assertEqual(options["version_group_labels"],
                         {22: "CHUNITHM LUMINOUS", 23: "CHUNITHM VERSE"})

    def test_fish_assets_and_options_shape(self):
        assets = data_utils.cn_filter_assets("fish")
        self.assertEqual(set(assets), {
            "chart_index", "alias_index", "latest_versions", "version_titles"})
        self.assertEqual(sorted(assets["chart_index"]), [11, 12])
        self.assertEqual(assets["alias_index"], {1: ["アルファ"], 2: []})
        self.assertEqual(assets["latest_versions"], ["CHUNITHM VERSE"])
        self.assertEqual(assets["version_titles"], TITLES)

        options = data_utils.cn_filter_options("fish", assets)
        self.assertEqual(options["genre"], ["FG", "OG"])
        self.assertEqual(options["artist"], ["FA", "FB"])
        self.assertEqual(options["charter"], ["C0"])
        self.assertEqual(options["version"], [22, 23])
        self.assertEqual(options["version_members"],
                         {22: ["CHUNITHM LUMINOUS"], 23: ["CHUNITHM VERSE"]})
        self.assertEqual(options["version_flat"], ["CHUNITHM LUMINOUS", "CHUNITHM VERSE"])
        self.assertEqual(options["version_labels"]["CHUNITHM VERSE"], "CHUNITHM VERSE")

    def test_missing_library_returns_empty_not_crash(self):
        self._use_missing_library()

        lxns_assets = data_utils.cn_filter_assets("lxns")
        self.assertEqual(lxns_assets["song_index"], {})
        self.assertEqual(lxns_assets["alias_index"], {})
        self.assertEqual(lxns_assets["new_versions"], [])
        self.assertEqual(lxns_assets["new_versions_ahead"], [])
        self.assertEqual(lxns_assets["version_titles"], {})
        self.assertFalse(lxns_assets["new_versions_authoritative"])
        # 曲庫缺失時下拉選項回 None（UI 據此置灰，不是報錯）
        self.assertIsNone(data_utils.cn_filter_options("lxns", lxns_assets))
        self.assertIsNone(data_utils.cn_filter_options("lxns", {}))

        fish_assets = data_utils.cn_filter_assets("fish")
        self.assertIsNone(fish_assets["chart_index"])
        self.assertIsNone(fish_assets["latest_versions"])
        self.assertIsNone(data_utils.cn_filter_options("fish", fish_assets))
        self.assertIsNone(data_utils.cn_filter_options("fish", None))


class ReExportTest(unittest.TestCase):
    """搬檔後保留的舊 import 路徑必須是同一函式物件，不是複製實作。"""

    def test_reexports_are_same_objects(self):
        self.assertIs(data_utils.video_clip_name, video_cache.video_clip_name)
        self.assertIs(data_utils.cn_version_titles, music_meta.cn_version_titles)
        self.assertEqual(data_utils.video_clip_name.__module__, "core.video_cache")
        self.assertEqual(data_utils.cn_version_titles.__module__, "core.music_meta")

    def test_reexported_clip_name_still_works(self):
        # `from core.data_utils import video_clip_name` 的舊呼叫路徑要維持可用
        self.assertEqual(data_utils.video_clip_name({"id": 7, "level_index": 3}), "7-MASTER")
        self.assertEqual(data_utils.video_clip_name({"id": 8, "level_index": 4}), "8-ULTIMA")


class UnifiedIntlLibraryTest(unittest.TestCase):
    """新制 meta + data（縮寫難度鍵）國際服：定數查詢、Best30 / New20 與向下相容。"""

    MIRROR = "https://chuni-data-mirror.oss-cn-hongkong.aliyuncs.com/chunithm/"

    @staticmethod
    def _chart(const):
        return {"level": const, "const": const, "maxcombo": 500, "is_const_unknown": 0}

    def _write(self, base, name, payload):
        with open(os.path.join(base, "music_datasets", name), "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)

    def _setup_fixture(self, base):
        self._write(base, "all_music_infos.json", [])
        jp_songs = [
            {"meta": {"id": "jpA", "idx": "101", "title": "Song A",
                      "version": "TESTVER", "deleted": False},
             "data": {"MAS": self._chart(14.0)}},
            {"meta": {"id": "jpDel", "idx": "102", "title": "Deleted Song",
                      "version": "TESTVER", "deleted": True},
             "data": {"MAS": self._chart(13.3)}},
            {"meta": {"id": "jpOld", "idx": "103", "title": "Old Song",
                      "version": "OLDVER", "deleted": False},
             "data": {"MAS": self._chart(12.0)}},
        ]
        intl_songs = [
            {"meta": {"id": "intA", "idx": "101", "title": "Song A",
                      "version": "TESTVER", "deleted": False},
             "data": {"BAS": self._chart(4.0), "MAS": self._chart(14.0)}},
            {"meta": {"id": "intDel", "idx": "102", "title": "Deleted Song",
                      "version": "TESTVER", "deleted": True},
             "data": {"MAS": self._chart(13.3)}},
            {"meta": {"id": "intOld", "idx": "103", "title": "Old Song",
                      "version": "OLDVER", "deleted": False},
             "data": {"MAS": self._chart(12.0)}},
            # 本機尚未更新的舊式 {title, difficulty} 也要能讀出來
            {"id": "104", "title": "Legacy Flat", "artist": "Legacy Artist",
             "difficulty": {"MASTER": "13.7"}, "version": "OLDVER"},
            {"meta": {"id": "intUpper", "idx": "201", "title": "FLOWER",
                      "version": "OLDVER", "deleted": False},
             "data": {"MAS": self._chart(13.5)}},
            {"meta": {"id": "intLower", "idx": "202", "title": "Flower",
                      "version": "OLDVER", "deleted": False},
             "data": {"MAS": self._chart(12.5)}},
        ]
        self._write(base, "jp_songs_info.json", jp_songs)
        self._write(base, "intl_songs_info.json", intl_songs)
        self._write(base, "sheet_sync_meta.json", {
            "int_col_used": "TESTVER", "int_version": "TESTVER",
            "jp_col_used": "TESTVER", "jp_version": "TESTVER",
        })
        return jp_songs, intl_songs

    def test_new_format_const_lookup_best30_and_deleted_not_in_new20(self):
        with _temp_data_root("datautils_intl_new_") as base:
            jp_songs, intl_songs = self._setup_fixture(base)

            records = [
                {"title": "Song A", "difficulty": "MASTER", "score": 1009000},
                {"title": "Deleted Song", "difficulty": "MASTER", "score": 1009500},
                {"title": "Old Song", "difficulty": "MASTER", "score": 990000},
                {"title": "Legacy Flat", "difficulty": "MASTER", "score": 980000},
            ]
            result = page_utils.records_to_best_new(records, region="INT")
            self.assertEqual([r["title"] for r in result["new"]], ["Song A"])
            best_titles = [r["title"] for r in result["best"]]
            # 已刪曲仍以最後定數 13.3 算 rating，且排進 Best 30（最高分先）
            self.assertEqual(best_titles[0], "Deleted Song")
            self.assertIn("Old Song", best_titles)
            self.assertIn("Legacy Flat", best_titles)
            self.assertNotIn("Deleted Song", [r["title"] for r in result["new"]])
            self.assertEqual(result["_missing_levels"], 0)

            indexes = page_utils.build_song_indexes([], jp_songs, intl_songs)
            _, deleted_levels = page_utils.lookup_song_fields(
                "102", "Deleted Song", 3, indexes, cn_by_title=True)
            self.assertAlmostEqual(deleted_levels["INT"], 13.3)
            self.assertAlmostEqual(deleted_levels["JP"], 13.3)
            _, legacy_levels = page_utils.lookup_song_fields(
                "104", "Legacy Flat", 3, indexes, cn_by_title=True)
            self.assertAlmostEqual(legacy_levels["INT"], 13.7)
            # 同名不同大小寫各自命中，不互蓋
            _, flower_upper = page_utils.lookup_song_fields(
                None, "FLOWER", 3, indexes, cn_by_title=True)
            _, flower_lower = page_utils.lookup_song_fields(
                None, "Flower", 3, indexes, cn_by_title=True)
            self.assertAlmostEqual(flower_upper["INT"], 13.5)
            self.assertAlmostEqual(flower_lower["INT"], 12.5)

            # Metadata 讀取（music_meta）也支援新制國際服與舊式扁平檔
            with mock.patch.object(music_meta, "DATA_ROOT", base):
                deleted_default = music_meta.lookup_song_manual_defaults(
                    "Deleted Song", 3, region="INT")
                self.assertAlmostEqual(deleted_default["level"], 13.3)
                legacy_default = music_meta.lookup_song_manual_defaults(
                    "Legacy Flat", 3, region="INT")
                self.assertAlmostEqual(legacy_default["level"], 13.7)
                self.assertAlmostEqual(
                    music_meta.lookup_song_manual_defaults("FLOWER", 3, region="INT")["level"],
                    13.5)
                self.assertAlmostEqual(
                    music_meta.lookup_song_manual_defaults("Flower", 3, region="INT")["level"],
                    12.5)
                self.assertIn("FLOWER", music_meta.list_song_titles())
                self.assertIn("Flower", music_meta.list_song_titles())


class MirrorStatusManifestTest(unittest.TestCase):
    """狀態檢查以 OSS manifest.json（更新時間、版本、曲目數）為準，不再讀舊 meta。"""

    MIRROR = "https://chuni-data-mirror.oss-cn-hongkong.aliyuncs.com/chunithm/"

    @staticmethod
    def _router(routes, requested):
        def fake_urlopen(req, timeout=None):
            url = getattr(req, "full_url", req)
            requested.append(url)
            if url not in routes:
                raise AssertionError(f"未預期的 URL 請求: {url}")
            value = routes[url]
            if isinstance(value, BaseException):
                raise value
            if isinstance(value, _FakeResponse):
                return value
            return _FakeResponse(value, status=200)

        return fake_urlopen

    def test_fetch_manifest_status_and_display(self):
        with _workspace_temp_dir("datautils_status_") as base:
            music = os.path.join(base, "music_datasets")
            os.makedirs(music, exist_ok=True)
            jp_path = os.path.join(music, "jp_songs_info.json")
            intl_path = os.path.join(music, "intl_songs_info.json")
            status_dir = os.path.join(music, "status")
            with open(jp_path, "w", encoding="utf-8") as f:
                json.dump([
                    {"meta": {"id": "a", "idx": "1", "title": "A", "deleted": False},
                     "data": {"MAS": {"const": 13.0}}},
                    {"meta": {"id": "b", "idx": "2", "title": "B", "deleted": True},
                     "data": {"MAS": {"const": 12.0}}},
                ], f, ensure_ascii=False)
            with open(intl_path, "w", encoding="utf-8") as f:
                json.dump([
                    {"meta": {"id": "a", "idx": "1", "title": "A", "deleted": False},
                     "data": {"MAS": {"const": 13.0}}},
                ], f, ensure_ascii=False)
            manifest = {
                "updated_at": "2026-12-15T15:29:30Z",
                "jp_version": "XVERSE PLUS",
                "int_version": "XVERSE",
                "same_version": False,
                "jp_songs_count": 2,
                "intl_songs_count": 1,
                "jp_deleted_count": 1,
                "intl_deleted_count": 0,
            }
            requested = []
            routes = {self.MIRROR + "manifest.json": manifest}

            patch_prefix = {
                "status_local_path": os.path.join(status_dir, "local.json"),
                "status_sources_path": os.path.join(status_dir, "sources.json"),
                "status_versions_path": os.path.join(status_dir, "versions.json"),
                "music_status_dir": status_dir,
                "jp_music_info_path": jp_path,
                "intl_music_info_path": intl_path,
                "music_info_path": os.path.join(music, "all_music_infos.json"),
                "fish_music_info_path": os.path.join(music, "fish_music_data.json"),
                "LIBRARY_ROWS": (
                    ("国际服", "国际服定数", intl_path, "国际服曲库", "intl"),
                    ("日服", "日服定数与版本参照", jp_path, "日服曲库", "jp"),
                ),
            }
            with mock.patch.multiple(data_utils, **patch_prefix), mock.patch.object(
                data_utils, "music_data_gaps", return_value=([], [])
            ), mock.patch.object(
                sheet_constant_sync, "read_sheet_sync_meta", return_value={}
            ), mock.patch("urllib.request.urlopen", self._router(routes, requested)):
                state = data_utils.fetch_mirror_status()
                self.assertEqual(requested, [self.MIRROR + "manifest.json"])
                self.assertIsNotNone(state)
                self.assertEqual(state["updated_at"], manifest["updated_at"])
                self.assertEqual(state["jp_version"], "XVERSE PLUS")
                self.assertEqual(state["jp_songs_count"], 2)
                self.assertEqual(state["intl_songs_count"], 1)
                self.assertFalse(any(url.endswith(".meta.json") for url in requested))

                status = data_utils.music_library_status()

            table = status["table"]
            rows = status["rows"]
            text = table + "\n" + "\n".join(" | ".join(r) for r in rows)
            self.assertNotIn("定数表", text)
            self.assertNotIn("(定数表)", text)
            self.assertIn("香港 OSS 鏡像", text)
            self.assertIn("chuni-data-mirror.oss-cn-hongkong.aliyuncs.com", text)
            self.assertIn("XVERSE PLUS", text)
            self.assertIn("XVERSE", text)
            self.assertIn("2 首", text)
            self.assertIn("1 首", text)
            expected_time = data_utils._fmt_manifest_time(manifest["updated_at"])
            self.assertIn(expected_time, text)
            self.assertEqual(rows[0][0], "国际服")
            self.assertEqual(rows[0][2], "1")
            self.assertEqual(rows[1][0], "日服")
            self.assertEqual(rows[1][2], "2")
            self.assertIsInstance(status["table"], str)


class DataUtilsBoundaryTest(unittest.TestCase):
    """架構守門：資料層不准回頭 import UI 框架或舊 utils 套件。"""

    def test_no_ui_or_legacy_imports(self):
        with open(DATA_UTILS_FILE, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=DATA_UTILS_FILE)

        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    roots.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level:  # 相對 import，不關外部框架
                    continue
                module = (node.module or "").split(".")[0]
                if module:
                    roots.add(module)

        self.assertEqual(roots & FORBIDDEN, set(),
                         "core/data_utils.py 不准 import streamlit／nicegui／utils")


if __name__ == "__main__":
    unittest.main()
