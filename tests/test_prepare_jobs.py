"""`core.prepare_jobs.run_video_jobs` 的雙並行契約測試。

只驗編排，不連網、不建存檔：`ensure_download_config`／`load_config`／`save_config`／
快取與搜尋下載全部 mock，重點是三件事：
- 搜尋與下載各自吃 `search_threads`／`download_threads`（用 Barrier 證明真的並行）；
- 兩段有先後：所有搜尋完成並落盤後才開始下載；
- 搜尋失敗的曲目直接定案，不會進下載階段；未傳新參數時 `threads` 仍然相容。
"""
from __future__ import annotations

import copy
import os
import shutil
import threading
import unittest
from unittest import mock

from core import prepare_jobs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TMP_SEQ = 0


def _workspace_tmp(prefix: str = "prepare_jobs_ut_") -> str:
    """工作區 `_tmp/` 下開唯一目錄（沙箱下系統 tempfile 的 0o700 DACL 會拒絕寫入）。"""
    global _TMP_SEQ
    base = os.path.join(ROOT, "_tmp")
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


def _entries() -> list:
    return [
        {"clip_id": "Best_1", "id": 1, "level_index": 3},
        {"clip_id": "New_1", "id": 2, "level_index": 3},
    ]


def _found(entry) -> tuple:
    """搜尋成功的回傳：配到一個假來源。"""
    video = {"id": str(entry["clip_id"]), "title": entry["clip_id"]}
    return ({"video_info_list": [video], "video_info_match": video}, "ok")


def _ok_download(*_args, **_kwargs) -> dict:
    return {"status": "success", "info": ""}


