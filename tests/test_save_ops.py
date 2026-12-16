"""core/save_ops.py 的契約測試：解析、建檔落盤、影片配置、架構守門。

全部走 tempfile／mock，零網路、零真實存檔：
- `parse_records` 只驗文字格式（曲庫補全在 create_save 內，這裡不碰真曲庫）；
- `create_save` 的「完整記錄」路徑直接落盤（不查曲庫）；「半成品」路徑用 mock
  換掉 `records_to_best_new`／`_process_b50_data`，只驗接線與寫了哪些檔；
- `build_video_config` mock 掉 `gen_video_config`，驗 warnings 與回傳形狀、素材路徑格式。
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import save_index, save_ops  # noqa: E402
from core.contracts import CoreError, NotReady  # noqa: E402
from core.filter_utils import PART_BEST, canon  # noqa: E402
from core.paths import get_data_paths, load_config, save_config  # noqa: E402

CSV_SAMPLE = (
    "# 曲名,難度,分數,FC\n"
    "天使のクローバー,MASTER,1009957,AJ\n"
    "11450,E,1007500\n"
)
MONKEY_RECORDS_SAMPLE = {
    "count": 2,
    "diag": [{"diff": "MASTER", "status": "ok", "rows": 2}],
    "records": [
        {"idx": 11450, "title": "天使のクローバー", "difficulty": "MASTER",
         "score": 1009957, "isAllJustice": True, "isFullCombo": True, "play_count": 10},
        {"idx": 2022, "title": "セカイ", "difficulty": "EXPERT",
         "score": 995000, "isAllJustice": False, "isFullCombo": False, "play_count": 3},
    ],
}

ENRICHED_RECORDS = [
    {"clip_id": "Best_1", "id": 1001, "song_name": "SongA", "artist": "A",
     "score": 1009000, "rating": 16.0, "level_index": 3,
     "full_combo": "fullcombo", "full_chain": None, "play_count": 3,
     "level_cn": 14.5, "level_jp": 14.5, "level_int": None, "level": 14.5, "level_next": 14.5},
    {"clip_id": "New_1", "id": 1002, "song_name": "SongB", "artist": "B",
     "score": 995000, "rating": 15.2, "level_index": 3,
     "full_combo": "alljustice", "full_chain": "fullchain", "play_count": 7,
     "level_cn": 14.0, "level_jp": 14.0, "level_int": None, "level": 14.0, "level_next": 14.0},
]


def _parse_monkey(payload) -> list:
    return save_ops.parse_records("monkey", json.dumps(payload, ensure_ascii=False))


class ListSourcesTest(unittest.TestCase):
    def test_shape_and_json_serializable(self):
        sources = save_ops.list_sources()
        self.assertEqual(sorted(sources), ["csv", "monkey"])
        for key in ("csv", "monkey"):
            self.assertIn("required", sources[key])
            self.assertIn("fields", sources[key])
            self.assertTrue(sources[key]["example"])
        json.dumps(sources)  # 回傳必須可 JSON 序列化


class ParseCsvTest(unittest.TestCase):
    def test_valid_sample_count_and_fields(self):
        records = save_ops.parse_records("csv", CSV_SAMPLE)
        self.assertEqual(len(records), 2)
        first, second = records
        self.assertEqual(first["song_name"], "天使のクローバー")
        self.assertEqual(first["level_index"], 3)
        self.assertEqual(first["score"], 1009957)
        self.assertEqual(first["full_combo"], "alljustice")
        # 難度縮寫 E → EXPERT(2)；沒寫 FC/AJ 就是 None
        self.assertEqual(second["level_index"], 2)
        self.assertEqual(second["score"], 1007500)
        self.assertIsNone(second["full_combo"])
        # 曲庫 ID 形式的曲名原樣保留，補全時才換（舊頁面同一順序）
        self.assertEqual(second["song_name"], "11450")
        self.assertEqual(second["id"], 11450)

    def test_header_comment_tab_and_blank_lines(self):
        text = "# 這是註解\n曲名\t分數\nセカイ\t1000000\n\n"
        records = save_ops.parse_records("csv", text)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["song_name"], "セカイ")
        self.assertEqual(records[0]["level_index"], 3)  # 難度省略 → MASTER

    def test_all_rows_invalid_raises_records_invalid(self):
        with self.assertRaises(CoreError) as caught:
            save_ops.parse_records("csv", "只有曲名沒有分數\n第二行也一樣")
        self.assertEqual(caught.exception.code, "records_invalid")

    def test_no_data_lines_is_not_ready(self):
        with self.assertRaises(NotReady):
            save_ops.parse_records("csv", "\n# 只有註解\n   \n")


class ParseMonkeyTest(unittest.TestCase):
    def test_records_shape(self):
        records = _parse_monkey(MONKEY_RECORDS_SAMPLE)
        self.assertEqual(len(records), 2)
        first = records[0]
        self.assertEqual(first["song_name"], "天使のクローバー")
        self.assertEqual(first["id"], 11450)
        self.assertEqual(first["level_index"], 3)
        self.assertEqual(first["score"], 1009957)
        self.assertEqual(first["full_combo"], "alljustice")
        self.assertEqual(first["play_count"], 10)
        second = records[1]
        self.assertEqual(second["level_index"], 2)  # EXPERT
        self.assertEqual(second["full_combo"], None)

    def test_best_new_shape_and_top_level_list(self):
        grouped = {"best": [{"idx": 1, "title": "A", "difficulty": "MASTER", "score": 1000000}],
                   "new": [{"idx": 2, "title": "B", "difficulty": "BASIC", "score": 900000}]}
        self.assertEqual(len(_parse_monkey(grouped)), 2)
        self.assertEqual(len(save_ops.parse_records(
            "monkey", json.dumps([{"title": "C", "score": 990000}]))), 1)

    def test_bad_json_raises_records_invalid(self):
        with self.assertRaises(CoreError) as caught:
            save_ops.parse_records("monkey", "{not json")
        self.assertEqual(caught.exception.code, "records_invalid")

    def test_unrecognized_shape_raises_records_invalid(self):
        with self.assertRaises(CoreError) as caught:
            save_ops.parse_records("monkey", json.dumps({"foo": [1, 2]}))
        self.assertEqual(caught.exception.code, "records_invalid")

    def test_all_items_invalid_raises_records_invalid(self):
        with self.assertRaises(CoreError) as caught:
            save_ops.parse_records("monkey", json.dumps({"records": [{"title": "沒分數"}]}))
        self.assertEqual(caught.exception.code, "records_invalid")

    def test_empty_records_is_not_ready(self):
        with self.assertRaises(NotReady):
            save_ops.parse_records("monkey", json.dumps({"records": []}))

    def test_empty_text_and_unknown_source(self):
        with self.assertRaises(NotReady):
            save_ops.parse_records("csv", "   ")
        with self.assertRaises(CoreError) as caught:
            save_ops.parse_records("streamlit", "x")
        self.assertEqual(caught.exception.code, "source_invalid")


class CreateSaveTest(unittest.TestCase):
    # 最小曲庫 fixture：只要 id→曲名 對得上，`_song_title_map` 就能反查補 id。
    SONG_DB = [
        {"id": 1001, "title": "SongA"},
        {"id": 1002, "title": "SongB"},
        {"id": 1003, "title": "SongC"},
    ]

    def setUp(self) -> None:
        self._root = tempfile.mkdtemp(prefix="save_ops_ut_")
        self.addCleanup(shutil.rmtree, self._root, ignore_errors=True)
        self._song_db = self._make_song_db_fixture()

    def _make_song_db_fixture(self) -> tempfile.TemporaryDirectory:
        """臨時造一份最小曲庫，取代原本靠未提交資料根（_tmp/chu-gen／舊倉庫）的做法。

        `save_ops._song_title_map()` 讀 `music_datasets/all_music_infos.json` 與
        `jp_songs_info.json` 補曲名→id；乾淨工作樹下這兩個檔不存在，半成品記錄那條
        用例會直接 `song_db_unavailable`。這裡用 TemporaryDirectory 現造，並把
        `save_ops` 的兩個模組級路徑指過去（絕對路徑，不吃 DATA_ROOT）。
        """
        tmp = tempfile.TemporaryDirectory(prefix="save_ops_songdb_")
        self.addCleanup(tmp.cleanup)
        db_dir = os.path.join(tmp.name, "music_datasets")
        os.makedirs(db_dir, exist_ok=True)
        for attr, name, payload in (
            ("music_info_path", "all_music_infos.json", self.SONG_DB),
            ("jp_music_info_path", "jp_songs_info.json", []),
        ):
            path = os.path.join(db_dir, name)
            save_config(path, payload)
            patcher = mock.patch.object(save_ops, attr, path)
            patcher.start()
            self.addCleanup(patcher.stop)
        return tmp

    def _create(self, records=None, **kwargs):
        params = dict(save_id="20260101_000000", region="CN", server="lxns", root=self._root)
        params.update(kwargs)
        records = ENRICHED_RECORDS if records is None else records
        return save_ops.create_save("tester", records, **params)

    def test_enriched_records_write_tree_and_four_json_files(self):
        result = self._create()
        self.assertEqual(result["username"], "tester")
        self.assertEqual(result["save_id"], "20260101_000000")
        paths = get_data_paths("tester", "20260101_000000", self._root)
        self.assertEqual(result["paths"], paths)

        save_dir = os.path.dirname(paths["data_file"])
        self.assertTrue(os.path.isdir(save_dir))
        self.assertTrue(os.path.isdir(paths["image_dir"]))
        self.assertTrue(os.path.isdir(paths["output_video_dir"]))
        for key in ("data_file", "raw_file", "meta_file", "custom_style"):
            self.assertTrue(os.path.isfile(paths[key]), f"{key} 沒寫出來")

        config = load_config(paths["data_file"])
        self.assertEqual(len(config), 2)
        self.assertEqual([row["clip_id"] for row in config], ["Best_1", "New_1"])
        self.assertEqual(config[0]["rating"], 16.0)

        raw = load_config(paths["raw_file"])
        self.assertEqual([row["title"] for row in raw["best"]], ["SongA"])
        self.assertEqual([row["title"] for row in raw["new"]], ["SongB"])
        self.assertTrue(raw["new"][0]["isAllJustice"])  # AJ 記錄要標成 True

        meta = load_config(paths["meta_file"])
        self.assertEqual(meta["schema"], 1)
        self.assertEqual(meta["server"], "lxns")
        self.assertEqual(meta["region"], "CN")

        style = load_config(paths["custom_style"])
        self.assertEqual(style["themes"], "default")
        self.assertIn("styleConfig", style)

        # save_index 找得到（存檔 ID 形狀與目錄都在）
        entry = save_index.entry_for("tester", "20260101_000000", self._root)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["paths"], paths)

        # 回傳純 dict、可 JSON 序列化
        json.dumps(result)

    def test_duplicate_save_refused(self):
        self._create()
        with self.assertRaises(CoreError) as caught:
            self._create()
        self.assertEqual(caught.exception.code, "save_exists")

    def test_invalid_targets(self):
        for kwargs, code in (
            ({"save_id": "not-a-save-id"}, "save_id_invalid"),
            ({"region": "TW"}, "region_invalid"),
            ({"theme": "no-such-theme"}, "theme_invalid"),
        ):
            with self.assertRaises(CoreError) as caught:
                self._create(**kwargs)
            self.assertEqual(caught.exception.code, code, kwargs)
        with self.assertRaises(CoreError) as caught:
            save_ops.create_save("../escape", ENRICHED_RECORDS, root=self._root)
        self.assertEqual(caught.exception.code, "username_invalid")

    def test_empty_records_is_not_ready(self):
        with self.assertRaises(NotReady):
            self._create(records=[])

    def test_mixed_enriched_and_partial_refused(self):
        mixed = [ENRICHED_RECORDS[0], {"song_name": "SongC", "score": 990000, "level_index": 3}]
        with self.assertRaises(CoreError) as caught:
            self._create(records=mixed)
        self.assertEqual(caught.exception.code, "records_invalid")

    def test_partial_records_go_through_existing_pipeline(self):
        """半成品記錄：records_to_best_new → _process_b50_data，且剪輯 ID 分組連續。"""
        partial = [
            {"song_name": "SongA", "level_index": 3, "score": 1009000},
            {"song_name": "SongB", "level_index": 3, "score": 995000},
            {"song_name": "SongC", "level_index": 2, "score": 990000},
        ]
        ranking = {
            "best": [{"idx": 1001, "title": "SongA", "difficulty": "MASTER", "score": 1009000},
                     {"idx": 1002, "title": "SongB", "difficulty": "MASTER", "score": 995000}],
            "new": [{"idx": 1003, "title": "SongC", "difficulty": "EXPERT", "score": 990000}],
        }
        processed = [
            dict(ENRICHED_RECORDS[0], clip_id="Best_1", id=1001, song_name="SongA"),
            dict(ENRICHED_RECORDS[0], clip_id="Best_2", id=1002, song_name="SongB"),
            dict(ENRICHED_RECORDS[1], clip_id="New_1", id=1003, song_name="SongC"),
        ]

        def fake_process(raw, source_type, raw_file, data_file, best_or_new,
                         clip_prefixes=None, data_field=None, region=None):
            save_config(raw_file, raw)  # 模擬 _process_b50_data 先寫 b30_raw
            return processed

        captured = {}

        def fake_convert(records, region="CN"):
            captured["ranking"] = records
            captured["region"] = region
            return ranking

        with mock.patch.object(save_ops, "records_to_best_new", fake_convert), \
                mock.patch.object(save_ops, "_process_b50_data",
                                  side_effect=fake_process) as process:
            result = self._create(records=partial, region="INT", server="intr")

        self.assertEqual(captured["region"], "INT")
        self.assertEqual(len(captured["ranking"]), 3)
        self.assertEqual(captured["ranking"][0]["title"], "SongA")
        self.assertEqual(captured["ranking"][0]["difficulty"], "MASTER")
        process.assert_called_once()
        args, kwargs = process.call_args
        self.assertEqual(args[1], "intr")
        self.assertEqual(args[4], "全都要")
        self.assertEqual(kwargs["region"], "INT")
        # B30 只有 2 首也要把 New_1 編成 New_1（不是舊全局規則的 Best_3）
        self.assertEqual(kwargs["clip_prefixes"], ["Best", "Best", "New"])
        config = load_config(result["paths"]["data_file"])
        self.assertEqual([row["clip_id"] for row in config], ["Best_1", "Best_2", "New_1"])
        self.assertEqual(load_config(result["paths"]["meta_file"])["server"], "intr")

    def test_failure_cleans_up_newly_created_dir(self):
        with mock.patch.object(save_ops, "_theme_style", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self._create()
        save_dir = os.path.join(self._root, "tester", "20260101_000000")
        self.assertFalse(os.path.exists(save_dir))


class BuildVideoConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self._root = tempfile.mkdtemp(prefix="save_ops_video_ut_")
        self.addCleanup(shutil.rmtree, self._root, ignore_errors=True)
        self._save_dir = os.path.join(self._root, "tester", "20260101_000000")
        os.makedirs(os.path.join(self._save_dir, "images", "background"), exist_ok=True)
        self.paths = get_data_paths("tester", "20260101_000000", self._root)
        songs = [dict(ENRICHED_RECORDS[0]), dict(ENRICHED_RECORDS[1])]
        save_config(self.paths["data_file"], songs)

    def _fake_gen(self, warnings=None, main=None):
        warnings = list(warnings or [])

        def fake(b50_data, images_path, videos_path, output_file,
                 clip_start_interval, clip_play_time, default_comment_placeholders,
                 on_warning=None):
            for message in warnings:
                on_warning(message)
            image_path = os.path.normpath(os.path.join(images_path, "Best_1.png"))
            config = {
                "intro": [{"id": "intro_1", "duration": 10}],
                "ending": [{"id": "ending_1", "duration": 10}],
                "main": main if main is not None else [{
                    "id": 1001, "clip_id": "Best_1", "song_name": "SongA",
                    "main_image": image_path, "full_image": None,
                    "video": os.path.normpath(os.path.join(videos_path, "1001-MASTER.mp4")),
                    "duration": 10, "start": 3, "end": 13,
                }],
            }
            save_config(output_file, config)
            return config

        return fake

    def test_missing_or_empty_data_is_not_ready(self):
        os.remove(self.paths["data_file"])
        with self.assertRaises(NotReady):
            save_ops.build_video_config(self.paths)
        save_config(self.paths["data_file"], [])
        with self.assertRaises(NotReady):
            save_ops.build_video_config(self.paths)

    def test_invalid_save_paths(self):
        with self.assertRaises(CoreError) as caught:
            save_ops.build_video_config({"data_file": self.paths["data_file"]})
        self.assertEqual(caught.exception.code, "save_paths_invalid")

    def test_warnings_shape_and_archive_path_format(self):
        data_root = self._root

        def fake_resolve(path):
            if not path:
                return ""
            return path if os.path.isabs(path) else os.path.normpath(
                os.path.join(data_root, path))

        with mock.patch.object(save_ops, "gen_video_config",
                               self._fake_gen(warnings=["图片不存在: Best_1.png",
                                                        "视频不存在: 1001-MASTER.mp4"])), \
                mock.patch.object(save_ops, "resolve_data_path", fake_resolve):
            result = save_ops.build_video_config(self.paths)

        self.assertEqual(result["created"], True)
        self.assertEqual(result["main_count"], 1)
        self.assertEqual(result["warnings"],
                         ["图片不存在: Best_1.png", "视频不存在: 1001-MASTER.mp4"])
        # 落盤的素材路徑要換回存檔格式（相對資料根），不能存成絕對路徑
        config = load_config(self.paths["video_config"])
        clip = config["main"][0]
        expected_image = os.path.normpath(os.path.relpath(
            os.path.join(self.paths["image_dir"], "background", "Best_1.png"), data_root))
        self.assertEqual(clip["main_image"], expected_image)
        self.assertEqual(clip["video"],
                         os.path.normpath(os.path.join("videos", "downloads", "1001-MASTER.mp4")))
        self.assertFalse(os.path.isabs(clip["main_image"]))

    def test_empty_main_means_not_created(self):
        with mock.patch.object(save_ops, "gen_video_config",
                               self._fake_gen(main=[])):
            result = save_ops.build_video_config(self.paths, clip_start_interval=(1, 2),
                                                 clip_play_time=5)
        self.assertEqual(result, {"created": False, "warnings": [], "main_count": 0})


class CreateSaveFromPoolTest(unittest.TestCase):
    """`create_save_from_pool`：候選池 → 去重／截斷 → 建立存檔。

    池的形狀照 `data_utils.build_cn_pool` 的真實回傳（`hits` 是
    `core.filter_utils.canon` 的規範化記錄），所以 fixture 直接用 `canon()` 造，
    不手寫欄位名。落盤走 `TemporaryDirectory` + `root=`，不碰真實 `_data` 存檔。
    """

    def setUp(self) -> None:
        self._root = tempfile.mkdtemp(prefix="save_ops_pool_ut_")
        self.addCleanup(shutil.rmtree, self._root, ignore_errors=True)

    @staticmethod
    def _item(song_id=None, title=None, level_index=3, score=1000000, rating=15.0,
              fc=None, chain=None):
        if title is None and song_id is not None:
            title = f"Song{song_id}"  # 真實池的 `_title` 一定有值（join 過 provider 欄位）
        return canon(_id=song_id, _title=title, _level_index=level_index, _score=score,
                     _rating=rating, _fc=fc, _chain=chain, _part=PART_BEST)

    @staticmethod
    def _pool(*items):
        return {"raw": {}, "prefixes": [PART_BEST] * len(items), "hits": list(items),
                "data_field": "data.bests", "stats": {}, "params": {}, "dropped": [],
                "assets": {}}

    def _capture(self, pool_result, **kwargs):
        """把 `create_save` 換掉，只驗「交給存檔層的記錄」與呼叫參數。"""
        captured = {}
        created = {"username": "tester", "save_id": "20260101_000000",
                   "paths": {"data_file": "x", "raw_file": "y"}}

        def fake_create(username, records, **params):
            captured["username"] = username
            captured["records"] = list(records)
            captured["params"] = params
            return created

        with mock.patch.object(save_ops, "create_save", side_effect=fake_create):
            result = save_ops.create_save_from_pool(
                "tester", "lxns", pool_result, make_config=False, root=self._root, **kwargs)
        return captured, result, created

    def test_empty_pool_is_not_ready(self):
        for pool_result in ({}, {"hits": []}, {"hits": None}):
            with self.subTest(pool_result=pool_result):
                with mock.patch.object(save_ops, "create_save") as create:
                    with self.assertRaises(NotReady):
                        save_ops.create_save_from_pool("tester", "fish", pool_result,
                                                       root=self._root)
                create.assert_not_called()

    def test_non_dict_pool_result_is_core_error(self):
        for bad in (None, [], "hits"):
            with self.subTest(bad=bad):
                with self.assertRaises(CoreError) as caught:
                    save_ops.create_save_from_pool("tester", "fish", bad, root=self._root)
                self.assertEqual(caught.exception.code, "pool_result_invalid")

    def test_invalid_limit_raises_before_any_work(self):
        pool_result = self._pool(self._item(1, level_index=3))
        for bad in (0, -3, None, "abc"):
            with self.subTest(limit=bad):
                with mock.patch.object(save_ops, "create_save") as create:
                    with self.assertRaises(CoreError) as caught:
                        save_ops.create_save_from_pool("tester", "lxns", pool_result,
                                                       limit=bad, root=self._root)
                self.assertEqual(caught.exception.code, "limit_invalid")
                create.assert_not_called()

    def test_dedup_keeps_higher_rating_per_song_and_level(self):
        pool_result = self._pool(
            self._item(1, level_index=3, score=1000000, rating=15.0),
            self._item(1, level_index=3, score=1009000, rating=16.0),   # 同曲同難度，留這條
            self._item(1, level_index=2, score=990000, rating=14.0),   # 同曲不同難度，另算一條
            self._item(2, level_index=3, score=995000, rating=12.0),
            self._item(1, level_index=3, score=1005000, rating=15.5),  # 仍不如 16.0
        )
        captured, _, _ = self._capture(pool_result)
        records = captured["records"]
        self.assertEqual(len(records), 3)
        best_1 = [r for r in records if r["id"] == 1 and r["level_index"] == 3]
        self.assertEqual(len(best_1), 1)
        self.assertEqual(best_1[0]["score"], 1009000)
        self.assertEqual([r["id"] for r in records], [1, 1, 2])  # Rating 降序

    def test_dedup_falls_back_to_song_name_when_id_missing(self):
        pool_result = self._pool(
            self._item(None, title="SongA", score=1000000, rating=15.0),
            self._item(None, title="SongA", score=1008000, rating=15.4),
        )
        captured, _, _ = self._capture(pool_result)
        self.assertEqual(len(captured["records"]), 1)
        self.assertEqual(captured["records"][0]["song_name"], "SongA")
        self.assertEqual(captured["records"][0]["score"], 1008000)

    def test_limit_truncates_by_rating_desc(self):
        pool_result = self._pool(*[
            self._item(index, level_index=3, score=1000000 - index, rating=10.0 + index)
            for index in range(1, 6)])
        captured, _, _ = self._capture(pool_result, limit=3)
        self.assertEqual([r["id"] for r in captured["records"]], [5, 4, 3])

    def test_pool_fields_mapped_to_record_fields(self):
        pool_result = self._pool(
            self._item(11, title="FishSong", level_index=2, score=1007500, rating=15.3,
                       fc="alljustice"),
            self._item(12, title="LxnsSong", level_index=3, score=995000, rating=14.1,
                       fc="fullcombo", chain="fullchain2"),
        )
        captured, _, _ = self._capture(pool_result)
        by_id = {record["id"]: record for record in captured["records"]}
        self.assertEqual(by_id[11]["song_name"], "FishSong")
        self.assertEqual(by_id[11]["level_index"], 2)
        self.assertEqual(by_id[11]["score"], 1007500)
        self.assertEqual(by_id[11]["full_combo"], "alljustice")
        self.assertIsNone(by_id[11]["full_chain"])
        self.assertEqual(by_id[12]["full_combo"], "fullcombo")
        self.assertEqual(by_id[12]["full_chain"], "fullchain2")
        self.assertIsNone(by_id[12]["play_count"])
        # 存檔一律是國服（region 固定 CN），查分器伺服器由呼叫方指定
        self.assertEqual(captured["params"]["region"], "CN")
        self.assertEqual(captured["params"]["server"], "lxns")
        self.assertEqual(captured["params"]["root"], self._root)
        self.assertIsNone(captured["params"]["save_id"])

    def test_summary_keys_match_save_from_text(self):
        pool_result = self._pool(self._item(1, level_index=3))
        _, result, created = self._capture(pool_result, save_id="20260101_000000")
        self.assertEqual(result["username"], created["username"])
        self.assertEqual(result["save_id"], created["save_id"])
        self.assertEqual(result["paths"], created["paths"])
        self.assertEqual(result["source"], "pool")
        self.assertEqual(result["record_count"], 1)
        self.assertNotIn("video_config", result)
        self.assertEqual(set(result), {"username", "save_id", "paths", "source",
                                       "record_count"})

    def test_full_save_with_video_config(self):
        """真建目錄（`create_save` 未 mock），再把 `build_video_config` 也真跑一次。"""
        pool_result = self._pool(
            self._item(1001, title="SongA", level_index=3, score=1009000, rating=16.0),
            self._item(1002, title="SongB", level_index=3, score=995000, rating=15.2),
            self._item(1003, title="SongC", level_index=2, score=990000, rating=14.4),
        )
        processed = [
            dict(ENRICHED_RECORDS[0], clip_id="Best_1", id=1001, song_name="SongA"),
            dict(ENRICHED_RECORDS[0], clip_id="Best_2", id=1002, song_name="SongB"),
            dict(ENRICHED_RECORDS[1], clip_id="New_1", id=1003, song_name="SongC"),
        ]

        def fake_process(raw, source_type, raw_file, data_file, best_or_new,
                         clip_prefixes=None, data_field=None, region=None):
            save_config(raw_file, raw)
            return processed

        with mock.patch.object(save_ops, "records_to_best_new",
                               return_value={"best": processed[:2], "new": processed[2:]}), \
                mock.patch.object(save_ops, "_process_b50_data", side_effect=fake_process):
            result = save_ops.create_save_from_pool(
                "tester", "lxns", pool_result, save_id="20260101_000000",
                limit=3, make_config=True, root=self._root)

        paths = get_data_paths("tester", "20260101_000000", self._root)
        self.assertEqual(result["paths"], paths)
        for key in ("data_file", "raw_file", "meta_file", "custom_style"):
            self.assertTrue(os.path.isfile(paths[key]), f"{key} 沒寫出來")
        self.assertEqual(len(load_config(paths["data_file"])), 3)
        meta = load_config(paths["meta_file"])
        self.assertEqual((meta["region"], meta["server"]), ("CN", "lxns"))

        self.assertTrue(os.path.isfile(paths["video_config"]), "video_configs.json 沒寫出來")
        config = load_config(paths["video_config"])
        self.assertEqual(len(config["main"]), 3)
        self.assertEqual(result["video_config"]["main_count"], 3)
        self.assertEqual(result["video_config"]["created"], True)
        self.assertEqual(result["record_count"], 3)
        self.assertEqual(set(result), {"username", "save_id", "paths", "source",
                                       "record_count", "video_config"})
        json.dumps(result, default=str)

    def test_failure_inside_create_save_leaves_no_half_dir(self):
        pool_result = self._pool(self._item(1, level_index=3))
        with mock.patch.object(save_ops, "_theme_style", side_effect=RuntimeError("boom")):
            with mock.patch.object(save_ops, "records_to_best_new",
                                   return_value={"best": [ENRICHED_RECORDS[0]], "new": []}), \
                    mock.patch.object(save_ops, "_process_b50_data",
                                      side_effect=lambda *a, **k: [ENRICHED_RECORDS[0]]):
                with self.assertRaises(RuntimeError):
                    save_ops.create_save_from_pool(
                        "tester", "lxns", pool_result, save_id="20260101_000000",
                        make_config=False, root=self._root)
        self.assertFalse(os.path.exists(os.path.join(self._root, "tester", "20260101_000000")))

    def test_preserves_original_part_classification_from_pool(self):
        """國服候選池已帶 Best / New / Select 原分組時，直接沿用不再呼叫 records_to_best_new。"""
        from core.filter_utils import PART_NEW, PART_SELECT
        pool_result = self._pool(
            dict(self._item(1001, title="OldHigh", level_index=3, score=1009000, rating=16.8), _part=PART_BEST),
            dict(self._item(1002, title="NewHigh", level_index=3, score=1008000, rating=16.7), _part=PART_NEW),
            dict(self._item(1003, title="SelectSong", level_index=3, score=1007000, rating=16.6), _part=PART_SELECT),
        )
        captured_call = {}

        def fake_process(raw, source_type, raw_file, data_file, best_or_new,
                         clip_prefixes=None, data_field=None, region=None):
            captured_call["raw"] = raw
            captured_call["clip_prefixes"] = clip_prefixes
            save_config(raw_file, raw)
            return [
                dict(ENRICHED_RECORDS[0], clip_id="Best_1", id=1001, song_name="OldHigh"),
                dict(ENRICHED_RECORDS[0], clip_id="Select_1", id=1003, song_name="SelectSong"),
                dict(ENRICHED_RECORDS[1], clip_id="New_1", id=1002, song_name="NewHigh"),
            ]

        with mock.patch.object(save_ops, "records_to_best_new",
                               side_effect=AssertionError("不應重跑 records_to_best_new")), \
                mock.patch.object(save_ops, "_process_b50_data", side_effect=fake_process):
            save_ops.create_save_from_pool(
                "tester", "fish", pool_result, save_id="20260101_000000",
                limit=50, make_config=False, root=self._root)

        self.assertEqual(captured_call["clip_prefixes"], ["Best", "Select", "New"])
        self.assertEqual([r["title"] for r in captured_call["raw"]["best"]], ["OldHigh", "SelectSong"])
        self.assertEqual([r["title"] for r in captured_call["raw"]["new"]], ["NewHigh"])


class BestNewAndWorldsEndTest(unittest.TestCase):
    """回歸測試：WORLD'S END 不覆蓋本體曲索引／版本，且 records_to_best_new 的 Best 排除 New。"""

    def test_build_song_indexes_does_not_overwrite_with_worlds_end(self):
        from core.page_utils import build_song_indexes
        cn_db = [
            {"id": 441, "title": "Kattobi KEIKYU Rider", "version": 12000,
             "difficulties": [{"difficulty": 3, "level_value": 14.9}]},
            {"id": 8307, "title": "Kattobi KEIKYU Rider", "version": 24000,
             "difficulties": [{"difficulty": 5, "level_value": 0}]},
        ]
        idx = build_song_indexes(cn_db, [], [])
        self.assertEqual(idx["CN_TITLE"]["Kattobi KEIKYU Rider"]["id"], 441)
        self.assertEqual(idx["CN_TITLE"]["Kattobi KEIKYU Rider"]["version"], 12000)

    def test_records_to_best_new_excludes_new_from_best_and_ignores_we_version(self):
        from core import page_utils
        cn_db = [
            {"id": 441, "title": "Kattobi KEIKYU Rider", "version": 12000,
             "difficulties": [{"difficulty": 3, "level_value": 14.9}]},
            {"id": 8307, "title": "Kattobi KEIKYU Rider", "version": 24000,
             "difficulties": [{"difficulty": 5, "level_value": 0}]},
            {"id": 2845, "title": "Star Saveler", "version": 24000,
             "difficulties": [{"difficulty": 3, "level_value": 14.4}]},
            {"id": 1086, "title": "OldSong", "version": 15500,
             "difficulties": [{"difficulty": 3, "level_value": 15.0}]},
        ]
        records = [
            {"idx": 2845, "title": "Star Saveler", "difficulty": "MASTER", "score": 1009000},
            {"idx": 441, "title": "Kattobi KEIKYU Rider", "difficulty": "MASTER", "score": 1007500},
            {"idx": 1086, "title": "OldSong", "difficulty": "MASTER", "score": 1005000},
        ]

        def fake_load_config(path, use_cache=True):
            if "fish_latest_version" in str(path):
                return {"version": ["CHUNITHM X-VERSE"]}
            if "all_music_infos" in str(path):
                return cn_db
            return []

        with mock.patch.object(page_utils, "load_config", side_effect=fake_load_config), \
                mock.patch("core.music_meta.cn_version_titles", return_value={
                    12000: "CHUNITHM STAR", 15500: "CHUNITHM PARADISE LOST", 24000: "CHUNITHM X-VERSE",
                }):
            res = page_utils.records_to_best_new(records, best_n=30, new_n=20, region="CN")

        self.assertEqual([r["title"] for r in res["new"]], ["Star Saveler"])
        self.assertEqual([r["title"] for r in res["best"]], ["Kattobi KEIKYU Rider", "OldSong"])
        self.assertFalse({r["title"] for r in res["best"]} & {r["title"] for r in res["new"]})


