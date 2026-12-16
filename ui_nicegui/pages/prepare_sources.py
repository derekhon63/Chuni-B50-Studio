"""② 準備頁的逐首來源確認：篩選、清單、檢視器、換源。

從 `prepare.py` 抽出來，維持單檔 ≤400 行。清單讀 `core.settings_ops.list_videos` 與
`core.save_state`，換源走 `core.settings_ops` / `core.clip_edit_ops`。
"""
from __future__ import annotations

from nicegui import ui

from core import card_jobs, clip_edit_ops, prepare_ops, save_state, settings_ops
from ui_nicegui import i18n, status, widgets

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



# ---------------------------------------------------------------- 逐首來源
async def sources_block(session, state: dict, body) -> None:
    @ui.refreshable
    async def list_panel() -> None:
        """只重繪清單與檢視器；篩選列與搜尋框留在外層，打字時焦點不流失。"""
        if not widgets.ui_alive():
            return
        if not session.paths():
            return
        lang = session.language
        if not state.get("rows_loaded") and not await _ensure_rows(session, state):
            if widgets.ui_alive():
                ui.label(i18n.t("prepare.sources.load_failed", lang,
                                error=state.get("load_error") or "")).classes("text-xs wb-err")
            return
        refresh_counts = state.get("refresh_counts")
        if callable(refresh_counts):
            refresh_counts()
        rows = _filtered(state)
        with ui.row().classes("w-full gap-3 items-start"):
            with ui.column().classes("flex-1 gap-0 max-h-[420px] overflow-auto"):
                if not rows:
                    widgets.empty(i18n.t("prepare.sources.no_match", lang),
                                  i18n.t("prepare.sources.no_match_hint", lang))
                for row in rows:
                    _clip_row(state, row, list_panel, lang)
            with ui.column().classes("w-[380px] gap-2"):
                await _inspector(session, state, list_panel)

    with widgets.card():
        _sources_header(session, state, list_panel)
        if not session.paths():
            return
        if not await _ensure_rows(session, state):
            if widgets.ui_alive():
                ui.label(i18n.t("prepare.sources.load_failed", session.language,
                                error=state.get("load_error") or "")).classes("text-xs wb-err")
            return
        if not widgets.ui_alive():
            return
        _filter_bar(session, state, list_panel)
        await list_panel()


async def _ensure_rows(session, state: dict) -> bool:
    if state.get("rows_loaded"):
        return True
    paths = session.paths()
    if not paths:
        return False
    state["load_error"] = ""
    loaded = await widgets.run_task(
        session, i18n.t("prepare.sources.load_task", session.language), _load_rows,
        dict(paths))
    if not widgets.ui_alive():
        return False
    if not loaded["ok"]:
        state["load_error"] = str(loaded.get("error") or "")
        return False
    state["rows"] = loaded["result"]["rows"]
    state["songs"] = loaded["result"]["songs"]
    state["rows_loaded"] = True
    return True


def _filter_bar(session, state: dict, refresher) -> None:
    lang = session.language
    buttons: dict = {}
    showing = {"label": None}

    def update_counts() -> None:
        for name, button in buttons.items():
            text = i18n.t(FILTER_LABELS[name], lang)
            button.set_text(f"{text} {_count(state, name)}")
        if showing["label"] is not None:
            showing["label"].set_text(i18n.t(
                "prepare.sources.showing", lang, rows=len(_filtered(state)),
                total=len(state["rows"])))

    state["refresh_counts"] = update_counts
    with ui.row().classes("items-center gap-2 flex-wrap"):
        for name in FILTERS:
            text = i18n.t(FILTER_LABELS[name], lang)
            button = widgets.chip(
                f"{text} {_count(state, name)}", state["filter"] == name,
                _filter_picker(state, name, refresher, update_counts))
            buttons[name] = button
        search = ui.input(i18n.t("prepare.sources.search", lang),
                          value=state["query"]).props(
            "dense outlined clearable").classes("w-56")
        timer_box: dict = {}
        search.on_value_change(_query_changed(state, search, refresher,
                                              update_counts, timer_box))
        showing["label"] = ui.label(i18n.t(
            "prepare.sources.showing", lang, rows=len(_filtered(state)),
            total=len(state["rows"]))).classes("text-xs wb-muted")
        ui.button(i18n.t("prepare.sources.reset", lang),
                  on_click=_reset(state, search, refresher, update_counts),
                  color=None).props("dense flat")


