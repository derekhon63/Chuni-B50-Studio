"""成績板卡片的任務層：把 Step 2（Generate_Pic_Resources）的生成核心抽成不碰界面框架的函式。

為什麼要抽（前端流程改造報告 §3）：
- 新「準備」頁要讓卡片與素材抓取同時跑；界面控件只能留在主執行緒，背景 worker 只能
  呼叫純函式，否則兩條執行緒會一起碰 `st.*`（實測會直接 ScriptRunContext 錯誤）。
- 「中斷續跑」「只重跑失敗項」都需要對單首（或一小批）重畫，不該為了重畫一首繞整頁 UI。
- 判據必須與舊頁逐條一致，否則同一份存檔在兩處看到不同結果：跳過用 `is_artifact_valid`
  （0 字節 PNG 不算已生成）、版本組合變了視同 force、單首失敗不中斷整批。

本模組不呼叫任何 `st.*`；`generate_single_image` 這類底層函式本身依賴界面框架沒關係，
只要不在 worker 裡叫 UI 函式。
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy

from core import save_state as SS
from core.data_utils import _load_optional_json
from core.image_utils import generate_single_image, save_version_selection, version_selection_changed
from core.page_utils import build_song_indexes, lookup_song_fields, record_levels
from core.paths import is_artifact_valid, load_config, resolve_data_path
from core.variables import intl_music_info_path, jp_music_info_path, music_info_path

# 成績板落在 <save>/images/background/<clip_id>.png；下游（剪輯、合成、MCP）都讀這個位置
CARD_SUBDIR = "background"


def card_image_dir(save_paths) -> str:
    """卡片輸出目錄。與舊頁同一條路徑，避免兩邊各拼一次。"""
    return os.path.join(save_paths["image_dir"], CARD_SUBDIR)


def card_image_path(save_paths, clip_id) -> str:
    return os.path.join(card_image_dir(save_paths), f"{clip_id}.png")


def normalize_versions(version_columns):
    """版本組合收斂成「去空、最多 3 個、沒有就 None」，與 generate_single_image 的吃法一致。"""
    return [v for v in (version_columns or []) if v][:3] or None


def _resolve_music_path(path: str) -> str:
    """相對路徑先看原路徑（相容測試與本機同步檔），不存在時退回 DATA_ROOT 下的同路徑。"""
    if path and os.path.isfile(path):
        return path
    resolved = resolve_data_path(path)
    return resolved if resolved and os.path.isfile(resolved) else path


def load_version_indexes():
    """建三服曲庫索引；曲庫缺檔或壞檔時回 None，讓單首退回 `record_levels` 的存檔定數。

    舊頁在這裡是讓例外往上拋（整頁只顯示一條 traceback）；準備頁是批次佇列，寧可少一點
    三服標註也要把能畫的畫完 —— 而且 `record_levels` 本來就是舊頁的缺值回退路徑。
    """
    try:
        return build_song_indexes(
            _load_optional_json(_resolve_music_path(music_info_path)) or [],
            _load_optional_json(_resolve_music_path(jp_music_info_path)) or [],
            _load_optional_json(_resolve_music_path(intl_music_info_path)) or [],
        )
    except Exception as exc:  # noqa: BLE001 - 曲庫壞掉不該擋住整批卡片
        print(f"[CardJobs] 曲庫索引建立失敗，三服定數退回存檔記錄值：{exc}")
        return None


def plan_card_jobs(save_paths, songs, *, version_columns=None, force=False) -> dict:
    """預掃描：這一輪哪些要畫、哪些可以直接沿用。

    Step 2 舊頁在畫之前也先掃一遍（好先 toast「將跳過 N 張」並決定要不要開進度條），
    這裡把那一段抽出來，讓 UI 與任務層用同一份判據，不必各掃一次。
    """
    versions = normalize_versions(version_columns)
    image_dir = card_image_dir(save_paths)
    # 版本組合變了就忽略舊底圖：否則切完版本點生成會繼續用舊圖（沿用舊頁判斷）
    force_effective = bool(force) or version_selection_changed(save_paths["image_dir"], versions)
    to_generate, existing = [], []
    for index, song in enumerate(songs or []):
        key = SS.song_key(song, index)
        clip_id = song.get("clip_id")
        if clip_id and not force_effective and is_artifact_valid(
                os.path.join(image_dir, f"{clip_id}.png")):
            existing.append(key)
        else:
            to_generate.append((index, song))
    return {
        "image_dir": image_dir,
        "versions": versions,
        "force": force_effective,
        "existing": existing,
        "to_generate": to_generate,
    }


def _render_one(save_paths, song, *, image_dir, versions, indexes, key=None) -> dict:
    """畫單首。任何例外都收成 failed 回傳：一首壞掉不該讓整批（或整個背景執行緒）停住。"""
    clip_id = song.get("clip_id")
    key = key or clip_id or ""
    try:
        # clip_id 同時是檔名與 manifest 的鍵；缺了它連落盤位置都定不出來，直接算這首失敗
        if not clip_id:
            raise ValueError("曲目缺少 clip_id，無法決定卡片檔名")
        custom_data = load_config(save_paths["custom_style"])
        if versions:
            stored_levels = record_levels(song)
            if isinstance(indexes, dict):
                _, live_levels = lookup_song_fields(
                    song.get("id"),
                    song.get("song_name") or "",
                    song.get("level_index"),
                    indexes,
                )
            else:
                live_levels = {}
            version_levels = {
                version: live_levels.get(version) or stored_levels.get(version)
                for version in versions
            }
            generate_single_image(
                song,
                custom_data,
                image_dir,
                version_columns=versions,
                version_levels=version_levels,
            )
        else:
            generate_single_image(song, custom_data, image_dir)
        return {"key": key, "status": "ok", "reason": ""}
    except Exception as exc:  # noqa: BLE001 - 逐首失敗要記下來，不能讓整批中斷
        # 只用訊息本體（不帶型別名）：舊頁的失敗清單就是「clip_id: 訊息」，兩邊要能對得上
        reason = str(exc) or type(exc).__name__
        print(f"在生成图片 {clip_id or song.get('song_name')} 失败: {reason}")
        return {"key": key, "status": "failed", "reason": reason}


def _emit(progress_cb, done, total, result):
    """回報進度。回呼本身出錯（例如 UI 已斷線）不該把生成結果一起帶走。"""
    if progress_cb is None:
        return
    try:
        progress_cb(done, total, result.get("key", ""), result.get("status", ""),
                    result.get("reason", ""))
    except Exception as exc:  # noqa: BLE001
        print(f"[CardJobs] progress_cb 失敗：{exc}")


def run_card_jobs(save_paths, songs, *, version_columns=None, force=False,
                  threads=8, progress_cb=None) -> list[dict]:
    """批量生成成績板卡片；回傳與 `songs` 同序的逐首結果。

    progress_cb(done, total, key, status, reason)：每首「定案」就回呼一次（含跳過與失敗），
    done/total 是**全部曲目**的計數（不是只算要畫的），呼叫端可以直接顯示 N/50；純快取命中的
    skipped 在生成開始前就回呼完，Step 2 舊頁的進度條只取 ok/failed 那幾次，行為不變。

    回傳：[{"key","status": "ok"/"skipped"/"failed","reason"}]，順序與 `songs` 一致。
    """
    songs = list(songs or [])
    if not songs:
        return []
    image_dir = card_image_dir(save_paths)
    os.makedirs(image_dir, exist_ok=True)

    plan = plan_card_jobs(save_paths, songs, version_columns=version_columns, force=force)
    versions = plan["versions"]
    indexes = load_version_indexes() if (versions and plan["to_generate"]) else None
    total = len(songs)
    results: list[dict | None] = [None] * total
    done = 0

    # 先回報確定沿用的（與舊頁「開畫前就知道跳過幾張」一致），再開始畫
    hit_keys = set(plan["existing"])
    for index, song in enumerate(songs):
        key = SS.song_key(song, index)
        if key in hit_keys:
            result = {"key": key, "status": "skipped", "reason": "已存在且非空，跳過重畫"}
            results[index] = result
            done += 1
            _emit(progress_cb, done, total, result)

    def work(item):
        index, song = item
        return index, _render_one(
            save_paths,
            deepcopy(song),
            image_dir=image_dir,
            versions=versions,
            indexes=indexes,
            key=SS.song_key(song, index),
        )

    pending = list(plan["to_generate"])
    try:
        workers = max(1, int(threads or 1))
    except (TypeError, ValueError):
        workers = 1

    if workers <= 1:
        for item in pending:
            index, result = work(item)
            results[index] = result
            done += 1
            _emit(progress_cb, done, total, result)
    else:
        with ThreadPoolExecutor(max_workers=min(workers, len(pending) or 1)) as executor:
            futures = [executor.submit(work, item) for item in pending]
            for future in as_completed(futures):
                index, result = future.result()
                results[index] = result
                done += 1
                _emit(progress_cb, done, total, result)

    final = [item or {"key": "", "status": "failed", "reason": "未回報結果"} for item in results]
    if versions and pending and all(r.get("status") != "failed" for r in final):
        save_version_selection(save_paths["image_dir"], versions)
    return final


def generate_one(save_paths, song, *, version_columns=None, version_indexes=None,
                 force=False) -> dict:
    """單首（測試、「只重跑失敗項」用）：已存在且非空就回 skipped，force=True 則無條件重畫。

    版本組合和上次記錄不同時視同 force —— 與批量路徑共用 plan_card_jobs 的同一個判斷，
    所以「切了版本後只重跑一首」也會拿到新版面，不會沿用舊圖。
    """
    plan = plan_card_jobs(save_paths, [song], version_columns=version_columns, force=force)
    key = SS.song_key(song)
    if not plan["to_generate"]:
        return {"key": key, "status": "skipped", "reason": "已存在且非空，跳過重畫"}
    versions = plan["versions"]
    indexes = version_indexes if isinstance(version_indexes, dict) else (
        load_version_indexes() if versions else None)
    return _render_one(
        save_paths,
        song,
        image_dir=plan["image_dir"],
        versions=versions,
        indexes=indexes,
        key=key,
    )
