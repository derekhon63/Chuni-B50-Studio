"""B50 存檔編輯與版本切換 core 層（`core/b50_edit_ops.py`）的契約測試。

全部零真實存檔、零曲庫：存檔用 `tempfile` 現造，三服曲庫用假的 `build_song_indexes`。
涵蓋：

- `load_b50_records`：原樣回傳、缺檔／壞檔／形狀錯的錯誤碼。
- `update_b50_record`：改分重算 Rating（與 `calculate_rating` 對照）、改難度後
  `apply_record_levels` 生效、重複 clip_id 被擋且 `b30_config.json` 位元組不變、
  未知 patch 鍵、index／score 越界、schema 不過時一個位元組都不寫。
- `list_versions_with_active`：版本清單與 `b50_version` 回讀、缺檔／壞檔不拋。
- `switch_b50_version`：主軌重建、編輯欄位按 `(id, level_index)` 搬移、非 `Best_`/`New_`
  片段接在後方、片頭片尾保留、備份檔存在、`b50_version` 寫入；版本不存在／新主軌為空
  時正式配置不動。
- 架構守門：AST 掃 `core/b50_edit_ops.py`，不得 import UI／下載／subprocess 模組。
- 資料根與 cwd 分離：`CHUGEN_DATA_ROOT != cwd` 時，四個入口的相對 save_paths 都錨在
  資料根，cwd 同名誘餌檔不被讀寫。
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import b50_edit_ops, page_utils, paths, timeline_ops  # noqa: E402
from core.contracts import CoreError  # noqa: E402

FORBIDDEN = {"nicegui", "streamlit", "yt_dlp", "subprocess"}


# --------------------------------------------------------------------- 假曲庫

def _song_indexes() -> dict:
    """兩首歌的假三服曲庫：國服按 id、日服／國際服按曲名（與真曲庫同一形狀）。"""
    cn = [
        {"id": 1, "title": "曲一", "artist": "曲師一",
         "difficulties": [{"difficulty": 3, "level_value": 14.5},
                          {"difficulty": 4, "level_value": 15.0}]},
        {"id": 2, "title": "曲二", "artist": "曲師二",
         "difficulties": [{"difficulty": 2, "level_value": 13.0},
                          {"difficulty": 3, "level_value": 13.5}]},
    ]
    jp = [
        {"meta": {"id": 1, "title": "曲一", "artist": "曲師一"},
         "data": {"MASTER": {"const": 14.6}, "ULTIMA": {"const": 15.1}}},
        {"meta": {"id": 2, "title": "曲二", "artist": "曲師二"},
         "data": {"EXPERT": {"const": 13.1}, "MASTER": {"const": 13.6}}},
    ]
    intl = [
        {"id": 1, "title": "曲一", "artist": "曲師一",
         "difficulty": {"MASTER": 14.4, "ULTIMA": 14.9}},
        {"id": 2, "title": "曲二", "artist": "曲師二",
         "difficulty": {"EXPERT": 13.2, "MASTER": 13.7}},
    ]
    return page_utils.build_song_indexes(cn, jp, intl)


def _record(clip_id: str, song_id: int, level_index: int = 3,
            score: int = 1_009_000) -> dict:
    return {
        "clip_id": clip_id,
        "id": song_id,
        "song_name": "曲一" if song_id == 1 else "曲二",
        "artist": "曲師",
        "score": score,
        "rating": 16.0,
        "level_index": level_index,
        "level_cn": 13.0,
        "level_jp": 13.1,
        "level_int": 13.2,
        "level": 13.0,
        "level_next": 13.0,
        "full_combo": None,
        "full_chain": None,
        "play_count": None,
    }


def _write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)


def _read_json(path: str):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _file_bytes(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


# --------------------------------------------------------------------- 1. 讀成績

class LoadRecordsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp.name)

    def test_returns_records_as_is(self):
        records = [_record("Best_1", 1), {"clip_id": "Best_2", "id": 2,
                                          "song_name": "曲二", "level_index": 2}]
        _write_json(self.paths["data_file"], records)
        loaded = b50_edit_ops.load_b50_records(self.paths)
        self.assertEqual(loaded, records)  # 原樣（不轉型、不過濾、不補欄位）

    def test_missing_file_raises(self):
        with self.assertRaises(CoreError) as ctx:
            b50_edit_ops.load_b50_records(self.paths)
        self.assertEqual(ctx.exception.code, "b50_missing")
        self.assertIn(self.paths["data_file"], ctx.exception.message)

    def test_broken_json_raises(self):
        os.makedirs(os.path.dirname(self.paths["data_file"]), exist_ok=True)
        with open(self.paths["data_file"], "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with self.assertRaises(CoreError) as ctx:
            b50_edit_ops.load_b50_records(self.paths)
        self.assertEqual(ctx.exception.code, "b50_unreadable")

    def test_non_list_raises(self):
        _write_json(self.paths["data_file"], {"main": []})
        with self.assertRaises(CoreError) as ctx:
            b50_edit_ops.load_b50_records(self.paths)
        self.assertEqual(ctx.exception.code, "b50_invalid")

    def test_missing_save_paths_key_raises(self):
        with self.assertRaises(CoreError) as ctx:
            b50_edit_ops.load_b50_records({})
        self.assertEqual(ctx.exception.code, "save_paths_invalid")


# --------------------------------------------------------------------- 2. 改一筆

class UpdateRecordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp.name)
        self.data_file = self.paths["data_file"]
        _write_json(self.data_file, [_record("Best_1", 1), _record("Best_2", 2, 2)])
        # 曲庫索引固定成假的：測試不碰真 music_datasets，rating 也能逐字對照
        patcher = mock.patch.object(b50_edit_ops.version_picker, "load_song_indexes",
                                    side_effect=lambda: _song_indexes())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_score_change_recomputes_rating(self):
        result = b50_edit_ops.update_b50_record(self.paths, 0, {"score": 1_000_000})
        expected = float(page_utils.calculate_rating(1_000_000, 14.5))
        self.assertEqual(result["rating"], expected)
        self.assertTrue(result["ok"])
        self.assertEqual(result["affected_clip_ids"], ["Best_1"])

        on_disk = _read_json(self.data_file)
        self.assertEqual(on_disk[0]["score"], 1_000_000)
        self.assertEqual(on_disk[0]["rating"], expected)
        # 第二筆完全沒被波及
        self.assertEqual(on_disk[1], _record("Best_2", 2, 2))

    def test_changing_level_index_reapplies_three_server_levels(self):
        result = b50_edit_ops.update_b50_record(self.paths, 0, {"level_index": 4})
        record = result["record"]
        # MASTER → ULTIMA：三服定數由曲庫依 id／難度重取（CN 按 id、JP／INT 按曲名）
        self.assertEqual((record["level_cn"], record["level_jp"], record["level_int"]),
                         (15.0, 15.1, 14.9))
        # 國服存檔的 rating 用 CN 定數；level／level_next 跟著換（難度變了）
        self.assertEqual(record["rating"],
                         float(page_utils.calculate_rating(1_009_000, 15.0)))
        self.assertEqual((record["level"], record["level_next"]), (15.0, 15.0))

        on_disk = _read_json(self.data_file)[0]
        self.assertEqual(on_disk["level_index"], 4)
        self.assertEqual((on_disk["level_cn"], on_disk["level_jp"]), (15.0, 15.1))

    def test_existing_level_is_not_wiped_when_song_is_missing_from_library(self):
        # 曲庫查不到這首歌（lookup 回 None）→ 定數退回存檔值，不洗成 None
        with mock.patch.object(b50_edit_ops, "lookup_song_fields",
                               return_value=(None, {"CN": None, "JP": None, "INT": None})):
            result = b50_edit_ops.update_b50_record(self.paths, 0, {"score": 1_005_000})
        record = result["record"]
        self.assertEqual((record["level_cn"], record["level_jp"], record["level_int"]),
                         (13.0, 13.1, 13.2))
        self.assertEqual(record["rating"],
                         float(page_utils.calculate_rating(1_005_000, 13.0)))

    def test_duplicate_clip_id_is_rejected_and_file_untouched(self):
        before = _file_bytes(self.data_file)
        with self.assertRaises(CoreError) as ctx:
            b50_edit_ops.update_b50_record(self.paths, 0, {"clip_id": "Best_2"})
        self.assertEqual(ctx.exception.code, "duplicate_clip_id")
        self.assertIn("Best_2", ctx.exception.message)
        self.assertIn("曲二", ctx.exception.message)  # 要指出撞到哪一筆
        self.assertEqual(_file_bytes(self.data_file), before, "被擋下來時不准寫檔")

    def test_rename_clip_id_reports_old_and_new(self):
        result = b50_edit_ops.update_b50_record(self.paths, 0, {"clip_id": "Other_9"})
        self.assertEqual(result["affected_clip_ids"], ["Best_1", "Other_9"])
        self.assertEqual(_read_json(self.data_file)[0]["clip_id"], "Other_9")

    def test_schema_violation_writes_nothing(self):
        records = _read_json(self.data_file)
        records[1]["song_name"] = ""  # 另一筆本來就不合法
        _write_json(self.data_file, records)
        before = _file_bytes(self.data_file)
        with self.assertRaises(CoreError) as ctx:
            b50_edit_ops.update_b50_record(self.paths, 0, {"score": 1_000_000})
        self.assertEqual(ctx.exception.code, "b30_invalid")
        self.assertEqual(_file_bytes(self.data_file), before)

    def test_unknown_patch_key_is_rejected_and_file_untouched(self):
        before = _file_bytes(self.data_file)
        with self.assertRaises(CoreError) as ctx:
            b50_edit_ops.update_b50_record(self.paths, 0, {"bpm": 200})
        self.assertEqual(ctx.exception.code, "patch_key_invalid")
        self.assertIn("bpm", ctx.exception.message)
        self.assertEqual(_file_bytes(self.data_file), before)

    def test_index_out_of_range(self):
        for bad in (-1, 2, 99, "0", True):
            with self.subTest(index=bad):
                with self.assertRaises(CoreError) as ctx:
                    b50_edit_ops.update_b50_record(self.paths, bad, {"score": 1_000_000})
                self.assertEqual(ctx.exception.code, "index_out_of_range")

    def test_score_out_of_range(self):
        for bad in (1_010_001, -1):
            with self.subTest(score=bad):
                with self.assertRaises(CoreError) as ctx:
                    b50_edit_ops.update_b50_record(self.paths, 0, {"score": bad})
                self.assertEqual(ctx.exception.code, "score_out_of_range")
        for bad in ("1009000", True, 1.5):
            with self.subTest(score=bad):
                with self.assertRaises(CoreError) as ctx:
                    b50_edit_ops.update_b50_record(self.paths, 0, {"score": bad})
                self.assertEqual(ctx.exception.code, "score_invalid")

    def test_other_field_validation(self):
        cases = [
            ({"level_index": 1}, "level_index_invalid"),
            ({"level_index": 3.0}, "level_index_invalid"),
            ({"level": "14.5"}, "level_invalid"),
            ({"clip_id": ""}, "clip_id_invalid"),
            ({"clip_id": 12}, "clip_id_invalid"),
            ({"song_name": "  "}, "song_name_invalid"),
            ({"play_count": -1}, "play_count_invalid"),
            ({"full_combo": 1}, "full_combo_invalid"),
        ]
        for patch, code in cases:
            with self.subTest(patch=patch):
                with self.assertRaises(CoreError) as ctx:
                    b50_edit_ops.update_b50_record(self.paths, 0, patch)
                self.assertEqual(ctx.exception.code, code)

    def test_patch_must_be_mapping_and_not_empty(self):
        for bad in ([("score", 1)], "score=1", None, 42):
            with self.subTest(patch=bad):
                with self.assertRaises(CoreError) as ctx:
                    b50_edit_ops.update_b50_record(self.paths, 0, bad)
                self.assertEqual(ctx.exception.code, "patch_invalid")
        with self.assertRaises(CoreError) as ctx:
            b50_edit_ops.update_b50_record(self.paths, 0, {})
        self.assertEqual(ctx.exception.code, "no_change")


# --------------------------------------------------------------------- 3. 版本清單

class ListVersionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp.name)
        _write_json(self.paths["data_file"], [_record("Best_1", 1)])
        _write_json(self.paths["video_config"], {"intro": [], "main": [], "ending": []})

    def test_lists_versions_and_reads_root_key(self):
        _write_json(os.path.join(os.path.dirname(self.paths["data_file"]), "b30_config_v1.json"),
                    [_record("Best_1", 1)])
        config = _read_json(self.paths["video_config"])
        config["b50_version"] = "v1"
        _write_json(self.paths["video_config"], config)

        state = b50_edit_ops.list_versions_with_active(self.paths)
        self.assertEqual(set(state), {"versions", "active_version"})
        self.assertEqual([item["version"] for item in state["versions"]], ["current", "v1"])
        self.assertEqual(state["active_version"], "v1")

    def test_missing_root_key_and_broken_file_do_not_raise(self):
        state = b50_edit_ops.list_versions_with_active(self.paths)
        self.assertEqual(state["active_version"], "")
        os.remove(self.paths["video_config"])
        state = b50_edit_ops.list_versions_with_active(self.paths)
        self.assertEqual(state["active_version"], "")
        self.assertEqual([item["version"] for item in state["versions"]], ["current"])

    def test_broken_json_does_not_raise(self):
        with open(self.paths["video_config"], "w", encoding="utf-8") as handle:
            handle.write("{broken")
        state = b50_edit_ops.list_versions_with_active(self.paths)
        self.assertEqual(state["active_version"], "")


# --------------------------------------------------------------------- 4. 切換版本

def _main_clip(clip_id: str, song_id: int, level_index: int, *, text: str = "",
               duration: int = 10, start: int = 0, extra: dict | None = None) -> dict:
    clip = {
        "id": song_id, "clip_id": clip_id, "song_name": "曲一" if song_id == 1 else "曲二",
        "artist": "曲師", "level_cn": 14.5, "level_jp": 14.6, "level_int": 14.4,
        "level": 14.5, "level_next": 14.5, "level_index": level_index,
        "score": 1_009_000, "rating": 16.0, "full_combo": None, "full_chain": None,
        "main_image": f"images/background/{clip_id}.png", "full_image": None,
        "video": f"videos/downloads/{song_id}-MASTER.mp4",
        "duration": duration, "start": start, "end": start + duration,
        "text": text,
    }
    clip.update(extra or {})
    return clip


def _oped(section: str, duration: int, text: str) -> dict:
    return {"id": f"{section}_1", "duration": duration, "text": text,
            "bg_page": False, "no_overlay": False, "no_sound": False}


class SwitchVersionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp.name)
        save_dir = os.path.dirname(self.paths["data_file"])
        os.makedirs(save_dir, exist_ok=True)
        # 目前版本：Best_1（曲一 MASTER）＋ New_1（曲二 EXPERT）
        _write_json(self.paths["data_file"], [_record("Best_1", 1),
                                              _record("New_1", 2, 2)])
        # 舊版快照：Best_1（曲一 MASTER）＋ Best_2（id 3 的新曲，舊配置沒有）
        snapshot = [_record("Best_1", 1),
                    {"clip_id": "Best_2", "id": 3, "song_name": "曲三", "artist": "曲師三",
                     "score": 1_000_000, "rating": 15.0, "level_index": 3,
                     "level_cn": 14.0, "level_jp": 14.1, "level_int": 14.2,
                     "level": 14.0, "level_next": 14.0,
                     "full_combo": None, "full_chain": None, "play_count": None}]
        _write_json(os.path.join(save_dir, "b30_config_v1.json"), snapshot)
        # 目前的剪輯配置：片頭／片尾有使用者文字，主軌有編輯過的 Best_1 與一段自訂卡
        self.old_config = {
            "intro": [_oped("intro", 5, "片頭文字")],
            "ending": [_oped("ending", 7, "片尾文字")],
            "main": [
                _main_clip("Best_1", 1, 3, text="舊評論", duration=12, start=4,
                           extra={"overlay_images": [{"id": "ov_1", "path": "x.png",
                                                      "x": 0.5, "y": 0.5,
                                                      "scale": 0.25, "opacity": 1.0}],
                                  "text_segments": [{"start": 0, "end": 12,
                                                     "text": "舊評論"}]}),
                _main_clip("New_1", 2, 2, text="第二首", duration=9),
                _main_clip("Other_1", 9, 3, text="自訂卡", duration=8,
                           extra={"is_other_card": True}),
            ],
        }
        _write_json(self.paths["video_config"], self.old_config)

    def _switch(self, version="v1"):
        return b50_edit_ops.switch_b50_version(self.paths, version)

    def test_rebuilds_main_carries_edits_keeps_extras_and_oped(self):
        result = self._switch("v1")

        self.assertTrue(result["ok"])
        self.assertEqual(result["main_count"], 2)   # 快照重建出的主軌
        self.assertEqual(result["carried"], 1)      # 只有曲一(MASTER)對得上舊配置
        self.assertEqual(result["extras"], 1)       # Other_1 自訂卡
        self.assertEqual(result["b50_version"], "v1")

        saved = _read_json(self.paths["video_config"])
        clip_ids = [clip["clip_id"] for clip in saved["main"]]
        self.assertEqual(len(clip_ids), 3)
        self.assertEqual(clip_ids[-1], "Other_1", "extras 要接在新主軌後面")
        # 舊配置有對位的那一段：編輯欄位搬過去（文字／時長／入出點／貼圖／分段）
        carried = next(clip for clip in saved["main"] if clip["id"] == 1)
        self.assertEqual(carried["text"], "舊評論")
        self.assertEqual((carried["start"], carried["duration"]), (4, 12))
        self.assertEqual(carried["overlay_images"][0]["id"], "ov_1")
        self.assertEqual(carried["text_segments"][0]["text"], "舊評論")
        # 舊配置沒有的新曲（id 3）不搬任何東西，用重建值
        fresh = next(clip for clip in saved["main"] if clip["id"] == 3)
        self.assertEqual(fresh["text"], "")
        # 片頭／片尾照舊配置保留
        self.assertEqual(saved["intro"][0]["text"], "片頭文字")
        self.assertEqual(saved["intro"][0]["duration"], 5)
        self.assertEqual(saved["ending"][0]["text"], "片尾文字")
        # 根鍵記下版本
        self.assertEqual(saved["b50_version"], "v1")

    def test_backup_file_holds_the_previous_config(self):
        before = _read_json(self.paths["video_config"])
        result = self._switch("v1")
        backup = result["backup"]
        self.assertTrue(os.path.isabs(backup))
        self.assertTrue(os.path.isfile(backup))
        self.assertTrue(os.path.basename(backup).startswith("video_configs_backup_"))
        self.assertEqual(os.path.dirname(backup),
                         os.path.dirname(self.paths["video_config"]))
        self.assertEqual(_read_json(backup), before)

    def test_switch_updates_active_version(self):
        self._switch("v1")
        state = b50_edit_ops.list_versions_with_active(self.paths)
        self.assertEqual(state["active_version"], "v1")

    def test_unknown_version_raises_and_keeps_config(self):
        before = _file_bytes(self.paths["video_config"])
        with self.assertRaises(CoreError) as ctx:
            self._switch("v9")
        self.assertEqual(ctx.exception.code, "version_not_found")
        self.assertIn("v9", ctx.exception.message)
        self.assertEqual(_file_bytes(self.paths["video_config"]), before)

    def test_empty_snapshot_raises_and_keeps_config(self):
        _write_json(os.path.join(os.path.dirname(self.paths["data_file"]),
                                 "b30_config_v1.json"), [])
        before = _file_bytes(self.paths["video_config"])
        with self.assertRaises(CoreError) as ctx:
            self._switch("v1")
        self.assertEqual(ctx.exception.code, "version_empty")
        self.assertEqual(_file_bytes(self.paths["video_config"]), before)

    def test_switch_without_existing_config_still_builds(self):
        os.remove(self.paths["video_config"])
        result = self._switch("v1")
        self.assertEqual(result["backup"], "")
        self.assertEqual(result["extras"], 0)
        self.assertEqual(result["carried"], 0)
        saved = _read_json(self.paths["video_config"])
        self.assertEqual(saved["b50_version"], "v1")
        self.assertEqual(len(saved["main"]), 2)

    def test_switch_does_not_touch_snapshot_or_data_file(self):
        snapshot = os.path.join(os.path.dirname(self.paths["data_file"]),
                                "b30_config_v1.json")
        snapshot_before = _file_bytes(snapshot)
        data_before = _file_bytes(self.paths["data_file"])
        self._switch("v1")
        self.assertEqual(_file_bytes(snapshot), snapshot_before)
        self.assertEqual(_file_bytes(self.paths["data_file"]), data_before)


# ----------------------------------------------- 5. 資料根與 cwd 分離（P2 回歸）

class DataRootRelativePathsTest(unittest.TestCase):
    """`CHUGEN_DATA_ROOT != cwd` 時，四個入口的相對 save_paths 都要錨在資料根。

    存檔路徑用 `os.path.relpath` 轉成存檔格式的相對路徑；cwd 另外搬到一個誘餌目錄，
    裡面放同名檔案——只要有一處偷看 cwd（舊版靠 chdir），斷言就會抓到。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_root = os.path.abspath(self.tmp.name)

        # 誘餌 cwd：搬離工作區，避免污染 repo，也讓「相對路徑錨在 cwd」現形
        self.decoy_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.decoy_tmp.cleanup)
        previous = os.getcwd()
        os.chdir(self.decoy_tmp.name)
        self.addCleanup(os.chdir, previous)

        patch_env = mock.patch.dict(os.environ, {"CHUGEN_DATA_ROOT": self.data_root})
        patch_env.start()
        self.addCleanup(patch_env.stop)
        patch_root = mock.patch.object(paths, "DATA_ROOT", self.data_root)
        patch_root.start()
        self.addCleanup(patch_root.stop)

        absolute = paths.get_data_paths(
            "player", "20250101_120000", root=os.path.join(self.data_root, "b30_datas"))
        self.absolute_paths = absolute
        self.save_paths = {key: os.path.relpath(value, self.data_root)
                           for key, value in absolute.items()}
        self.save_dir = os.path.dirname(absolute["data_file"])
        self.data_file = absolute["data_file"]
        self.video_config = absolute["video_config"]
        os.makedirs(self.save_dir, exist_ok=True)

    def _decoy(self, key: str) -> str:
        """cwd 下與相對 save_paths 同名同形的誘餌檔。"""
        return os.path.join(self.decoy_tmp.name, self.save_paths[key])

    def _write_decoy(self, key: str, data) -> None:
        _write_json(self._decoy(key), data)

    def test_data_root_is_not_cwd(self):
        self.assertEqual(paths.data_root(), self.data_root)
        self.assertNotEqual(paths.data_root(), os.getcwd())

    def test_load_b50_records_reads_from_data_root(self):
        records = [_record("Best_1", 1)]
        _write_json(self.data_file, records)
        self._write_decoy("data_file", [_record("Decoy_1", 2)])
        decoy = self._decoy("data_file")

        self.assertEqual(b50_edit_ops.load_b50_records(self.save_paths), records)
        self.assertEqual(_read_json(decoy), [_record("Decoy_1", 2)], "cwd 誘餌檔不准被讀")

    def test_load_b50_records_error_shows_resolved_path(self):
        with self.assertRaises(CoreError) as ctx:
            b50_edit_ops.load_b50_records(self.save_paths)
        self.assertEqual(ctx.exception.code, "b50_missing")
        self.assertIn(self.data_file, ctx.exception.message)  # 顯示解析後的絕對路徑

    def test_update_b50_record_writes_under_data_root_only(self):
        _write_json(self.data_file, [_record("Best_1", 1)])
        self._write_decoy("data_file", [_record("Decoy_1", 2)])
        decoy = self._decoy("data_file")
        before = _file_bytes(decoy)

        patcher = mock.patch.object(b50_edit_ops.version_picker, "load_song_indexes",
                                    side_effect=lambda: _song_indexes())
        patcher.start()
        self.addCleanup(patcher.stop)

        result = b50_edit_ops.update_b50_record(self.save_paths, 0, {"score": 1_000_000})
        self.assertEqual(result["record"]["score"], 1_000_000)
        self.assertEqual(_read_json(self.data_file)[0]["score"], 1_000_000)
        self.assertEqual(_file_bytes(decoy), before, "cwd 同名誘餌檔不准被寫")

    def test_list_versions_with_active_reads_save_dir_under_data_root(self):
        _write_json(self.data_file, [_record("Best_1", 1)])
        _write_json(os.path.join(self.save_dir, "b30_config_v1.json"),
                    [_record("Best_1", 1)])
        _write_json(self.video_config,
                    {"intro": [], "main": [], "ending": [], "b50_version": "v1"})
        # 誘餌：cwd 同名 video_config 指向 decoy，且 cwd 沒有 v1 快照
        self._write_decoy("video_config",
                          {"intro": [], "main": [], "ending": [],
                           "b50_version": "decoy"})

        state = b50_edit_ops.list_versions_with_active(self.save_paths)
        self.assertEqual([item["version"] for item in state["versions"]],
                         ["current", "v1"])
        self.assertEqual(state["active_version"], "v1")
        self.assertEqual(os.path.dirname(state["versions"][0]["path"]), self.save_dir)

    def test_switch_b50_version_backs_up_and_writes_under_data_root(self):
        _write_json(self.data_file, [_record("Best_1", 1), _record("New_1", 2, 2)])
        _write_json(os.path.join(self.save_dir, "b30_config_v1.json"),
                    [_record("Best_1", 1)])
        old_config = {
            "intro": [_oped("intro", 5, "片頭文字")],
            "ending": [_oped("ending", 7, "片尾文字")],
            "main": [_main_clip("Best_1", 1, 3, text="舊評論", duration=12, start=4)],
        }
        _write_json(self.video_config, old_config)
        self._write_decoy("video_config", old_config)
        decoy = self._decoy("video_config")
        decoy_before = _file_bytes(decoy)
        cwd_before = sorted(os.listdir(self.decoy_tmp.name))

        result = b50_edit_ops.switch_b50_version(self.save_paths, "v1")

        self.assertTrue(result["ok"])
        self.assertEqual(result["b50_version"], "v1")
        self.assertEqual(result["carried"], 1)
        saved = _read_json(self.video_config)
        self.assertEqual(saved["b50_version"], "v1")
        self.assertEqual(saved["intro"][0]["text"], "片頭文字")
        # 備份落在資料根的存檔目錄（不是 cwd）
        self.assertTrue(os.path.isabs(result["backup"]))
        self.assertEqual(os.path.dirname(result["backup"]), self.save_dir)
        self.assertTrue(os.path.isfile(result["backup"]))
        # cwd 完全沒被寫（含備份檔、save_manifest.json）
        self.assertEqual(_file_bytes(decoy), decoy_before)
        self.assertEqual(sorted(os.listdir(self.decoy_tmp.name)), cwd_before)


# --------------------------------------------------------------------- 架構守門

class B50EditOpsBoundaryTest(unittest.TestCase):
    def test_module_imports_no_ui_or_downloader_modules(self):
        path = os.path.join(APP_ROOT, "core", "b50_edit_ops.py")
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=path)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                roots.add((node.module or "").split(".")[0])
        self.assertEqual(roots & FORBIDDEN, set())

    def test_public_api_is_complete(self):
        for name in ("load_b50_records", "update_b50_record",
                     "list_versions_with_active", "switch_b50_version"):
            self.assertIn(name, b50_edit_ops.__all__)
            self.assertTrue(callable(getattr(b50_edit_ops, name)))


if __name__ == "__main__":
    unittest.main()