class SaveFromTextTest(unittest.TestCase):
    def setUp(self) -> None:
        self._root = tempfile.mkdtemp(prefix="save_ops_flow_ut_")
        self.addCleanup(shutil.rmtree, self._root, ignore_errors=True)

    def test_parse_create_and_optional_config(self):
        created = {"username": "tester", "save_id": "20260101_000000",
                   "paths": {"data_file": "x", "raw_file": "y", "meta_file": "z",
                             "image_dir": "i", "video_config": "v"}}
        config_result = {"created": True, "warnings": [], "main_count": 2}
        with mock.patch.object(save_ops, "parse_records",
                               return_value=ENRICHED_RECORDS) as parse, \
                mock.patch.object(save_ops, "create_save", return_value=created) as create, \
                mock.patch.object(save_ops, "build_video_config",
                                  return_value=config_result) as build:
            result = save_ops.save_from_text(
                "tester", "csv", "x,y", save_id="20260101_000000", region="JP",
                server="csv", theme="default", root=self._root)

        parse.assert_called_once_with("csv", "x,y")
        create.assert_called_once()
        self.assertEqual(create.call_args.kwargs["region"], "JP")
        self.assertEqual(create.call_args.kwargs["server"], "csv")
        build.assert_called_once_with(created["paths"])
        self.assertEqual(result["source"], "csv")
        self.assertEqual(result["record_count"], len(ENRICHED_RECORDS))
        self.assertEqual(result["video_config"], config_result)

    def test_make_config_false_skips_build(self):
        created = {"username": "tester", "save_id": "20260101_000000", "paths": {}}
        with mock.patch.object(save_ops, "parse_records", return_value=ENRICHED_RECORDS), \
                mock.patch.object(save_ops, "create_save", return_value=created), \
                mock.patch.object(save_ops, "build_video_config") as build:
            result = save_ops.save_from_text(
                "tester", "monkey", "{}", make_config=False, root=self._root)
        build.assert_not_called()
        self.assertNotIn("video_config", result)


class ArchitectureGateTest(unittest.TestCase):
    """邊界守門：core/save_ops.py 不准 import UI 框架或舊 utils 套件。"""

    def test_no_ui_or_legacy_imports(self):
        path = os.path.join(APP_ROOT, "core", "save_ops.py")
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=path)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    continue
                if node.module:
                    roots.add(node.module.split(".")[0])
        forbidden = roots & {"streamlit", "nicegui", "utils"}
        self.assertEqual(forbidden, set(), f"core/save_ops.py 不准 import {sorted(forbidden)}")


if __name__ == "__main__":
    unittest.main()
