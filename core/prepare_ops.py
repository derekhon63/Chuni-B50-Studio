"""② 準備：卡片／素材的編排層（cli 與 UI 共用；不碰 UI、不寫 session）。

做的事就是舊「② 準備」頁的業務部分：
1. 讀存檔的曲目資料（`b30_config.json`）。
2. 卡片：`core.card_jobs.run_card_jobs`（成績板 PNG）。
3. 素材：`core.prepare_jobs.run_video_jobs`（逐首補下載，抓片索引寫回存檔）。
4. 進度一律寫 `save_manifest.json` 的 `run` 欄位（`begin_run`／`update_run`／`end_run`），
   UI 只讀檔；`on_progress` 只是給 cli 印日誌的可選回呼，不是唯一來源。

失敗語義：前置資料不足 → `NotReady`（顯示提示）；真的跑不起來 → `CoreError`。
"""
from __future__ import annotations

import os
from typing import Callable, Optional, Sequence

from core import card_jobs, data_utils, fetch_settings, prepare_jobs, save_state
from core.contracts import CoreError, NotReady
from core.paths import DOWNLOADS_DIR, is_artifact_valid, read_global_config, resolve_data_path, save_config

KINDS = ("cards", "videos")
# 「這一首要重跑」的狀態（`save_state.derive` 的逐首 status，以及 manifest 逐首記錄的
# card/video 值）。刻意不含 `ok`／`skipped`／`no_source`：
# ok 已完成、skipped 是快取命中、no_source 是「還沒指定來源」——重跑抓片也救不回來，
# 把它算成失敗只會讓「只重跑失敗項」永遠有事做。
FAILED_STATUSES = ("failed", "unconfirmed", "missing", "stale")
ProgressCb = Callable[[str, int, int, str, str, str], None]
_STAGE_LABELS = {"search": "搜尋配源", "download": "下載影片"}


def _status_field(kind: str) -> str:
    """manifest 的逐首記錄用單數鍵（`card`／`video`），derive 的逐首 map 用複數鍵。"""
    if kind not in KINDS:
        raise CoreError("invalid_kind", f"kind 必須是 {'／'.join(KINDS)} 之一（收到 {kind!r}）")
    return "card" if kind == "cards" else "video"


def failed_keys(save_paths: dict, kind: str) -> list:
    """這份存檔裡「kind 這一類沒做完」的 clip_id 清單（唯讀，不寫任何檔案）。

    `kind ∈ {"cards", "videos"}`，非法值一律 `CoreError`（不靜默回空清單——空清單的意思是
    「都做完了」，跟「你傳錯參數」是兩件完全不同的事）。

    判據兩路合併，缺一不可：
    - `save_state.derive()` 的逐首 `status`：以磁碟事實為準（缺檔＝missing、比來源舊＝stale），
      這是「現在到底有沒有可用產物」的唯一真源；
    - `save_manifest.json` 逐首記錄的 `card`／`video`：上次跑完逐首回報的 `failed`／
      `unconfirmed`。這類狀態 derive 看不出來（失敗的卡片畫不出 PNG，derive 只會說 missing），
      但失敗原因留著才有意義，所以也要納入。
    """
    field = _status_field(kind)
    state = save_state.derive(save_paths)
    statuses = state.get(kind) or {}
    recorded = (state.get("manifest") or {}).get("songs") or {}
    failed = []
    for key, item in statuses.items():
        status = str((item or {}).get("status") or "")
        logged = str((recorded.get(str(key)) or {}).get(field) or "")
        if status in FAILED_STATUSES or logged in FAILED_STATUSES:
            failed.append(str(key))
    return failed


