"""T11～T14「插入 main 片段」後端契約測試（標準庫 unittest，零網路、零真實存檔）。

隔離方式：每個測試在 tempfile 造一份完整存檔目錄（`save_paths` 全用絕對路徑），
不碰 `_data/`／`b30_datas/`；過渡影片與本地譜面影片一律落在暫存目錄，目錄位置由
payload 的 `transitions_dir`／`videos_dir` 顯式覆寫，因此不依賴 `DATA_ROOT` 也不依賴 cwd。

背景執行緒：測試會等到任務進入終態（ok／failed）才斷言，`tearDown` 再 join 全部
下載執行緒，避免測試進程被殘留執行緒拖住。

跑法（在應用根，用專案自己的 .venv）：
    $env:PYTHONIOENCODING='utf-8'
    $env:CHUGEN_DATA_ROOT=(Resolve-Path _data).Path
    .venv\\Scripts\\python.exe -m unittest tests/test_insert_clips.py -v
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import card_jobs, card_library, paths  # noqa: E402
from core import timeline_commands as TC  # noqa: E402
from core import timeline_ops as TLO  # noqa: E402
from core.contracts import CoreError  # noqa: E402


# ---------------------------------------------------------------- 測試資料
def make_record(clip_id, song_name, level_index=3, score=1009000, rating=15.0,
                song_id=1001, **extra) -> dict:
    record = {
        "clip_id": clip_id,
        "id": song_id,
        "song_name": song_name,
        "artist": "TEST ARTIST",
        "level_index": level_index,
        "score": score,
        "rating": rating,
        "level_cn": 14.0,
        "level_jp": 14.0,
        "level_int": 14.0,
        "level": 14.0,
        "level_next": 14.0,
        "full_combo": None,
        "full_chain": None,
        "play_count": 3,
    }
    record.update(extra)
    return record


def make_main_clip(clip_id, level_index=3) -> dict:
    return {
        "id": 9000,
        "clip_id": clip_id,
        "song_name": f"曲 {clip_id}",
        "artist": "曲師",
        "level_index": level_index,
        "score": 1000000,
        "rating": 14.0,
        "main_image": "",
        "video": "",
        "duration": 10,
        "start": 0,
        "end": 10,
        "text": "",
    }


class _RaisingDownloader:
    """模擬 crawler 拋錯（搜尋階段就失敗）。"""

    search_max_results = 5

    def search_video(self, keyword):
        raise RuntimeError("crawler 模擬失敗：連線被重置")


class _EmptyDownloader:
    """模擬 crawler 找不到任何影片源（搜尋回空清單）。"""

    search_max_results = 5

    def search_video(self, keyword):
        return []


class SaveFixture(unittest.TestCase):
    """共用：暫存存檔目錄＋save_paths（鍵名照 `core.paths.get_data_paths`）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="chugen_insert_")
        self.save_dir = os.path.join(self.tmp, "b30_datas", "player", "20260101_120000")
        self.image_dir = os.path.join(self.save_dir, "images")
        self.downloads_dir = os.path.join(self.tmp, "videos", "downloads")
        self.transitions_dir = os.path.join(self.tmp, "videos", "transitions")
        for folder in (self.image_dir, os.path.join(self.image_dir, "background"),
                       self.downloads_dir, self.transitions_dir):
            os.makedirs(folder, exist_ok=True)
        self.save_id = os.path.basename(self.save_dir)
        self.paths = {
            "raw_file": os.path.join(self.save_dir, "b30_raw.json"),
            "data_file": os.path.join(self.save_dir, "b30_config.json"),
            "meta_file": os.path.join(self.save_dir, "save_meta.json"),
            "config_yt": os.path.join(self.save_dir, "b30_config_youtube.json"),
            "config_bi": os.path.join(self.save_dir, "b30_config_bilibili.json"),
            "custom_style": os.path.join(self.save_dir, "customization.json"),
            "video_config": os.path.join(self.save_dir, "video_configs.json"),
            "old_video_config": os.path.join(self.save_dir, "old_video_configs.json"),
            "exported_b30_search_config": os.path.join(self.save_dir, "exported.json"),
            "image_dir": self.image_dir,
            "output_video_dir": os.path.join(self.save_dir, "videos"),
        }
        self._write_config([])
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        TLO._join_background_download_threads(timeout=5.0)
        for job in TLO.get_background_download_jobs(self.save_id):
            TLO.dismiss_background_download_job(job.get("save_id"), job.get("clip_id"))
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- 檔案 helpers ------------------------------------------------------
    def _patch(self, target, **kwargs):
        """patch 到測試結束才還原：背景下載在另一條執行緒跑，with-block 一結束就還原
        會讓 worker 拿到真下載器（測試就會真的連網）；所以用 addCleanup 掛住。"""
        patcher = mock.patch(target, **kwargs)
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    def _write_config(self, main):
        TLO.save_video_config(self.paths["video_config"],
                              {"intro": [], "main": list(main), "ending": []})

    def _main(self):
        return TLO.load_video_config(self.paths["video_config"])["main"]

    def _write_scores(self, records):
        paths.save_config(self.paths["data_file"], records)

    def _touch(self, path, payload=b"fake-video-bytes"):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "wb") as f:
            f.write(payload)
        return path

    def _wait_job(self, job_id, timeout=8.0):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            for job in TLO.get_background_download_jobs(self.save_id):
                if job.get("job_id") == job_id:
                    last = job
                    if job.get("status") in ("ok", "failed"):
                        return job
            time.sleep(0.02)
        self.fail(f"背景下載任務 {job_id} 沒有在 {timeout}s 內進入終態：{last}")


