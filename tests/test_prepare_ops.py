"""core/prepare_ops.py 的契約測試：編排層寫 manifest、失敗不裝成功、可注入下載器。

不跑真的卡片渲染／下載：用 unittest.mock 換掉 `card_jobs.run_card_jobs` 與
`prepare_jobs.run_video_jobs`，只驗編排與進度欄位。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from unittest import mock

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from core import card_jobs, fetch_settings, paths, prepare_jobs, prepare_ops, save_state  # noqa: E402
from core.contracts import CoreError, NotReady  # noqa: E402

_TMP_SEQ = 0


def _workspace_tmp(prefix: str = "prepare_ops_ut_") -> str:
    """工作區 `_tmp/` 下開唯一目錄（沙箱下系統 tempfile 的 0o700 DACL 會拒絕寫入）。"""
    global _TMP_SEQ
    base = os.path.join(APP_ROOT, "_tmp")
    os.makedirs(base, exist_ok=True)
    for _ in range(100):
        _TMP_SEQ += 1
        path = os.path.join(base, f"{prefix}{os.getpid()}_{_TMP_SEQ}")
        try:
            os.makedirs(path)
            return path
        except FileExistsError:
            continue
    raise RuntimeError("無法建立測試暫存目錄")


def _fake_save(songs=None):
    """造一份最小存檔目錄；回 (save_paths, cleanup)。"""
    root = _workspace_tmp()
    save_dir = os.path.join(root, "b30_datas", "tester", "20260101_000000")
    for sub in ("images", "videos"):
        os.makedirs(os.path.join(save_dir, sub), exist_ok=True)
    paths = {
        "data_file": os.path.join(save_dir, "b30_config.json"),
        "raw_file": os.path.join(save_dir, "b30_raw.json"),
        "meta_file": os.path.join(save_dir, "save_meta.json"),
        "config_yt": os.path.join(save_dir, "b30_config_youtube.json"),
        "config_bi": os.path.join(save_dir, "b30_config_bilibili.json"),
        "custom_style": os.path.join(save_dir, "customization.json"),
        "video_config": os.path.join(save_dir, "video_configs.json"),
        "old_video_config": os.path.join(save_dir, "old_video_configs.json"),
        "exported_b30_search_config": os.path.join(save_dir, "exported.json"),
        "image_dir": os.path.join(save_dir, "images"),
        "output_video_dir": os.path.join(save_dir, "videos"),
    }
    songs = songs if songs is not None else [
        {"clip_id": "Best_1", "id": 1001, "song_name": "SongA", "artist": "A",
         "score": 1009000, "rating": 16.0, "level_index": 3, "level_cn": 14.5},
        {"clip_id": "New_1", "id": 1002, "song_name": "SongB", "artist": "B",
         "score": 995000, "rating": 15.2, "level_index": 3, "level_cn": 14.0},
    ]
    with open(paths["data_file"], "w", encoding="utf-8") as fh:
        json.dump(songs, fh, ensure_ascii=False)
    with open(paths["custom_style"], "w", encoding="utf-8") as fh:
        json.dump({"themes": "default"}, fh)
    return paths, root


class LoadSongsTest(unittest.TestCase):
    def test_missing_data_file_is_not_ready(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        os.remove(paths["data_file"])
        with self.assertRaises(NotReady):
            prepare_ops.load_songs(paths)

    def test_empty_songs_is_not_ready(self):
        paths, root = _fake_save(songs=[])
        self.addCleanup(shutil.rmtree, root, True)
        with self.assertRaises(NotReady):
            prepare_ops.load_songs(paths)

    def test_ok(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.assertEqual(len(prepare_ops.load_songs(paths)), 2)


class PlanTest(unittest.TestCase):
    def test_plan_counts_and_stage(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        plan = prepare_ops.plan(paths)
        self.assertEqual(plan["total"], 2)
        self.assertEqual(plan["targets"], 2)
        self.assertIn("stage", plan)
        self.assertIn("to_generate", plan["cards"])

    def test_limit_and_invalid_limit(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.assertEqual(prepare_ops.plan(paths, limit=1)["targets"], 1)
        with self.assertRaises(CoreError):
            prepare_ops.plan(paths, limit=0)


class RunCardsTest(unittest.TestCase):
    def test_manifest_run_lifecycle_and_counts(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        calls = []

        def fake_run(save_paths, songs, *, force=False, version_columns=None,
                     threads=8, progress_cb=None):
            calls.append(len(songs))
            for i, song in enumerate(songs, start=1):
                progress_cb(i, len(songs), song["clip_id"], "ok", "")
            return [{"key": s["clip_id"], "status": "ok", "reason": ""} for s in songs]

        with mock.patch.object(card_jobs, "run_card_jobs", fake_run):
            result = prepare_ops.run_cards(paths)
        self.assertEqual(calls, [2])
        self.assertEqual(result["counts"], {"ok": 2, "skipped": 0, "failed": 0})
        manifest = save_state.load_manifest(paths)
        # end_run 會清空 run、把摘要放進 last_run（見 core.save_state.end_run）
        self.assertFalse(save_state.is_running(paths))
        self.assertEqual(manifest["last_run"]["kind"], "cards")
        self.assertEqual(manifest["last_run"]["total"], 2)
        self.assertEqual(manifest["last_run"]["ok"], 2)

    def test_progress_callback_sees_each_song(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        seen = []

        def fake_run(save_paths, songs, *, force=False, version_columns=None,
                     threads=8, progress_cb=None):
            for i, song in enumerate(songs, start=1):
                progress_cb(i, len(songs), song["clip_id"], "ok", "")
            return [{"key": s["clip_id"], "status": "ok"} for s in songs]

        with mock.patch.object(card_jobs, "run_card_jobs", fake_run):
            prepare_ops.run_cards(paths, on_progress=lambda *a: seen.append(a))
        self.assertEqual([row[3] for row in seen], ["Best_1", "New_1"])
        self.assertEqual(seen[0][0], "cards")

    def test_exception_ends_run_before_raising(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)

        def boom(*a, **k):
            raise RuntimeError("render exploded")

        with mock.patch.object(card_jobs, "run_card_jobs", boom):
            with self.assertRaises(RuntimeError):
                prepare_ops.run_cards(paths)
        self.assertFalse(save_state.is_running(paths))
        manifest = save_state.load_manifest(paths)
        self.assertIn("error", json.dumps(manifest.get("last_run") or {}))

    def test_backfills_empty_or_missing_main_image_after_cards(self):
        songs = [
            {"clip_id": "Best_1", "id": 1001, "song_name": "SongA", "artist": "A",
             "score": 1009000, "rating": 16.0, "level_index": 3, "level_cn": 14.5},
            {"clip_id": "New_1", "id": 1002, "song_name": "SongB", "artist": "B",
             "score": 995000, "rating": 15.2, "level_index": 3, "level_cn": 14.0},
            {"clip_id": "Custom_1", "id": 1003, "song_name": "SongC", "artist": "C",
             "score": 990000, "rating": 15.0, "level_index": 3, "level_cn": 13.5},
        ]
        save_paths, root = _fake_save(songs=songs)
        self.addCleanup(shutil.rmtree, root, True)
        custom_file = os.path.join(root, "custom.png")
        with open(custom_file, "wb") as fh:
            fh.write(b"custom")
        custom_stored = os.path.relpath(custom_file, paths.data_root())

        def clip(clip_id, main_image):
            return {
                "clip_id": clip_id, "song_name": f"曲 {clip_id}", "main_image": main_image,
                "full_image": f"full_{clip_id}.png", "video": f"videos/{clip_id}.mp4",
                "duration": 12, "start": 1, "end": 11, "text": f"文案 {clip_id}",
            }

        config = {
            "intro": [], "main": [
                clip("Best_1", ""),
                clip("New_1", "b30_datas/missing/New_1.png"),
                clip("Custom_1", custom_stored),
            ], "ending": [],
        }
        with open(save_paths["video_config"], "w", encoding="utf-8") as fh:
            json.dump(config, fh, ensure_ascii=False)

        def fake_run(save_paths_, _songs, *, force=False, version_columns=None,
                     threads=8, progress_cb=None):
            folder = os.path.join(save_paths_["image_dir"], "background")
            os.makedirs(folder, exist_ok=True)
            for song in _songs:
                with open(os.path.join(folder, f"{song['clip_id']}.png"), "wb") as fh:
                    fh.write(b"png")
            return [{"key": s["clip_id"], "status": "ok"} for s in _songs]

        with mock.patch.object(card_jobs, "run_card_jobs", fake_run):
            result = prepare_ops.run_cards(save_paths)
        self.assertEqual(result["counts"], {"ok": 3, "skipped": 0, "failed": 0})

        with open(save_paths["video_config"], "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        by_id = {item["clip_id"]: item for item in saved["main"]}
        for clip_id in ("Best_1", "New_1"):
            main_image = by_id[clip_id]["main_image"]
            self.assertTrue(main_image)
            self.assertNotEqual(main_image, "b30_datas/missing/New_1.png")
            self.assertTrue(paths.is_artifact_valid(paths.resolve_data_path(main_image)))
            self.assertTrue(main_image.endswith(os.path.join("background", f"{clip_id}.png")))
            self.assertEqual(by_id[clip_id]["full_image"], f"full_{clip_id}.png")
            self.assertEqual(by_id[clip_id]["video"], f"videos/{clip_id}.mp4")
            self.assertEqual(by_id[clip_id]["duration"], 12)
            self.assertEqual(by_id[clip_id]["start"], 1)
            self.assertEqual(by_id[clip_id]["end"], 11)
            self.assertEqual(by_id[clip_id]["text"], f"文案 {clip_id}")
        self.assertEqual(by_id["Custom_1"]["main_image"], custom_stored)

    def test_cards_do_not_create_video_config_when_absent(self):
        save_paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)

        def fake_run(save_paths_, songs, *, force=False, version_columns=None,
                     threads=8, progress_cb=None):
            folder = os.path.join(save_paths_["image_dir"], "background")
            os.makedirs(folder, exist_ok=True)
            for song in songs:
                with open(os.path.join(folder, f"{song['clip_id']}.png"), "wb") as fh:
                    fh.write(b"png")
            return [{"key": s["clip_id"], "status": "ok"} for s in songs]

        self.assertFalse(os.path.exists(save_paths["video_config"]))
        with mock.patch.object(card_jobs, "run_card_jobs", fake_run):
            prepare_ops.run_cards(save_paths)
        self.assertFalse(os.path.exists(save_paths["video_config"]))


class RunVideosTest(unittest.TestCase):
    def test_injected_settings_and_downloader(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        captured = {}

        def fake_run(save_paths, songs, *, dl_instance, settings, downloads_dir=None,
                     threads=4, progress_cb=None, search_threads=None,
                     download_threads=None):
            captured["dl"] = dl_instance
            captured["settings"] = settings
            captured["search_threads"] = search_threads
            captured["download_threads"] = download_threads
            for i, song in enumerate(songs, start=1):
                progress_cb(i, len(songs), song["clip_id"], "skipped", "已快取")
            return [{"key": s["clip_id"], "status": "skipped"} for s in songs]

        sentinel_dl = object()
        settings = {"downloader": "yt-dlp", "search_concurrency": 2,
                    "download_concurrency": 5}
        with mock.patch.object(prepare_jobs, "run_video_jobs", fake_run):
            result = prepare_ops.run_videos(paths, downloader=sentinel_dl, settings=settings)
        self.assertIs(captured["dl"], sentinel_dl)
        self.assertEqual(captured["settings"], settings)
        self.assertEqual(captured["search_threads"], 2)
        self.assertEqual(captured["download_threads"], 5)
        self.assertEqual(result["counts"]["skipped"], 2)
        self.assertEqual(save_state.load_manifest(paths)["last_run"]["kind"], "videos")

    def test_failed_video_reason_is_persisted_and_summarized_in_plan(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)

        def fake_run(save_paths, songs, **_kwargs):
            return [
                {"key": songs[0]["clip_id"], "status": "failed", "reason": "YouTube 触发人机验证"},
                {"key": songs[1]["clip_id"], "status": "failed", "reason": "YouTube 触发人机验证"},
            ]

        settings = {"downloader": "yt-dlp", "search_concurrency": 1, "download_concurrency": 1}
        with mock.patch.object(prepare_jobs, "run_video_jobs", fake_run):
            prepare_ops.run_videos(paths, downloader=object(), settings=settings)

        manifest = save_state.load_manifest(paths)
        self.assertEqual(manifest["songs"]["Best_1"]["video_reason"], "YouTube 触发人机验证")
        plan = prepare_ops.plan(paths)
        self.assertEqual(plan["failed_reasons"], [{"reason": "YouTube 触发人机验证", "count": 2}])

    def test_run_videos_includes_missing_other_card_from_timeline(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        # 用測試專屬存檔內的絕對路徑，隔離本機 DATA_ROOT/videos/downloads 既有快取
        isolated_video = os.path.join(paths["output_video_dir"], "2514-MASTER.mp4")
        self.assertFalse(os.path.exists(isolated_video))
        with open(paths["video_config"], "w", encoding="utf-8") as fh:
            json.dump({
                "main": [{
                    "id": 2514, "clip_id": "Other_2", "is_other_card": True,
                    "song_name": "天使のクローバー", "level_index": 3,
                    "video": isolated_video,
                }]
            }, fh, ensure_ascii=False)
        captured_keys = []

        def fake_run(save_paths, songs, **_kwargs):
            captured_keys.extend(str(s.get("clip_id") or "") for s in songs)
            return [{"key": str(s.get("clip_id") or ""), "status": "ok"} for s in songs]

        settings = {"downloader": "yt-dlp", "search_concurrency": 1, "download_concurrency": 1}
        with mock.patch.object(prepare_jobs, "run_video_jobs", fake_run):
            result = prepare_ops.run_videos(paths, downloader=object(), settings=settings)

        self.assertEqual(captured_keys, ["Best_1", "New_1", "Other_2"])
        self.assertEqual(result["total"], 3)

    def test_search_progress_updates_manifest_stage_and_message(self):
        """第一段搜尋配源成功時，manifest 即時反映搜尋階段進度，之後切到下載階段。"""
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        songs = prepare_ops.load_songs(paths)
        seen = []

        def on_progress(kind, done, total, key, status, reason):
            run = save_state.load_manifest(paths).get("run") or {}
            seen.append((kind, done, total, key, status,
                         run.get("stage"), run.get("stage_label"), run.get("message")))

        def search_impl(_dl, entry):
            video = {"id": str(entry["clip_id"]), "title": entry["clip_id"]}
            return ({"video_info_list": [video], "video_info_match": video}, "ok")

        settings = {"search_wait_time": [0, 0], "download_high_res": False,
                    "search_concurrency": 1, "download_concurrency": 1}
        with mock.patch.object(prepare_jobs, "ensure_download_config",
                               return_value=paths["config_yt"]), \
             mock.patch.object(prepare_jobs, "load_config",
                               return_value=json.loads(json.dumps(songs))), \
             mock.patch.object(prepare_jobs, "save_config"), \
             mock.patch.object(prepare_jobs, "load_video_cache_index",
                               return_value={}), \
             mock.patch.object(prepare_jobs, "is_video_cached", return_value=False), \
             mock.patch.object(prepare_jobs, "search_one_video",
                               side_effect=search_impl), \
             mock.patch.object(prepare_jobs, "download_one_video",
                               return_value={"status": "success", "info": ""}), \
             mock.patch.object(prepare_jobs, "_polite_wait"):
            result = prepare_ops.run_videos(paths, downloader=object(),
                                            settings=settings, on_progress=on_progress)
        self.assertEqual(result["counts"], {"ok": 2, "skipped": 0, "failed": 0})
        search_rows = [row for row in seen if row[5] == "search"]
        download_rows = [row for row in seen if row[5] == "download"]
        self.assertEqual(search_rows[:2], [
            ("videos", 1, 2, "Best_1", "found", "search", "搜尋配源",
             "搜尋配源｜Best_1: found"),
            ("videos", 2, 2, "New_1", "found", "search", "搜尋配源",
             "搜尋配源｜New_1: found"),
        ])
        self.assertEqual(download_rows, [
            ("videos", 1, 2, "Best_1", "ok", "download", "下載影片",
             "下載影片｜Best_1: ok"),
            ("videos", 2, 2, "New_1", "ok", "download", "下載影片",
             "下載影片｜New_1: ok"),
        ])
        self.assertFalse(save_state.is_running(paths))


# ---------------------------------------------------------------------------
# failed_keys：只讀，且非法 kind 必須擋
# ---------------------------------------------------------------------------


def _write_card(paths, key: str) -> None:
    """造一張「有效」卡片檔（is_artifact_valid 只要求非零位元組）。"""
    folder = os.path.join(paths["image_dir"], "background")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f"{key}.png"), "wb") as fh:
        fh.write(b"png")


def _write_match_config(paths, clip_ids) -> None:
    """寫抓片索引（b30_config_youtube.json）：有 video_info_match 但沒有實際檔案
    → derive 判 missing（不是 no_source），也就是「該抓沒抓到」。"""
    entries = [{"clip_id": clip_id, "id": 1000 + index, "level_index": 3,
                "video_info_match": {"id": f"vid{index}", "title": "t"}}
               for index, clip_id in enumerate(clip_ids)]
    with open(paths["config_yt"], "w", encoding="utf-8") as fh:
        json.dump(entries, fh, ensure_ascii=False)


class FailedKeysTest(unittest.TestCase):
    def test_invalid_kind_raises_core_error(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        for bad in ("", "card", "video", "songs", None):
            with self.subTest(kind=bad):
                with self.assertRaises(CoreError):
                    prepare_ops.failed_keys(paths, bad)

    def test_missing_cards_are_reported(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.assertEqual(prepare_ops.failed_keys(paths, "cards"), ["Best_1", "New_1"])

    def test_all_cards_ok_is_empty(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        _write_card(paths, "Best_1")
        _write_card(paths, "New_1")
        self.assertEqual(prepare_ops.failed_keys(paths, "cards"), [])

    def test_no_source_videos_are_not_failures(self):
        """沒指定來源是「等著人補來源」，重跑抓片救不回來，不算失敗項。"""
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        self.assertEqual(prepare_ops.failed_keys(paths, "videos"), [])

    def test_missing_videos_are_reported(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        _write_match_config(paths, ["Best_1", "New_1"])
        self.assertEqual(prepare_ops.failed_keys(paths, "videos"), ["Best_1", "New_1"])

    def test_manifest_recorded_failure_survives_derive(self):
        """derive 只看磁碟（卡片在＝ok），manifest 記的 failed 才是「上次怎麼失敗的」。"""
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        _write_card(paths, "Best_1")
        _write_card(paths, "New_1")
        save_state.record_song_results(
            paths, {"New_1": {"status": "failed", "reason": "模板壞了"}}, "card")
        self.assertEqual(prepare_ops.failed_keys(paths, "cards"), ["New_1"])

    def test_failed_keys_is_read_only(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        manifest_file = save_state.manifest_path(paths)
        before = os.path.exists(manifest_file)
        prepare_ops.failed_keys(paths, "cards")
        self.assertEqual(os.path.exists(manifest_file), before)


# ---------------------------------------------------------------------------
# keys：[None]／[]／子集 三種情況
# ---------------------------------------------------------------------------


class RunCardsKeysTest(unittest.TestCase):
    def _run(self, paths, **kwargs):
        seen = []

        def fake_run(save_paths, songs, *, force=False, version_columns=None,
                     threads=8, progress_cb=None):
            seen.append([s["clip_id"] for s in songs])
            return [{"key": s["clip_id"], "status": "ok"} for s in songs]

        with mock.patch.object(card_jobs, "run_card_jobs", fake_run):
            result = prepare_ops.run_cards(paths, **kwargs)
        return result, seen

    def test_keys_none_runs_everything(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        result, seen = self._run(paths, keys=None)
        self.assertEqual(seen, [["Best_1", "New_1"]])
        self.assertEqual(result["total"], 2)

    def test_keys_empty_does_not_fall_back_to_full_run(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        result, seen = self._run(paths, keys=[])
        self.assertEqual(seen, [])
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["counts"], {"ok": 0, "skipped": 0, "failed": 0})
        self.assertEqual(result["reason"], "keys_empty")
        # 沒有真的開跑，就不該在 manifest 留下 run 記錄
        self.assertFalse(save_state.is_running(paths))

    def test_keys_subset_runs_only_matching_song(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        result, seen = self._run(paths, keys=["New_1"])
        self.assertEqual(seen, [["New_1"]])
        self.assertEqual(result["total"], 1)
        self.assertEqual(save_state.load_manifest(paths)["last_run"]["total"], 1)

    def test_keys_with_limit_caps_matched_not_all(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        result, seen = self._run(paths, keys=["New_1", "Best_1"], limit=1)
        self.assertEqual(seen, [["Best_1"]])
        self.assertEqual(result["total"], 1)

    def test_unknown_keys_are_reported_not_run(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        result, seen = self._run(paths, keys=["Nope_1"])
        self.assertEqual(seen, [])
        self.assertEqual(result["reason"], "keys_unmatched")
        self.assertEqual(result["unmatched"], ["Nope_1"])


class RunVideosKeysTest(unittest.TestCase):
    def test_keys_empty_skips_downloader_init(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)

        def boom(*a, **k):
            raise AssertionError("0 首要處理時不該初始化下載器")

        with mock.patch.object(fetch_settings, "init_downloader", boom), \
                mock.patch.object(prepare_jobs, "run_video_jobs", boom):
            result = prepare_ops.run_videos(paths, keys=[])
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["reason"], "keys_empty")

    def test_keys_subset_runs_only_matching_song(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        seen = []

        def fake_run(save_paths, songs, *, dl_instance, settings, downloads_dir=None,
                     threads=4, progress_cb=None, search_threads=None,
                     download_threads=None):
            seen.append([s["clip_id"] for s in songs])
            return [{"key": s["clip_id"], "status": "ok"} for s in songs]

        with mock.patch.object(prepare_jobs, "run_video_jobs", fake_run):
            result = prepare_ops.run_videos(paths, keys=["Best_1"],
                                            downloader=object(), settings={})
        self.assertEqual(seen, [["Best_1"]])
        self.assertEqual(result["total"], 1)


if __name__ == "__main__":
    unittest.main()
