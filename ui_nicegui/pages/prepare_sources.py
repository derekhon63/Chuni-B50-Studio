"""② 準備頁的逐首來源確認：篩選、清單、檢視器、換源。

從 `prepare.py` 抽出來，維持單檔 ≤400 行。清單讀 `core.settings_ops.list_videos` 與
`core.save_state`，換源走 `core.settings_ops` / `core.clip_edit_ops`。
"""
from __future__ import annotations

from nicegui import ui

from core import card_jobs, clip_edit_ops, save_state, settings_ops
from ui_nicegui import status, widgets

FILTERS = ("全部", "缺卡片", "缺影片", "無來源", "已就緒")
# 清單欄位窄，狀態只留短標籤（完整說明仍在 core 的 cache_status_label，必要時再展開）。
CACHE_LABELS = {
    "cached": "已快取（一致）",
    "stale": "舊快取",
    "missing": "尚未下載",
    "local_ok": "本機檔就緒",
    "local_missing": "本機檔缺",
    "none": "未指定來源",
}



# ---------------------------------------------------------------- 逐首來源
async def sources_block(session, state: dict, body) -> None:
    @ui.refreshable
    async def sources() -> None:
            paths = session.paths()
            if not paths:
                return
            if not state["rows"]:
                loaded = await widgets.run_task(session, "讀逐首狀態", _load_rows,
                                               dict(paths))
                if not widgets.ui_alive():
                    return
                if not loaded["ok"]:
                    ui.label(f"讀取失敗：{loaded['error']}").classes("text-xs wb-err")
                    return
                state["rows"] = loaded["result"]["rows"]
                state["songs"] = loaded["result"]["songs"]
            rows = _filtered(state)
            total = len(state["rows"])
            with ui.row().classes("items-center gap-2 flex-wrap"):
                for name in FILTERS:
                    widgets.chip(f"{name} {_count(state, name)}", state["filter"] == name,
                                 _filter_picker(state, name, sources))
                search = ui.input("搜曲名／clip_id", value=state["query"]).props(
                    "dense outlined clearable").classes("w-56")
                search.on_value_change(_query_changed(state, search, sources))
                ui.label(f"顯示 {len(rows)}／{total}").classes("text-xs wb-muted")
                ui.button("重設", on_click=_reset(state, sources),
                          color=None).props("dense flat")
            with ui.row().classes("w-full gap-3 items-start"):
                with ui.column().classes("flex-1 gap-0 max-h-[420px] overflow-auto"):
                    if not rows:
                        widgets.empty("沒有符合條件的曲目", "換一個篩選或清掉搜尋")
                    for row in rows:
                        _clip_row(state, row, sources)
                with ui.column().classes("w-[380px] gap-2"):
                    await _inspector(session, state, sources)

    with widgets.card():
        _sources_header(session, state, sources)
        await sources()


def _sources_header(session, state: dict, refresher) -> None:
    with ui.row().classes("w-full items-center gap-2"):
        ui.label("③ 逐首來源確認").classes("text-sm font-bold")
        if state.get("clip_id"):
            ui.label(f"選中 {state['clip_id']}").classes("text-[11px] wb-ok")
        ui.space()
        ui.button("重新讀取", on_click=_reload_rows(session, state, refresher),
                  color=None).props("dense flat no-caps")