# ---------------------------------------------------------------- 插入位置
class ResolveInsertIndexTest(unittest.TestCase):
    CLIPS = [
        {"clip_id": "New_1"},
        {"clip_id": "New_2"},
        {"clip_id": "Best_1"},
        {"clip_id": "Other_1"},
    ]

    def test_after_current(self):
        self.assertEqual(TLO.resolve_insert_index(self.CLIPS, "after_current", 0), 1)
        self.assertEqual(TLO.resolve_insert_index(self.CLIPS, "after_current", 3), 4)

    def test_after_current_out_of_range_goes_to_end(self):
        self.assertEqual(TLO.resolve_insert_index(self.CLIPS, "after_current", 99), 4)
        self.assertEqual(TLO.resolve_insert_index(self.CLIPS, "after_current", -3), 4)
        self.assertEqual(TLO.resolve_insert_index(self.CLIPS, "after_current", None), 4)

    def test_after_current_default_mode(self):
        self.assertEqual(TLO.resolve_insert_index(self.CLIPS, "", 1), 2)

    def test_n1_b30_boundary(self):
        self.assertEqual(TLO.resolve_insert_index(self.CLIPS, "n1_b30_boundary", 0), 2)

    def test_n1_b30_boundary_without_best_goes_to_end(self):
        clips = [{"clip_id": "New_1"}, {"clip_id": "Other_1"}]
        self.assertEqual(TLO.resolve_insert_index(clips, "n1_b30_boundary", 0), 2)

    def test_end(self):
        self.assertEqual(TLO.resolve_insert_index(self.CLIPS, "end", 0), 4)
        self.assertEqual(TLO.resolve_insert_index([], "end", 0), 0)

    def test_unknown_mode_raises_core_error(self):
        with self.assertRaises(CoreError) as caught:
            TLO.resolve_insert_index(self.CLIPS, "somewhere")
        self.assertEqual(caught.exception.code, "invalid_insert_mode")

    def test_input_not_mutated(self):
        before = [dict(clip) for clip in self.CLIPS]
        TLO.resolve_insert_index(self.CLIPS, "end", 0)
        self.assertEqual(self.CLIPS, before)


