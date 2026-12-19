"""⑤ 設定 core 層契約測試（`core/settings_ops.py`）。

全部零網路、零真實存檔：global_config 用 mock、存檔用 tempfile 現造、
曲庫索引直接餵假索引。涵蓋：
- `read_settings`／`apply_settings`：讀出形狀、round-trip、不合法值（CoreError）。
- `downloader_state`：無憑證時的形狀。
- `list_themes`：default 在列、每項 key 齊、name／kind／capabilities 各是什麼。
- `version_state`／`apply_versions`：token、可選項、寫回 `images/versions_manifest.json`。
- `list_videos`／`set_video_source`：改完再讀一致、未知 clip_id 丟 CoreError、快取標記清除。
- `regen_resources`：委派 `prepare_ops.run_cards` 與回傳形狀。
- `apply_theme`：套模板（含 `custom_` 解鎖）與 regen 時的 manifest run 收尾。
- `read_render_settings`／`apply_render_settings`：預設值、合法更新、各類非法參數
  （CoreError 且原檔一字不動）、無關配置鍵完整保留、read／apply 往返一致。
  這批測試一律把 `core.paths.GLOBAL_CONFIG_PATH` 指到臨時檔，並在每個測試前後比對
  真 `global_config.yaml` 的位元組（那是使用者的真實設定，測試不准碰）。
- `update_customization_file`／`read_customization`／`update_customization`：樣式檔
  （`customization.json`）的深度合併（未 patch 的深層鍵完整保留）、`.bak` 備份、
  `custom_` 前綴（只加一次、`mark_custom=False` 不加）、字體／字號／線寬／對齊的校驗
  （CoreError 且原檔位元組不變、不留 `.bak`）、**背景亮度 `darkness`**（-1.0～1.0，
  寫對值＋`.bak`＋`custom_`，越界／非數字一律拒絕且原檔不動）、缺檔／壞檔／非映射的
  錯誤碼、缺檔時不代建、往返一致、寫檔失敗保舊檔。全部用 TemporaryDirectory，不碰真實
  `_data` 存檔。
- 已刪除的死鍵 `VIDEO_BRIGHTNESS`：`read_render_settings` 不再回 `brightness`、
  `apply_render_settings` 收 `brightness` 一律擋（當成不認識的鍵）、舊存檔殘留的鍵在
  寫回時被清掉。
- `render_encoder_choices`：只列「自動＋本機實探可用的硬體＋軟編」，
  已保存但本機不可用的編碼器保留一項並標註；`allowed_encoders()` 仍是 variable 總表。
- 架構守門：AST 掃 `core/settings_ops.py` 禁 import streamlit／nicegui／utils。
"""
from __future__ import annotations

import ast
import base64
import json
import os
import shutil
import tempfile
import unittest
import uuid
from unittest import mock

from core import crawler, paths, prepare_ops, settings_ops, theme_jobs, variables, version_picker
from core.contracts import CoreError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN = {"streamlit", "nicegui", "utils"}
SETTING_KEYS = tuple(settings_ops.SETTING_KEYS)


def _config() -> dict:
    """一份像樣的 global_config.yaml（bilibili 分支，含唯讀欄位與 yaml tuple）。"""
    return {
        "DOWNLOADER": "bilibili",
        "USE_PROXY": True,
        "PROXY_ADDRESS": "127.0.0.1:7890",
        "NO_BILIBILI_CREDENTIAL": False,
        "DOWNLOAD_HIGH_RES": True,
        "USE_OAUTH": False,
        "USE_CUSTOM_PO_TOKEN": True,
        "USE_AUTO_PO_TOKEN": False,
        "CUSTOMER_PO_TOKEN": {"po_token": "PO", "visitor_data": "VD"},
        "YOUTUBE_CHANNEL": "@chunithm_humen",
        "USE_YOUTUBE_API": False,
        "YOUTUBE_API_KEY": "",
        "SEARCH_MAX_RESULTS": 7,
        "SEARCH_SCAN_PAGES": 2,
        "SEARCH_WAIT_TIME": [3, 8],
        "SEARCH_CONCURRENCY": 2,
        "DOWNLOAD_CONCURRENCY": 6,
        # 以下是不會被 apply_settings 寫回的唯讀欄位
        "DATA_ROOT": "../chu-gen",
        "CLIP_PLAY_TIME": 10,
        "VIDEO_RES": (1920, 1080),
    }


def _expected_settings() -> dict:
    return {
        "downloader": "bilibili",
        "use_proxy": True,
        "proxy_address": "127.0.0.1:7890",
        "no_credential": False,
        "download_high_res": True,
        "use_oauth": False,
        "use_custom_po_token": True,
        "use_auto_po_token": False,
        "po_token": "PO",
        "visitor_data": "VD",
        "youtube_channel": "@chunithm_humen",
        "cookies_from_browser": "",
        "cookies_file": "",
        "use_youtube_api": False,
        "youtube_api_key": "",
        "search_max_results": 7,
        "search_scan_pages": 2,
        "search_wait_time": [3, 8],
        "search_concurrency": 2,
        "download_concurrency": 6,
    }


def _write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)


def _read_json(path: str):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


# --------------------------------------------------------------------- 設定讀寫

class ReadSettingsTest(unittest.TestCase):
    def setUp(self):
        self.config = _config()
        patcher = mock.patch.object(settings_ops, "read_global_config",
                                    side_effect=lambda: self.config)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_splits_writable_settings_and_readonly_config(self):
        result = settings_ops.read_settings()
        self.assertEqual(result["settings"], _expected_settings())
        self.assertEqual(result["global_config"], {
            "DATA_ROOT": "../chu-gen",
            "CLIP_PLAY_TIME": 10,
            "VIDEO_RES": [1920, 1080],  # yaml tuple 收成 JSON 友善的 list
        })
        self.assertEqual(set(result), {"settings", "global_config"})
        self.assertEqual(set(result["settings"]), set(SETTING_KEYS))

    def test_unreadable_config_becomes_core_error(self):
        with mock.patch.object(settings_ops, "read_global_config",
                               side_effect=OSError("no file")):
            with self.assertRaises(CoreError) as ctx:
                settings_ops.read_settings()
        self.assertEqual(ctx.exception.code, "settings_unreadable")


