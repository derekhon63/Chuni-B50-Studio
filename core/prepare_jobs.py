"""影片素材任務層：搜尋、下載、每首落盤，供「準備」頁的批次佇列直接呼叫（不碰界面框架）。

舊流程把「搜尋全部缺配源」與「下載全部有配源」拆成兩個按鈕、兩段各自複製的批次迴圈
（3_Confirm_Videos.st_search_all_videos / st_download_video）。準備頁要「一鍵產出」按一首歌
的實際狀態自動決定搜尋或下載，所以抽成一條逐首管線：

    沒有 video_info_match → 搜尋（仍沒有就記 failed）→ 有配源 → 下載；已快取就跳過

約束：
- 每首完成就 `save_config` 回寫抓片索引，中斷後再進來只補沒完成的（續跑）。
- 兩段並行：搜尋（受平台限流，`search_threads`）先全部跑完並落盤，下載
  （`download_threads`）再開跑；兩段分開才不會讓下載被搜尋的退避拖住。
- 並行時索引只有一份，讀改寫都走同一把鎖；同一個輸出名（clip_file）再上一把鎖，
  避免兩條執行緒同時對同一個 mp4 動手（舊下載頁也是按輸出名去重）。
- 搜尋有平台限流，沿用 `settings['search_wait_time']` 的退避，失敗也退避（風控期越敲越糟）。
"""
from __future__ import annotations

import os
import random
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from core import save_state as SS
from core.data_utils import (
    download_one_video,
    is_video_cached,
    load_video_cache_index,
    merge_b50_data,
    search_one_video,
    video_clip_name,
)
from core.paths import DOWNLOADS_DIR, load_config, read_global_config, resolve_data_path, save_config
from core.video_cache import is_artifact_valid

# 下載器名稱 → 抓片索引檔在 save_paths 裡的鍵（與 3_Confirm_Videos 的 if/elif 同一口徑）
DOWNLOADER_CONFIG_KEYS = {"youtube": "config_yt", "yt-dlp": "config_yt", "bilibili": "config_bi"}

_INDEX_LOCK = threading.Lock()
_CLIP_LOCKS_GUARD = threading.Lock()
_CLIP_LOCKS: dict[str, threading.Lock] = {}


def downloader_name() -> str:
    """global_config.yaml 目前選的抓取來源（小寫）。"""
    config = read_global_config() or {}
    return str(config.get("DOWNLOADER") or "").strip().lower()


def ensure_download_config(save_paths) -> str:
    """確保這份存檔有對應平台的抓片索引，並用最新成績補齊（回傳索引檔路徑）。

    與 3_Confirm_Videos 現行行為一致：不存在就從 b30_config.json 複製，再用 merge_b50_data
    併入舊索引（保留已配好的 video_info_match）；只有真的變了才寫盤，避免每輪 rerun 都
    原子替換一次全量 JSON（會跟後台曲庫執行緒搶 os.replace）。
    """
    kind = downloader_name()
    key = DOWNLOADER_CONFIG_KEYS.get(kind)
    if key is None:
        raise ValueError(f"不支持的下载器【{kind or '未设置'}】，请在设置页选择 bilibili 或 youtube。")
    data_file = save_paths["data_file"]
    if not os.path.exists(data_file):
        raise FileNotFoundError("未找到 Best50 数据文件，请检查存档的数据完整性！")

    config_file = save_paths[key]
    if not os.path.exists(config_file):
        os.makedirs(os.path.dirname(config_file) or ".", exist_ok=True)
        shutil.copy(data_file, config_file)
        print(f"[PrepareJobs] 已生成 {kind} 的抓片索引：{config_file}")

    old_index = load_config(config_file)
    merged, update_count = merge_b50_data(load_config(data_file), old_index)
    # 不能只看 update_count：merge_b50_data 在長短不一致時回 0 卻做的是整份替換
    if update_count > 0 or len(merged) != len(old_index):
        save_config(config_file, merged)
    return config_file