def load_songs(save_paths: dict) -> list:
    """讀存檔的曲目資料；缺檔／空清單都是 NotReady（不是錯誤）。"""
    data_file = str((save_paths or {}).get("data_file") or "")
    if not data_file or not os.path.isfile(data_file):
        raise NotReady("這份存檔還沒有曲目資料", hint="先完成 ① 存檔（生成成績配置）")
    try:
        songs = data_utils.load_config_with_types(data_file)
    except CoreError as exc:
        raise CoreError("songs_unreadable", f"曲目資料讀不出來：{exc.message}") from exc
    songs = list(songs or [])
    if not songs:
        raise NotReady("這份存檔的曲目清單是空的", hint="回 ① 存檔重新生成成績配置")
    return songs


def _targets(songs: list, limit: Optional[int]) -> list:
    if limit is None:
        return songs
    if limit < 1:
        raise CoreError("invalid_limit", f"--limit 必須 >= 1（收到 {limit}）")
    return songs[:limit]


def _targets_for(songs: list, keys) -> tuple:
    """按 keys 挑曲目：回 `(命中的曲目, 沒對上任何曲目的 key)`。

    比對口徑與 `save_state.song_key` 完全一致（有 `clip_id` 就認 `clip_id`，否則
    `{id}-{level_index}`）——`failed_keys` 給的就是這個鍵，兩邊不能各用一套。
    曲目順序一律照存檔順序，keys 的順序不影響產出順序。
    """
    index = {}
    for position, song in enumerate(songs or []):
        index.setdefault(save_state.song_key(song, position), song)
    if isinstance(keys, str):
        keys = [keys]
    wanted, seen = [], set()
    for key in keys or []:
        text = str(key or "").strip()
        if text and text not in seen:
            seen.add(text)
            wanted.append(text)
    # 命中項一律按存檔順序輸出：卡片／抓片的下載節奏與 cli 既有的「照 B50 名次跑」一致，
    # 不會因為 UI 勾選的順序而變。
    hits = [index[key] for key in index if key in seen]
    unmatched = [key for key in wanted if key not in index]
    return hits, unmatched


def _empty_summary(kind: str, keys, unmatched: list) -> dict:
    """`keys=[]`／`keys` 一個都對不上時的回傳：`total=0`，絕不退回跑全量。"""
    return {
        "kind": kind, "total": 0,
        "counts": {"ok": 0, "skipped": 0, "failed": 0},
        "failed": [], "keys": [str(k) for k in (keys or [])],
        "unmatched": list(unmatched or []),
        "reason": "keys_empty" if not list(keys or []) else "keys_unmatched",
    }


def _select_targets(songs: list, *, kind: str, keys, limit: Optional[int]) -> tuple:
    """回 `(targets, empty_summary)`。`keys is None` 時第二項一律是 None（舊行為不變）。"""
    if keys is None:
        return _targets(songs, limit), None
    if isinstance(keys, str):      # 單一字串不是字元序列，別把 "Best_1" 拆成 6 個 key
        keys = [keys]
    matched, unmatched = _targets_for(songs, keys)
    # limit 在 keys 之後才裁切：`--limit 3 --keys ...` 的意思是「前 3 首命中的」，
    # 而不是「前 3 首裡剛好命中的」——後者會讓 --limit 把要修的曲目整批切掉。
    targets = _targets(matched, limit)
    return targets, (None if targets else _empty_summary(kind, keys, unmatched))


def _make_progress(save_paths: dict, kind: str, on_progress: Optional[ProgressCb]):
    """包一層：先把進度寫進 manifest，再（可選）交給 cli 印字。"""
    state = {"stage": "", "stage_label": ""}

    def cb(done: int, total: int, key: str, status: str, reason: str = "") -> None:
        prefix = f"{state['stage_label']}｜" if state["stage_label"] else ""
        save_state.update_run(save_paths, done=done, total=total,
                              message=f"{prefix}{key}: {status}")
        if on_progress is not None:
            try:
                on_progress(kind, done, total, key, status, reason)
            except Exception as exc:  # noqa: BLE001 - 回呼壞掉不能影響產出
                print(f"[prepare_ops] on_progress 失敗：{exc}")

    def set_stage(stage: str, done: int, total: int) -> None:
        """階段切換（由 prepare_jobs 的可選 set_stage 介面呼叫）：更新 manifest 顯示。"""
        stage = str(stage or "")
        label = _STAGE_LABELS.get(stage, "")
        state["stage"], state["stage_label"] = stage, label
        save_state.update_run(save_paths, stage=stage, stage_label=label,
                              done=int(done), total=int(total), message=label)

    cb.set_stage = set_stage
    return cb