# ---------------------------------------------------------------- 未上軌曲目
class ListUnplacedB30SongsTest(SaveFixture):
    def test_filters_placed_and_keeps_other_difficulty(self):
        self._write_config([make_main_clip("Best_1", 3), make_main_clip("New_1", 3)])
        self._write_scores([
            make_record("Best_1", "SongA", level_index=3, rating=15.0),
            make_record("Best_1", "SongA", level_index=2, rating=14.0),
            make_record("New_1", "SongB", level_index=3, rating=13.0),
        ])
        unplaced = TLO.list_unplaced_b30_songs(self.paths)
        keys = {(item.get("clip_id"), item.get("level_index")) for item in unplaced}
        # Best_1/MASTER 與 New_1/MASTER 已在軌上；Best_1/EXPERT 是不同難度，仍可插入
        self.assertEqual(keys, {("Best_1", 2)})

    def test_item_has_required_keys(self):
        self._write_scores([make_record("Best_9", "SongZ", level_index=3, rating=12.5)])
        unplaced = TLO.list_unplaced_b30_songs(self.paths)
        self.assertEqual(len(unplaced), 1)
        for key in ("clip_id", "song_name", "level_index", "level", "rating", "score"):
            self.assertIn(key, unplaced[0])

    def test_no_scores_returns_empty_list(self):
        self.assertFalse(os.path.exists(self.paths["data_file"]))
        self.assertEqual(TLO.list_unplaced_b30_songs(self.paths), [])

    def test_missing_save_paths_returns_empty_list(self):
        self.assertEqual(TLO.list_unplaced_b30_songs({}), [])


# ---------------------------------------------------------------- 插入成功路徑
class InsertB30SongTest(SaveFixture):
    def test_success_and_index(self):
        self._write_config([make_main_clip("New_1")])
        self._write_scores([make_record("Best_1", "SongA", song_id=2001)])
        song = TLO.list_unplaced_b30_songs(self.paths)[0]
        # 卡片底圖與 core.save_ops 建存檔時同一位置：<save>/images/background/<clip_id>.png
        self._touch(os.path.join(self.image_dir, "background", f"{song['clip_id']}.png"), b"\x89PNG")
        self._touch(os.path.join(self.downloads_dir, "2001-MASTER.mp4"))

        result = TC.insert_main_clip(
            self.paths, "b30_song",
            {"song": song, "insert_mode": "end", "videos_dir": self.downloads_dir},
        )

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["index"], 1)
        self.assertEqual(result["clip_id"], "Best_1")
        self.assertIsNone(result["download_job_id"])
        self.assertEqual(result["error"], "")
        main = self._main()
        self.assertEqual(len(main), 2)
        self.assertEqual(main[1]["clip_id"], "Best_1")
        self.assertTrue(main[1]["main_image"].endswith("Best_1.png"))
        self.assertTrue(main[1]["video"].endswith("2001-MASTER.mp4"))

    def test_after_current_index(self):
        self._write_config([make_main_clip("New_1"), make_main_clip("New_2")])
        self._write_scores([make_record("Best_1", "SongA", song_id=2001)])
        song = TLO.list_unplaced_b30_songs(self.paths)[0]
        result = TC.insert_main_clip(
            self.paths, "b30_song",
            {"record": song, "insert_mode": "after_current",
             "videos_dir": self.downloads_dir},
            current_idx=0,
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["index"], 1)
        self.assertEqual(self._main()[1]["clip_id"], "Best_1")

    def test_missing_song_payload_fails_without_writing(self):
        self._write_config([make_main_clip("New_1")])
        result = TC.insert_main_clip(self.paths, "b30_song", {})
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"])
        self.assertEqual(result["error_code"], "invalid_payload")
        self.assertEqual(result["index"], -1)
        self.assertEqual(len(self._main()), 1)