def _polite_wait(wait_window):
    """向平台發過請求就隔一段再發下一次；純快取命中沒發請求就不用等。"""
    try:
        low = int((wait_window or [0, 0])[0])
    except (TypeError, ValueError, IndexError):
        low = 0
    if low > 0:
        high = int((wait_window or [low, low])[1]) if len(wait_window or []) > 1 else low
        time.sleep(random.randint(low, max(low, high)))


def _clip_lock(clip_file):
    """同一個輸出檔（曲ID-難度.mp4）只允許一條執行緒下載。"""
    with _CLIP_LOCKS_GUARD:
        return _CLIP_LOCKS.setdefault(clip_file, threading.Lock())


def _entry_key(entry, index=None):
    return SS.song_key(entry, index)


def _status_of(result):
    """download_one_video 的 status → 任務層狀態。"""
    if result.get("status") == "success":
        return "ok", ""
    if result.get("status") == "skip":
        return "skipped", result.get("info", "")
    return "failed", result.get("info", "下載失敗")


def _search_song(entry, *, dl_instance, settings):
    """搜尋單首（可能在執行緒裡跑）；回 `(定案結果 or None, 索引 patch)`。

    回 `None` 代表「已配到源，交給下載階段」；回 dict 代表這首在搜尋階段就定案
    （例外、無結果）——下載階段不會再碰它。patch 由呼叫端在鎖內寫回索引。
    """
    key = _entry_key(entry)
    wait_window = settings.get("search_wait_time")
    try:
        searched, output_info = search_one_video(dl_instance, dict(entry))
    except Exception as exc:  # noqa: BLE001 - 單首失敗不中斷整批
        _polite_wait(wait_window)
        return {"key": key, "status": "failed", "reason": f"搜尋異常: {exc}"}, None
    _polite_wait(wait_window)
    patch = {
        "video_info_list": list(searched.get("video_info_list") or []),
        "video_info_match": dict(searched.get("video_info_match") or {}),
    }
    if not patch["video_info_match"]:
        reason = f"無搜尋結果：{output_info}" if output_info else "無搜尋結果"
        return {"key": key, "status": "failed", "reason": reason}, patch
    return None, patch


def _download_song(entry, *, dl_instance, settings, downloads_dir, cache_index):
    """下載單首（可能在執行緒裡跑）；回 `{"key", "status", "reason"}`。"""
    key = _entry_key(entry)
    clip_name = video_clip_name(entry)
    wait_window = settings.get("search_wait_time")
    # 同一輸出檔只讓一條執行緒碰
    with _clip_lock(clip_name):
        # 等鎖的期間別人也許已經下好了（重複 clip 或重跑），進鎖後重驗一次
        if is_video_cached(entry, downloads_dir, cache_index):
            return {"key": key, "status": "skipped", "reason": "已快取"}
        if not entry.get("video_info_match") and is_artifact_valid(
                os.path.join(downloads_dir, f"{clip_name}.mp4")):
            return {"key": key, "status": "skipped", "reason": "已有其他來源快取"}
        try:
            result = download_one_video(
                dl_instance,
                entry,
                downloads_dir,
                bool(settings.get("download_high_res", False)),
                cache_index=cache_index,
            )
        except Exception as exc:  # noqa: BLE001 - 下載器內部擋不住時也要逐首記下來
            result = {"status": "error", "info": f"下載異常: {exc}"}
        _polite_wait(wait_window)
    status, reason = _status_of(result)
    return {"key": key, "status": status, "reason": reason}


def _run_phase(items, worker, workers):
    """逐項執行 `worker`，完成一項就 yield `(item, outcome)`（generator）。

    `workers <= 1` 走本執行緒；否則用 `ThreadPoolExecutor`，`outcome` 是 worker 的回傳值，
    worker 本身抛例外時 `outcome` 是那個例外（由呼叫端換成逐首 failed）。
    """
    if workers <= 1:
        for item in items:
            try:
                yield item, worker(item)
            except Exception as exc:  # noqa: BLE001
                yield item, exc
        return
    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_item = {executor.submit(worker, item): item for item in items}
        for future in as_completed(future_to_item):
            try:
                yield future_to_item[future], future.result()
            except Exception as exc:  # noqa: BLE001
                yield future_to_item[future], exc


