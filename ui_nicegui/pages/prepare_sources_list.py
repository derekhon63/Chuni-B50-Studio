"""準備頁逐首來源的清單 UI：表頭、篩選列、搜尋 debounce、列與重載。

清單資料與篩選規則在 `prepare_sources_data`；選中後的檢視器與換源動作在
`prepare_sources_inspector`。
"""
from __future__ import annotations

from nicegui import ui

from ui_nicegui import i18n, widgets
from ui_nicegui.pages import prepare_sources_data as data


async def _ensure_rows(session, state: dict) -> bool:
    if state.get("rows_loaded"):
        return True
    paths = session.paths()
    if not paths:
        return False
    state["load_error"] = ""
    loaded = await widgets.run_task(
        session, i18n.t("prepare.sources.load_task", session.language), data._load_rows,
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
            text = i18n.t(data.FILTER_LABELS[name], lang)
            button.set_text(f"{text} {data._count(state, name)}")
        if showing["label"] is not None:
            showing["label"].set_text(i18n.t(
                "prepare.sources.showing", lang, rows=len(data._filtered(state)),
                total=len(state["rows"])))

    state["refresh_counts"] = update_counts
    with ui.row().classes("items-center gap-2 flex-wrap"):
        for name in data.FILTERS:
            text = i18n.t(data.FILTER_LABELS[name], lang)
            button = widgets.chip(
                f"{text} {data._count(state, name)}", state["filter"] == name,
                _filter_picker(state, name, refresher, update_counts))
            buttons[name] = button
        search = ui.input(i18n.t("prepare.sources.search", lang),
                          value=state["query"]).props(
            "dense outlined clearable").classes("w-56")
        timer_box: dict = {}
        search.on_value_change(_query_changed(state, search, refresher,
                                              update_counts, timer_box))
        showing["label"] = ui.label(i18n.t(
            "prepare.sources.showing", lang, rows=len(data._filtered(state)),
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
        has_video = row.get("cache_status") in ("cached", "cached_other", "local_ok")
        video_reason = "" if has_video else str(row.get("video_reason") or "")
        status_cls = ("wb-ok" if has_video else ("wb-err" if video_reason else "wb-muted"))
        status_label = ui.label(data._cache_text(row, lang)).classes(
            f"text-[11px] w-36 truncate {status_cls}")
        if video_reason:
            status_label.tooltip(video_reason)
