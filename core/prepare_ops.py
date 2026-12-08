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
from typing import Callable, Optional

from core import card_jobs, data_utils, fetch_settings, prepare_jobs, save_state
from core.contracts import CoreError, NotReady
from core.paths import read_global_config

KINDS = ("cards", "videos")
ProgressCb = Callable[[str, int, int, str, str, str], None]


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


def _make_progress(save_paths: dict, kind: str, on_progress: Optional[ProgressCb]):
    """包一層：先把進度寫進 manifest，再（可選）交給 cli 印字。"""

    def cb(done: int, total: int, key: str, status: str, reason: str = "") -> None:
        save_state.update_run(save_paths, done=done, total=total, message=f"{key}: {status}")
        if on_progress is not None:
            try:
                on_progress(kind, done, total, key, status, reason)
            except Exception as exc:  # noqa: BLE001 - 回呼壞掉不能影響產出
                print(f"[prepare_ops] on_progress 失敗：{exc}")

    return cb


def _count(results: list) -> dict:
    counts = {"ok": 0, "skipped": 0, "failed": 0}
    for result in results or []:
        status = str((result or {}).get("status") or "failed")
        counts[status] = counts.get(status, 0) + 1
    return counts


def _failed(results: list, limit: int = 10) -> list:
    return [r for r in (results or []) if str(r.get("status")) == "failed"][:limit]


def plan(save_paths: dict, *, force: bool = False, limit: Optional[int] = None) -> dict:
    """只讀：回逐首待辦與目前階段（給 cli `prepare plan` 與 UI 清單用）。"""
    songs = load_songs(save_paths)
    targets = _targets(songs, limit)
    cards = card_jobs.plan_card_jobs(save_paths, targets, force=force)
    state = save_state.derive(save_paths)
    counts = state.get("counts") or {}
    return {
        "total": len(songs),
        "targets": len(targets),
        "limit": limit,
        "stage": state.get("stage"),
        "stage_label": state.get("stage_label"),
        "details": list(state.get("details") or []),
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
    }


def run_cards(save_paths: dict, *, force: bool = False, limit: Optional[int] = None,
              on_progress: Optional[ProgressCb] = None) -> dict:
    """生成成績板卡片；中斷後重跑只補缺的（`card_jobs` 自己判快取）。"""
    songs = load_songs(save_paths)
    targets = _targets(songs, limit)
    save_state.begin_run(save_paths, "cards", total=len(targets))
    try:
        results = card_jobs.run_card_jobs(
            save_paths, targets, force=force,
            progress_cb=_make_progress(save_paths, "cards", on_progress),
        )
    except Exception as exc:  # noqa: BLE001 - 先把 run 收尾再往上丟，免得 manifest 卡在 running
        save_state.end_run(save_paths, summary={"kind": "cards", "error": str(exc)})
        raise
    counts = _count(results)
    summary = {"kind": "cards", "total": len(targets), **counts}
    save_state.end_run(save_paths, summary=summary)
    save_state.refresh_manifest(save_paths, write=True)
    return {"kind": "cards", "total": len(targets), "counts": counts,
            "failed": _failed(results)}


def run_videos(save_paths: dict, *, limit: Optional[int] = None,
               on_progress: Optional[ProgressCb] = None,
               downloader=None, settings: Optional[dict] = None) -> dict:
    """逐首補素材。`downloader`／`settings` 可注入（測試與 UI 共用同一個下載器實例）。"""
    songs = load_songs(save_paths)
    targets = _targets(songs, limit)
    if settings is None:
        settings = fetch_settings.settings_from_config(read_global_config())
    if downloader is None:
        downloader = fetch_settings.init_downloader(settings)  # 未知下載器回 None，逐首記 failed
    save_state.begin_run(save_paths, "videos", total=len(targets))
    try:
        results = prepare_jobs.run_video_jobs(
            save_paths, targets, dl_instance=downloader, settings=settings,
            progress_cb=_make_progress(save_paths, "videos", on_progress),
        )
    except Exception as exc:  # noqa: BLE001
        save_state.end_run(save_paths, summary={"kind": "videos", "error": str(exc)})
        raise
    counts = _count(results)
    summary = {"kind": "videos", "total": len(targets), **counts}
    save_state.end_run(save_paths, summary=summary)
    save_state.refresh_manifest(save_paths, write=True)
    return {"kind": "videos", "total": len(targets), "counts": counts,
            "failed": _failed(results)}


def prepare_all(save_paths: dict, *, force: bool = False, limit: Optional[int] = None,
                on_progress: Optional[ProgressCb] = None) -> dict:
    """先卡片再素材（順序同舊頁：卡片是素材下載的判斷依據）。"""
    cards = run_cards(save_paths, force=force, limit=limit, on_progress=on_progress)
    videos = run_videos(save_paths, limit=limit, on_progress=on_progress)
    return {"cards": cards, "videos": videos}


__all__ = ["KINDS", "load_songs", "plan", "run_cards", "run_videos", "prepare_all"]