class ApplySettingsTest(unittest.TestCase):
    def setUp(self):
        self.config = _config()
        patcher = mock.patch.object(settings_ops, "read_global_config",
                                    side_effect=lambda: self.config)
        patcher.start()
        self.addCleanup(patcher.stop)
        write = mock.patch("core.fetch_settings.write_global_config")
        self.write = write.start()
        self.addCleanup(write.stop)

    def test_round_trip_of_read_then_apply(self):
        before = settings_ops.read_settings()
        after = settings_ops.apply_settings(before)
        self.assertEqual(after["settings"], before["settings"])
        self.write.assert_called_once()
        self.assertEqual(self.config["DOWNLOADER"], "bilibili")

    def test_accepts_plain_settings_mapping(self):
        plain = settings_ops.read_settings()["settings"]
        after = settings_ops.apply_settings(plain)
        self.assertEqual(after["settings"], plain)

    def test_changed_values_are_written_and_returned(self):
        settings = dict(settings_ops.read_settings()["settings"],
                        proxy_address="10.0.0.9:1080",
                        search_wait_time=(1, 2))
        after = settings_ops.apply_settings(settings)
        self.assertEqual(after["settings"]["proxy_address"], "10.0.0.9:1080")
        self.assertEqual(after["settings"]["search_wait_time"], [1, 2])
        self.assertEqual(self.config["PROXY_ADDRESS"], "10.0.0.9:1080")
        self.assertEqual(self.config["SEARCH_WAIT_TIME"], [1, 2])
        self.assertIsInstance(self.config["SEARCH_WAIT_TIME"], list)

    def test_readonly_config_fields_are_not_rewritten(self):
        settings_ops.apply_settings(settings_ops.read_settings())
        self.assertEqual(self.config["DATA_ROOT"], "../chu-gen")
        self.assertEqual(self.config["CLIP_PLAY_TIME"], 10)

    def test_write_failure_becomes_core_error(self):
        self.write.side_effect = OSError("disk full")
        with self.assertRaises(CoreError) as ctx:
            settings_ops.apply_settings(settings_ops.read_settings())
        self.assertEqual(ctx.exception.code, "settings_write_failed")

    def _invalid(self, settings) -> CoreError:
        with self.assertRaises(CoreError) as ctx:
            settings_ops.apply_settings(settings)
        self.assertEqual(ctx.exception.code, "settings_invalid")
        self.assertTrue(ctx.exception.message)
        return ctx.exception

    def test_rejects_non_mapping(self):
        self._invalid([("downloader", "bilibili")])

    def test_rejects_missing_key(self):
        settings = settings_ops.read_settings()["settings"]
        settings.pop("search_scan_pages")
        self.assertIn("search_scan_pages", self._invalid(settings).message)

    def test_rejects_unknown_downloader(self):
        settings = dict(settings_ops.read_settings()["settings"], downloader="megacrawler")
        self.assertIn("megacrawler", self._invalid(settings).message)

    def test_rejects_non_boolean_flag(self):
        settings = dict(settings_ops.read_settings()["settings"], use_proxy="yes")
        self.assertIn("use_proxy", self._invalid(settings).message)

    def test_rejects_out_of_range_search_values(self):
        base = settings_ops.read_settings()["settings"]
        self._invalid(dict(base, search_max_results=0))
        self._invalid(dict(base, search_scan_pages=4))
        self._invalid(dict(base, search_concurrency=0))
        self._invalid(dict(base, search_concurrency=6))
        self._invalid(dict(base, download_concurrency=0))
        self._invalid(dict(base, download_concurrency=9))

    def test_rejects_non_integer_concurrency(self):
        base = settings_ops.read_settings()["settings"]
        self._invalid(dict(base, search_concurrency=True))
        self._invalid(dict(base, download_concurrency=2.5))

    def test_rejects_bad_wait_window(self):
        base = settings_ops.read_settings()["settings"]
        self._invalid(dict(base, search_wait_time=[9, 2]))
        self._invalid(dict(base, search_wait_time=[1]))
        self._invalid(dict(base, search_wait_time=[-1, 2]))

    def test_rejects_youtube_api_without_key(self):
        base = dict(settings_ops.read_settings()["settings"],
                    downloader="youtube", use_youtube_api=True, youtube_api_key="")
        self.assertIn("API Key", self._invalid(base).message)


# --------------------------------------------------------------------- 下載器狀態

class DownloaderStateTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(settings_ops, "read_global_config",
                                    side_effect=lambda: _config())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_shape_without_credential(self):
        with mock.patch.object(settings_ops, "credential_state", return_value=(False, 0)):
            state = settings_ops.downloader_state()
        self.assertEqual(set(state), {"name", "credential", "login_hint"})
        self.assertEqual(state["name"], "bilibili")
        self.assertEqual(state["credential"], (False, 0))
        self.assertIsInstance(state["login_hint"], str)
        self.assertIn("未檢測到", state["login_hint"])

    def test_hint_changes_with_credential(self):
        with mock.patch.object(settings_ops, "credential_state", return_value=(True, 123.0)):
            state = settings_ops.downloader_state()
        self.assertEqual(state["credential"], (True, 123.0))
        self.assertIn("已檢測到", state["login_hint"])

    def test_yt_dlp_has_no_login_requirement(self):
        config = dict(_config(), DOWNLOADER="yt-dlp")
        with mock.patch.object(settings_ops, "read_global_config", return_value=config), \
             mock.patch.object(settings_ops, "credential_state", return_value=(False, 0)):
            state = settings_ops.downloader_state()
        self.assertEqual(state["name"], "yt-dlp")
        self.assertIn("免登入", state["login_hint"])


# --------------------------------------------------------------------- 模板

class ListThemesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.themes = tmp.name
        _write_json(os.path.join(self.themes, "default.json"),
                    {"themes": "default", "capabilities": {"draw": ["成绩板"], "edit": ["坐标"]}})
        _write_json(os.path.join(self.themes, "mmj.json"), {"themes": "mmj"})
        # 檔名與渲染分支不同：name=my_mmj、kind=mmj
        _write_json(os.path.join(self.themes, "my_mmj.json"), {"themes": "mmj"})
        patcher = mock.patch.object(theme_jobs, "themes_dir", side_effect=lambda: self.themes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_default_is_listed_with_all_keys(self):
        themes = settings_ops.list_themes()
        names = [item["name"] for item in themes]
        self.assertIn("default", names)
        for item in themes:
            self.assertEqual(set(item), {"name", "kind", "capabilities"})
            self.assertIsInstance(item["name"], str)
            self.assertIsInstance(item["kind"], str)

    def test_kind_is_renderer_branch_and_capabilities_come_from_theme(self):
        by_name = {item["name"]: item for item in settings_ops.list_themes()}
        self.assertEqual(by_name["default"]["kind"], "default")
        self.assertEqual(by_name["default"]["capabilities"]["draw"], ["成绩板"])
        self.assertEqual(by_name["my_mmj"]["kind"], "mmj")
        self.assertIsNone(by_name["mmj"]["capabilities"])


# --------------------------------------------------------------------- 版本選擇

class VersionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp)
        _write_json(self.paths["meta_file"], {"schema": 1, "region": "CN"})
        _write_json(self.paths["data_file"], [
            {"clip_id": "Best_1", "id": 1, "song_name": "曲一", "level_index": 3,
             "level_cn": 14.5, "level_jp": 14.6, "level_int": 14.4},
            {"clip_id": "Best_2", "id": 2, "song_name": "曲二", "level_index": 2,
             "level_cn": 13.0, "level_jp": 13.1, "level_int": 13.2},
        ])
        os.makedirs(self.paths["image_dir"], exist_ok=True)
        _write_json(os.path.join(self.paths["image_dir"], "versions_manifest.json"),
                    {"versions": ["CN", "JP"], "layout": 1})
        # 空索引：定數全部從存檔的 level_cn/jp/int 來，測試不碰真實曲庫
        patcher = mock.patch.object(
            version_picker, "load_song_indexes",
            return_value={"CN": {}, "CN_TITLE": {}, "JP": {}, "INT": {}, "INT_ID": {}})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_state_token_and_available_selection(self):
        state = settings_ops.version_state(self.paths)
        self.assertEqual(state["region"], "CN")
        self.assertEqual(state["token"], ("player", "20250101_120000", "CN"))
        self.assertEqual(state["available"], ["CN", "INT", "JP"])
        self.assertEqual(state["selected"], ["CN", "JP"])  # 沿用 versions_manifest
        self.assertEqual(state["coverage"], {"CN": 2, "INT": 2, "JP": 2})
        self.assertTrue(state["ready"])

    def test_state_without_song_library_is_not_ready(self):
        with mock.patch.object(version_picker, "load_song_indexes", return_value=None):
            state = settings_ops.version_state(self.paths)
        self.assertFalse(state["ready"])
        self.assertEqual(state["available"], [])
        self.assertEqual(state["selected"], [])
        self.assertEqual(state["coverage"], {})

    def test_apply_versions_writes_versions_manifest(self):
        result = settings_ops.apply_versions(
            self.paths, {"version_ref": "CN", "version_cmp1": "INT", "version_cmp2": ""})
        self.assertEqual(result["selected"], ["CN", "INT"])
        manifest_path = os.path.join(self.paths["image_dir"], "versions_manifest.json")
        from core import image_utils

        manifest = _read_json(manifest_path)
        self.assertEqual(manifest.get("versions"), ["CN", "INT"])
        self.assertEqual(manifest.get("layout"), image_utils.VERSION_COLUMN_LAYOUT_VERSION)
        self.assertEqual(set((manifest.get("logos") or {}).keys()), {"CN", "INT"})

    def test_apply_versions_dedupes_and_requires_base(self):
        result = settings_ops.apply_versions(
            self.paths, {"version_ref": "CN", "version_cmp1": "CN", "version_cmp2": None})
        self.assertEqual(result["selected"], ["CN"])
        with self.assertRaises(CoreError) as ctx:
            settings_ops.apply_versions(self.paths, {"version_ref": "", "version_cmp1": "JP"})
        self.assertEqual(ctx.exception.code, "version_invalid")

    def test_apply_versions_rejects_unknown_or_unavailable(self):
        with self.assertRaises(CoreError) as ctx:
            settings_ops.apply_versions(self.paths, {"version_ref": "XX"})
        self.assertEqual(ctx.exception.code, "version_invalid")
        with mock.patch.object(version_picker, "version_coverage",
                               return_value={"CN": 2, "JP": 0, "INT": 0}):
            with self.assertRaises(CoreError) as ctx:
                settings_ops.apply_versions(self.paths, {"version_ref": "INT"})
        self.assertEqual(ctx.exception.code, "version_invalid")

    def test_apply_versions_accepts_version_state_selected(self):
        state = settings_ops.version_state(self.paths)
        result = settings_ops.apply_versions(self.paths, {"selected": ["JP", "INT"]})
        self.assertEqual(state["selected"], ["CN", "JP"])
        self.assertEqual(result["selected"], ["JP", "INT"])

    def test_apply_versions_without_library_still_writes_and_echoes_selection(self):
        with mock.patch.object(version_picker, "load_song_indexes", return_value=None):
            result = settings_ops.apply_versions(self.paths, {"version_ref": "JP"})
        self.assertEqual(result["selected"], ["JP"])
        self.assertFalse(result["ready"])
        manifest_path = os.path.join(self.paths["image_dir"], "versions_manifest.json")
        self.assertEqual(_read_json(manifest_path)["versions"], ["JP"])