def _count(results: list) -> dict:
    counts = {"ok": 0, "skipped": 0, "failed": 0}
    for result in results or []:
        status = str((result or {}).get("status") or "failed")
        counts[status] = counts.get(status, 0) + 1
    return counts


def _failed(results: list, limit: int = 10) -> list:
    return [r for r in (results or []) if str(r.get("status")) == "failed"][:limit]


def _record_results(save_paths: dict, results: list, kind: str) -> None:
    """把逐首結果（含失敗原因）寫進 save_manifest.json，成功／略過時清掉舊原因。"""
    mapped = {}
    for item in results or []:
        key = str((item or {}).get("key") or "").strip()
        if not key:
            continue
        status = str((item or {}).get("status") or "failed")
        reason = str((item or {}).get("reason") or "").strip() if status == "failed" else ""
        mapped[key] = {"status": status, "reason": reason}
    if mapped:
        save_state.record_song_results(save_paths, mapped, kind)


def _summarize_failed_reasons(state: dict, limit: int = 3) -> list[dict]:
    """彙整目前尚未完成且留有失敗原因的曲目，回 [{reason, count}, ...]（按次數降序）。"""
    recorded = (state.get("manifest") or {}).get("songs") or {}
    videos = state.get("videos") or {}
    cards = state.get("cards") or {}
    counts: dict[str, int] = {}
    for key, entry in recorded.items():
        if not isinstance(entry, dict):
            continue
        v_reason = str(entry.get("video_reason") or "").strip()
        if v_reason and (videos.get(key) or {}).get("status") != "ok":
            counts[v_reason] = counts.get(v_reason, 0) + 1
        c_reason = str(entry.get("card_reason") or "").strip()
        if c_reason and (cards.get(key) or {}).get("status") != "ok":
            counts[c_reason] = counts.get(c_reason, 0) + 1
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return [{"reason": reason, "count": count} for reason, count in ranked[:limit]]


def resolve_versions(save_paths: dict):
    """只回傳存檔已明確儲存的三服版本組合；未設定時回 None，交由底圖走預設 CN＋JP 動態雙欄。"""
    versions = save_state.current_versions(save_paths)
    return versions or None


def plan(save_paths: dict, *, force: bool = False, limit: Optional[int] = None) -> dict:
    """只讀：回逐首待辦與目前階段（給 cli `prepare plan` 與 UI 清單用）。"""
    songs = load_songs(save_paths)
    targets = _targets(songs, limit)
    versions = resolve_versions(save_paths)
    cards = card_jobs.plan_card_jobs(
        save_paths, targets, force=force,
        **({"version_columns": versions} if versions else {}),
    )
    state = save_state.derive(save_paths)
    counts = state.get("counts") or {}
    return {
        "total": len(songs),
        "targets": len(targets),
        "limit": limit,
        "stage": state.get("stage"),
        "stage_label": state.get("stage_label"),
        "details": list(state.get("details") or []),
        "detail_items": list(state.get("detail_items") or []),
        "cards": {
            "to_generate": len(cards.get("to_generate") or []),
            "existing": len(cards.get("existing") or []),
            "versions": list(cards.get("versions") or []),
        },
        "videos": {
            "ok": counts.get("videos_ok", 0),
            "missing": counts.get("videos_missing", 0),
            "no_source": counts.get("no_source", 0),
        },
        "failed_reasons": _summarize_failed_reasons(state),
    }


