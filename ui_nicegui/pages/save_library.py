"""① 存檔頁的曲庫卡片：狀態、版本表、更新按鈕、資料位置。

從 `save.py` 抽出來，維持單檔 ≤400 行；業務全部走 `core.data_utils` 與
`core.sheet_constant_sync`。
"""
from __future__ import annotations

from nicegui import ui

from core import data_utils
from ui_nicegui import i18n, widgets



# ---------------------------------------------------------------- 曲庫
def library_card(session) -> None:
    state = data_utils.music_data_state()
    info = data_utils.music_library_status(state.get("note"))
    lang = session.language

    async def on_update_all() -> None:
        data_utils.start_music_data_update(force=True)
        session.log(i18n.t("save.library.log_update_all", lang), "run")
        ui.notify(i18n.t("save.library.update_all_notify", lang), type="info")

    async def on_update_jp() -> None:
        result = await widgets.run_task(
            session, i18n.t("save.library.update_jp_task", lang), _sync_jp)
        if result["ok"]:
            widgets.notify_safe(i18n.t("save.library.update_jp_done", lang),
                                type="positive")

    with widgets.card():
        ui.label(i18n.t("save.library.title", lang)).classes("text-sm font-bold")
        if state.get("running"):
            ui.label(i18n.t("save.library.running", lang)).classes("text-xs wb-warn")
        elif not state.get("core_ready"):
            note = state.get("note") or i18n.t("save.library.no_data", lang)
            ui.label(i18n.t("save.library.not_ready", lang, note=note)).classes(
                "text-xs wb-warn")
        else:
            ui.label(i18n.library_brief(info, lang,
                                        fallback=i18n.t("save.library.ready", lang))
                     ).classes("text-xs")
        for problem in (info.get("problems") or [])[:3]:
            ui.label(i18n.t("save.library.problem", lang, problem=problem)).classes(
                "text-[11px] wb-warn")
        ready = bool(state.get("core_ready"))
        with ui.row().classes("items-center gap-2"):
            if ready:
                ui.button(i18n.t("save.library.update_jp", lang), on_click=on_update_jp,
                          color=None).props("dense outline no-caps")
                ui.button(i18n.t("save.library.update_all", lang), on_click=on_update_all,
                          color=None).props("dense flat no-caps").classes("wb-muted")
            else:
                ui.button(i18n.t("save.library.update_all", lang),
                          on_click=on_update_all).props("dense unelevated color=primary no-caps")
                ui.button(i18n.t("save.library.update_jp", lang), on_click=on_update_jp,
                          color=None).props("dense flat no-caps")


def _sync_jp() -> dict:
    from core import sheet_constant_sync

    return sheet_constant_sync.sync_constants_from_sheet(refresh_jp_from_chunirec=True)


__all__ = ["library_card"]