class InsertTransitionTest(SaveFixture):
    def test_success_with_uploaded_bytes(self):
        self._write_config([make_main_clip("New_1")])
        payload = {
            "title": "過渡 A",
            "uploaded_bytes": b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64,
            "original_name": "transition.mp4",
            "duration": 3,
            "no_sound": True,
            "insert_mode": "end",
            "transitions_dir": self.transitions_dir,
        }
        result = TC.insert_main_clip(self.paths, "transition", payload)

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["index"], 1)
        self.assertTrue(result["clip_id"].startswith("Trans_"))
        clip = self._main()[1]
        self.assertTrue(clip.get("is_transition"))
        self.assertTrue(clip.get("no_sound"))
        self.assertEqual(clip["duration"], 3)
        stored = clip["video"] if os.path.isabs(clip["video"]) else paths.resolve_data_path(clip["video"])
        self.assertTrue(os.path.isfile(stored), f"過渡影片沒有落盤：{stored}")

    def test_missing_source_fails_without_writing(self):
        self._write_config([make_main_clip("New_1")])
        result = TC.insert_main_clip(self.paths, "transition", {"title": "沒有檔案"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "invalid_payload")
        self.assertIn("過渡影片", result["error"])
        self.assertEqual(len(self._main()), 1)


class InsertOldCardTest(SaveFixture):
    def _write_card(self):
        card = card_library.clip_to_card(
            {**make_main_clip("Best_1"), "text": "舊卡評論", "start": 3, "end": 13},
            origin_save="20250101_000000",
            label="OLD",
        )
        card_library.save_cards(self.save_dir, [card])
        return card

    def test_success_allocates_other_clip(self):
        self._write_config([make_main_clip("New_1")])
        card = self._write_card()
        result = TC.insert_main_clip(
            self.paths, "old_card", {"card_id": card["card_id"], "insert_mode": "end"})

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["index"], 1)
        self.assertEqual(result["clip_id"], "Other_1")
        clip = self._main()[1]
        self.assertTrue(clip.get("is_other_card"))
        self.assertEqual(clip["text"], "舊卡評論")
        self.assertEqual((clip["start"], clip["end"]), (3, 13))

    def test_unknown_card_fails_without_writing(self):
        self._write_config([make_main_clip("New_1")])
        self._write_card()
        result = TC.insert_main_clip(self.paths, "old_card", {"card_id": "OLD_不存在"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "card_not_found")
        self.assertEqual(len(self._main()), 1)

    def test_missing_payload_fails(self):
        result = TC.insert_main_clip(self.paths, "old_card", {})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "invalid_payload")


class InsertCustomClipTest(SaveFixture):
    def test_missing_song_name_fails(self):
        result = TC.insert_main_clip(self.paths, "custom_clip", {"artist": "只有曲師"})
        self.assertFalse(result["ok"])
        self.assertIn("曲名", result["error"])

    def test_success(self):
        result = TC.insert_main_clip(
            self.paths, "custom_clip",
            {"song_name": "手動曲目", "duration": 8, "insert_mode": "end"})
        self.assertTrue(result["ok"], result)
        clip = self._main()[result["index"]]
        self.assertEqual(clip["song_name"], "手動曲目")
        self.assertEqual(clip["duration"], 8)


class InsertKindValidationTest(SaveFixture):
    def test_unknown_kind_fails(self):
        result = TC.insert_main_clip(self.paths, "not_a_kind", {})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "invalid_argument")

    def test_non_main_section_fails(self):
        result = TC.insert_main_clip(self.paths, "b30_song", {}, section="intro")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "unsupported_section")