def _sources_header(session, state: dict, refresher) -> None:
    lang = session.language
    with ui.row().classes("w-full items-center gap-2"):
        ui.label(i18n.t("prepare.sources.title", lang)).classes("text-sm font-bold")
        if state.get("clip_id"):
            ui.label(i18n.t("prepare.sources.selected", lang,
                            clip_id=state["clip_id"])).classes("text-[11px] wb-ok")
        ui.space()
        ui.button(i18n.t("prepare.sources.reload", lang),
                  on_click=_reload_rows(session, state, refresher),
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


def _filter_picker(state: dict, name: str, refresher, on_changed) -> None:
    async def on_filter() -> None:
        state["filter"] = name
        on_changed()
        await refresher.refresh()
    return on_filter


def _query_changed(state: dict, search, refresher, on_changed, timer_box: dict):
    def on_query(_event) -> None:
        state["query"] = search.value or ""
        seq = int(timer_box.get("seq") or 0) + 1
        timer_box["seq"] = seq

        async def on_debounce() -> None:
            if seq != timer_box.get("seq"):
                return
            if not widgets.ui_alive():
                return
            on_changed()
            await refresher.refresh()

        ui.timer(0.3, on_debounce, once=True)
    return on_query


def _reset(state: dict, search, refresher, on_changed) -> None:
    async def on_reset() -> None:
        state["filter"] = "all"
        state["query"] = ""
        state["clip_id"] = ""
        if search.value:
            search.set_value("")
        on_changed()
        await refresher.refresh()
    return on_reset


def _reload_rows(session, state: dict, refresher) -> None:
    async def on_reload() -> None:
        state["rows_loaded"] = False
        state["rows"] = []
        await refresher.refresh()
    return on_reload


def _clip_row(state: dict, row: dict, refresher, lang: str) -> None:
    async def on_pick() -> None:
        state["clip_id"] = row["clip_id"]
        await refresher.refresh()

    active = row["clip_id"] == state["clip_id"]
    card_label = i18n.t("prepare.sources.card_ok" if row.get("card_ok")
                        else "prepare.sources.card_missing", lang)
    with ui.row().classes("w-full items-center gap-2 py-1 px-1 cursor-pointer" +
                          (" wb-row-on" if active else "")).on("click", on_pick):
        ui.label(str(row.get("clip_id") or "")).classes("text-[11px] wb-muted w-20")
        ui.label(str(row.get("song_name") or "")).classes("text-sm flex-1 truncate")
        ui.label(str(row.get("level_label") or "")).classes("text-[11px] wb-muted w-20")
        ui.label(card_label).classes(
            "text-[11px] w-14 " + ("wb-ok" if row.get("card_ok") else "wb-warn"))
        ui.label(_cache_text(row, lang)).classes(
            "text-[11px] w-36 truncate " +
            ("wb-ok" if row.get("cache_status") in ("cached", "cached_other", "local_ok")
             else "wb-muted"))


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


async def _inspector(session, state: dict, refresher) -> None:
    lang = session.language
    row = next((r for r in state["rows"] if r["clip_id"] == state["clip_id"]), None)
    if row is None:
        ui.label(i18n.t("prepare.sources.pick_hint", lang)).classes("text-xs wb-muted")
        return
    with widgets.card(padding="px-3 py-2"):
        ui.label(f"{row.get('song_name') or ''}（{row.get('level_label') or ''}）").classes(
            "text-sm font-bold")
        image = session.media_url(row.get("card_path") or "")
        if image:
            ui.image(image).classes("w-full max-h-[180px] object-contain rounded")
        else:
            ui.label(i18n.t("prepare.sources.no_card_image", lang)).classes(
                "text-[11px] wb-warn")
        current = row.get("current_label") or i18n.t("prepare.sources.no_source", lang)
        ui.label(i18n.t("prepare.sources.current_source", lang, source=current)).classes(
            "text-[11px] wb-muted")
        if row.get("current_url"):
            ui.link(row["current_url"], row["current_url"]).classes("text-[11px]").props(
                "target=_blank")

        candidates = list(row.get("candidates") or [])
        mode_state = {"mode": "candidates" if candidates else "url"}
        mode_labels = {
            "candidates": i18n.t("prepare.sources.mode_candidate", lang),
            "url": i18n.t("prepare.sources.mode_url", lang),
        }

        @ui.refreshable
        def replace_body() -> None:
            if mode_state["mode"] == "candidates":
                if not candidates:
                    ui.label(i18n.t("prepare.sources.no_candidates_hint", lang)).classes(
                        "text-xs wb-muted")
                    return
                options = {item["id"]: item["label"] for item in candidates}
                url_by_id = {item["id"]: item["url"] for item in candidates}
                pick = ui.select(options, value=candidates[0]["id"],
                                 label=i18n.t("prepare.sources.candidates", lang)
                                 ).classes("w-full").props("dense outlined")

                @ui.refreshable
                def preview_link() -> None:
                    href = url_by_id.get(str(pick.value or "")) or ""
                    if href:
                        ui.link(i18n.t("prepare.sources.preview_candidate", lang),
                                href).classes("text-xs").props("target=_blank")

                pick.on_value_change(lambda _e: preview_link.refresh())
                preview_link()

                async def on_candidate() -> None:
                    info = next((item for item in (row.get("video_info_list") or [])
                                 if str(item.get("id") or item.get("aid")) == str(pick.value)),
                                None)
                    if info is None:
                        ui.notify(i18n.t("prepare.sources.need_candidate", lang),
                                  type="warning")
                        return
                    await _apply_source(session, state, row,
                                        "prepare.sources.apply_candidate_task",
                                        _set_video_source, info, refresher)

                ui.button(i18n.t("prepare.sources.apply_candidate", lang),
                          on_click=on_candidate).props(
                    "dense unelevated color=primary no-caps").classes("w-full")
                return

            url_input = ui.input(i18n.t("prepare.sources.url_label", lang)
                                 ).props("dense outlined").classes("w-full")

            async def on_url() -> None:
                link = (url_input.value or "").strip()
                if not link:
                    ui.notify(i18n.t("prepare.sources.need_url", lang), type="warning")
                    return
                await _apply_source(session, state, row, "prepare.sources.download_task",
                                    _set_video_url, link, refresher)

            ui.button(i18n.t("prepare.sources.download", lang), on_click=on_url).props(
                "dense unelevated color=primary no-caps").classes("w-full")

        def on_mode_change(event) -> None:
            mode_state["mode"] = str(event.value or "candidates")
            replace_body.refresh()

        ui.toggle(mode_labels, value=mode_state["mode"],
                  on_change=on_mode_change).props("dense unelevated no-caps").classes(
            "wb-toggle")
        replace_body()

        with ui.expansion(i18n.t("prepare.sources.more_actions", lang)
                          ).props("dense").classes("w-full text-xs"):
            path_input = ui.input(i18n.t("prepare.sources.path_label", lang)
                                  ).props("dense outlined").classes("w-full")

            async def on_path() -> None:
                value = (path_input.value or "").strip()
                if not value:
                    ui.notify(i18n.t("prepare.sources.need_path", lang), type="warning")
                    return
                await _apply_source(session, state, row, "prepare.sources.local_task",
                                    _set_video_file, value, refresher)

            async def on_regen() -> None:
                song = state["songs"].get(row["clip_id"])
                if song is None:
                    ui.notify(i18n.t("prepare.sources.no_song", lang), type="warning")
                    return
                paths = session.paths()
                versions = prepare_ops.resolve_versions(dict(paths))
                result = await widgets.run_task(
                    session,
                    i18n.t("prepare.sources.regen_task", lang),
                    card_jobs.generate_one, dict(paths), song,
                    version_columns=versions, force=True,
                )
                if result["ok"]:
                    state["rows_loaded"] = False
                    state["rows"] = []
                    if widgets.notify_safe(i18n.t("prepare.sources.card_regenerated", lang),
                                           type="positive"):
                        await refresher.refresh()

            with ui.row().classes("gap-2 mt-1"):
                ui.button(i18n.t("prepare.sources.local", lang), on_click=on_path).props(
                    "dense flat no-caps")
                ui.button(i18n.t("prepare.sources.regen", lang), on_click=on_regen).props(
                    "dense flat no-caps")


def _set_video_source(paths, clip_id, value):
    return settings_ops.set_video_source(paths, clip_id, value)


def _set_video_url(paths, clip_id, value):
    return clip_edit_ops.set_video_url(paths, "main", clip_id, value)


def _set_video_file(paths, clip_id, value):
    return clip_edit_ops.set_video_file(paths, "main", clip_id, value)


async def _apply_source(session, state: dict, row: dict, label_key: str, fn, value,
                        refresher) -> None:
    lang = session.language
    paths = session.paths()
    if not paths:
        ui.notify(i18n.t("common.no_save", lang), type="warning")
        return
    label = i18n.t(label_key, lang)
    result = await widgets.run_task(session, label, fn, dict(paths), row["clip_id"], value)
    if not result["ok"]:
        return
    alive = widgets.notify_safe(i18n.t("prepare.sources.done", lang, label=label),
                                type="positive")
    state["rows_loaded"] = False
    state["rows"] = []
    status.forget(session)
    if not alive:
        return
    await refresher.refresh()


__all__ = ["sources_block"]