# --------------------------------------------------------------------- 逐首影片來源

class VideosTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp)
        _write_json(self.paths["data_file"], [
            {"clip_id": "Best_1", "id": 1, "song_name": "曲一", "level_index": 3},
            {"clip_id": "Best_2", "id": 2, "song_name": "曲二", "level_index": 2},
        ])
        # 下載器名固定成 yt-dlp，索引檔才會是 config_yt（不讀本機 global_config）
        patcher = mock.patch("core.prepare_jobs.downloader_name", return_value="yt-dlp")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cache_file = os.path.join(self.tmp, "cache", "video_cache_index.json")
        cache_patcher = mock.patch.object(settings_ops, "_video_cache_index_file",
                                          side_effect=lambda: self.cache_file)
        cache_patcher.start()
        self.addCleanup(cache_patcher.stop)

    def test_list_videos_reads_index_and_reports_gaps(self):
        videos = settings_ops.list_videos(self.paths)
        self.assertEqual([item["clip_id"] for item in videos], ["Best_1", "Best_2"])
        first = videos[0]
        for key in ("clip_id", "key", "id", "song_name", "level_index", "level_label",
                    "video_info_match", "video_info_list", "source", "source_label",
                    "clip_file", "cache_status", "cache_status_label"):
            self.assertIn(key, first)
        self.assertEqual(first["video_info_match"], {})
        self.assertEqual(first["source"], "none")
        self.assertEqual(first["level_label"], "MASTER")
        self.assertEqual(first["clip_file"], "1-MASTER.mp4")

    def test_set_video_source_writes_both_keys_and_round_trips(self):
        info = {"id": "VID123", "title": "谱面", "source": "youtube",
                "duration": 12, "url": "https://example.invalid/VID123"}
        updated = settings_ops.set_video_source(self.paths, "Best_1", info)
        self.assertEqual(updated["video_info_match"], info)
        self.assertEqual(updated["video_info_list"], [info])
        self.assertTrue(updated["source_label"])
        self.assertFalse(updated["cache_cleared"])

        # 直接讀索引檔：兩個鍵都寫進去了（舊頁手動換源就是同時改 match 與 list）
        records = _read_json(self.paths["config_yt"])
        target = next(item for item in records if item["clip_id"] == "Best_1")
        self.assertEqual(target["video_info_match"], info)
        self.assertEqual(target["video_info_list"], [info])

        # 再讀一次清單，內容一致
        again = {item["clip_id"]: item for item in settings_ops.list_videos(self.paths)}
        self.assertEqual(again["Best_1"]["video_info_match"], info)

    def test_unknown_clip_id_raises_core_error(self):
        with self.assertRaises(CoreError) as ctx:
            settings_ops.set_video_source(self.paths, "Best_99", {"id": "x", "source": "youtube"})
        self.assertEqual(ctx.exception.code, "clip_not_found")
        self.assertIn("Best_99", ctx.exception.message)

    def test_invalid_video_info_raises_core_error(self):
        with self.assertRaises(CoreError) as ctx:
            settings_ops.set_video_source(self.paths, "Best_1", {})
        self.assertEqual(ctx.exception.code, "video_invalid")

    def test_changing_source_clears_video_cache_marker(self):
        _write_json(self.cache_file, {
            "1-MASTER": {"video_id": "OLD", "p_index": 0},
            "2-EXPERT": {"video_id": "OTHER", "p_index": 0},
        })
        updated = settings_ops.set_video_source(
            self.paths, "Best_1",
            {"id": "NEW", "title": "新的", "source": "youtube", "duration": 9})
        self.assertTrue(updated["cache_cleared"])
        cache = _read_json(self.cache_file)
        self.assertNotIn("1-MASTER", cache)
        self.assertIn("2-EXPERT", cache, "不該清掉別首的快取標記")


class TimelineExtrasInPrepareTest(unittest.TestCase):
    """時間軸額外插入片段併入準備頁清單、換源回寫與刪除同步（不碰真實存檔）。"""

    def setUp(self):
        self.tmp = os.path.join(ROOT, "_tmp", f"test_timeline_extras_{uuid.uuid4().hex}")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp)
        self.downloads = os.path.join(self.tmp, "videos", "downloads")
        for folder in (os.path.dirname(self.paths["video_config"]),
                       os.path.join(self.paths["image_dir"], "background"),
                       self.downloads):
            os.makedirs(folder, exist_ok=True)
        _write_json(self.paths["data_file"], [
            {"clip_id": "Best_1", "id": 1, "song_name": "曲一", "level_index": 3},
        ])
        card = os.path.join(self.paths["image_dir"], "background", "Other_1.png")
        with open(card, "wb") as handle:
            handle.write(b"\x89PNG\r\n\x1a\n")
        videos = [
            {"clip_id": "Best_1", "id": 1, "song_name": "曲一", "level_index": 3,
             "main_image": "", "video": "", "duration": 10, "start": 0, "end": 10},
            {"clip_id": "Other_1", "id": 2, "song_name": "加曲", "level_index": 3,
             "main_image": card, "video": "", "duration": 10, "start": 0, "end": 10,
             "is_other_card": True, "score": 1009000, "artist": "A"},
            {"clip_id": "Trans_1", "song_name": "過渡", "duration": 3,
             "start": 0, "end": 3, "is_transition": True, "video": ""},
        ]
        from core import timeline_ops
        timeline_ops.save_video_config(
            self.paths["video_config"],
            {"intro": [], "main": videos, "ending": []})
        self.cache_file = os.path.join(self.tmp, "cache", "video_cache_index.json")
        for patcher in (
            mock.patch("core.prepare_jobs.downloader_name", return_value="yt-dlp"),
            mock.patch.object(settings_ops, "_video_cache_index_file",
                              side_effect=lambda: self.cache_file),
            mock.patch.object(settings_ops, "DOWNLOADS_DIR", self.downloads),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_list_videos_merges_timeline_extras_with_card_and_source_mark(self):
        videos = settings_ops.list_videos(self.paths)
        ids = [item["clip_id"] for item in videos]
        self.assertEqual(ids, ["Best_1", "Other_1"])
        extra = videos[1]
        self.assertTrue(extra["from_timeline"])
        self.assertEqual(extra["origin"], "timeline")
        self.assertTrue(extra["card_ok"])
        self.assertTrue(extra["card_path"].endswith("Other_1.png"))
        self.assertNotIn("Trans_1", ids)
        self.assertFalse(videos[0]["from_timeline"])

    def test_prepare_load_rows_keeps_timeline_card_status(self):
        from ui_nicegui.pages import prepare_sources

        loaded = prepare_sources._load_rows(dict(self.paths))
        extra = next(row for row in loaded["rows"] if row["clip_id"] == "Other_1")
        self.assertTrue(extra["card_ok"])
        self.assertIn("Other_1.png", extra["card_path"])

    def test_set_video_source_writes_back_timeline_video_and_does_not_touch_b30(self):
        video = os.path.join(self.downloads, "2-MASTER.mp4")
        with open(video, "wb") as handle:
            handle.write(b"fake-video-bytes")
        info = {"id": "2", "title": "新來源", "source": "youtube",
                "url": "https://example.invalid/2"}
        updated = settings_ops.set_video_source(self.paths, "Other_1", info)
        self.assertTrue(updated["from_timeline"])
        self.assertEqual(updated["video_info_match"], info)
        self.assertTrue(updated["video"].endswith("2-MASTER.mp4"))
        from core import timeline_ops
        config = timeline_ops.load_video_config(self.paths["video_config"])
        clip = next(c for c in config["main"] if c["clip_id"] == "Other_1")
        self.assertEqual(clip["video_info_match"], info)
        self.assertEqual(clip["video_info_list"], [info])
        self.assertTrue(clip["video"].endswith("2-MASTER.mp4"))
        self.assertEqual(_read_json(self.paths["data_file"])[0]["clip_id"], "Best_1")
        records = _read_json(self.paths["config_yt"])
        self.assertNotIn("Other_1", [item.get("clip_id") for item in records])
        again = {row["clip_id"]: row for row in settings_ops.list_videos(self.paths)}
        self.assertEqual(again["Other_1"]["video_info_match"], info)
        self.assertEqual(again["Other_1"]["cache_status"], "cached")

    def test_deleted_timeline_extra_disappears_without_garbage(self):
        from core import timeline_commands
        timeline_commands.delete_clip_by_id(self.paths, "Other_1")
        ids = [row["clip_id"] for row in settings_ops.list_videos(self.paths)]
        self.assertNotIn("Other_1", ids)
        self.assertIn("Best_1", ids)
        records = _read_json(self.paths["config_yt"])
        self.assertNotIn("Other_1", [item.get("clip_id") for item in records])


# --------------------------------------------------------------------- 卡片重生成

class RegenResourcesTest(unittest.TestCase):
    def test_delegates_to_prepare_ops_and_maps_shape(self):
        save_paths = {"meta_file": "x/save_meta.json"}
        fake = {"kind": "cards", "total": 3,
                "counts": {"ok": 2, "skipped": 0, "failed": 1},
                "failed": [{"key": "Best_3", "status": "failed", "reason": "no data"}]}
        progress = mock.Mock()
        with mock.patch.object(prepare_ops, "run_cards", return_value=fake) as run:
            result = settings_ops.regen_resources(save_paths, force=True, on_progress=progress)
        run.assert_called_once_with(save_paths, force=True, on_progress=progress)
        self.assertEqual(result["ok"], 2)
        self.assertEqual(result["failed"], fake["failed"])
        self.assertEqual(result["total"], 3)
        self.assertIn("生成失敗", "；".join(result["warnings"]))

    def test_skipped_items_become_warning(self):
        fake = {"kind": "cards", "total": 2,
                "counts": {"ok": 0, "skipped": 2, "failed": 0}, "failed": []}
        with mock.patch.object(prepare_ops, "run_cards", return_value=fake):
            result = settings_ops.regen_resources({"meta_file": "x"}, force=False)
        self.assertEqual(result["ok"], 0)
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["skipped"], 2)
        self.assertIn("跳過 2 張", "；".join(result["warnings"]))


