"""② 準備頁的逐首來源確認：篩選、清單、檢視器、換源。

從 `prepare.py` 抽出來，維持單檔 ≤400 行；再依職責分成三層：
- `prepare_sources_data`：載入、篩選、短標籤與候選網址（純資料整形）
- `prepare_sources_list`：篩選列、搜尋 debounce、清單列與重載
- `prepare_sources_inspector`：檢視器面板、換源動作與 core 轉接
本檔只保留對外入口 `sources_block` 與既有名稱的轉匯出，維持舊介面。
"""
from __future__ import annotations

from nicegui import ui

from core import clip_edit_ops
from ui_nicegui import i18n, status, widgets
from ui_nicegui.pages.prepare_sources_data import (
    CACHE_LABELS,
    FILTER_LABELS,
    FILTERS,
    _cache_text,
    _candidate_url,
    _count,
    _filtered,
    _load_rows,
)
from ui_nicegui.pages.prepare_sources_inspector import (
    _apply_source,
    _inspector,
    _set_video_file,
    _set_video_source,
    _set_video_url,
)
from ui_nicegui.pages.prepare_sources_list import (
    _clip_row,
    _ensure_rows,
    _filter_bar,
    _filter_picker,
    _query_changed,
    _reload_rows,
    _reset,
    _sources_header,
)

__all__ = ["sources_block"]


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