def _load_rows(paths: dict) -> dict:
    rows = settings_ops.list_videos(paths)
    songs = {str(song.get("clip_id") or ""): song
             for song in (save_state.load_songs(paths) or [])}
    sources = save_state.read_sources(paths)
    cards = {}
    for index, song in enumerate(save_state.load_songs(paths) or []):
        key = save_state.song_key(song, index)
        cards[str(song.get("clip_id") or "")] = save_state.card_status(
            song, paths, sources, key)
    for row in rows:
        card = cards.get(str(row.get("clip_id") or ""), {})
        row["card_ok"] = card.get("status") == "ok"
        row["card_path"] = str(card.get("path") or "")
        row["candidates"] = [
            {"id": item.get("id") or item.get("aid") or "",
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
        if state["filter"] == "缺卡片":
            return not row.get("card_ok")
        if state["filter"] == "缺影片":
            return cached != "cached"
        if state["filter"] == "無來源":
            return not row.get("current_url")
        if state["filter"] == "已就緒":
            return bool(row.get("card_ok")) and cached == "cached"
        return True

    return [row for row in state["rows"] if keep(row)]


def _count(state: dict, name: str) -> int:
    saved = state["filter"]
    state["filter"] = name
    try:
        return len(_filtered(state))
    finally:
        state["filter"] = saved


def _filter_picker(state: dict, name: str, refresher) -> None:
    async def on_filter() -> None:
        state["filter"] = name
        await refresher.refresh()
    return on_filter


def _query_changed(state: dict, search, refresher):
    async def on_query(_event) -> None:
        state["query"] = search.value or ""
        await refresher.refresh()
    return on_query


def _reset(state: dict, refresher) -> None:
    async def on_reset() -> None:
        state["filter"] = "全部"
        state["query"] = ""
        state["clip_id"] = ""
        await refresher.refresh()
    return on_reset


def _reload_rows(session, state: dict, refresher) -> None:
    async def on_reload() -> None:
        state["rows"] = []
        await refresher.refresh()
    return on_reload


def _clip_row(state: dict, row: dict, refresher) -> None:
    async def on_pick() -> None:
        state["clip_id"] = row["clip_id"]
        await refresher.refresh()

    active = row["clip_id"] == state["clip_id"]
    with ui.row().classes("w-full items-center gap-2 py-1 px-1 cursor-pointer" +
                          (" wb-row-on" if active else "")).on("click", on_pick):
        ui.label(str(row.get("clip_id") or "")).classes("text-[11px] wb-muted w-16")
        ui.label(str(row.get("song_name") or "")).classes("text-sm flex-1 truncate")
        ui.label(str(row.get("level_label") or "")).classes("text-[11px] wb-muted w-20")
        ui.label("卡片 " + ("✓" if row.get("card_ok") else "缺")).classes(
            "text-[11px] w-14 " + ("wb-ok" if row.get("card_ok") else "wb-warn"))
        ui.label(_cache_text(row)).classes(
            "text-[11px] w-36 truncate " +
            ("wb-ok" if row.get("cache_status") == "cached" else "wb-muted"))


def _cache_text(row: dict) -> str:
    """快取狀態 → 短標籤；未知狀態沿用 core 給的標籤（不吞訊息）。"""
    status = str(row.get("cache_status") or "")
    return CACHE_LABELS.get(status, str(row.get("cache_status_label") or "—"))


async def _inspector(session, state: dict, refresher) -> None:
    row = next((r for r in state["rows"] if r["clip_id"] == state["clip_id"]), None)
    if row is None:
        ui.label("點擊任一首查看來源").classes("text-xs wb-muted")
        return
    with widgets.card(padding="px-3 py-2"):
        ui.label(f"{row.get('song_name') or ''}（{row.get('level_label') or ''}）").classes(
            "text-sm font-bold")
        image = session.media_url(row.get("card_path") or "")
        if image:
            ui.image(image).classes("w-full rounded")
        else:
            ui.label("卡片底圖還沒生成").classes("text-[11px] wb-warn")
        ui.label("目前來源：" + (row.get("current_label") or "尚未配源")).classes(
            "text-[11px] wb-muted")
        if row.get("current_url"):
            ui.link(row["current_url"], row["current_url"]).classes("text-[11px]").props(
                "target=_blank")

        if row.get("candidates"):
            options = {item["id"]: item["label"] for item in row["candidates"]}
            pick = ui.select(options, label="候選影片").classes("w-full").props("dense")

            async def on_candidate() -> None:
                info = next((item for item in (row.get("video_info_list") or [])
                             if str(item.get("id") or item.get("aid")) == str(pick.value)), None)
                if info is None:
                    ui.notify("先選一個候選", type="warning")
                    return
                await _apply_source(session, state, row, "套用候選", settings_ops.set_video_source,
                                    info, refresher)

            ui.button("套用此候選", on_click=on_candidate).props("dense").classes("w-full")

        url_input = ui.input("貼 YouTube／Bilibili 連結（由 core 下載）").classes("w-full")

        async def on_url() -> None:
            link = (url_input.value or "").strip()
            if not link:
                ui.notify("先貼連結", type="warning")
                return
            await _apply_source(session, state, row, "下載並換源",
                                lambda paths, clip_id, value: clip_edit_ops.set_video_url(
                                    paths, "main", clip_id, value), link, refresher)

        path_input = ui.input("或指定本機影片完整路徑").classes("w-full")

        async def on_path() -> None:
            value = (path_input.value or "").strip()
            if not value:
                ui.notify("先填路徑", type="warning")
                return
            await _apply_source(session, state, row, "換成本機檔",
                                lambda paths, clip_id, value: clip_edit_ops.set_video_file(
                                    paths, "main", clip_id, value), value, refresher)

        async def on_regen() -> None:
            song = state["songs"].get(row["clip_id"])
            if song is None:
                ui.notify("找不到這首的曲目資料", type="warning")
                return
            paths = session.paths()
            result = await widgets.run_task(session, "重畫卡片",
                                           card_jobs.generate_one, dict(paths), song)
            if result["ok"]:
                state["rows"] = []
                if widgets.notify_safe("卡片已重畫", type="positive"):
                    await refresher.refresh()

        with ui.row().classes("gap-2"):
            ui.button("下載並換源", on_click=on_url).props("dense")
            ui.button("指定本機檔", on_click=on_path).props("dense flat")
            ui.button("重畫這張卡片", on_click=on_regen).props("dense flat")


async def _apply_source(session, state: dict, row: dict, label: str, fn, value,
                        refresher) -> None:
    paths = session.paths()
    if not paths:
        ui.notify("尚未選擇存檔", type="warning")
        return
    result = await widgets.run_task(session, label, fn, dict(paths), "main",
                                    row["clip_id"], value)
    if not result["ok"]:
        return
    alive = widgets.notify_safe(f"{label}完成", type="positive")
    state["rows"] = []
    status.forget(session)
    if not alive:
        return
    await refresher.refresh()


__all__ = ["sources_block"]
