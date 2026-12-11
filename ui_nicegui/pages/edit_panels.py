"""③ 剪輯頁的區塊：狀態條、B50 版本、檢查器、時間軸、進階。

排版照舊版 `st_pages/4_Edit_Video_Content.py`：
- 頂部緊湊狀態條（序列／總長／即時保存提示／下一步）
- B50 版本切換（只有多版本時出現）
- Zone 1&2：左監視器 [1.22]（骨架在 `edit_player.py`，舞台只掛一次、不進 refreshable）
            右檢查器 [1.28]（tab 評論 & 貼圖／樣式／素材庫）
- Zone 3：底部全寬水平多軌時間軸
- 進階設置／危險區域：內容整支委託 `edit_danger_panel`（唯一真源）

業務一律 core：換時長走 `clip_edit_ops.set_range`，選取走 `timeline_commands`（經 /api/edit/event），
資料讀 `session.payload()`。B50 版本清單／切換走 `b50_edit_ops`（本檔只做下拉與二次確認）；
破壞性操作（刪剪輯配置／清下載／重指卡片路徑）已由 core `danger_ops` 提供，全在危險區面板。
"""
from __future__ import annotations

import inspect

from nicegui import ui

from core import b50_edit_ops
from core.contracts import CoreError, NotReady
from ui_nicegui import confirm_dialog, i18n, status, widgets
from ui_nicegui.pages import edit_inspector

SECTIONS = {"main": "edit.section.main", "intro": "edit.section.intro",
            "ending": "edit.section.ending"}


# ---------------------------------------------------------------- 頂部狀態條
def status_bar(session, state: dict, on_jump) -> None:
    summary = status.timeline_summary(session)
    with widgets.card(padding="px-3 py-2"):
        with ui.row().classes("w-full items-center gap-3"):
            if summary.get("ready"):
                text = i18n.t("edit.timeline.serial", session.language,
                              intro=summary['intro'], main=summary['main'],
                              ending=summary['ending'])
                minutes, seconds = divmod(summary["seconds"], 60)
                ui.label(text).classes("text-sm")
                ui.label(i18n.t("edit.timeline.total", session.language,
                                time=f"{minutes:02d}:{seconds:02d}")).classes(
                    "text-xs wb-muted w-24")
            else:
                ui.label(i18n.t("edit.no_config", session.language)).classes("text-xs wb-warn")
            ui.space()
            ui.label(i18n.t("edit.autosaved", session.language)).classes(
                "px-2 py-1 rounded text-[11px] wb-muted").style(
                "background:var(--wb-stat)")
            ui.button(i18n.t("edit.next_export", session.language), on_click=on_jump).props(
                "dense outline").classes("text-xs")


def jump_to_export() -> None:
    ui.navigate.to("/export")


# ---------------------------------------------------------------- B50 版本
# `state=None` 時的保底：模組層單例（跨頁共用）。正常呼叫端會給 state，快取在頁面自己身上。
_FALLBACK_CONFIRM: dict = {}


def version_card(session, state=None, on_switched=None) -> None:
    """B50 版本切換（只有多版本時出現）：下拉＋二次確認，切換全走 `b50_edit_ops`。

    - `state` 是頁面自己的 dict（`edit.py` 的 `state`）：確認彈窗快取在裡面，這張卡
      在 `@ui.refreshable` 裡重畫也不會多建一份 DOM；`None` 時退回模組層單例。
    - `on_switched`：切換成功後的回呼，可為 sync 函式、async 函式或 refreshable
      （取其 `.refresh`），呼叫方式見 `_call_switched`。主代理在 `edit.py` 接的是
      `top_panels.refresh` 之類的重畫函式即可。

    紅線：本檔不判斷檔案在不在、不備份、不寫檔；版本清單與切換都在 core。
    """
    paths = session.paths() or {}
    try:
        info = b50_edit_ops.list_versions_with_active(dict(paths))
    except (CoreError, NotReady):
        return
    versions = list(info.get("versions") or [])
    if len(versions) <= 1:
        return
    active = str(info.get("active_version") or "")
    labels = _version_labels(versions, active, session.language)
    if not labels:
        return
    default = active if active in labels else next(iter(labels))
    with widgets.card(padding="px-3 py-2"):
        with ui.row().classes("w-full items-center gap-3"):
            pick = ui.select(labels, value=default, label=i18n.t(
                "edit.version.label", session.language)).classes("w-72").props("dense")
            ui.button(i18n.t("edit.version.switch", session.language),
                      on_click=_switch_clicked(
                          session, state, pick, labels, on_switched)).props(
                "dense outline no-caps")
        ui.label(i18n.t("edit.version.hint", session.language)).classes(
            "text-[11px] wb-muted")