def run_video_jobs(save_paths, songs, *, dl_instance, settings,
                   downloads_dir=None, threads=4, progress_cb=None,
                   search_threads=None, download_threads=None,
                   search_only: bool = False) -> list[dict]:
    """逐首補齊素材；回傳與 `songs` 同序的 [{"key","status","reason"}]。

    兩段式並行（`search_threads`／`download_threads` 未傳時沿用 `threads`，保持相容）：
    1. 先以 `search_threads` 路徑並行搜尋「還沒有配源」的曲目，每首搜完就在索引鎖內
       寫回 `save_paths['config_yt'|'config_bi']`；搜不到／搜尋例外的曲目在此定案。
    2. 再以 `download_threads` 路徑並行下載已配源的曲目；已快取直接沿用。

    兩段刻意分開：搜尋受平台限流（B 站只建議 1 路），下載可以吃滿頻寬（預設 4 路），
    同一條管線跑會讓下載被搜尋的等待拖慢，也讓兩個平台共用同一個併發數。

    progress_cb(done, total, key, status, reason)（維持原簽名）：
    - 搜尋階段：每首搜完立即回呼（找到配源 status="found"／失敗 status="failed"），
      done/total 為搜尋階段進度（待搜尋曲目數）；
    - 下載階段：每首定案回呼一次（ok/skipped/failed），done/total 為全部曲目，
      搜尋階段已定案的失敗數計入已完成，最終 done == total。
    若 progress_cb 另提供 set_stage(stage, done, total)，階段切換時會收到通知
    （可選，純 5 參數回呼完全相容）。
    """
    config_file = ensure_download_config(save_paths)
    index = load_config(config_file)
    if not isinstance(index, list):
        index = []
    downloads_dir = downloads_dir or resolve_data_path(DOWNLOADS_DIR)
    os.makedirs(downloads_dir, exist_ok=True)
    cache_index = load_video_cache_index()

    songs = list(songs if songs is not None else index)
    total = len(songs)
    if not total:
        return []

    # 曲目（成績資料）與索引（含 video_info_match）是兩份檔案：一律以索引的條目為工作對象，
    # 索引缺這首時才用成績資料補一條進去（ensure_download_config 正常已補齊）
    position_by_key = {_entry_key(entry, i): i for i, entry in enumerate(index)}
    ephemeral_positions: set[int] = set()
    jobs = []
    for index_hint, song in enumerate(songs):
        key = _entry_key(song, index_hint)
        pos = position_by_key.get(key)
        if pos is None:
            pos = len(index)
            index.append(dict(song))
            position_by_key[key] = pos
            if song.get("is_other_card") or str(key).lower().startswith("other"):
                ephemeral_positions.add(pos)
        jobs.append((pos, key))

    if dl_instance is None:
        # 沒有可用下載器時不要讓整批卡在半路：逐首記 failed，頁面據此顯示原因
        results = [(key, {"key": key, "status": "failed",
                          "reason": "下載器未初始化（請到設定頁確認抓取設定）"})
                   for _, key in jobs]
        for done, (key, result) in enumerate(results, start=1):
            _emit(progress_cb, done, total, result)
        return [result for _, result in results]

    search_workers = max(1, int(threads if search_threads is None else search_threads or 1))
    download_workers = max(1, int(threads if download_threads is None else download_threads or 1))
    work_results: list[dict | None] = [None] * total

    def apply_patch(job_index, patch):
        """把搜尋到的配源寫回索引並落盤（同一把鎖，避免半截 JSON）。"""
        if not patch:
            return
        pos, _key = jobs[job_index]
        with _INDEX_LOCK:
            index[pos].update(patch)
            if pos in ephemeral_positions:
                return
            # 每首搜完即落盤：中斷後重進頁面，已配源的曲目不會再搜一次
            persisted = ([entry for i, entry in enumerate(index)
                          if i not in ephemeral_positions]
                         if ephemeral_positions else index)
            save_config(config_file, persisted)

    def search_one(job_index):
        pos, _key = jobs[job_index]
        return _search_song(index[pos], dl_instance=dl_instance, settings=settings)

    def download_one(job_index):
        pos, _key = jobs[job_index]
        return _download_song(index[pos], dl_instance=dl_instance, settings=settings,
                              downloads_dir=downloads_dir, cache_index=cache_index)

    def _has_existing_video(entry) -> bool:
        if entry.get("video_info_match"):
            return True
        clip_path = os.path.join(downloads_dir, f"{video_clip_name(entry)}.mp4")
        return is_artifact_valid(clip_path)

    settled = set()
    pending_search = [job_index for job_index in range(total)
                      if not _has_existing_video(index[jobs[job_index][0]])]
    search_total = len(pending_search)
    if search_total:
        _notify_stage(progress_cb, "search", 0, search_total)
    search_done = 0
    for job_index, outcome in _run_phase(
            pending_search, search_one, min(search_workers, total)):
        if isinstance(outcome, Exception):
            result, patch = ({"key": jobs[job_index][1], "status": "failed",
                              "reason": f"搜尋異常: {outcome}"}, None)
        else:
            result, patch = outcome
        apply_patch(job_index, patch)
        search_done += 1
        if result is not None:
            settled.add(job_index)
            work_results[job_index] = result
            event = result
        elif search_only:
            settled.add(job_index)
            ok_item = {"key": jobs[job_index][1], "status": "ok", "reason": "已配源（待確認）"}
            work_results[job_index] = ok_item
            event = ok_item
        else:
            event = {"key": jobs[job_index][1], "status": "found", "reason": "已配源"}
        # 搜尋一完成就回報（找到配源也要動，不能等整段搜完才跳）
        _emit(progress_cb, search_done, search_total, event)

    if search_only:
        for job_index in range(total):
            if work_results[job_index] is None:
                work_results[job_index] = {
                    "key": jobs[job_index][1], "status": "skipped", "reason": "已有配源或快取",
                }
        return [item or {"key": "", "status": "failed", "reason": "未回報結果"}
                for item in work_results]

    pending_download = [job_index for job_index in range(total)
                        if job_index not in settled]
    if pending_download:
        _notify_stage(progress_cb, "download", len(settled), total)
    finalized = len(settled)
    for job_index, outcome in _run_phase(
            pending_download, download_one, min(download_workers, total)):
        if isinstance(outcome, Exception):
            result = {"key": jobs[job_index][1], "status": "failed",
                      "reason": f"下載異常: {outcome}"}
        else:
            result = outcome
        work_results[job_index] = result
        finalized += 1
        _emit(progress_cb, finalized, total, result)

    return [item or {"key": "", "status": "failed", "reason": "未回報結果"}
            for item in work_results]


def _emit(progress_cb, done, total, result):
    """回報進度；回呼出錯（例如頁面已斷線）不影響已完成的落盤。"""
    if progress_cb is None:
        return
    try:
        progress_cb(done, total, result.get("key", ""), result.get("status", ""),
                    result.get("reason", ""))
    except Exception as exc:  # noqa: BLE001
        print(f"[PrepareJobs] progress_cb 失敗：{exc}")


def _notify_stage(progress_cb, stage, done, total):
    """通知階段切換（可選介面：回呼有 set_stage 才呼叫，沒有就略過）。"""
    setter = getattr(progress_cb, "set_stage", None)
    if not callable(setter):
        return
    try:
        setter(stage, done, total)
    except Exception as exc:  # noqa: BLE001
        print(f"[PrepareJobs] progress_cb.set_stage 失敗：{exc}")
