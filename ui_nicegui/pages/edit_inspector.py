"""③ 剪輯右側檢查器：文案／分段（貼圖明細在 `edit_overlay_panel`）＋「素材庫」入口。

從 `edit_panels.py` 拆出來的理由：那支已 361 行，貼圖圖層＋文案分段再塞進去會撞 400 行
守門線（`tests/test_ui_structure.py`）；貼圖清單再拆一支 `edit_overlay_panel.py`。

文案 tab 只留：分段下拉（多段時）、編輯器標籤、編輯器掛載與資料、編輯器下方的貼圖圖層。
打字停止約 0.3 秒自動 POST `/api/edit/text` 寫回該段，樣式改動 POST `/api/edit/style`；
手動保存／拆段／刪段／評論圖按鈕與說明列已移除，文案以編輯器自動保存為準。

局部刷新：貼圖或樣式存完只重抓當前 (section, idx) 的 `/api/player/payload`，只換
text／overlays／board／still 四層（`web/components/player.js`，保留播放進度、不重載
視頻流）。底部時間軸 DOM 在 `edit.py` 的 refreshable 之外，這裡不呼叫 `panels.refresh()`。

素材庫 tab 只留新增片段：存檔曲目／過渡影片／B30 模版卡／舊卡由 `edit_insert_panel`
派發、表單在 `edit_insert_forms`；貼圖圖層改由 `edit_overlay_panel.overlay_section`
掛在評論 tab 的編輯器下方。
"""
from __future__ import annotations

from nicegui import ui

from core import clip_edit_ops
from core.contracts import CoreError, NotReady
from ui_nicegui import i18n, widgets
from ui_nicegui.pages import edit_rte_panel


# ---------------------------------------------------------------- 檢查器外框
def inspector_card(session, state: dict, item: dict | None, clip_id: str, refresh) -> None:
    """右檢查器：三個 tab 留在原位；文案／分段（含貼圖圖層）、樣式、素材庫（新增片段）都接通。"""
    with widgets.card(padding="px-3 py-2"):
        if item is None or not clip_id:
            # 主軌 0 段也要留「素材庫」：否則第一段永遠插不進來（T11～T14 的死路）。
            ui.label(i18n.t("edit.inspector.no_clip", session.language)).classes(
                "text-xs wb-muted")
        with ui.tabs().props("dense align=left no-caps").classes("w-full") as tabs:
            tab_comment = ui.tab(i18n.t("edit.tab.comment", session.language))
            tab_style = ui.tab(i18n.t("edit.tab.style", session.language))
            tab_media = ui.tab(i18n.t("edit.tab.media", session.language))
            tab_template = ui.tab(i18n.t("edit.tab.template", session.language))
        with ui.tab_panels(tabs, value=tab_comment).classes("w-full"):
            with ui.tab_panel(tab_comment):
                if item is None or not clip_id:
                    _no_clip_hint(i18n.t("edit.tab.text_segments", session.language),
                                  session.language)
                else:
                    _comment_tab(session, state, clip_id)
            with ui.tab_panel(tab_style):
                if item is None or not clip_id:
                    _no_clip_hint(i18n.t("edit.tab.style", session.language),
                                  session.language)
                else:
                    _style_tab(session, state)
            with ui.tab_panel(tab_media):
                _media_tab(session, state, clip_id, refresh)
            with ui.tab_panel(tab_template):
                _template_tab(session, state, item, clip_id)


def _no_clip_hint(what: str, lang=None) -> None:
    """未選中片段時的非破壞性提示（不建表單、不讀檔）。"""
    ui.label(i18n.t("edit.inspector.no_clip_hint", lang, what=what)).classes(
        "text-xs wb-muted")