# ---------------------------------------------------------------- B30 模版卡＋背景下載
class InsertB30TemplateTest(SaveFixture):
    def setUp(self):
        super().setUp()
        self.record = make_record(None, "模版曲", song_id=1001, rating=16.0)
        self._write_config([make_main_clip("New_1")])

    def _fake_generate_one(self, save_paths, song, **kwargs):
        """mock card_jobs.generate_one：真的把底圖寫到 images/background/<clip_id>.png。"""
        image_path = card_jobs.card_image_path(save_paths, song["clip_id"])
        self._touch(image_path, b"\x89PNG-fake")
        return {"key": song.get("clip_id"), "status": "ok", "reason": ""}

    def test_reuses_local_video(self):
        self._touch(os.path.join(self.downloads_dir, "1001-MASTER.mp4"))
        generate = self._patch("core.card_jobs.generate_one",
                               side_effect=self._fake_generate_one)
        result = TC.insert_main_clip(
            self.paths, "b30_template",
            {"record": self.record, "videos_dir": self.downloads_dir,
             "insert_mode": "end"},
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["clip_id"], "Other_1")
        self.assertIsNone(result["download_job_id"])
        clip = self._main()[result["index"]]
        self.assertTrue(clip["main_image"].endswith("Other_1.png"))
        self.assertTrue(clip["video"].endswith("1001-MASTER.mp4"))
        self.assertTrue(generate.called)
        self.assertTrue(generate.call_args.kwargs.get("force"))

    def test_missing_video_starts_download_and_surfaces_failure(self):
        self._patch("core.card_jobs.generate_one", side_effect=self._fake_generate_one)
        self._patch("core.fetch_settings.init_downloader",
                    return_value=_RaisingDownloader())
        result = TC.insert_main_clip(
            self.paths, "b30_template",
            {"record": self.record, "videos_dir": self.downloads_dir},
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["download_job_id"])
        self.assertEqual(self._main()[result["index"]]["video"], "")
        job = self._wait_job(result["download_job_id"])

        self.assertEqual(job["status"], "failed")
        self.assertIn("crawler 模擬失敗", job["error"])
        self.assertTrue(job["log"])
        for entry in job["log"]:
            self.assertIn("ts", entry)
            self.assertIn("message", entry)

    def test_missing_source_fails_readably(self):
        self._patch("core.card_jobs.generate_one", side_effect=self._fake_generate_one)
        self._patch("core.fetch_settings.init_downloader",
                    return_value=_EmptyDownloader())
        result = TC.insert_main_clip(
            self.paths, "b30_template",
            {"record": self.record, "videos_dir": self.downloads_dir},
        )
        self.assertTrue(result["ok"], result)
        job = self._wait_job(result["download_job_id"])

        self.assertEqual(job["status"], "failed")
        self.assertIn("找不到", job["error"])
        self.assertTrue(any("失敗" in entry.get("message", "") for entry in job["log"]))

    def test_template_reads_record_video_path_without_bg_download(self):
        self._patch("core.card_jobs.generate_one", side_effect=self._fake_generate_one)
        local_mp4 = self._touch(os.path.join(self.downloads_dir, "manual-MASTER.mp4"))
        rec = dict(self.record, video_path=local_mp4)
        result = TC.insert_main_clip(
            self.paths, "b30_template",
            {"record": rec, "videos_dir": self.downloads_dir},
        )
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["download_job_id"])
        self.assertTrue(self._main()[result["index"]]["video"].endswith("manual-MASTER.mp4"))


class BackgroundDownloadJobTest(SaveFixture):
    def _start(self, downloader):
        self._write_config([make_main_clip("Other_9")])
        self._patch("core.fetch_settings.init_downloader", return_value=downloader)
        return TLO.start_background_clip_download(
            self.save_id, "Other_9",
            {"clip_id": "Other_9", "id": 4321, "song_name": "無片曲",
             "level_index": 3},
            self.paths["video_config"], self.downloads_dir, {},
        )

    def test_job_lifecycle_and_snapshot_keys(self):
        job = self._start(_RaisingDownloader())
        job_id = job["job_id"]
        self.assertEqual(job_id, f"{self.save_id}:Other_9")
        for key in ("job_id", "save_id", "clip_id", "status", "error", "log",
                    "started_at", "updated_at"):
            self.assertIn(key, job)

        failed = self._wait_job(job_id)
        self.assertEqual(failed["status"], "failed")
        self.assertTrue(failed["error"])
        self.assertTrue(failed["log"])

        TLO.mark_background_download_synced(self.save_id, "Other_9")
        synced = TLO.get_background_download_jobs(self.save_id)[0]
        self.assertTrue(synced["synced"])

        TLO.dismiss_background_download_job(self.save_id, "Other_9")
        self.assertEqual(TLO.get_background_download_jobs(self.save_id), [])

    def test_local_video_reuse_returns_ok_without_thread(self):
        self._write_config([make_main_clip("Other_9")])
        self._touch(os.path.join(self.downloads_dir, "4321-MASTER.mp4"))
        job = TLO.start_background_clip_download(
            self.save_id, "Other_9",
            {"clip_id": "Other_9", "id": 4321, "song_name": "已有片曲",
             "level_index": 3},
            self.paths["video_config"], self.downloads_dir, {},
        )
        self.assertEqual(job["status"], "ok")
        self.assertTrue(job["synced"])
        self.assertTrue(job["video_path"].endswith("4321-MASTER.mp4"))
        self.assertTrue(self._main()[0]["video"].endswith("4321-MASTER.mp4"))


if __name__ == "__main__":
    unittest.main()
