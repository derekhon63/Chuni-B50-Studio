"""③ 剪輯頁的區塊：狀態條、B50 版本、檢查器、時間軸、進階。

排版照舊版 `st_pages/4_Edit_Video_Content.py`：
- 頂部緊湊狀態條（序列／總長／即時保存提示／下一步）
- B50 版本切換（只有多版本時出現）
- Zone 1&2：左監視器 [1.22]（骨架在 `edit_player.py`，舞台只掛一次、不進 refreshable）
            右檢查器 [1.28]（tab 评论 & 贴图／样式／素材库）
- Zone 3：底部全寬水平多軌時間軸
- 進階設置／危險區域：內容整支委託 `edit_danger_panel`（唯一真源）

業務一律 core：換時長走 `clip_edit_ops.set_range`，選取走 `timeline_commands`（經 /api/edit/event），
資料讀 `session.payload()`。core 沒有的入口（B50 版本切換）就地停用並標 TODO，不假造功能；
破壞性操作（刪剪輯配置／清下載／重指卡片路徑）已由 core `danger_ops` 提供，全在危險區面板。
"""
from __future__ import annotations

import inspect
import os

from nicegui import ui

from core import card_library
from core.contracts import CoreError, NotReady
from ui_nicegui import status, widgets
from ui_nicegui.pages import edit_inspector

SECTIONS = {"main": "主軌", "intro": "片頭", "ending": "片尾"}


# ---------------------------------------------------------------- 頂部狀態條
def status_bar(session, state: dict, on_jump) -> None:
    summary = status.timeline_summary(session)
    with widgets.card(padding="px-3 py-2"):
        with ui.row().classes("w-full items-center gap-3"):
            if summary.get("ready"):
                text = (f"序列：片頭 {summary['intro']} ｜ 曲目 {summary['main']}"
                        f" ｜ 片尾 {summary['ending']}")
                minutes, seconds = divmod(summary["seconds"], 60)
                ui.label(text).classes("text-sm")
                ui.label(f"總長 {minutes:02d}:{seconds:02d}").classes(
                    "text-xs wb-muted w-24")
            else:
                ui.label("這份存檔還沒有剪輯配置").classes("text-xs text-amber-300")
            ui.space()
            ui.label("改動已即時保存").classes(
                "text-[11px] wb-muted px-2 py-1 rounded bg-[#1b1f2a] border border-white/10")
            ui.button("下一步 生成影片", on_click=on_jump).props(
                "dense outline").classes("text-xs")


def jump_to_export() -> None:
    ui.navigate.to("/export")


# ---------------------------------------------------------------- B50 版本
def version_card(session) -> None:
    paths_ = session.paths() or {}
    save_dir = os.path.dirname(str(paths_.get("video_config") or ""))
    try:
        versions = card_library.list_b50_versions(save_dir) if save_dir else []
    except (CoreError, NotReady):
        versions = []
    if len(versions) <= 1:
        return
    with widgets.card(padding="px-3 py-2"):
        with ui.row().classes("w-full items-center gap-3"):
            labels = {str(v.get("version")): str(v.get("label") or v.get("version"))
                      for v in versions}
            pick = ui.select(labels, value=next(iter(labels), None), label="B50 版本").classes(
                "w-72").props("dense")
            widgets.todo_placeholder("切換到此版本", "core 缺切換 B50 版本並搬移編輯內容的入口")
        ui.label("切換會重排主軌順序，並按曲目搬移評論／樣式／貼圖／入出點；自訂與過渡片段保留在後方。"
                 ).classes("text-[11px] wb-muted")
        _ = pick


# ---------------------------------------------------------------- 右：檢查器
def inspector_card(session, state: dict, refresh) -> None:
    """委託 `edit_inspector`（文案／分段／評論圖／貼圖）；這裡只保留選取解析。

    三個 tab（评论 & 贴图／样式／素材库）本身也在 `edit_inspector.inspector_card` 內，
    原位不動；拆出來是因為本檔塞不進 400 行守門線。
    """
    item, clip_id = current_item(session, state)
    edit_inspector.inspector_card(session, state, item, clip_id, refresh)


# ---------------------------------------------------------------- 時間軸（Zone 3）
def timeline_card(session, state: dict) -> None:
    with widgets.card(padding="px-3 py-2"):
        with ui.row().classes("w-full items-center gap-2"):
            ui.label("時間軸").classes("text-sm font-bold")
            ui.label(f"選中：{SECTIONS[state['section']]} #{state['idx'] + 1}"
                     ).classes("text-[11px] wb-muted")
            ui.space()
            ui.button("重新載入", on_click=_reload_timeline).props("dense flat no-caps")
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
