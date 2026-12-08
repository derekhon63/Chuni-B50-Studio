"""core/save_state.py 的離線單元測試（標準庫 unittest，不需 pytest）。

原則：
- 一律用 tempfile 造假存檔；不讀、不寫真實 b30_datas/ 與 videos/downloads。
- 素材目錄用 `derive(..., downloads_dir=暫存目錄)` 指到沙盒，快取索引用 `{}`，
  避免讀到本機 cache/video_cache_index.json。
- global_config.yaml 用 mock 固定 DOWNLOADER，測試不隨本機設定漂移。

跑法（在應用根，用專案自己的 .venv，環境裡沒有 streamlit）：
    $env:PYTHONIOENCODING='utf-8'
    .venv\\Scripts\\python.exe -m unittest discover tests -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import save_state as SS  # noqa: E402
from core.video_cache import video_clip_name  # noqa: E402

# 固定基準時間（2026-09 左右）。全部用 os.utime 指定，不依賴執行時刻。
BASE = 1790000000.0


class FakeSave:
    """一份假存檔：目錄形狀與 get_data_paths 相同，但整棵樹在暫存目錄下。"""

    def __init__(self, n_songs=2, username="tester", save_id="20260101_000000"):
        self.root = tempfile.mkdtemp(prefix="savestate_ut_")
        self.username = username
        self.save_dir = os.path.join(self.root, "b30_datas", username, save_id)
        self.downloads = os.path.join(self.root, "downloads")
        os.makedirs(self.save_dir, exist_ok=True)
        os.makedirs(self.downloads, exist_ok=True)
        self.paths = {
            "raw_file": os.path.join(self.save_dir, "b30_raw.json"),
            "data_file": os.path.join(self.save_dir, "b30_config.json"),
            "meta_file": os.path.join(self.save_dir, "save_meta.json"),
            "config_yt": os.path.join(self.save_dir, "b30_config_youtube.json"),
            "config_bi": os.path.join(self.save_dir, "b30_config_bilibili.json"),
            "custom_style": os.path.join(self.save_dir, "customization.json"),
            "video_config": os.path.join(self.save_dir, "video_configs.json"),
            "image_dir": os.path.join(self.save_dir, "images"),
            "output_video_dir": os.path.join(self.save_dir, "videos"),
        }
        self.songs = [self._song(i) for i in range(n_songs)]
        self.image_dir = self.paths["image_dir"]

    # ---- 基礎資料 ----

    @staticmethod
    def _song(i, level_index=3):
        return {
            "id": 1000 + i,
            "level_index": level_index,
            "clip_id": f"Best_{i + 1}",
            "song_name": f"假曲目{i + 1}",
            "score": 1000000 + i,
        }

    def write_json(self, path, data, ts=None):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        if ts is not None:
            self.set_ts(path, ts)
        return path

    def write_bytes(self, path, data=b"x", ts=None):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        if ts is not None:
            self.set_ts(path, ts)
        return path

    def set_ts(self, path, ts):
        os.utime(path, (ts, ts))

    # ---- 造各種階段的檔案 ----

    def base(self, ts=BASE):
        """raw + 定稿 config（= tuned 的檔案條件；total 由 config 決定）。"""
        self.write_json(self.paths["raw_file"], self.songs, ts)
        self.write_json(self.paths["data_file"], self.songs, ts)
        return self

    def cards(self, ts=BASE + 100, keys=None, size=1):
        for song in self.songs:
            key = song["clip_id"]
            if keys is not None and key not in keys:
                continue
            self.write_bytes(
                os.path.join(self.image_dir, "background", f"{key}.png"),
                b"P" * size, ts)
        return self

    def downloads_dir_with_clips(self, ts=BASE + 100):
        for song in self.songs:
            self.write_bytes(os.path.join(self.downloads, f"{video_clip_name(song)}.mp4"),
                             b"video", ts)
        return self

    def match_index(self, path_key="config_yt", source="youtube", ts=BASE + 50):
        data = []
        for song in self.songs:
            item = dict(song)
            item["video_info_match"] = {"id": f"vid-{song['id']}", "source": source,
                                        "p_index": 0}
            item["video_info_list"] = [item["video_info_match"]]
            data.append(item)
        self.write_json(self.paths[path_key], data, ts)
        return self

    def video_config(self, main_count=None, ts=BASE + 200):
        main = [{"id": s["id"], "song_id": s["id"]} for s in self.songs]
        self.write_json(self.paths["video_config"],
                        {"intro": [{"id": 0}], "ending": [{"id": 1}], "main": main}, ts)
        return self

    def export(self, ts=BASE + 300, name=None):
        name = name or f"{self.username}_Best50.mp4"
        self.write_bytes(os.path.join(self.paths["output_video_dir"], name), b"film", ts)
        return self

    def paths_for(self, save_id):
        """同一使用者底下的另一份假存檔（CLI 的 --all 測試用）。"""
        other_dir = os.path.join(self.root, "b30_datas", self.username, save_id)
        os.makedirs(other_dir, exist_ok=True)
        return {key: os.path.join(other_dir, os.path.basename(path))
                for key, path in self.paths.items()}

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


class SaveStateTestBase(unittest.TestCase):
    """共用：暫存假存檔 + 固定 DOWNLOADER + 海綿參數的 derive。"""

    downloader = "yt-dlp"

    def setUp(self):
        self.save = FakeSave()
        self.addCleanup(self.save.cleanup)
        patcher = mock.patch.object(SS, "read_global_config",
                                    return_value={"DOWNLOADER": self.downloader})
        self.mock_global = patcher.start()
        self.addCleanup(patcher.stop)

    def derive(self, **kwargs):
        kwargs.setdefault("username", self.save.username)
        kwargs.setdefault("downloads_dir", self.save.downloads)
        kwargs.setdefault("cache_index", {})
        return SS.derive(self.save.paths, **kwargs)


# ---------------------------------------------------------------- 七種階段

class StageTest(SaveStateTestBase):
    def test_empty(self):
        state = self.derive()
        self.assertEqual(state["stage"], "empty")
        self.assertEqual(state["total"], 0)
        self.assertEqual(state["counts"]["cards_ok"], 0)
        self.assertEqual(state["export"]["status"], "missing")
        self.assertFalse(any(state["flags"].values()))

    def test_uploaded(self):
        self.save.write_json(self.save.paths["raw_file"], self.save.songs, BASE)
        state = self.derive()
        self.assertEqual(state["stage"], "uploaded")
        self.assertEqual(state["total"], 2)
        self.assertTrue(state["flags"]["uploaded"])
        self.assertFalse(state["flags"]["tuned"])
        self.assertEqual(state["counts"]["cards_missing"], 2)

    def test_tuned(self):
        self.save.base()
        state = self.derive()
        self.assertEqual(state["stage"], "tuned")
        self.assertTrue(state["flags"]["tuned"])
        self.assertFalse(state["flags"]["cards_ready"])
        self.assertEqual(state["edit"]["status"], "missing")
        self.assertIn("卡片缺 2 首", state["details"])

    def test_raw_newer_than_config_is_not_tuned(self):
        # 重新上傳 raw 之後要重算配置：config 比 raw 舊就不算定稿
        self.save.write_json(self.save.paths["raw_file"], self.save.songs, BASE + 100)
        self.save.write_json(self.save.paths["data_file"], self.save.songs, BASE)
        state = self.derive()
        self.assertEqual(state["stage"], "uploaded")
        self.assertFalse(state["flags"]["tuned"])

    def test_cards_ready(self):
        self.save.base().cards()
        state = self.derive()
        self.assertEqual(state["stage"], "cards_ready")
        self.assertTrue(state["flags"]["cards_ready"])
        self.assertEqual(state["counts"]["cards_ok"], 2)
        self.assertEqual(state["counts"]["cards_missing"], 0)
        # 沒有抓片索引 → 素材是 no_source，不是 missing
        self.assertEqual(state["counts"]["no_source"], 2)
        self.assertFalse(state["flags"]["videos_ready"])

    def test_videos_ready(self):
        self.save.base().cards().downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        state = self.derive()
        self.assertEqual(state["stage"], "videos_ready")
        self.assertTrue(state["flags"]["videos_ready"])
        self.assertEqual(state["counts"]["videos_ok"], 2)
        self.assertEqual(state["counts"]["no_source"], 0)

    def test_edited(self):
        self.save.base().cards().downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        self.save.video_config()  # BASE+200 > 卡片/素材（BASE+100）
        state = self.derive()
        self.assertEqual(state["stage"], "edited")
        self.assertEqual(state["edit"]["status"], "ok")
        self.assertEqual(state["edit"]["main"], 2)

    def test_exported(self):
        self.save.base().cards().downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        self.save.video_config()
        self.save.export()  # BASE+300 > 設定 BASE+200
        state = self.derive()
        self.assertEqual(state["stage"], "exported")
        self.assertTrue(state["flags"]["exported"])
        self.assertEqual(state["export"]["status"], "ok")
        self.assertTrue(state["export"]["name"].startswith(self.save.username))

    def test_export_stale_when_config_newer_than_film(self):
        self.save.base().cards().downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        self.save.export(ts=BASE + 150)
        self.save.video_config(ts=BASE + 200)  # 剪輯配置比成片新
        state = self.derive()
        self.assertEqual(state["export"]["status"], "stale")
        self.assertEqual(state["stage"], "edited")


# ---------------------------------------------------------------- stale 判定

class CardStaleTest(SaveStateTestBase):
    def test_config_newer_than_card_is_stale(self):
        self.save.write_json(self.save.paths["data_file"], self.save.songs, BASE + 200)
        self.save.cards(ts=BASE + 100)  # 卡片比 config 舊
        state = self.derive()
        self.assertEqual(state["cards"]["Best_1"]["status"], "stale")
        self.assertEqual(state["counts"]["cards_stale"], 2)
        self.assertIn("Best_1", state["lists"]["cards_stale"])
        self.assertIn("卡片過期 2 首（改了分數或模板）", state["details"])

    def test_card_newer_than_config_is_ok(self):
        self.save.base(ts=BASE)
        self.save.cards(ts=BASE + 100)  # 卡片比 config 新
        state = self.derive()
        self.assertEqual(state["cards"]["Best_1"]["status"], "ok")
        self.assertEqual(state["counts"]["cards_stale"], 0)

    def test_zero_byte_png_is_missing_not_ok(self):
        self.save.base()
        for song in self.save.songs:
            self.save.write_bytes(
                os.path.join(self.save.image_dir, "background", f"{song['clip_id']}.png"),
                b"", BASE + 100)  # 0 字節殼子
        state = self.derive()
        self.assertEqual(state["cards"]["Best_1"]["status"], "missing")
        self.assertEqual(state["counts"]["cards_missing"], 2)
        self.assertFalse(state["flags"]["cards_ready"])

    def test_customization_newer_than_card_is_stale(self):
        # 這條規則的原意：換樣式後卡片要重畫
        self.save.base()
        self.save.cards(ts=BASE + 100)
        self.save.write_json(self.save.paths["custom_style"], {"themes": "mmj"}, BASE + 200)
        state = self.derive()
        self.assertEqual(state["cards"]["Best_1"]["status"], "stale")

    def test_one_second_tolerance_boundary(self):
        # png_mtime + 1 < newest_source 才判 stale；誤差 1 秒內放行
        self.save.write_json(self.save.paths["data_file"], self.save.songs, BASE + 100.5)
        self.save.cards(ts=BASE + 100)
        state = self.derive()
        self.assertEqual(state["cards"]["Best_1"]["status"], "ok")

    def test_versions_manifest_mtime_does_not_mark_cards_stale(self):
        """R1 修正後的迴歸：versions_manifest.json 是整批畫完才寫的 sidecar，它的 mtime
        不代表卡片內容舊。修好後即使 sidecar 比卡片晚 2 秒落地，卡片仍應判 ok。
        （修正前這裡會 2/2 全判 stale，真實 20261207_144740 因此誤報 16 首。）"""
        self.save.base()
        self.save.cards(ts=BASE + 100)  # 整批同一時刻生成
        self.save.write_json(
            os.path.join(self.save.image_dir, "versions_manifest.json"),
            {"versions": [], "layout": 1}, BASE + 102)  # 生成完才寫
        state = self.derive()
        self.assertEqual(state["counts"]["cards_stale"], 0)
        self.assertEqual(state["counts"]["cards_ok"], 2)
        for item in state["cards"].values():
            self.assertEqual(item["status"], "ok")


# ---------------------------------------------------------------- 版本組合（內容比對）

class SelectedVersionsTest(SaveStateTestBase):
    """R1 修正：卡片是否過期改看「manifest 記的上次生成版本 vs UI 現在選的版本」，
    兩邊都 >= 2 版且集合不同才把卡片判 stale。"""

    def _record_signature(self, versions):
        self.save.write_json(
            os.path.join(self.save.image_dir, "versions_manifest.json"),
            {"versions": versions, "layout": 1}, BASE + 50)
        SS.refresh_manifest(self.save.paths, username=self.save.username,
                            state=self.derive())

    def test_refresh_records_versions_artifact(self):
        self.save.base().cards()
        self._record_signature(["CN", "INT", "JP"])
        artifacts = SS.load_manifest(self.save.paths)["artifacts"]
        self.assertEqual(artifacts["versions"], ["CN", "INT", "JP"])
        self.assertEqual(artifacts["theme"], "")

    def test_same_versions_keeps_cards_ok(self):
        self.save.base().cards()
        self._record_signature(["CN", "INT", "JP"])
        state = self.derive(selected_versions=["JP", "CN", "INT"])  # 順序不影響
        self.assertEqual(state["counts"]["cards_stale"], 0)
        self.assertEqual(state["counts"]["cards_ok"], 2)

    def test_changed_versions_marks_all_cards_stale(self):
        self.save.base().cards()
        self._record_signature(["CN", "INT", "JP"])
        state = self.derive(selected_versions=["CN", "INT"])
        self.assertEqual(state["counts"]["cards_stale"], 2)
        self.assertEqual(state["counts"]["cards_ok"], 0)
        for item in state["cards"].values():
            self.assertEqual(item["status"], "stale")
            self.assertIn("版本", item["reason"])
        self.assertFalse(state["flags"]["cards_ready"])
        self.assertTrue(state["flags"]["tuned"])
        # 沒有素材 → 階段退到 tuned（不會停在 cards_ready）
        self.assertEqual(state["stage"], "tuned")
        self.assertIn("三服版本組合換了：卡片要按新版本重畫", state["details"])

    def test_single_selected_version_does_not_force_stale(self):
        self.save.base().cards()
        self._record_signature(["CN", "INT", "JP"])
        state = self.derive(selected_versions=["CN"])
        self.assertEqual(state["counts"]["cards_stale"], 0)

    def test_recorded_signature_needs_two_versions(self):
        self.save.base().cards()
        self._record_signature(["CN"])
        state = self.derive(selected_versions=["CN", "INT"])
        self.assertEqual(state["counts"]["cards_stale"], 0)

    def test_no_signature_does_not_force_stale(self):
        # 還沒 refresh 過（舊存檔沒有 artifacts.versions）→ 降級為不阻擋
        self.save.base().cards()
        state = self.derive(selected_versions=["CN", "INT"])
        self.assertEqual(state["counts"]["cards_stale"], 0)


# ---------------------------------------------------------------- manifest

class ManifestTest(SaveStateTestBase):
    def test_refresh_manifest_preserves_failure_reason_and_timestamps(self):
        self.save.base()  # 沒有卡片 → 逐首 card=missing
        SS.write_manifest(self.save.paths, {
            "songs": {"Best_1": {"card": "failed", "reason": "OpenCV 讀圖失敗",
                                 "card_at": "2026-01-01T00:00:00",
                                 "video_at": "2026-01-01T00:05:00"}},
            "last_run": {"kind": "card", "at": "2026-01-01T00:00:00", "count": 2},
        })
        # 先 derive（會讀到剛寫的 manifest），再把同一份 state 交給 refresh_manifest；
        # refresh_manifest 本身不吃 downloads_dir，重新 derive 會讀到真實 downloads 目錄。
        state = self.derive()
        manifest = SS.refresh_manifest(self.save.paths, username=self.save.username,
                                       state=state)
        self.assertEqual(manifest["songs"]["Best_1"]["reason"], "OpenCV 讀圖失敗")
        self.assertEqual(manifest["songs"]["Best_1"]["card"], "missing")  # 事實優先
        # R6：逐首時間戳也要一起保留（修正前會被清掉）
        self.assertEqual(manifest["songs"]["Best_1"]["card_at"], "2026-01-01T00:00:00")
        self.assertEqual(manifest["songs"]["Best_1"]["video_at"], "2026-01-01T00:05:00")
        # 有寫回磁碟且內容一致
        on_disk = SS.load_manifest(self.save.paths)
        self.assertEqual(on_disk["songs"]["Best_1"]["reason"], "OpenCV 讀圖失敗")
        self.assertEqual(on_disk["songs"]["Best_1"]["card_at"], "2026-01-01T00:00:00")
        self.assertEqual(on_disk["last_run"]["kind"], "card")
        self.assertEqual(on_disk["stage"], "tuned")

    def test_record_song_results_roundtrip(self):
        self.save.base()
        SS.record_song_results(
            self.save.paths,
            {"Best_1": {"status": "failed", "reason": "下載 timeout"}},
            "video")
        manifest = SS.load_manifest(self.save.paths)
        self.assertEqual(manifest["songs"]["Best_1"]["video"], "failed")
        self.assertEqual(manifest["songs"]["Best_1"]["reason"], "下載 timeout")
        self.assertIn("video_at", manifest["songs"]["Best_1"])
        self.assertEqual(manifest["last_run"]["kind"], "video")

        # 之後的推導刷新不得清掉原因與時間戳
        SS.refresh_manifest(self.save.paths, username=self.save.username,
                            state=self.derive())
        manifest = SS.load_manifest(self.save.paths)
        self.assertEqual(manifest["songs"]["Best_1"]["reason"], "下載 timeout")
        self.assertIn("video_at", manifest["songs"]["Best_1"])

    def test_refresh_manifest_is_dry_run_when_write_false(self):
        self.save.base()
        path = SS.manifest_path(self.save.paths)
        SS.refresh_manifest(self.save.paths, username=self.save.username,
                            state=self.derive(), write=False)
        self.assertFalse(os.path.exists(path))


# ---------------------------------------------------------------- run 鎖

class RunLockTest(SaveStateTestBase):
    def _set_run_stamps(self, started_minutes_ago=None, heartbeat_minutes_ago=None,
                        started_raw=None, heartbeat_raw=None):
        manifest = SS.load_manifest(self.save.paths)
        now = datetime.now()
        if started_raw is not None:
            manifest["run"]["started"] = started_raw
        elif started_minutes_ago is not None:
            manifest["run"]["started"] = (
                now - timedelta(minutes=started_minutes_ago)).isoformat(timespec="seconds")
        if heartbeat_raw is not None:
            manifest["run"]["heartbeat"] = heartbeat_raw
        elif heartbeat_minutes_ago is not None:
            manifest["run"]["heartbeat"] = (
                now - timedelta(minutes=heartbeat_minutes_ago)).isoformat(timespec="seconds")
        SS.write_manifest(self.save.paths, manifest)

    def test_begin_run_sets_both_stamps_and_locks(self):
        run = SS.begin_run(self.save.paths, "prepare", total=50)
        self.assertIn("started", run)
        self.assertIn("heartbeat", run)  # R9 修正：一開始就有心跳
        self.assertTrue(SS.is_running(self.save.paths))
        state = self.derive()
        self.assertEqual(state["running"]["kind"], "prepare")

    def test_both_stamps_stale_unlocks(self):
        SS.begin_run(self.save.paths, "prepare", total=50)
        # started 與 heartbeat 都是 20 分鐘前（> RUN_STALE_SECONDS=900）→ 進程已死
        self._set_run_stamps(started_minutes_ago=20, heartbeat_minutes_ago=20)
        self.assertFalse(SS.is_running(self.save.paths))
        self.assertEqual(self.derive()["running"], {})

    def test_heartbeat_new_started_old_still_running(self):
        """R9 修正：長批次跑超過 15 分鐘時 started 會很舊，但心跳持續更新；
        只看 started 會把還活著的批次誤判成已死，取 max(heartbeat, started) 才對。"""
        SS.begin_run(self.save.paths, "export")
        self._set_run_stamps(started_minutes_ago=30, heartbeat_minutes_ago=0)
        self.assertTrue(SS.is_running(self.save.paths))
        self.assertNotEqual(self.derive()["running"], {})

    def test_run_within_stale_window_still_running(self):
        SS.begin_run(self.save.paths, "export")
        seconds = SS.RUN_STALE_SECONDS - 60
        self._set_run_stamps(started_minutes_ago=seconds / 60.0,
                             heartbeat_minutes_ago=seconds / 60.0)
        self.assertTrue(SS.is_running(self.save.paths))

    def test_malformed_stamps_is_not_running(self):
        SS.begin_run(self.save.paths, "prepare")
        self._set_run_stamps(started_raw="不是日期", heartbeat_raw="也不是日期")
        self.assertFalse(SS.is_running(self.save.paths))

    def test_started_valid_but_heartbeat_malformed_uses_started(self):
        SS.begin_run(self.save.paths, "prepare")
        self._set_run_stamps(started_minutes_ago=1, heartbeat_raw="壞掉的心跳")
        self.assertTrue(SS.is_running(self.save.paths))

    def test_end_run_clears_lock(self):
        SS.begin_run(self.save.paths, "prepare")
        SS.end_run(self.save.paths, {"kind": "prepare", "at": "2026-01-01T00:00:00"})
        self.assertFalse(SS.is_running(self.save.paths))
        self.assertEqual(SS.load_manifest(self.save.paths)["run"], {})


# ---------------------------------------------------------------- 素材來源

class VideoSourceTest(SaveStateTestBase):
    def test_no_index_file_means_no_source_not_crash(self):
        self.save.base().cards()
        state = self.derive()
        self.assertEqual(state["counts"]["no_source"], 2)
        self.assertEqual(state["counts"]["videos_missing"], 0)
        for item in state["videos"].values():
            self.assertEqual(item["status"], "no_source")
        self.assertIn("2 首沒有指定影片來源", state["details"])

    def test_downloader_youtube_uses_config_yt(self):
        self.save.base().cards().downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        self.save.match_index("config_bi", "bilibili")
        state = self.derive()
        self.assertEqual(state["videos"]["Best_1"]["source"], "YouTube")
        self.assertEqual(state["videos"]["Best_1"]["status"], "ok")

    def test_downloader_bilibili_uses_config_bi(self):
        self.mock_global.return_value = {"DOWNLOADER": "Bilibili"}
        self.save.base().cards().downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        self.save.match_index("config_bi", "bilibili")
        state = self.derive()
        self.assertEqual(state["videos"]["Best_1"]["source"], "Bilibili")

    def test_downloader_value_is_normalised(self):
        self.mock_global.return_value = {"DOWNLOADER": "  BILIBILI  "}
        self.save.base().cards()
        self.save.match_index("config_yt", "youtube")
        self.save.match_index("config_bi", "bilibili")
        state = self.derive()
        self.assertEqual(state["videos"]["Best_1"]["source"], "Bilibili")

    def test_missing_clip_file_is_missing_not_ok(self):
        self.save.base().cards()
        self.save.match_index("config_yt", "youtube")  # 有來源但沒下載
        state = self.derive()
        self.assertEqual(state["videos"]["Best_1"]["status"], "missing")
        self.assertEqual(state["counts"]["videos_missing"], 2)


# ---------------------------------------------------------------- 其他已觀察行為

class ObservedBehaviourTest(SaveStateTestBase):
    def test_stage_can_be_edited_while_cards_stale(self):
        """設計取捨（R8 殘留）：階段是「走到哪」，卡片過期只進 details。
        edit_state 現在只比 data_file 與素材（不比卡片），所以「分數改了、卡片過期、
        時間軸比新分數還新」時仍會是 edited，靠 details 警告。"""
        self.save.write_json(self.save.paths["data_file"], self.save.songs, BASE + 200)
        self.save.write_json(self.save.paths["raw_file"], self.save.songs, BASE)
        self.save.cards(ts=BASE + 100)  # 卡片比新分數舊 → stale
        self.save.downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        self.save.video_config(ts=BASE + 300)  # 時間軸比新分數新 → edit ok
        state = self.derive()
        self.assertEqual(state["counts"]["cards_stale"], 2)
        self.assertFalse(state["flags"]["cards_ready"])
        self.assertEqual(state["edit"]["status"], "ok")
        self.assertEqual(state["stage"], "edited")

    def test_edit_state_ignores_card_mtime(self):
        """edit_state 刻意不比卡片 PNG：重畫卡片不該讓時間軸變成「要重播重排」。"""
        self.save.base()
        self.save.cards(ts=BASE + 300)  # 卡片重畫後變新
        self.save.downloads_dir_with_clips(ts=BASE + 50)
        self.save.match_index("config_yt", "youtube", ts=BASE + 40)
        self.save.video_config(ts=BASE + 200)
        state = self.derive()
        self.assertEqual(state["edit"]["status"], "ok")
        self.assertEqual(state["counts"]["cards_stale"], 0)

    def test_edit_state_stale_when_scores_newer_than_timeline(self):
        self.save.base()
        self.save.cards(ts=BASE + 100)
        self.save.downloads_dir_with_clips(ts=BASE + 100)
        self.save.match_index("config_yt", "youtube", ts=BASE + 50)
        self.save.video_config(ts=BASE + 200)
        self.save.write_json(self.save.paths["data_file"], self.save.songs, BASE + 300)
        state = self.derive()
        self.assertEqual(state["edit"]["status"], "stale")
        self.assertIn("剪輯配置比素材舊（要重播/重排）", state["details"])


# ---------------------------------------------------------------- 成片（R4／R5 修正後語義）

class ExportSafetyTest(SaveStateTestBase):
    def test_export_ignores_segment_mp4_without_username(self):
        """R4 修正：成片只認 `*_Best50.mp4`。videos/ 內的逐段 mp4 更新時，
        就算 derive 沒傳 username 也不能被當成成片（修正前會被挑到 → 誤判 exported）。"""
        self.save.base().cards().downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        self.save.export(ts=BASE + 300)                      # 真正的成片
        self.save.write_bytes(                               # 之後重切片段，更新了
            os.path.join(self.save.paths["output_video_dir"], "1_1000.mp4"),
            b"segment", BASE + 400)
        self.save.video_config(ts=BASE + 350)                # 成片 300 已比設定舊

        with_username = self.derive(username=self.save.username)
        self.assertEqual(with_username["export"]["status"], "stale")

        # 沒傳 username：片段被忽略，仍只看 *_Best50.mp4 → 一樣 stale
        without_username = self.derive(username=None)
        self.assertEqual(without_username["export"]["status"], "stale")
        self.assertIn("_Best50.mp4", with_username["export"]["path"])

    def test_export_without_video_config_is_missing(self):
        """R5 修正：沒有可用的 video_configs.json（edit missing）時不可能真的輸出過，
        即使 videos/ 內有 `*_Best50.mp4` 也回 missing，不會亮成 exported。"""
        self.save.base().cards().downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        self.save.export()  # 只有成片，沒有 video_configs.json
        state = self.derive()
        self.assertEqual(state["export"]["status"], "missing")
        self.assertFalse(state["flags"]["exported"])
        self.assertEqual(state["stage"], "videos_ready")

    def test_export_missing_when_video_config_has_empty_main(self):
        self.save.base().cards().downloads_dir_with_clips()
        self.save.match_index("config_yt", "youtube")
        self.save.export()
        self.save.write_json(self.save.paths["video_config"],
                             {"intro": [{"id": 0}], "ending": [], "main": []}, BASE + 200)
        state = self.derive()
        self.assertEqual(state["edit"]["status"], "missing")
        self.assertEqual(state["export"]["status"], "missing")


# ---------------------------------------------------------------- 原始成績比配置新（R7 修正）

class ConfigOutdatedTest(SaveStateTestBase):
    def test_config_older_than_raw_marks_cards_stale_and_blocks_stage(self):
        """R7 修正：重新上傳 raw 但沒有重生成 b30_config.json 時，
        卡片全部判 stale、details 講明原因，且卡片/素材/剪輯/匯出都不能算就緒。"""
        self.save.write_json(self.save.paths["raw_file"], self.save.songs, BASE + 300)
        self.save.write_json(self.save.paths["data_file"], self.save.songs, BASE)  # 舊配置
        self.save.cards(ts=BASE + 400)  # 卡片比 raw 新，mtime 本身不 stale
        self.save.downloads_dir_with_clips(ts=BASE + 400)
        self.save.match_index("config_yt", "youtube", ts=BASE + 350)
        self.save.video_config(ts=BASE + 500)
        state = self.derive()
        self.assertTrue(state["flags"]["uploaded"])
        self.assertFalse(state["flags"]["tuned"])
        self.assertFalse(state["flags"]["cards_ready"])
        self.assertFalse(state["flags"]["videos_ready"])
        self.assertFalse(state["flags"]["edited"])
        self.assertFalse(state["flags"]["exported"])
        self.assertEqual(state["stage"], "uploaded")
        self.assertEqual(state["counts"]["cards_stale"], 2)
        self.assertIn("原始成績比配置新：要重新生成配置，否則分數對不上", state["details"])

    def test_config_outdated_without_cards_only_updates_details(self):
        self.save.write_json(self.save.paths["raw_file"], self.save.songs, BASE + 300)
        self.save.write_json(self.save.paths["data_file"], self.save.songs, BASE)
        state = self.derive()
        self.assertFalse(state["flags"]["tuned"])
        self.assertIn("原始成績比配置新：要重新生成配置，否則分數對不上", state["details"])

    def test_same_second_raw_config_is_tuned(self):
        # 1 秒容差：下載/生成同一秒寫入不該被當成過期
        self.save.write_json(self.save.paths["raw_file"], self.save.songs, BASE)
        self.save.write_json(self.save.paths["data_file"], self.save.songs, BASE + 0.4)
        state = self.derive()
        self.assertTrue(state["flags"]["tuned"])


# ---------------------------------------------------------------- manifest 併發（R3 修正）

class ManifestConcurrencyTest(SaveStateTestBase):
    def test_concurrent_record_song_results_keeps_both(self):
        """R3 修正：兩條背景執行緒（卡片／抓片）並行逐首回報時，RLock 保證彼此的
        結果不會互相覆蓋。修正前用同樣的併發（甚至更寬鬆）必掉一半。"""
        self.save.base()
        card_keys = [f"Card_{i}" for i in range(20)]
        video_keys = [f"Video_{i}" for i in range(20)]
        barrier = threading.Barrier(2, timeout=5)

        def record(keys, kind, reason):
            results = {key: {"status": "failed", "reason": reason} for key in keys}
            barrier.wait(timeout=5)
            for round_index in range(5):  # 多輪放大競爭視窗
                SS.record_song_results(self.save.paths, results, kind)
                del round_index

        threads = [threading.Thread(target=record, args=(card_keys, "card", "讀圖失敗")),
                   threading.Thread(target=record, args=(video_keys, "video", "下載失敗"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)

        songs = SS.load_manifest(self.save.paths)["songs"]
        self.assertEqual(set(songs), set(card_keys) | set(video_keys))
        for key in card_keys:
            self.assertEqual(songs[key]["card"], "failed")
            self.assertEqual(songs[key]["reason"], "讀圖失敗")
        for key in video_keys:
            self.assertEqual(songs[key]["video"], "failed")

    def test_update_run_and_record_do_not_clobber_each_other(self):
        """R3 修正：主執行緒的心跳 update_run 與 worker 的 record_song_results 併發時，
        兩邊的寫入都要保住（run 旗標 + 逐首結果）。"""
        self.save.base()
        barrier = threading.Barrier(2, timeout=5)

        def record():
            barrier.wait(timeout=5)
            for i in range(10):
                SS.record_song_results(
                    self.save.paths, {f"Song_{i}": {"status": "ok"}}, "card")

        def heartbeat():
            barrier.wait(timeout=5)
            for i in range(10):
                SS.update_run(self.save.paths, done=i)

        threads = [threading.Thread(target=record), threading.Thread(target=heartbeat)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)

        manifest = SS.load_manifest(self.save.paths)
        self.assertEqual(len([k for k in manifest["songs"] if k.startswith("Song_")]), 10)
        self.assertEqual(manifest["run"].get("done"), 9)
        self.assertIn("heartbeat", manifest["run"])


# ---------------------------------------------------------------- 仍未修（文件保留）

class ResidualRiskTest(SaveStateTestBase):
    def test_reason_is_tracked_per_kind_after_r11_fix(self):
        """R11（本輪已修）：manifest 逐類記 `card_reason` / `video_reason`，
        素材「成功」不再把卡片失敗原因清掉；共用的 `reason` 欄位保留給舊讀法，
        值等於目前還存在的那個原因。"""
        self.save.base()
        SS.record_song_results(self.save.paths,
                               {"Best_1": {"status": "failed", "reason": "讀圖失敗"}}, "card")
        entry = SS.load_manifest(self.save.paths)["songs"]["Best_1"]
        self.assertEqual(entry["card_reason"], "讀圖失敗")
        self.assertEqual(entry["reason"], "讀圖失敗")
        # 素材那條線稍後「成功」：只清自己的 video_reason，不動卡片的
        SS.record_song_results(self.save.paths,
                               {"Best_1": {"status": "ok"}}, "video")
        entry = SS.load_manifest(self.save.paths)["songs"]["Best_1"]
        self.assertNotIn("video_reason", entry)
        self.assertEqual(entry["card_reason"], "讀圖失敗")
        self.assertEqual(entry["reason"], "讀圖失敗")
        # 卡片也成功之後，兩邊都沒有原因，共用欄位才跟著消失
        SS.record_song_results(self.save.paths,
                               {"Best_1": {"status": "ok"}}, "card")
        entry = SS.load_manifest(self.save.paths)["songs"]["Best_1"]
        self.assertNotIn("reason", entry)
        self.assertNotIn("card_reason", entry)

    def test_corrupted_manifest_degrades_without_crash(self):
        self.save.base()
        manifest_path = SS.manifest_path(self.save.paths)
        with open(manifest_path, "w", encoding="utf-8") as f:
            f.write("{壞掉的 JSON")
        state = self.derive()
        self.assertEqual(state["stage"], "tuned")
        self.assertFalse(SS.is_running(self.save.paths))
        self.assertIn("songs", SS.load_manifest(self.save.paths))


# ---------------------------------------------------------------- CLI（R9 修正）

class CliJsonTest(SaveStateTestBase):
    def setUp(self):
        super().setUp()
        self._old_cwd = os.getcwd()
        self.addCleanup(os.chdir, self._old_cwd)
        os.chdir(self.save.root)

    def _run(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = SS.main(argv)
        return code, out.getvalue()

    def test_all_json_is_single_json_array(self):
        """R9 修正：多份存檔的 --all --json 必須是單一合法 JSON 陣列（修正前是
        多個 JSON 物件直接串接，程式無法解析）。"""
        self.save.base()
        second = self.save.paths_for("20260102_000000")
        self.save.write_json(second["raw_file"], self.save.songs, BASE + 10)
        self.save.write_json(second["data_file"], self.save.songs, BASE + 10)

        code, out = self._run(["--all", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)  # 整份輸出必須可解析
        self.assertIsInstance(payload, list)
        self.assertEqual(len(payload), 2)
        self.assertEqual({item["username"] for item in payload}, {self.save.username})
        self.assertEqual({item["save_id"] for item in payload},
                         {"20260101_000000", "20260102_000000"})
        for item in payload:
            self.assertIn("stage", item)
            self.assertNotIn("manifest", item)  # 大物件不進 CLI payload

    def test_single_json_is_object_not_array(self):
        self.save.base()
        code, out = self._run(["--save", "b30_datas/tester/20260101_000000", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertIsInstance(payload, dict)
        self.assertEqual(payload["save_id"], "20260101_000000")

    def test_all_json_ignores_non_save_directories(self):
        self.save.base()
        second = self.save.paths_for("20260102_000000")
        self.save.write_json(second["raw_file"], self.save.songs, BASE + 10)
        self.save.write_json(second["data_file"], self.save.songs, BASE + 10)
        os.makedirs(os.path.join(self.save.root, "b30_datas", "tester", "backup"),
                    exist_ok=True)
        code, out = self._run(["--all", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertIsInstance(payload, list)
        self.assertEqual(len(payload), 2)
        self.assertNotIn("backup", {item["save_id"] for item in payload})


if __name__ == "__main__":
    unittest.main(verbosity=2)