# ---------------------------------------------------------------- 文案／分段
def _comment_tab(session, state: dict, clip_id: str) -> None:
    from ui_nicegui.pages import edit_overlay_panel

    @ui.refreshable
    def body() -> None:
        detail = _load_detail(session, state, clip_id)
        if detail is None:
            return
        segs = list(detail.get("text_segments") or [])
        if not segs:
            ui.label(i18n.t("edit.text.no_segments", session.language)).classes(
                "text-xs wb-muted")
            return
        seg_idx = _seg_index(state, len(segs))
        if len(segs) > 1:
            with ui.row().classes("w-full items-center gap-2"):
                options = {i: i18n.t("edit.text.segment_option", session.language,
                                     index=i + 1, start=s['start'], end=s['end'])
                           for i, s in enumerate(segs)}
                pick = ui.select(options, value=seg_idx, label=i18n.t(
                    "edit.text.segment_label", session.language)).props(
                    "dense options-dense").classes("flex-1")
                pick.on_value_change(_pick_segment(state, body))
        ui.label(_editor_label(state, session.language)).classes("text-xs wb-muted")
        edit_rte_panel.mount_host(show_status=True, lang=session.language)
        edit_rte_panel.attach(dict(session.paths() or {}), state["section"], clip_id,
                              seg_idx, segs[seg_idx], session.language)
        edit_overlay_panel.overlay_section(session, state, clip_id)

    body()


def _editor_label(state: dict, lang=None) -> str:
    key = "edit.text.editor_main" if state["section"] == "main" else "edit.text.editor_intro"
    return i18n.t(key, lang)


def _pick_segment(state: dict, body):
    def on_pick(event) -> None:
        try:
            state["text_seg"] = max(0, int(event.value or 0))
        except (TypeError, ValueError):
            state["text_seg"] = 0
        body.refresh()
    return on_pick


# ---------------------------------------------------------------- 樣式（T2-2：文本渲染參數）
def _style_tab(session, state: dict) -> None:
    """文本渲染參數表單在 `edit_style_panel`（這裡只留入口，避免本檔逼近 400 行）。"""
    from ui_nicegui.pages import edit_style_panel
    edit_style_panel.style_tab(session, state)


def _media_tab(session, state: dict, clip_id: str, refresh) -> None:
    """素材庫只留新增片段表單（`edit_insert_panel`），貼圖已移到評論 tab 的編輯器下方。"""
    from ui_nicegui.pages import edit_overlay_panel
    edit_overlay_panel.media_tab(session, state, clip_id, refresh)


def _template_tab(session, state: dict, item: dict | None, clip_id: str) -> None:
    """片頭／片尾模板獨立頁籤（PR 風格視覺縮圖卡片＋編輯表單）。"""
    from ui_nicegui.pages import edit_template_panel
    edit_template_panel.template_tab(session, state, item, clip_id)


# ---------------------------------------------------------------- 共用（貼圖面板也用）
def _load_detail(session, state: dict, clip_id: str):
    """讀單段快照（core 一次小 JSON 讀；與頁面建構期 `session.payload()` 同一口徑）。"""
    if not clip_id:
        return None
    try:
        return clip_edit_ops.get_clip_detail(
            dict(session.paths() or {}), state["section"], clip_id)
    except (NotReady, CoreError) as exc:
        widgets.notify_exception(exc)
        return None


def _seg_index(state: dict, count: int) -> int:
    try:
        index = int(state.get("text_seg") or 0)
    except (TypeError, ValueError):
        index = 0
    index = max(0, min(index, max(0, count - 1)))
    state["text_seg"] = index
    return index


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _refresh_preview() -> None:
    """重拉當前段的播放器 payload，只換圖層（時間軸 DOM 與元素樹都不動）。

    `chugenRefreshPreview` 由 `web/components/player.js` 定義；它記著目前 (section, idx)，
    所以這裡不必傳參。播放中的 `<video>` 不會被重載，位置與緩衝都留著。
    """
    ui.run_javascript("window.chugenRefreshPreview && window.chugenRefreshPreview();")


def _file_name(raw) -> str:
    text = str(raw or "").replace("\\", "/")
    return text.rsplit("/", 1)[-1] or "—"


__all__ = ["inspector_card"]