# --------------------------------------------------------------------- 套用模板

class ApplyThemeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.themes = os.path.join(self.tmp, "themes")
        _write_json(os.path.join(self.themes, "default.json"),
                    {"themes": "default", "capabilities": {"draw": ["成绩板"]}})
        patcher = mock.patch.object(theme_jobs, "themes_dir", side_effect=lambda: self.themes)
        patcher.start()
        self.addCleanup(patcher.stop)
        save_dir = os.path.join(self.tmp, "b30_datas", "player", "20250101_120000")
        self.themes_dir = self.themes
        self.save_paths = {
            "meta_file": os.path.join(save_dir, "save_meta.json"),
            "custom_style": os.path.join(save_dir, "customization.json"),
            "video_config": os.path.join(save_dir, "video_configs.json"),
            "image_dir": os.path.join(save_dir, "images"),
        }

    def test_apply_copies_template_into_save(self):
        result = settings_ops.apply_theme(self.save_paths, "default")
        self.assertEqual(result["theme"], "default")
        self.assertEqual(result["regen"], {"regen": 0, "failed": 0, "error": ""})
        style = _read_json(self.save_paths["custom_style"])
        self.assertEqual(style["themes"], "default")
        self.assertTrue(os.path.exists(os.path.join(self.themes_dir, "default.json")))

    def test_custom_prefix_unlocks_editing_mode(self):
        result = settings_ops.apply_theme(self.save_paths, "custom_default")
        self.assertEqual(result["theme"], "custom_default")
        style = _read_json(self.save_paths["custom_style"])
        self.assertEqual(style["themes"], "custom_default")

    def test_regen_records_and_clears_manifest_run(self):
        result = settings_ops.apply_theme(self.save_paths, "default", regen=True)
        self.assertEqual(set(result["regen"]), {"regen", "failed", "error"})
        manifest_path = os.path.join(os.path.dirname(self.save_paths["meta_file"]),
                                     "save_manifest.json")
        manifest = _read_json(manifest_path)
        self.assertEqual(manifest["run"], {}, "重畫結束要把 run 收尾，UI 才不會一直顯示生成中")
        self.assertEqual(manifest["last_run"]["kind"], "theme")

    def test_unknown_theme_raises_core_error(self):
        with self.assertRaises(CoreError) as ctx:
            settings_ops.apply_theme(self.save_paths, "no_such_theme")
        self.assertEqual(ctx.exception.code, "theme_invalid")

    def test_missing_save_paths_raises_core_error(self):
        with self.assertRaises(CoreError) as ctx:
            settings_ops.apply_theme({}, "default")
        self.assertEqual(ctx.exception.code, "save_paths_invalid")


# --------------------------------------------------------------------- 畫面渲染參數

REAL_CONFIG_PATH = os.path.join(ROOT, "global_config.yaml")


def _write_yaml(path: str, data) -> None:
    import yaml

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        yaml.dump(data, handle)


def _read_yaml(path: str):
    import yaml

    with open(path, "r", encoding="utf-8") as handle:
        return yaml.load(handle, Loader=yaml.FullLoader)


