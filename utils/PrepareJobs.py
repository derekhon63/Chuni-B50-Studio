"""影片素材任務層：搜尋、下載、每首落盤，供「準備」頁的批次佇列直接呼叫（不碰 Streamlit）。

舊流程把「搜尋全部缺配源」與「下載全部有配源」拆成兩個按鈕、兩段各自複製的批次迴圈
（3_Confirm_Videos.st_search_all_videos / st_download_video）。準備頁要「一鍵產出」按一首歌
的實際狀態自動決定搜尋或下載，所以抽成一條逐首管線：

    沒有 video_info_match → 搜尋（仍沒有就記 failed）→ 有配源 → 下載；已快取就跳過

約束：
- 每首完成就 `save_config` 回寫抓片索引，中斷後再進來只補沒完成的（續跑）。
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

from utils import SaveState as SS
from utils.DataUtils import (
    download_one_video,
    is_video_cached,
    load_video_cache_index,
    merge_b50_data,
    search_one_video,
    video_clip_name,
)
from utils.PathUtils import DOWNLOADS_DIR, load_config, read_global_config, save_config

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


def _process_song(entry, *, dl_instance, settings, downloads_dir, cache_index):
    """單首管線（可能在執行緒裡跑）。只讀 entry，不在這裡改索引——索引改寫留給呼叫端，
    否則並行時另一條執行緒正好在 save_config，會把「改到一半的 dict」dump 出去。
    """
    key = _entry_key(entry)
    clip_name = video_clip_name(entry)
    wait_window = settings.get("search_wait_time")
    patch = None

    # 已有配源且檔案與目前選定來源一致 → 直接沿用，連網路都不用發
    if entry.get("video_info_match") and is_video_cached(entry, downloads_dir, cache_index):
        return {"key": key, "status": "skipped", "reason": "已快取"}, patch

    effective = entry
    if not entry.get("video_info_match"):
        try:
            searched, output_info = search_one_video(dl_instance, dict(entry))
        except Exception as exc:  # noqa: BLE001 - 單首失敗不中斷整批
            _polite_wait(wait_window)
            return {"key": key, "status": "failed", "reason": f"搜尋異常: {exc}"}, patch
        _polite_wait(wait_window)
        patch = {
            "video_info_list": list(searched.get("video_info_list") or []),
            "video_info_match": dict(searched.get("video_info_match") or {}),
        }
        if not patch["video_info_match"]:
            reason = f"無搜尋結果：{output_info}" if output_info else "無搜尋結果"
            return {"key": key, "status": "failed", "reason": reason}, patch
        # 搜到的配源還沒寫回索引，下載要用「剛搜到」的這份（entry 本身是舊的）
        effective = dict(entry)
        effective.update(patch)

    # 有配源就下載；同一輸出檔只讓一條執行緒碰
    with _clip_lock(clip_name):
        # 等鎖的期間別人也許已經下好了（重複 clip 或重跑），進鎖後重驗一次
        if is_video_cached(effective, downloads_dir, cache_index):
            return {"key": key, "status": "skipped", "reason": "已快取"}, patch
        try:
            result = download_one_video(
                dl_instance,
                effective,
                downloads_dir,
                bool(settings.get("download_high_res", False)),
                cache_index=cache_index,
            )
        except Exception as exc:  # noqa: BLE001 - 下載器內部擋不住時也要逐首記下來
            result = {"status": "error", "info": f"下載異常: {exc}"}
        _polite_wait(wait_window)
    status, reason = _status_of(result)
    return {"key": key, "status": status, "reason": reason}, patch


def run_video_jobs(save_paths, songs, *, dl_instance, settings,
                   downloads_dir=None, threads=4, progress_cb=None) -> list[dict]:
    """逐首補齊素材；回傳與 `songs` 同序的 [{"key","status","reason"}]。

    songs：要處理的曲目（通常是全部曲目，內部會按抓片索引取實際的 video_info_match）。
    每首完成即把抓片索引寫回 `save_paths['config_yt'|'config_bi']`，所以中斷後重跑
    只會補沒完成的那幾首（已快取/已配源的直接跳過）。
    progress_cb(done, total, key, status, reason)：每首定案回呼一次，done/total 為全部曲目。
    """
    config_file = ensure_download_config(save_paths)
    index = load_config(config_file)
    if not isinstance(index, list):
        index = []
    downloads_dir = downloads_dir or DOWNLOADS_DIR
    os.makedirs(downloads_dir, exist_ok=True)
    cache_index = load_video_cache_index()

    songs = list(songs if songs is not None else index)
    total = len(songs)
    if not total:
        return []

    # 曲目（成績資料）與索引（含 video_info_match）是兩份檔案：一律以索引的條目為工作對象，
    # 索引缺這首時才用成績資料補一條進去（ensure_download_config 正常已補齊）
    position_by_key = {_entry_key(entry, i): i for i, entry in enumerate(index)}
    jobs = []
    for index_hint, song in enumerate(songs):
        key = _entry_key(song, index_hint)
        pos = position_by_key.get(key)
        if pos is None:
            pos = len(index)
            index.append(dict(song))
            position_by_key[key] = pos
        jobs.append((pos, key))

    if dl_instance is None:
        # 沒有可用下載器時不要讓整批卡在半路：逐首記 failed，頁面據此顯示原因
        results = [(key, {"key": key, "status": "failed",
                          "reason": "下載器未初始化（請到設定頁確認抓取設定）"})
                   for _, key in jobs]
        for done, (key, result) in enumerate(results, start=1):
            _emit(progress_cb, done, total, result)
        return [result for _, result in results]

    work_results: list[dict | None] = [None] * total
    done = 0
    workers = max(1, int(threads or 1))
    workers = min(workers, total)

    def apply(job_index, result, patch):
        """把單首結果寫回：索引更新 + 落盤（同一把鎖，避免半截 JSON）。"""
        nonlocal done
        pos, key = jobs[job_index]
        with _INDEX_LOCK:
            if patch:
                index[pos].update(patch)
            # 每首完成即落盤：中斷後重進頁面，已完成的曲目不會再搜一次／下一次
            save_config(config_file, index)
        work_results[job_index] = result
        done += 1
        _emit(progress_cb, done, total, result)

    if workers <= 1:
        for job_index, (pos, key) in enumerate(jobs):
            result, patch = _process_song(
                index[pos], dl_instance=dl_instance, settings=settings,
                downloads_dir=downloads_dir, cache_index=cache_index)
            apply(job_index, result, patch)
    else:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_to_job = {
                executor.submit(
                    _process_song,
                    index[pos],
                    dl_instance=dl_instance,
                    settings=settings,
                    downloads_dir=downloads_dir,
                    cache_index=cache_index,
                ): job_index
                for job_index, (pos, _key) in enumerate(jobs)
            }
            for future in as_completed(future_to_job):
                job_index = future_to_job[future]
                try:
                    result, patch = future.result()
                except Exception as exc:  # noqa: BLE001 - 極端情況下 restructure 成逐首失敗
                    result, patch = (
                        {"key": jobs[job_index][1], "status": "failed",
                         "reason": f"處理異常: {exc}"}, None)
                apply(job_index, result, patch)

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
