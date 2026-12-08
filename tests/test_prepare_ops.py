"""core/prepare_ops.py 的契約測試：編排層寫 manifest、失敗不裝成功、可注入下載器。

不跑真的卡片渲染／下載：用 unittest.mock 換掉 `card_jobs.run_card_jobs` 與
`prepare_jobs.run_video_jobs`，只驗編排與進度欄位。
"""
from __future__ import annotations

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

from core import card_jobs, prepare_jobs, prepare_ops, save_state  # noqa: E402
from core.contracts import CoreError, NotReady  # noqa: E402


def _fake_save(songs=None):
    """造一份最小存檔目錄；回 (save_paths, cleanup)。"""
    root = tempfile.mkdtemp(prefix="prepare_ops_ut_")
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


class RunVideosTest(unittest.TestCase):
    def test_injected_settings_and_downloader(self):
        paths, root = _fake_save()
        self.addCleanup(shutil.rmtree, root, True)
        captured = {}

        def fake_run(save_paths, songs, *, dl_instance, settings, downloads_dir=None,
                     threads=4, progress_cb=None):
            captured["dl"] = dl_instance
            captured["settings"] = settings
            for i, song in enumerate(songs, start=1):
                progress_cb(i, len(songs), song["clip_id"], "skipped", "已快取")
            return [{"key": s["clip_id"], "status": "skipped"} for s in songs]

        sentinel_dl = object()
        settings = {"downloader": "yt-dlp"}
        with mock.patch.object(prepare_jobs, "run_video_jobs", fake_run):
            result = prepare_ops.run_videos(paths, downloader=sentinel_dl, settings=settings)
        self.assertIs(captured["dl"], sentinel_dl)
        self.assertEqual(captured["settings"], settings)
        self.assertEqual(result["counts"]["skipped"], 2)
        self.assertEqual(save_state.load_manifest(paths)["last_run"]["kind"], "videos")


if __name__ == "__main__":
    unittest.main()