def _file_bytes(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def _render_config() -> dict:
    """一份像真的 global_config.yaml：四個渲染鍵 + 一堆無關鍵（apply 不准丟）。"""
    return {
        "VIDEO_RES": (1920, 1080),  # 真檔存的就是 !!python/tuple
        "VIDEO_BITRATE": 5000,
        "VIDEO_TRANS_ENABLE": True,
        "VIDEO_TRANS_TIME": 1.5,
        "DATA_ROOT": "../chu-gen",
        "DOWNLOADER": "yt-dlp",
        "CLIP_PLAY_TIME": 10,
        "SEARCH_WAIT_TIME": [1, 10],
        "CUSTOMER_PO_TOKEN": {"po_token": "", "visitor_data": ""},
    }


class RenderSettingsTest(unittest.TestCase):
    """④ 匯出「改畫面參數」的存檔層契約（`global_config.yaml`）。

    全程只碰臨時檔：`core.paths.GLOBAL_CONFIG_PATH` 被指到 TemporaryDirectory，
    真檔則在 setUp／tearDown 兩端比對位元組（測試若誤寫真檔就會紅在 tearDown）。
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "global_config.yaml")
        _write_yaml(self.path, _render_config())
        real_before = _file_bytes(REAL_CONFIG_PATH)
        patcher = mock.patch("core.paths.GLOBAL_CONFIG_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.assertEqual(
            _file_bytes(REAL_CONFIG_PATH), real_before, "測試動到了真的 global_config.yaml"))

    def test_patched_path_is_not_the_real_file(self):
        self.assertEqual(paths.GLOBAL_CONFIG_PATH, self.path)
        self.assertNotEqual(paths.GLOBAL_CONFIG_PATH, REAL_CONFIG_PATH)

    def test_read_returns_what_the_renderer_would_use(self):
        self.assertEqual(settings_ops.read_render_settings(), {
            "resolution": [1920, 1080],  # yaml tuple 收成 JSON 友善的 list
            "bitrate": 5000,
            "trans_enabled": True,
            "trans_duration": 1.5,
            "encoder": "",
        })

    def test_read_falls_back_like_export_ops_when_keys_are_missing(self):
        _write_yaml(self.path, {"DATA_ROOT": "../chu-gen"})
        values = settings_ops.read_render_settings()
        self.assertEqual(values["resolution"], [1920, 1080])
        self.assertEqual(values["bitrate"], 5000)
        self.assertTrue(values["trans_enabled"])
        self.assertEqual(values["trans_duration"], 0.0)
        self.assertEqual(values["encoder"], "")

    def test_brightness_is_gone_from_the_render_settings_contract(self):
        """`VIDEO_BRIGHTNESS` 是死鍵：契約、預設值、校驗常數裡都不准再出現。"""
        self.assertNotIn("brightness", settings_ops.read_render_settings())
        self.assertNotIn("brightness", settings_ops.DEFAULT_RENDER)
        self.assertFalse(hasattr(settings_ops, "RENDER_BRIGHTNESS_RANGE"),
                         "RENDER_BRIGHTNESS_RANGE 應該隨死鍵一起刪掉")

    def test_read_tolerates_broken_resolution(self):
        _write_yaml(self.path, dict(_render_config(), VIDEO_RES="1280x720"))
        # 字串會被 list() 拆成字元（export_ops 會算出 1×2 的假分辨率），這裡一律退讓
        self.assertEqual(settings_ops.read_render_settings()["resolution"], [1920, 1080])
        _write_yaml(self.path, dict(_render_config(), VIDEO_RES=1920))
        self.assertEqual(settings_ops.read_render_settings()["resolution"], [1920, 1080])

    def test_apply_writes_values_and_round_trips(self):
        applied = settings_ops.apply_render_settings({
            "resolution": [1280, 720],
            "bitrate": 8000,
            "trans_enabled": False,
            "trans_duration": 2.5,
            "encoder": "h264_nvenc",
        })
        self.assertEqual(applied["resolution"], [1280, 720])
        self.assertEqual(applied["bitrate"], 8000)
        self.assertFalse(applied["trans_enabled"])
        self.assertEqual(applied["trans_duration"], 2.5)
        self.assertEqual(applied["encoder"], "h264_nvenc")

        on_disk = _read_yaml(self.path)  # 真的落盤了，不是只回傳
        self.assertEqual(on_disk["VIDEO_RES"], [1280, 720])
        self.assertEqual(on_disk["VIDEO_BITRATE"], 8000)
        self.assertFalse(on_disk["VIDEO_TRANS_ENABLE"])
        self.assertEqual(on_disk["VIDEO_TRANS_TIME"], 2.5)
        self.assertEqual(on_disk["VIDEO_ENCODER"], "h264_nvenc")
        self.assertNotIn("VIDEO_BRIGHTNESS", on_disk, "亮度不住 global_config")
        self.assertEqual(settings_ops.read_render_settings(), applied, "read／apply 往返要一致")

    def test_apply_drops_legacy_video_brightness_key(self):
        """舊存檔殘留的 `VIDEO_BRIGHTNESS`：一次寫回就清掉，不再有消費者。"""
        _write_yaml(self.path, dict(_render_config(), VIDEO_BRIGHTNESS=-0.3))
        settings_ops.apply_render_settings({"bitrate": 6000})
        on_disk = _read_yaml(self.path)
        self.assertNotIn("VIDEO_BRIGHTNESS", on_disk)
        self.assertEqual(on_disk["VIDEO_BITRATE"], 6000)

    def test_apply_keeps_unrelated_config_keys(self):
        original = _render_config()
        settings_ops.apply_render_settings({"bitrate": 6000})
        on_disk = _read_yaml(self.path)
        for key, value in original.items():
            if key.startswith("VIDEO_"):
                continue
            self.assertEqual(on_disk[key], value, f"無關的配置鍵【{key}】被丟掉了")
        self.assertEqual(on_disk["VIDEO_BITRATE"], 6000)
        # 沒給的渲染鍵原樣留著（真檔的 VIDEO_RES 本來就是 yaml tuple，這裡不強行改型別）
        self.assertEqual(list(on_disk["VIDEO_RES"]), [1920, 1080])

    def test_apply_partial_only_touches_given_keys(self):
        settings_ops.apply_render_settings({"trans_duration": 3})
        on_disk = _read_yaml(self.path)
        self.assertEqual(on_disk["VIDEO_TRANS_TIME"], 3.0)
        self.assertEqual(on_disk["VIDEO_BITRATE"], 5000)
        self.assertTrue(on_disk["VIDEO_TRANS_ENABLE"])

    def test_apply_accepts_every_encoder_in_the_variables_table(self):
        for codec in settings_ops.allowed_encoders():
            with self.subTest(codec=codec):
                self.assertEqual(
                    settings_ops.apply_render_settings({"encoder": codec})["encoder"], codec)
        self.assertEqual(settings_ops.apply_render_settings({"encoder": ""})["encoder"], "")

    def test_allowed_encoders_comes_from_core_variables(self):
        """「認得」的名字（校驗用）仍然是 `core.variables` 的整份總表，不因實探而縮水。"""
        from core import variables

        expected = list(variables.ENCODER_BY_CODEC)
        expected += [codec for codec in variables.SOFTWARE_ENCODERS
                     if codec not in variables.ENCODER_BY_CODEC]
        self.assertEqual(settings_ops.allowed_encoders(), expected)

    def test_encoder_choices_only_list_what_this_machine_can_run(self):
        """本機沒裝／跑不動的編碼器不准出現在下拉（實探只回 h264_nvenc 的機器為例）。"""
        with mock.patch("core.ffmpeg.probe_hw_encoders",
                        return_value=[("h264_nvenc", "NVIDIA NVENC")]):
            choices = settings_ops.render_encoder_choices()
        self.assertEqual([item["codec"] for item in choices],
                         ["", "h264_nvenc", "libx264", "libx265"])
        labels = " ".join(str(item["label"]) for item in choices)
        for not_here in ("h264_videotoolbox", "VideoToolbox", "h264_amf", "h264_qsv"):
            self.assertNotIn(not_here, labels, f"{not_here} 不在本機可用清單裡，不准列")
        for item in choices:
            self.assertEqual(set(item), {"codec", "label"})
            self.assertTrue(str(item["label"]).strip())

    def test_auto_choice_is_first_and_has_no_stale_note(self):
        with mock.patch("core.ffmpeg.probe_hw_encoders", return_value=[]):
            choices = settings_ops.render_encoder_choices()
        self.assertEqual(choices[0]["codec"], "")
        self.assertIn("自動", choices[0]["label"])
        # 舊文案「目前 export_ops 一律走這條」已經不成立（VIDEO_ENCODER 現在真的會生效）
        self.assertNotIn("export_ops", choices[0]["label"])
        self.assertNotIn("一律走這條", choices[0]["label"])

    def test_software_choices_come_from_the_variables_table(self):
        from core import variables

        software = [row["codec"] for row in variables.HW_ENCODERS if row.get("software")]
        self.assertEqual(software, ["libx264", "libx265"])
        with mock.patch("core.ffmpeg.probe_hw_encoders", return_value=[]):
            choices = settings_ops.render_encoder_choices()
        self.assertEqual([item["codec"] for item in choices[1:]], software)

    def test_saved_but_unavailable_encoder_stays_listed(self):
        """已保存但目前不可用：保留一項並標註，避免下拉因為值沒有選項而變空。"""
        with mock.patch("core.ffmpeg.probe_hw_encoders",
                        return_value=[("h264_nvenc", "NVIDIA NVENC")]):
            choices = settings_ops.render_encoder_choices("h264_amf")
        labels = {item["codec"]: item["label"] for item in choices}
        self.assertIn("h264_amf", labels)
        self.assertIn("本機目前不可用", labels["h264_amf"])
        # 已保存且本機可用時不重複列一項
        with mock.patch("core.ffmpeg.probe_hw_encoders",
                        return_value=[("h264_nvenc", "NVIDIA NVENC")]):
            dup = settings_ops.render_encoder_choices("h264_nvenc")
        self.assertEqual([item["codec"] for item in dup].count("h264_nvenc"), 1)

    def _invalid(self, params) -> CoreError:
        """不合法參數：丟 CoreError("render_settings_invalid")，且原檔一個字都不動。"""
        before = _file_bytes(self.path)
        with self.assertRaises(CoreError) as ctx:
            settings_ops.apply_render_settings(params)
        self.assertEqual(ctx.exception.code, "render_settings_invalid")
        self.assertTrue(ctx.exception.message)
        self.assertEqual(_file_bytes(self.path), before, "不合法參數不准覆蓋原檔")
        return ctx.exception

    def test_rejects_resolution_that_is_not_two_positive_ints(self):
        for bad in ([0, 1080], [-1920, 1080], [1920, -1080], [1920, 1080, 0],
                    [True, 1080], [1920.5, 1080], ["1920", "1080"], "1920x1080",
                    [1920], None):
            with self.subTest(resolution=bad):
                self._invalid({"resolution": bad})

    def test_rejects_illegal_bitrate(self):
        for bad in (0, -1, 999, 20001, 100000, "fast", True, None):
            with self.subTest(bitrate=bad):
                self._invalid({"bitrate": bad})

    def test_rejects_negative_transition_duration(self):
        for bad in (-0.1, -5, "1.5", True, None):
            with self.subTest(duration=bad):
                self._invalid({"trans_duration": bad})

    def test_rejects_non_boolean_transition_switch(self):
        self._invalid({"trans_enabled": "yes"})

    def test_rejects_encoder_outside_the_allowed_list(self):
        for bad in ("h264_foo", "nvenc", 123):
            with self.subTest(encoder=bad):
                self._invalid({"encoder": bad})

    def test_rejects_removed_brightness_key(self):
        """`VIDEO_BRIGHTNESS` 已刪除：再送 `brightness` 就是「不認識的畫面參數」。"""
        self.assertIn("brightness", self._invalid({"brightness": 0.2}).message)
        self.assertIn("brightness", self._invalid({"brightness": -1.5}).message)
        self.assertIn("brightness", self._invalid({"brightness": "0.2"}).message)

    def test_rejects_params_that_are_not_a_mapping(self):
        for bad in ([("bitrate", 8000)], "bitrate=8000", None, 42):
            with self.subTest(params=bad):
                self._invalid(bad)

    def test_rejects_unknown_or_empty_params(self):
        self.assertIn("VIDEO_FPS", self._invalid({"VIDEO_FPS": 60}).message)
        self._invalid({})

    def test_write_failure_becomes_core_error_and_keeps_old_file(self):
        before = _file_bytes(self.path)
        with mock.patch.object(settings_ops, "write_global_config",
                               side_effect=OSError("disk full")):
            with self.assertRaises(CoreError) as ctx:
                settings_ops.apply_render_settings({"bitrate": 8000})
        self.assertEqual(ctx.exception.code, "render_settings_write_failed")
        self.assertEqual(_file_bytes(self.path), before)

    def test_unreadable_config_becomes_core_error(self):
        os.remove(self.path)
        with self.assertRaises(CoreError) as ctx:
            settings_ops.read_render_settings()
        self.assertEqual(ctx.exception.code, "settings_unreadable")


# --------------------------------------------------------------------- 樣式（文本渲染參數）

# 假的字體清單：不讀真 assets/fonts（否則測試結果會跟著機器上的字體檔漂）。
REAL_FONT = "SOURCEHANSANSSC-BOLD.OTF"
OTHER_FONT = "SweiBellLegCJKsc-Black.ttf"
FAKE_FONTS = [REAL_FONT, OTHER_FONT]


def _customization() -> dict:
    """一份像真的 customization.json：含大量不會被 patch 的深層鍵（position／顏色／版面）。"""
    return {
        "themes": "mmj",
        "darkness": 0.2,
        "position": {
            "video": {"content": [0.748, 0.139], "intro": [0.155, 0.09],
                      "overlay": [0.02135, 0.03056]},
            "text": {"content": [0.05, 0.05]},
        },
        "styleConfig": {
            "content": {"font": REAL_FONT, "size": 29, "color": [255, 255, 255],
                        "stroke": {"enable": True, "color": [17, 24, 39], "width": 2}},
            "intro": {"font": REAL_FONT, "size": 44, "color": [255, 255, 255],
                      "stroke": {"enable": False, "color": [0, 0, 0], "width": 0}},
        },
        "layoutConfig": {
            "content": {"width": 436, "lineSpacing": 8, "autoHeight": True,
                        "AlignConfig": {"horizontal": "left", "vertical": "top"}},
            "intro": {"width": 1080, "lineSpacing": 8, "autoHeight": True,
                      "AlignConfig": {"horizontal": "center", "vertical": "center"}},
        },
    }


def _write_raw(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class CustomizationFileTest(unittest.TestCase):
    """`core.theme_jobs.update_customization_file` 的底層契約（合併／校驗／備份／原子寫入）。

    全程只碰 TemporaryDirectory：真 `_data` 存檔一概不碰。
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp)
        self.style_path = self.paths["custom_style"]
        self.bak_path = self.style_path + ".bak"
        _write_json(self.style_path, _customization())

    def test_merges_only_given_keys_and_returns_full_dict(self):
        result = theme_jobs.update_customization_file(
            self.style_path, {"styleConfig": {"content": {"size": 33}}})
        self.assertEqual(result["styleConfig"]["content"]["size"], 33)
        self.assertEqual(result["styleConfig"]["content"]["color"], [255, 255, 255])
        self.assertEqual(result["styleConfig"]["intro"], _customization()["styleConfig"]["intro"])
        self.assertEqual(result["position"], _customization()["position"])
        self.assertEqual(result["darkness"], 0.2)
        self.assertEqual(_read_json(self.style_path), result, "回傳值要等於落盤內容")

    def test_custom_prefix_is_added_once(self):
        for theme, expected in (("mmj", "custom_mmj"), ("custom_mmj", "custom_mmj")):
            with self.subTest(theme=theme):
                _write_json(self.style_path, dict(_customization(), themes=theme))
                result = theme_jobs.update_customization_file(
                    self.style_path, {"styleConfig": {"content": {"size": 30}}})
                self.assertEqual(result["themes"], expected)
                self.assertEqual(_read_json(self.style_path)["themes"], expected)

    def test_mark_custom_false_keeps_theme(self):
        result = theme_jobs.update_customization_file(
            self.style_path, {"styleConfig": {"content": {"size": 30}}}, mark_custom=False)
        self.assertEqual(result["themes"], "mmj")

    def test_empty_theme_is_not_invented(self):
        data = _customization()
        data.pop("themes")
        _write_json(self.style_path, data)
        result = theme_jobs.update_customization_file(
            self.style_path, {"styleConfig": {"content": {"size": 30}}})
        self.assertNotIn("themes", result)

    def test_schema_violation_writes_nothing(self):
        before = _file_bytes(self.style_path)
        with self.assertRaises(CoreError) as ctx:
            theme_jobs.update_customization_file(self.style_path, {"position": []})
        self.assertEqual(ctx.exception.code, "customization_invalid")
        self.assertEqual(_file_bytes(self.style_path), before)
        self.assertFalse(os.path.exists(self.bak_path), "校驗失敗不該留下 .bak")

    def test_missing_file_raises_missing(self):
        os.remove(self.style_path)
        with self.assertRaises(CoreError) as ctx:
            theme_jobs.update_customization_file(self.style_path, {"darkness": 0.1})
        self.assertEqual(ctx.exception.code, "customization_missing")

    def test_broken_json_raises_unreadable(self):
        _write_raw(self.style_path, "{not json")
        with self.assertRaises(CoreError) as ctx:
            theme_jobs.update_customization_file(self.style_path, {"darkness": 0.1})
        self.assertEqual(ctx.exception.code, "customization_unreadable")

    def test_patch_must_be_mapping(self):
        for bad in ([("darkness", 0.1)], "darkness=0.1", None, 42):
            with self.subTest(patch=bad):
                with self.assertRaises(CoreError) as ctx:
                    theme_jobs.update_customization_file(self.style_path, bad)
                self.assertEqual(ctx.exception.code, "customization_invalid")