class RunVideoJobsConcurrencyTest(unittest.TestCase):
    def _run(self, search_impl, download_impl, *, songs=None, search_threads=2,
             download_threads=2, threads=4, index=None, progress_cb=None,
             cache_hit=False):
        index = _entries() if index is None else index
        saved = []
        tmp_dir = _workspace_tmp()
        self.addCleanup(shutil.rmtree, tmp_dir, True)
        kwargs = {"threads": threads}
        if search_threads is not None:
            kwargs["search_threads"] = search_threads
        if download_threads is not None:
            kwargs["download_threads"] = download_threads
        with mock.patch.object(prepare_jobs, "ensure_download_config",
                               return_value="index.json"), \
             mock.patch.object(prepare_jobs, "load_config", return_value=index), \
             mock.patch.object(prepare_jobs, "save_config",
                               side_effect=lambda _path, data: saved.append(copy.deepcopy(data))), \
             mock.patch.object(prepare_jobs, "load_video_cache_index", return_value={}), \
             mock.patch.object(prepare_jobs, "is_video_cached", return_value=cache_hit), \
             mock.patch.object(prepare_jobs, "search_one_video", side_effect=search_impl), \
             mock.patch.object(prepare_jobs, "download_one_video", side_effect=download_impl), \
             mock.patch.object(prepare_jobs, "_polite_wait"):
            results = prepare_jobs.run_video_jobs(
                {"data_file": ""}, songs if songs is not None else _entries(),
                dl_instance=object(),
                settings={"search_wait_time": [0, 0], "download_high_res": False},
                downloads_dir=tmp_dir, progress_cb=progress_cb, **kwargs)
        return results, saved

    def test_search_then_download_each_uses_its_own_thread_pool(self):
        barrier = threading.Barrier(2, timeout=5)
        events = []
        lock = threading.Lock()

        def search_impl(_dl, entry):
            with lock:
                events.append(("search", entry["clip_id"]))
            barrier.wait()  # 兩路搜尋沒同時跑就會 BrokenBarrierError → 逐首 failed
            return _found(entry)

        def download_impl(_dl, entry, *_args, **_kwargs):
            with lock:
                events.append(("download", entry["clip_id"]))
            barrier.wait()  # 同理，證明下載也真的兩路並行
            return _ok_download()

        results, saved = self._run(search_impl, download_impl)
        self.assertEqual([item["status"] for item in results], ["ok", "ok"])
        self.assertEqual([kind for kind, _clip in events],
                         ["search", "search", "download", "download"],
                         "所有搜尋要先跑完並落盤，才輪到下載")
        self.assertEqual(len(saved), 2, "每首搜到配源就各落盤一次")

    def test_failed_search_is_not_downloaded(self):
        calls = []

        def search_impl(_dl, entry):
            calls.append(("search", entry["clip_id"]))
            return {"video_info_list": [], "video_info_match": {}}, "沒有結果"

        def download_impl(_dl, entry, *_args, **_kwargs):
            calls.append(("download", entry["clip_id"]))
            return _ok_download()

        results, _saved = self._run(search_impl, download_impl, songs=_entries()[:1])
        self.assertEqual(results[0]["status"], "failed")
        self.assertIn("無搜尋結果", results[0]["reason"])
        self.assertEqual(calls, [("search", "Best_1")], "搜尋失敗不該再進下載")

    def test_threads_parameter_still_drives_both_phases(self):
        """相容：只傳舊的 `threads=1` 時，搜尋與下載都照它循序跑。"""
        results, saved = self._run(lambda _dl, entry: _found(entry), _ok_download,
                                   search_threads=None, download_threads=None, threads=1)
        self.assertEqual([item["status"] for item in results], ["ok", "ok"])
        self.assertEqual(len(saved), 2)

    def test_search_success_emits_progress_immediately(self):
        """第一段搜尋成功也要即時回呼：每搜完一首 done 立即遞增，且早於下載。"""
        events = []

        def search_impl(_dl, entry):
            events.append(("search", entry["clip_id"]))
            return _found(entry)

        def download_impl(_dl, entry, *_args, **_kwargs):
            events.append(("download", entry["clip_id"]))
            return _ok_download()

        def progress_cb(done, total, key, status, reason):
            events.append(("progress", done, total, key, status))

        results, _saved = self._run(
            search_impl, download_impl, search_threads=1, download_threads=1,
            progress_cb=progress_cb)
        self.assertEqual([item["status"] for item in results], ["ok", "ok"])
        search_progress = [e for e in events if e[0] == "progress"
                           and e[4] == "found"]
        self.assertEqual(search_progress, [
            ("progress", 1, 2, "Best_1", "found"),
            ("progress", 2, 2, "New_1", "found"),
        ])
        first_download = next(i for i, e in enumerate(events) if e[0] == "download")
        for event in search_progress:
            self.assertLess(events.index(event), first_download,
                            "搜尋進度必須在下載開始前就回報")
        download_progress = [e for e in events if e[0] == "progress"
                             and e[4] == "ok"]
        self.assertEqual(download_progress, [
            ("progress", 1, 2, "Best_1", "ok"),
            ("progress", 2, 2, "New_1", "ok"),
        ])

    def test_search_progress_increments_on_failure(self):
        def search_impl(_dl, _entry):
            return {"video_info_list": [], "video_info_match": {}}, "沒有結果"

        seen = []

        def progress_cb(done, total, key, status, reason):
            seen.append((done, total, key, status))

        results, _saved = self._run(
            search_impl, _ok_download, search_threads=1, download_threads=1,
            progress_cb=progress_cb)
        self.assertEqual([item["status"] for item in results], ["failed", "failed"])
        self.assertEqual(seen, [
            (1, 2, "Best_1", "failed"),
            (2, 2, "New_1", "failed"),
        ])

    def test_stage_handoff_reports_download_over_all_songs(self):
        """混合情況：搜尋成功後進下載，下載進度仍以全部曲目為 total 並收斂到 total。"""
        index = _entries()
        index[1]["video_info_match"] = {"id": "pre", "title": "pre"}
        stages, progress = [], []

        def progress_cb(done, total, key, status, reason):
            progress.append((done, total, key, status))

        progress_cb.set_stage = lambda stage, done, total: stages.append(
            (stage, done, total))

        results, _saved = self._run(
            lambda _dl, entry: _found(entry), _ok_download,
            index=index, search_threads=1, download_threads=1,
            progress_cb=progress_cb)
        self.assertEqual([item["status"] for item in results], ["ok", "ok"])
        self.assertEqual(stages, [("search", 0, 1), ("download", 0, 2)])
        self.assertEqual(progress, [
            (1, 1, "Best_1", "found"),
            (1, 2, "Best_1", "ok"),
            (2, 2, "New_1", "ok"),
        ])
        self.assertEqual(progress[-1][:2], (2, 2))

    def test_failed_search_counts_as_settled_then_download_finishes_total(self):
        index = _entries()
        index[1]["video_info_match"] = {"id": "pre", "title": "pre"}
        stages, progress = [], []

        def progress_cb(done, total, key, status, reason):
            progress.append((done, total, key, status))

        progress_cb.set_stage = lambda stage, done, total: stages.append(
            (stage, done, total))

        results, _saved = self._run(
            lambda _dl, _entry: ({"video_info_list": [], "video_info_match": {}},
                                 "沒有結果"),
            _ok_download, index=index, search_threads=1, download_threads=1,
            progress_cb=progress_cb)
        self.assertEqual([item["status"] for item in results], ["failed", "ok"])
        self.assertEqual(stages, [("search", 0, 1), ("download", 1, 2)])
        self.assertEqual(progress, [
            (1, 1, "Best_1", "failed"),
            (2, 2, "New_1", "ok"),
        ])

    def test_cached_download_still_reports_progress(self):
        progress = []

        def progress_cb(done, total, key, status, reason):
            progress.append((done, total, key, status, reason))

        results, _saved = self._run(
            lambda _dl, entry: _found(entry), _ok_download,
            songs=_entries()[:1], index=_entries()[:1],
            search_threads=1, download_threads=1,
            progress_cb=progress_cb, cache_hit=True)
        self.assertEqual(results[0]["status"], "skipped")
        self.assertEqual(progress, [
            (1, 1, "Best_1", "found", "已配源"),
            (1, 1, "Best_1", "skipped", "已快取"),
        ])


if __name__ == "__main__":
    unittest.main()