def _version_labels(versions, active: str, lang=None) -> dict:
    """下拉選項：生效那一版標「（目前使用）」，其餘照 core 給的 label。"""
    labels = {}
    for item in versions:
        version = str(item.get("version") or "")
        if not version:
            continue
        label = str(item.get("label") or version)
        labels[version] = i18n.t("edit.version.active_suffix", lang, label=label) \
            if version == active else label
    return labels


def _switch_clicked(session, state, pick, labels: dict, on_switched):
    """回一個具名 async 回呼：按下按鈕只開二次確認，真正切換在 `_switch_confirm`。"""

    async def on_switch_clicked() -> None:
        version = str(pick.value or "")
        if not version:
            widgets.notify_safe(i18n.t("edit.version.pick_first", session.language),
                                type="warning")
            return
        label = labels.get(version, version)
        dialog = _version_confirm(state)
        dialog.open(
            title=i18n.t("edit.version.confirm_title", session.language, label=label),
            body=i18n.t("edit.version.confirm_body", session.language),
            confirm_text=i18n.t("edit.version.confirm_action", session.language),
            on_confirm=_switch_confirm(session, state, version, on_switched))

    return on_switch_clicked


def _switch_confirm(session, state, version: str, on_switched):
    """回一個具名 async on_confirm：成功回 True（關彈窗），失敗回錯誤字串（留在彈窗）。"""

    async def on_confirm_switch():
        paths = session.paths()
        if not paths:
            return i18n.t("common.no_save", session.language)
        result = await widgets.run_task(
            session, i18n.t("edit.task.switch_version", session.language),
            b50_edit_ops.switch_b50_version, dict(paths), version)
        if not result["ok"]:
            return str(result["error"] or i18n.t("edit.version.switch_failed",
                                                 session.language))
        payload = dict(result["result"] or {})
        _reset_after_switch(session, state)
        main_count = _as_count(payload.get("main_count"))
        carried = _as_count(payload.get("carried"))
        extras = _as_count(payload.get("extras"))
        session.log(i18n.t("edit.version.switched_log", session.language,
                           version=payload.get('b50_version') or version, main=main_count,
                           carried=carried, extras=extras), "ok")
        backup_note = (i18n.t("edit.version.backed_up", session.language)
                       if payload.get("backup")
                       else i18n.t("edit.version.not_backed_up", session.language))
        status.forget(session)
        widgets.notify_safe(
            i18n.t("edit.version.switched", session.language, main=main_count,
                   carried=carried, extras=extras, backup=backup_note), type="positive")
        await _call_switched(on_switched)
        return True

    return on_confirm_switch