class CustomizationOpsTest(unittest.TestCase):
    """`core.settings_ops` 對外暴露的樣式入口（③ 剪輯「樣式」tab 的存檔層）。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.paths = paths.get_data_paths("player", "20250101_120000", root=self.tmp)
        self.style_path = self.paths["custom_style"]
        self.bak_path = self.style_path + ".bak"
        _write_json(self.style_path, _customization())
        # 字體清單固定成假的：校驗走 available_fonts()，不讀本機 assets/fonts
        patcher = mock.patch.object(settings_ops, "available_fonts",
                                    side_effect=lambda: list(FAKE_FONTS))
        patcher.start()
        self.addCleanup(patcher.stop)

    # ------------------------------------------------ 讀
    def test_read_returns_whole_file(self):
        self.assertEqual(settings_ops.read_customization(self.paths), _customization())

    def test_read_missing_file_raises_missing(self):
        os.remove(self.style_path)
        with self.assertRaises(CoreError) as ctx:
            settings_ops.read_customization(self.paths)
        self.assertEqual(ctx.exception.code, "customization_missing")

    def test_read_non_mapping_raises_invalid(self):
        _write_raw(self.style_path, "[]")
        with self.assertRaises(CoreError) as ctx:
            settings_ops.read_customization(self.paths)
        self.assertEqual(ctx.exception.code, "customization_invalid")

    def test_read_broken_json_raises_unreadable(self):
        _write_raw(self.style_path, "{not json")
        with self.assertRaises(CoreError) as ctx:
            settings_ops.read_customization(self.paths)
        self.assertEqual(ctx.exception.code, "customization_unreadable")

    def test_read_empty_file_raises_unreadable(self):
        _write_raw(self.style_path, "")
        with self.assertRaises(CoreError) as ctx:
            settings_ops.read_customization(self.paths)
        self.assertEqual(ctx.exception.code, "customization_unreadable")

    def test_read_without_save_paths_key_raises(self):
        with self.assertRaises(CoreError) as ctx:
            settings_ops.read_customization({})
        self.assertEqual(ctx.exception.code, "save_paths_invalid")

    # ------------------------------------------------ 寫／往返
    def test_update_then_read_round_trips(self):
        applied = settings_ops.update_customization(self.paths, {
            "font": OTHER_FONT, "size": 34, "stroke_enable": True,
            "stroke_width": 3, "horizontal": "center", "vertical": "bottom"})
        self.assertEqual(settings_ops.read_customization(self.paths), applied)
        self.assertEqual(settings_ops.text_render_params(applied, section="main"), {
            "section": "content", "font": OTHER_FONT, "size": 34,
            "stroke_enable": True, "stroke_width": 3,
            "horizontal": "center", "vertical": "bottom"})

    def test_partial_update_keeps_the_rest(self):
        settings_ops.update_customization(self.paths, {"size": 34, "stroke_width": 5})
        settings_ops.update_customization(self.paths, {"size": 36})
        params = settings_ops.text_render_params(settings_ops.read_customization(self.paths))
        self.assertEqual(params["size"], 36)
        self.assertEqual(params["stroke_width"], 5, "第二次保存不准把線寬洗回預設")
        self.assertEqual(params["font"], REAL_FONT)

    def test_untouched_nested_keys_are_preserved(self):
        original = _customization()
        settings_ops.update_customization(self.paths, {"size": 33})
        on_disk = _read_json(self.style_path)
        self.assertEqual(on_disk["position"], original["position"])
        self.assertEqual(on_disk["darkness"], original["darkness"])
        self.assertEqual(on_disk["layoutConfig"], original["layoutConfig"])
        self.assertEqual(on_disk["styleConfig"]["content"]["color"], [255, 255, 255])
        self.assertEqual(on_disk["styleConfig"]["content"]["stroke"],
                         original["styleConfig"]["content"]["stroke"])
        self.assertEqual(on_disk["styleConfig"]["intro"], original["styleConfig"]["intro"])
        self.assertEqual(on_disk["styleConfig"]["content"]["font"], REAL_FONT)

    def test_section_maps_to_intro_for_oped(self):
        settings_ops.update_customization(self.paths, {"section": "ending", "size": 40})
        on_disk = _read_json(self.style_path)
        self.assertEqual(on_disk["styleConfig"]["intro"]["size"], 40)
        self.assertEqual(on_disk["styleConfig"]["content"]["size"], 29)

    def test_bak_holds_the_previous_file(self):
        before = _file_bytes(self.style_path)
        settings_ops.update_customization(self.paths, {"size": 32})
        self.assertEqual(_file_bytes(self.bak_path), before)
        first = _file_bytes(self.style_path)  # 第二次保存的 .bak 是「上一次」的內容
        settings_ops.update_customization(self.paths, {"size": 33})
        self.assertEqual(_file_bytes(self.bak_path), first)

    def test_update_without_style_file_raises_missing(self):
        os.remove(self.style_path)
        with self.assertRaises(CoreError) as ctx:
            settings_ops.update_customization(self.paths, {"size": 30})
        self.assertEqual(ctx.exception.code, "customization_missing")

    def test_write_failure_keeps_old_file(self):
        before = _file_bytes(self.style_path)
        with mock.patch.object(theme_jobs, "save_config", side_effect=OSError("disk full")):
            with self.assertRaises(CoreError) as ctx:
                settings_ops.update_customization(self.paths, {"size": 30})
        self.assertEqual(ctx.exception.code, "customization_write_failed")
        self.assertEqual(_file_bytes(self.style_path), before)

    # ------------------------------------------------ 背景亮度（darkness：唯一真源）
    def test_darkness_is_written_to_the_save_style_file(self):
        before = _file_bytes(self.style_path)
        result = settings_ops.update_customization(self.paths, {"darkness": -0.35})
        self.assertEqual(result["darkness"], -0.35)
        on_disk = _read_json(self.style_path)
        self.assertEqual(on_disk["darkness"], -0.35)
        self.assertEqual(on_disk["themes"], "custom_mmj", "寫入仍走 custom_ 語義")
        self.assertEqual(on_disk["position"], _customization()["position"],
                         "只改亮度，其他鍵一個都不准動")
        self.assertEqual(_file_bytes(self.bak_path), before, ".bak 要是寫入前的原檔")

    def test_darkness_round_trips_through_read_customization(self):
        settings_ops.update_customization(self.paths, {"darkness": 0.5})
        self.assertEqual(settings_ops.read_customization(self.paths)["darkness"], 0.5)

    def test_darkness_can_be_saved_together_with_style_keys(self):
        result = settings_ops.update_customization(self.paths, {"size": 31, "darkness": 0.1})
        self.assertEqual(result["styleConfig"]["content"]["size"], 31)
        self.assertEqual(result["darkness"], 0.1)

    def test_darkness_accepts_the_range_bounds(self):
        for edge in (-1.0, 1.0, 0, 0.0):
            with self.subTest(darkness=edge):
                result = settings_ops.update_customization(self.paths, {"darkness": edge})
                self.assertEqual(result["darkness"], float(edge))

    def test_darkness_rejects_out_of_range_and_non_numbers(self):
        for bad in (-1.5, 1.5, "0.2", True, None, [0.1]):
            with self.subTest(darkness=bad):
                self._invalid({"darkness": bad})
        self.assertIn("-1.0", self._invalid({"darkness": -1.5}).message)
        self.assertIn("1.0", self._invalid({"darkness": 1.5}).message)

    # ------------------------------------------------ 校驗失敗
    def _invalid(self, patch) -> CoreError:
        """不合法 patch：CoreError("customization_invalid")，原檔位元組不變、不留 .bak。"""
        before = _file_bytes(self.style_path)
        with self.assertRaises(CoreError) as ctx:
            settings_ops.update_customization(self.paths, patch)
        self.assertEqual(ctx.exception.code, "customization_invalid")
        self.assertTrue(ctx.exception.message)
        self.assertEqual(_file_bytes(self.style_path), before, "不合法參數不准覆蓋原檔")
        self.assertFalse(os.path.exists(self.bak_path), "校驗失敗不該留下 .bak")
        return ctx.exception

    def test_rejects_font_outside_the_available_list(self):
        for bad in ("NoSuchFont.otf", "  ", "", None, 123):
            with self.subTest(font=bad):
                self._invalid({"font": bad})
        self.assertIn("NoSuchFont.otf", self._invalid({"font": "NoSuchFont.otf"}).message)

    def test_rejects_font_size_out_of_range(self):
        for bad in (9, 141, 0, -12, 12.5, "32", True, None):
            with self.subTest(size=bad):
                self._invalid({"size": bad})

    def test_rejects_negative_or_too_wide_stroke(self):
        for bad in (-1, -0.5, 13, "2", True, None):
            with self.subTest(width=bad):
                self._invalid({"stroke_width": bad})

    def test_rejects_illegal_alignments(self):
        for bad in ("middle", "LEFT2", "", None):
            with self.subTest(horizontal=bad):
                self._invalid({"horizontal": bad})
        for bad in ("middle", "bottom2", "", None):
            with self.subTest(vertical=bad):
                self._invalid({"vertical": bad})

    def test_rejects_non_boolean_stroke_switch(self):
        self._invalid({"stroke_enable": "yes"})

    def test_rejects_patch_that_is_not_a_mapping(self):
        for bad in ([("size", 32)], "size=32", None, 42):
            with self.subTest(patch=bad):
                self._invalid(bad)

    def test_rejects_unknown_style_keys_and_empty_patch(self):
        self.assertIn("font_size", self._invalid({"font_size": 30}).message)
        self.assertIn("沒有任何樣式參數", self._invalid({}).message)
        self._invalid({"section": "chorus", "size": 30})

    # ------------------------------------------------ 字體列舉走 core 封裝
    # （本類 setUp 把 available_fonts 固定成假清單，wrapper 本身另在 AvailableFontsTest 測）

    # ------------------------------------------------ 初值與渲染器同一口徑
    def test_defaults_match_the_renderer(self):
        main = settings_ops.text_render_params({}, section="main")
        intro = settings_ops.text_render_params({}, section="intro")
        self.assertEqual(main["section"], "content")
        self.assertEqual(main["size"], 29)
        self.assertEqual(intro["section"], "intro")
        self.assertEqual(intro["size"], 44)
        self.assertEqual(main["font"], os.path.basename(variables.ui_font_path))
        self.assertFalse(main["stroke_enable"])
        self.assertEqual(main["stroke_width"], 0)
        self.assertEqual(main["horizontal"], "left")
        self.assertEqual(main["vertical"], "top")

    def test_unknown_section_is_rejected(self):
        with self.assertRaises(CoreError) as ctx:
            settings_ops.text_render_params({}, section="chorus")
        self.assertEqual(ctx.exception.code, "customization_invalid")


class AvailableFontsTest(unittest.TestCase):
    """字體列舉的 core 封裝：UI 不准掃目錄，一律問這支（不碰真 assets/fonts）。"""

    def test_wraps_text_render_with_the_assets_fonts_dir(self):
        from core import text_render

        with mock.patch.object(text_render, "list_available_fonts",
                               return_value=["a.otf"]) as lister:
            fonts = settings_ops.available_fonts()
        self.assertEqual(fonts, ["a.otf"])
        lister.assert_called_once_with(paths.resolve_app_path(variables.font_path))
        self.assertTrue(settings_ops.fonts_dir().endswith("fonts"))


class BilibiliLoginTest(unittest.TestCase):
    """B 站憑證檢查／掃碼登入／登出：全部 mock `core.crawler`，不連網、不碰真憑證。"""

    def test_check_login_without_credential(self):
        with mock.patch.object(crawler, "load_credential", return_value=(None, None)):
            result = settings_ops.bilibili_check_login()
        self.assertFalse(result["logged_in"])
        self.assertIn("未登入", result["message"])
        self.assertEqual(set(result), {"logged_in", "username", "message", "state"})

    def test_check_login_with_credential_reports_username(self):
        with mock.patch.object(crawler, "load_credential",
                               return_value=(object(), "tester")):
            result = settings_ops.bilibili_check_login()
        self.assertTrue(result["logged_in"])
        self.assertEqual(result["username"], "tester")

    def test_check_login_failure_is_reported_not_raised(self):
        with mock.patch.object(crawler, "load_credential",
                               side_effect=RuntimeError("boom")):
            result = settings_ops.bilibili_check_login()
        self.assertFalse(result["logged_in"])
        self.assertIn("boom", result["message"])

    def test_logout_removes_credential_file(self):
        with mock.patch.object(crawler, "CREDENTIAL_PATH", "cred.pkl"), \
                mock.patch.object(settings_ops.os.path, "isfile", return_value=True), \
                mock.patch.object(settings_ops.os, "remove") as remover:
            result = settings_ops.bilibili_logout()
        remover.assert_called_once_with("cred.pkl")
        self.assertTrue(result["removed"])
        self.assertFalse(result["logged_in"])

    def test_logout_without_file_is_still_success(self):
        with mock.patch.object(crawler, "CREDENTIAL_PATH", "cred.pkl"), \
                mock.patch.object(settings_ops.os.path, "isfile", return_value=False), \
                mock.patch.object(settings_ops.os, "remove") as remover:
            result = settings_ops.bilibili_logout()
        remover.assert_not_called()
        self.assertFalse(result["removed"])

    def test_logout_failure_becomes_core_error(self):
        with mock.patch.object(crawler, "CREDENTIAL_PATH", "cred.pkl"), \
                mock.patch.object(settings_ops.os.path, "isfile", return_value=True), \
                mock.patch.object(settings_ops.os, "remove", side_effect=OSError("busy")):
            with self.assertRaises(CoreError) as ctx:
                settings_ops.bilibili_logout()
        self.assertEqual(ctx.exception.code, "bilibili_logout_failed")

    def test_start_qr_login_returns_png_data_url(self):
        class FakeImage:
            def save(self, buffer, format):  # noqa: A002 - PIL 的介面就是 format
                buffer.write(b"PNG")

        class FakeSession:
            def __init__(self, proxy=None):
                self.proxy = proxy

            def generate_qrcode(self):
                return FakeImage()

        with mock.patch.object(crawler, "BilibiliQrCodeLoginSession", FakeSession):
            result = settings_ops.bilibili_start_qr_login("127.0.0.1:7890")
        self.assertIsInstance(result["session"], FakeSession)
        self.assertEqual(result["session"].proxy, "127.0.0.1:7890")
        prefix = "data:image/png;base64,"
        self.assertTrue(result["qr_data_url"].startswith(prefix))
        self.assertEqual(base64.b64decode(result["qr_data_url"][len(prefix):]), b"PNG")

    def test_start_qr_login_failure_becomes_core_error(self):
        class FakeSession:
            def __init__(self, proxy=None):
                pass

            def generate_qrcode(self):
                raise RuntimeError("no net")

        with mock.patch.object(crawler, "BilibiliQrCodeLoginSession", FakeSession):
            with self.assertRaises(CoreError) as ctx:
                settings_ops.bilibili_start_qr_login()
        self.assertEqual(ctx.exception.code, "bilibili_qr_failed")

    def test_poll_waiting_passes_state_through(self):
        class FakeSession:
            def check_state(self):
                return ("waiting", "等掃碼")

            def get_credential(self):
                raise AssertionError("還沒成功不該取憑證")

        result = settings_ops.bilibili_poll_qr_login(FakeSession())
        self.assertEqual(result["state"], "waiting")
        self.assertFalse(result["logged_in"])
        self.assertEqual(result["message"], "等掃碼")

    def test_poll_success_saves_credential_and_reads_username(self):
        credential = object()

        class FakeSession:
            def check_state(self):
                return ("success", "登录成功！")

            def get_credential(self):
                return credential

        with mock.patch.object(crawler, "save_credential") as saver, \
                mock.patch.object(crawler.user, "get_self_info",
                                  new=mock.Mock(return_value={})), \
                mock.patch.object(crawler, "sync", return_value={"name": "tester"}):
            result = settings_ops.bilibili_poll_qr_login(FakeSession())
        saver.assert_called_once_with(credential, crawler.CREDENTIAL_PATH)
        self.assertTrue(result["logged_in"])
        self.assertEqual(result["username"], "tester")
        self.assertEqual(result["state"], "success")

    def test_poll_save_failure_becomes_core_error(self):
        class FakeSession:
            def check_state(self):
                return ("success", "登录成功！")

            def get_credential(self):
                return object()

        with mock.patch.object(crawler, "save_credential", side_effect=OSError("disk")):
            with self.assertRaises(CoreError) as ctx:
                settings_ops.bilibili_poll_qr_login(FakeSession())
        self.assertEqual(ctx.exception.code, "bilibili_credential_write_failed")

    def test_poll_rejects_invalid_session(self):
        with self.assertRaises(CoreError) as ctx:
            settings_ops.bilibili_poll_qr_login(object())
        self.assertEqual(ctx.exception.code, "bilibili_qr_invalid")


# --------------------------------------------------------------------- 架構守門

class SettingsOpsBoundaryTest(unittest.TestCase):
    def test_module_imports_no_ui_or_legacy_modules(self):
        path = os.path.join(ROOT, "core", "settings_ops.py")
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=path)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                roots.add((node.module or "").split(".")[0])
        self.assertEqual(roots & FORBIDDEN, set())


if __name__ == "__main__":
    unittest.main()