def _other_card_songs(save_paths: dict, existing_keys: set[str]) -> list:
    """從 video_configs.json 撈出主軌上的自訂小卡（Other_*），一併納入卡片重畫。"""
    vc_path = str((save_paths or {}).get("video_config") or "")
    if not vc_path or not os.path.isfile(vc_path):
        return []
    try:
        vc = data_utils.load_config(vc_path)
    except Exception:
        return []
    extras = []
    for item in (vc.get("main") if isinstance(vc, dict) else []) or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("clip_id") or "").strip()
        if not cid or cid in existing_keys:
            continue
        if not (cid.lower().startswith("other") or item.get("is_other_card")):
            continue
        if not item.get("song_name") or item.get("level_index") is None:
            continue
        extras.append(item)
        existing_keys.add(cid)
    return extras


def _other_video_songs(save_paths: dict, existing_keys: set[str]) -> list:
    """從主軌撈出尚未就緒的自訂小卡（Other_*），一併納入影片搜尋與下載。"""
    extras = []
    for item in _other_card_songs(save_paths, existing_keys):
        video = str(item.get("video") or "").strip()
        if video and is_artifact_valid(resolve_data_path(video)):
            continue
        extras.append(item)
    return extras


def _backfill_other_video_paths(save_paths: dict) -> None:
    """下載完成後，若主軌 Other_* 的 video 欄位為空但對應 mp4 已落盤，順手回填。"""
    vc_path = str((save_paths or {}).get("video_config") or "")
    if not vc_path or not os.path.isfile(vc_path):
        return
    try:
        vc = data_utils.load_config(vc_path)
    except Exception:
        return
    if not isinstance(vc, dict):
        return
    changed = False
    for item in vc.get("main") or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("clip_id") or "").strip()
        if not (cid.lower().startswith("other") or item.get("is_other_card")):
            continue
        if str(item.get("video") or "").strip():
            continue
        if not item.get("song_name") or item.get("level_index") is None:
            continue
        clip_name = data_utils.video_clip_name(item)
        rel = os.path.join(DOWNLOADS_DIR, f"{clip_name}.mp4")
        if is_artifact_valid(resolve_data_path(rel)):
            item["video"] = rel
            changed = True
    if changed:
        save_config(vc_path, vc)


def run_cards(save_paths: dict, *, force: bool = False, limit: Optional[int] = None,
              keys: Optional[Sequence[str]] = None,
              on_progress: Optional[ProgressCb] = None) -> dict:
    """生成成績板卡片；中斷後重跑只補缺的（`card_jobs` 自己判快取）。

    `keys`：只跑這幾首（`save_state.song_key` 口徑＝`clip_id`／`id-level_index`）。
    - `None`（預設）：全部曲目（含時間軸上的自訂小卡 Other_*，仍受 `limit` 裁切）。
    - `[]` 或全部對不上：直接回 `total=0` 的空摘要，**不會**退回跑全量。
    """
    songs = list(load_songs(save_paths))
    existing_keys = {save_state.song_key(s, i) for i, s in enumerate(songs)}
    other_songs = _other_card_songs(save_paths, existing_keys)
    all_songs = songs + other_songs if limit is None else songs
    targets, empty = _select_targets(all_songs, kind="cards", keys=keys, limit=limit)
    if empty is not None:
        return empty
    save_state.begin_run(save_paths, "cards", total=len(targets))
    versions = resolve_versions(save_paths)
    try:
        results = card_jobs.run_card_jobs(
            save_paths, targets, force=force,
            progress_cb=_make_progress(save_paths, "cards", on_progress),
            **({"version_columns": versions} if versions else {}),
        )
    except Exception as exc:  # noqa: BLE001 - 先把 run 收尾再往上丟，免得 manifest 卡在 running
        save_state.end_run(save_paths, summary={"kind": "cards", "error": str(exc)})
        raise
    counts = _count(results)
    _record_results(save_paths, results, "card")
    summary = {"kind": "cards", "total": len(targets), **counts}
    save_state.end_run(save_paths, summary=summary)
    try:
        # 卡片 PNG 落盤後回填已存在的剪輯配置；回填失敗不能把已完成的卡片說成失敗
        from core import danger_ops

        danger_ops.backfill_main_image_paths(save_paths)
    except Exception as exc:  # noqa: BLE001 - 回填只是收尾，例外只留警告
        print(f"[prepare_ops] 卡片完成後回填 main_image 失敗：{exc}")
    save_state.refresh_manifest(save_paths, write=True)
    return {"kind": "cards", "total": len(targets), "counts": counts,
            "failed": _failed(results)}