def _as_count(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _reset_after_switch(session, state) -> None:
    """切版本後選取歸零、清片段快取（下次 `_load_clips` 重讀新主軌）。"""
    if isinstance(state, dict):
        state["section"] = "main"
        state["idx"] = 0
        state["text_seg"] = 0
        state["clips"] = []
        state["clips_key"] = None
    session.section, session.idx = "main", 0


async def _call_switched(on_switched) -> None:
    """呼叫呼叫端的收尾回呼：sync／async／refreshable（取其 `.refresh`）都吃。"""
    if on_switched is None:
        return
    refresh = getattr(on_switched, "refresh", None)
    target = refresh if callable(refresh) else on_switched
    if not callable(target):
        return
    outcome = target()
    if inspect.isawaitable(outcome):
        await outcome


def _version_confirm(state):
    """取這頁的確認彈窗（`state["version_confirm"]`，沒有就建一份快取起來）。

    為什麼要快取：這張卡在 `@ui.refreshable` 裡重畫，每次重建會多掛一份 dialog。
    為什麼還要驗死活：NiceGUI 3.x 的 dialog 掛在 client.layout，但建立處會留一個 canary
    元素；該 slot 重畫後 canary 被回收、dialog 也跟著被刪，所以快取到的實例可能已經死，
    這裡順手重建。`state=None` 時退回模組層單例（只是保底，正常呼叫端要給 state）。
    """
    store = state if isinstance(state, dict) else _FALLBACK_CONFIRM
    dialog = store.get("version_confirm")
    if dialog is None or not _dialog_alive(dialog):
        dialog = confirm_dialog.create()
        store["version_confirm"] = dialog
    return dialog


def _dialog_alive(dialog) -> bool:
    """確認彈窗的內層 dialog 還在不在（被所在 slot 的重畫回收後要重建）。"""
    inner = getattr(dialog, "_dialog", None)
    return inner is not None and not getattr(inner, "is_deleted", True)


# ---------------------------------------------------------------- 右：檢查器
def inspector_card(session, state: dict, refresh) -> None:
    """委託 `edit_inspector`（文案／分段／評論圖／貼圖）；這裡只保留選取解析。

    三個 tab（評論 & 貼圖／樣式／素材庫）本身也在 `edit_inspector.inspector_card` 內，
    原位不動；拆出來是因為本檔塞不進 400 行守門線。
    """
    item, clip_id = current_item(session, state)
    edit_inspector.inspector_card(session, state, item, clip_id, refresh)


# ---------------------------------------------------------------- 時間軸（Zone 3）
def timeline_card(session, state: dict) -> None:
    with widgets.card(padding="px-3 py-2"):
        with ui.row().classes("w-full items-center gap-2"):
            ui.label(i18n.t("edit.timeline.title", session.language)).classes(
                "text-sm font-bold")
            ui.label(i18n.t("edit.timeline.selected", session.language,
                            section=i18n.t(SECTIONS[state['section']], session.language),
                            index=state['idx'] + 1)).classes("text-[11px] wb-muted")
            ui.space()
            ui.button(i18n.t("common.reload", session.language), on_click=_reload_timeline,
                      color=None).props("dense flat no-caps")
        host = ui.html('<div style="width:100%;max-width:100%;overflow-x:auto;overflow-y:hidden">'
                       '<div id="nle-host" style="min-width:1200px"></div></div>')
        # ui.html 的元素本身是 inline，會隨內容撐寬（時間軸 51 段 ~8400px）→ 明確改成 block 滿寬，
        # 讓橫向捲動發生在內層 wrapper，而不是把整頁撐出橫向捲軸。
        host.style("display:block;width:100%;max-width:100%")


def _reload_timeline() -> None:
    ui.run_javascript("if (window.chugenTimeline) { fetch('/api/edit/state')"
                      ".then(r => r.json()).then(d => d && d.payload && "
                      "window.chugenTimeline.update(d.payload)); }")


# ---------------------------------------------------------------- 進階／危險區域
def advanced_card(session, state: dict, refresh) -> None:
    """高級設置／存檔遷移／危險區域：整張卡委託 `edit_danger_panel`（單一真源）。"""
    from ui_nicegui.pages import edit_danger_panel

    return edit_danger_panel.danger_card(session, state, refresh)


# ---------------------------------------------------------------- 共用
def safe_payload(session):
    try:
        return session.payload()
    except (NotReady, CoreError):
        return None


def current_item(session, state: dict):
    """目前選取的 payload 項目與穩定 clip_id（payload 不帶 clip_id，另從清單取）。

    `clips` 由 `core.clip_edit_ops.list_clips` 來，已帶 `video_exists`（T10 的禁用依據）：
    這裡一併補進 item，UI 不准自己 `os.path.exists`。
    """
    payload = safe_payload(session) or {}
    items = payload.get(state["section"]) or []
    if not items:
        return None, ""
    state["idx"] = max(0, min(state["idx"], len(items) - 1))
    item = dict(items[state["idx"]])
    item["_video"] = _video_of(session, state)
    item["video_exists"] = _video_exists_of(state)
    return item, _clip_id_of(session, state)


def _clip_id_of(session, state: dict) -> str:
    clips = state.get("clips") or []
    if 0 <= state["idx"] < len(clips):
        return str(clips[state["idx"]].get("clip_id") or "")
    return ""


def _video_of(session, state: dict) -> str:
    clips = state.get("clips") or []
    if 0 <= state["idx"] < len(clips):
        return str(clips[state["idx"]].get("video") or "")
    return ""


def _video_exists_of(state: dict) -> bool:
    clips = state.get("clips") or []
    if 0 <= state["idx"] < len(clips):
        return bool(clips[state["idx"]].get("video_exists"))
    return False


async def refresh_selection(session, state: dict, refresher) -> None:
    """換段後清片段快取、同步選取，再重畫面版。

    `refresher` 可能是 async（`edit.py` 的 `_refresh`）或同步 callable：
    一律接收回傳值，是 awaitable 就 await，避免留下沒被 await 的 coroutine
    （那會讓面板要等 0.6 秒輪詢才更新，甚至不更新）。
    """
    state["clips"] = []
    session.section, session.idx = state["section"], state["idx"]
    if not callable(refresher):
        return
    result = refresher()
    if inspect.isawaitable(result):
        await result


__all__ = [
    "advanced_card",
    "current_item",
    "inspector_card",
    "refresh_selection",
    "safe_payload",
    "status_bar",
    "timeline_card",
    "version_card",
]
