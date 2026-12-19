"""準備頁逐首來源的資料層：篩選常數、清單載入、篩選與顯示文字。

只做資料整形（經 `core.settings_ops` / `core.save_state`），不建 UI 元件；
清單與檢視器的繪製分別在 `prepare_sources_list` / `prepare_sources_inspector`。
"""
from __future__ import annotations

from core import save_state, settings_ops
from ui_nicegui import i18n

FILTERS = ("all", "missing_card", "missing_video", "no_source", "ready")
FILTER_LABELS = {
    "all": "prepare.sources.filter.all",
    "missing_card": "prepare.sources.filter.missing_card",
    "missing_video": "prepare.sources.filter.missing_video",
    "no_source": "prepare.sources.filter.no_source",
    "ready": "prepare.sources.filter.ready",
}
# 清單欄位窄，狀態只留短標籤（完整說明仍在 core 的 cache_status_label，必要時再展開）。
CACHE_LABELS = {
    "cached": "prepare.sources.cache.cached",
    "cached_other": "prepare.sources.cache.cached_other",
    "stale": "prepare.sources.cache.stale",
    "missing": "prepare.sources.cache.missing",
    "local_ok": "prepare.sources.cache.local_ok",
    "local_missing": "prepare.sources.cache.local_missing",
    "none": "prepare.sources.cache.none",
}


def _load_rows(paths: dict) -> dict:
    rows = settings_ops.list_videos(paths)
    songs = {str(song.get("clip_id") or ""): song
             for song in (save_state.load_songs(paths) or [])}
    sources = save_state.read_sources(paths)
    manifest_songs = (save_state.load_manifest(paths) or {}).get("songs") or {}
    cards = {}
    for index, song in enumerate(save_state.load_songs(paths) or []):
        key = save_state.song_key(song, index)
        cards[str(song.get("clip_id") or "")] = save_state.card_status(
            song, paths, sources, key)
    for row in rows:
        cid = str(row.get("clip_id") or "")
        logged = manifest_songs.get(cid) or {}
        row["video_reason"] = str(logged.get("video_reason") or "").strip()
        row["card_reason"] = str(logged.get("card_reason") or "").strip()
        if row.get("from_timeline"):
            row["card_ok"] = bool(row.get("card_ok"))
            row["card_path"] = str(row.get("card_path") or "")
        else:
            card = cards.get(str(row.get("clip_id") or ""), {})
            row["card_ok"] = card.get("status") == "ok"
            row["card_path"] = str(card.get("path") or "")
        row["candidates"] = [
            {"id": str(item.get("id") or item.get("aid") or ""),
             "url": _candidate_url(item),
             "label": f"{item.get('id') or item.get('aid')}｜{str(item.get('title') or '')[:48]}"}
            for item in (row.get("video_info_list") or [])[:8]]
        row["current_label"] = str((row.get("video_info_match") or {}).get("title") or "")
        row["current_url"] = str((row.get("video_info_match") or {}).get("url") or "")
    return {"rows": rows, "songs": songs}


def _filtered(state: dict) -> list:
    query = (state["query"] or "").strip().lower()

    def keep(row: dict) -> bool:
        name = f"{row.get('song_name') or ''} {row.get('clip_id') or ''}".lower()
        if query and query not in name:
            return False
        cached = str(row.get("cache_status") or "")
        has_video = cached in ("cached", "cached_other", "local_ok")
        if state["filter"] == "missing_card":
            return not row.get("card_ok")
        if state["filter"] == "missing_video":
            return not has_video
        if state["filter"] == "no_source":
            return not row.get("current_url") and cached != "cached_other"
        if state["filter"] == "ready":
            return bool(row.get("card_ok")) and has_video
        return True

    return [row for row in state["rows"] if keep(row)]


def _count(state: dict, name: str) -> int:
    saved = state["filter"]
    state["filter"] = name
    try:
        return len(_filtered(state))
    finally:
        state["filter"] = saved


def _cache_text(row: dict, lang: str) -> str:
    """快取狀態 → 短標籤；未知狀態沿用 core 給的標籤（不吞訊息）。"""
    key = CACHE_LABELS.get(str(row.get("cache_status") or ""))
    if key:
        return i18n.t(key, lang)
    return str(row.get("cache_status_label") or "—")


def _candidate_url(item: dict) -> str:
    """組出候選影片的外連預覽網址，方便套用前直接點開確認是否為譜面預覽。"""
    url = str((item or {}).get("url") or "").strip()
    if url:
        return url
    vid = str((item or {}).get("id") or (item or {}).get("aid") or "").strip()
    if not vid:
        return ""
    if vid.upper().startswith("BV"):
        return f"https://www.bilibili.com/video/{vid}"
    source = str((item or {}).get("source") or "").lower()
    if source == "bilibili" or (item or {}).get("aid"):
        return f"https://www.bilibili.com/video/av{vid}"
    return f"https://www.youtube.com/watch?v={vid}"