def run_videos(save_paths: dict, *, limit: Optional[int] = None,
               keys: Optional[Sequence[str]] = None,
               on_progress: Optional[ProgressCb] = None,
               downloader=None, settings: Optional[dict] = None,
               search_only: bool = False) -> dict:
    """逐首補素材。`downloader`／`settings` 可注入（測試與 UI 共用同一個下載器實例）。

    `keys` 語義同 `run_cards`：`None`＝全部（舊行為不變）；`[]`／全部對不上＝空摘要，
    連下載器都不初始化（不為 0 首要處理的曲目去探測下載器）。
    `search_only=True` 只搜尋候選並寫回抓片索引，不下載影片。
    """
    songs = list(load_songs(save_paths))
    existing_keys = {save_state.song_key(s, i) for i, s in enumerate(songs)}
    other_songs = _other_video_songs(save_paths, existing_keys)
    all_songs = songs + other_songs if limit is None else songs
    targets, empty = _select_targets(all_songs, kind="videos", keys=keys, limit=limit)
    if empty is not None:
        return empty
    if settings is None:
        settings = fetch_settings.settings_from_config(read_global_config())
    if downloader is None:
        downloader = fetch_settings.init_downloader(settings)  # 未知下載器回 None，逐首記 failed
    save_state.begin_run(save_paths, "videos", total=len(targets))
    extra_kwargs = {"search_only": True} if search_only else {}
    try:
        results = prepare_jobs.run_video_jobs(
            save_paths, targets, dl_instance=downloader, settings=settings,
            search_threads=settings.get("search_concurrency"),
            download_threads=settings.get("download_concurrency"),
            progress_cb=_make_progress(save_paths, "videos", on_progress),
            **extra_kwargs,
        )
    except Exception as exc:  # noqa: BLE001
        save_state.end_run(save_paths, summary={"kind": "videos", "error": str(exc)})
        raise
    counts = _count(results)
    _record_results(save_paths, results, "video")
    summary = {"kind": "videos", "total": len(targets), **counts}
    save_state.end_run(save_paths, summary=summary)
    if not search_only:
        try:
            _backfill_other_video_paths(save_paths)
        except Exception as exc:  # noqa: BLE001 - 回填只是收尾，例外只留警告
            print(f"[prepare_ops] 影片完成後回填 Other_* video 失敗：{exc}")
    save_state.refresh_manifest(save_paths, write=True)
    return {"kind": "videos", "total": len(targets), "counts": counts,
            "failed": _failed(results)}


def run_search(save_paths: dict, *, limit: Optional[int] = None,
               keys: Optional[Sequence[str]] = None,
               on_progress: Optional[ProgressCb] = None,
               downloader=None, settings: Optional[dict] = None) -> dict:
    """只搜尋配源候選並落盤，不自動下載影片，供使用者先挑選或貼連結後再統一下載。"""
    return run_videos(
        save_paths, limit=limit, keys=keys, on_progress=on_progress,
        downloader=downloader, settings=settings, search_only=True,
    )


def prepare_all(save_paths: dict, *, force: bool = False, limit: Optional[int] = None,
                on_progress: Optional[ProgressCb] = None) -> dict:
    """先卡片再素材（順序同舊頁：卡片是素材下載的判斷依據）。"""
    cards = run_cards(save_paths, force=force, limit=limit, on_progress=on_progress)
    videos = run_videos(save_paths, limit=limit, on_progress=on_progress)
    return {"cards": cards, "videos": videos}


__all__ = ["KINDS", "FAILED_STATUSES", "failed_keys", "load_songs", "plan", "run_cards",
           "run_search", "run_videos", "prepare_all"]
