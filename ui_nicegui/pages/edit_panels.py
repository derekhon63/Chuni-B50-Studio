"""③ 剪輯頁的區塊：狀態條、B50 版本、監視器、檢查器、時間軸、進階。

排版照舊版 `st_pages/4_Edit_Video_Content.py`：
- 頂部緊湊狀態條（序列／總長／保存／下一步）
- B50 版本切換（只有多版本時出現）
- Zone 1&2：左監視器 [1.22]（標題列＋快速跳轉＋⋯，tab Program／Source）
            右檢查器 [1.28]（tab 评论 & 贴图／样式／素材库）
- Zone 3：底部全寬水平多軌時間軸
- 進階設置／存檔遷移／危險區域（expander）

業務一律 core：換時長走 `clip_edit_ops.set_range`，選取走 `timeline_commands`（經 /api/edit/event），
資料讀 `session.payload()`。core 沒有的入口（文案輸入、樣式編輯、素材庫、刪除片段的檔案操作）
就地停用並標 TODO，不假造功能。
"""
from __future__ import annotations

import inspect
import json
import os
import time

from nicegui import ui

from core import card_library, clip_edit_ops, paths, settings_ops
from core.contracts import CoreError, NotReady
from ui_nicegui import status, widgets

SECTIONS = {"main": "主軌", "intro": "片頭", "ending": "片尾"}
QUICK_DURATIONS = (8, 10, 12, 15)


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
            ui.button("保存").props("dense disable").classes("text-xs")
            ui.button("下一步 生成影片", on_click=on_jump).props(
                "dense outline").classes("text-xs")
        ui.label("TODO：改動已即時寫回 video_configs.json，core 沒有獨立「保存」入口，"
                 "所以這顆按鈕先停用。").classes("text-[11px] wb-muted")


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


# ---------------------------------------------------------------- 左：監視器
async def monitor_card(session, state: dict, refresh) -> None:
    item, clip_id = current_item(session, state)
    with widgets.card(padding="px-3 py-2"):
        if item is None:
            ui.label("當前軌道為空，請在下方時間軸添加片段。").classes("text-xs wb-muted")
            return
        title = f"{clip_id or '—'} · {item.get('label') or ''}"
        ui.label(f"{title} [{item.get('diff') or '—'}]").classes("text-sm font-bold")
        with ui.row().classes("w-full items-center gap-2 flex-nowrap"):
            options = _jump_options(session, state)
            pick = ui.select(options, value=state["idx"], label="快速跳轉").props(
                "dense options-dense").classes("w-52 shrink-0")

            async def on_jump(event) -> None:
                if event.value is None or int(event.value) == state["idx"]:
                    return
                state["idx"] = int(event.value)
                await refresh_selection(session, state, refresh)

            pick.on_value_change(on_jump)
            _ellipsis(session, state, item, clip_id, refresh)

        with ui.tabs().classes("w-full") as tabs:
            prog = ui.tab(f"Program：合成預覽（{clip_id or '—'}）")
            src = ui.tab("Source：原素材")
        with ui.tab_panels(tabs, value=prog).classes("w-full"):
            with ui.tab_panel(prog):
                await _player_tab(session, state, item, clip_id)
            with ui.tab_panel(src):
                _source_tab(session, item)


def _jump_options(session, state: dict) -> dict:
    payload = safe_payload(session) or {}
    items = payload.get(state["section"]) or []
    return {index: f"{index + 1:02d}｜{item.get('label') or ''}"
            for index, item in enumerate(items[:200])}


def _ellipsis(session, state: dict, item: dict, clip_id: str, refresh) -> None:
    with ui.button("⋯").props("dense flat no-caps").classes("w-9 shrink-0"):
        with ui.menu():
            ui.label("快速設定本段時長").classes("text-[11px] wb-muted px-2")
            with ui.row().classes("gap-1 px-2"):
                for duration in QUICK_DURATIONS:
                    ui.button(f"{duration}s", on_click=_quick_duration(
                        session, state, clip_id, duration, refresh)).props("dense flat")
            ui.separator()
            ui.button("打開影片目錄", on_click=_open_video_dir(item)).props(
                "dense flat no-caps align=left w-full")
            widgets.todo_placeholder("刪除本地視頻", "core 沒有刪除素材檔的入口")


def _quick_duration(session, state: dict, clip_id: str, duration: int, refresh):
    async def on_quick() -> None:
        if state["section"] != "main" or not clip_id:
            ui.notify("片頭／片尾的時長調整缺 core 入口", type="warning")
            return
        result = await widgets.run_task(
            session, f"設為 {duration}s", clip_edit_ops.set_range,
            dict(session.paths() or {}), "main", clip_id, duration=duration)
        if result["ok"]:
            status.forget(session)
            if widgets.notify_safe(f"{clip_id} → {duration} 秒", type="positive"):
                await refresh()
    return on_quick


def _open_video_dir(item: dict):
    def on_open() -> None:
        raw = str(item.get("_video") or "")
        target = paths.resolve_data_path(raw) if raw else ""
        paths.open_file_explorer(os.path.dirname(target) if target else paths.DATA_ROOT)
    return on_open


async def _player_tab(session, state: dict, item: dict, clip_id: str) -> None:
    ui.image(f"/api/preview/frame?section={state['section']}&index={state['idx']}"
             f"&max_w=880&_={time.time():.3f}").classes("w-full rounded").style(
        "max-height:32vh;object-fit:contain")
    ui.html('<video id="wb-player" controls preload="metadata" '
            'style="width:100%;display:none;background:#000;border-radius:8px"></video>'
            '<img id="wb-still" alt="片段畫面" style="width:100%;display:none;'
            'border-radius:8px" />')
    ui.run_javascript(f"window.chugenLoadPlayer({json.dumps(state['section'])}, {state['idx']});")


def _source_tab(session, item: dict) -> None:
    raw = str(item.get("_video") or "")
    target = paths.resolve_data_path(raw) if raw else ""
    url = session.media_url(target) if target else ""
    if url:
        ui.html(f'<video controls preload="metadata" style="width:100%;background:#000;'
                f'border-radius:8px" src="{url}"></video>')
        ui.label(os.path.basename(target)).classes("text-[11px] wb-muted")
    else:
        ui.label("這一段沒有指定影片來源（回 ② 準備換源）。").classes("text-xs wb-muted")


# ---------------------------------------------------------------- 右：檢查器
def inspector_card(session, state: dict, refresh) -> None:
    item, clip_id = current_item(session, state)
    with widgets.card(padding="px-3 py-2"):
        with ui.tabs().classes("w-full") as tabs:
            tab_comment = ui.tab("评论 & 贴图")
            tab_style = ui.tab("样式")
            tab_media = ui.tab("素材库")
        with ui.tab_panels(tabs, value=tab_comment).classes("w-full"):
            with ui.tab_panel(tab_comment):
                _comment_tab(session, state, item)
            with ui.tab_panel(tab_style):
                _style_tab(item)
            with ui.tab_panel(tab_media):
                _media_tab(item)


def _comment_tab(session, state: dict, item: dict | None) -> None:
    if item is None:
        ui.label("請先選定或添加片段。").classes("text-xs wb-muted")
        return
    segments = list(item.get("text_segments") or [])
    if len(segments) > 1:
        with ui.row().classes("w-full items-center gap-2"):
            options = {index: f"段{index + 1} ({seg.get('start')}s~{seg.get('end')}s)"
                       for index, seg in enumerate(segments)}
            ui.select(options, value=state.get("text_seg", 0), label="文字分段").props(
                "dense").classes("flex-1")
            widgets.todo_placeholder("刪段", "core 缺按 clip_id 的文案分段存檔層入口")
    label = ("評論／字幕文本（左側監視器即時合成）" if state["section"] == "main"
             else "介紹頁文本（支援 [靜音] [無底圖]）")
    preview = str(item.get("text_preview") or "")
    area = ui.textarea(label, value=preview).props("outlined rows=6").classes("w-full")
    area.disable()
    if segments:
        for index, seg in enumerate(segments[:6]):
            ui.label(f"段{index + 1}：{seg.get('start')}–{seg.get('end')}s｜"
                     f"{seg.get('text_preview') or '（空）'}").classes("text-[11px] wb-muted")
    widgets.todo_placeholder("編輯文案（即時寫回）", "core 缺文案存檔層入口")
    widgets.todo_placeholder("生成評論圖", "core 缺單段文字圖生成入口")


def _style_tab(item: dict | None) -> None:
    if item is None:
        ui.label("請先選定或添加片段。").classes("text-xs wb-muted")
        return
    ui.label("文本渲染參數（全片）").classes("text-xs wb-muted")
    with ui.row().classes("w-full gap-2"):
        ui.select({}, label="字體").props("dense").classes("flex-1").disable()
        ui.number("字體大小", value=None).classes("w-28").disable()
    with ui.row().classes("w-full gap-2"):
        ui.checkbox("啟用描邊", value=False).disable()
        ui.number("線寬", value=None).classes("w-24").disable()
    with ui.row().classes("w-full gap-2"):
        ui.select({}, label="水平對齊").classes("flex-1").props("dense").disable()
        ui.select({}, label="垂直對齊").classes("flex-1").props("dense").disable()
    widgets.todo_placeholder("保存文本渲染參數", "core 缺 customization／樣式寫入入口")


def _media_tab(item: dict | None) -> None:
    if item is None:
        ui.label("請先選定或添加片段。").classes("text-xs wb-muted")
        return
    ui.label("目前貼圖圖層：—").classes(
        "text-[11px] wb-muted")
    widgets.todo_placeholder("插入圖片圖層（拖移／縮放／透明）", "core 缺 overlay_images 寫入入口")
    with ui.row().classes("gap-1 flex-wrap"):
        for name in ("存檔曲目", "插入過渡影片", "插入 B30 模版卡", "插入舊卡"):
            ui.button(name).props("dense flat disable no-caps")
    ui.label("TODO：新增片段／過渡／模版卡的存檔層入口在 core 尚未提供。").classes(
        "text-[11px] wb-muted")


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
def advanced_card(session) -> None:
    with ui.expansion("高級設置 / 存檔遷移 / 危險區域").classes("w-full wb-card"):
        paths_ = session.paths() or {}
        with ui.row().classes("gap-2 flex-wrap"):
            ui.button("打開配置文件夾", on_click=_open_save_dir(session)).props("dense flat")

            def on_downloads() -> None:
                settings_ops.DOWNLOADS_DIR  # 常數由 core.settings_ops 定義
                paths.open_file_explorer(paths.resolve_data_path(settings_ops.DOWNLOADS_DIR))

            ui.button("打開譜面確認下載文件夾", on_click=on_downloads).props("dense flat")
        widgets.todo_placeholder("更新成績圖存檔路徑", "core 缺改 main_image 路徑的入口")
        widgets.todo_placeholder("遷移舊存檔剪輯數據", "core 缺遷移入口")
        widgets.todo_placeholder("刪除視頻配置文件", "core 缺刪檔入口（破壞性操作）")
        widgets.todo_placeholder("刪除所有已下載視頻", "core 缺刪檔入口（破壞性操作）")
        if paths_.get("video_config"):
            ui.label(str(paths_["video_config"])).classes("text-[11px] wb-muted truncate")


def _open_save_dir(session):
    def on_open() -> None:
        target = session.save_dir()
        paths.open_file_explorer(target or paths.DATA_ROOT)
    return on_open


# ---------------------------------------------------------------- 共用
def safe_payload(session):
    try:
        return session.payload()
    except (NotReady, CoreError):
        return None


def current_item(session, state: dict):
    """目前選取的 payload 項目與穩定 clip_id（payload 不帶 clip_id，另從清單取）。"""
    payload = safe_payload(session) or {}
    items = payload.get(state["section"]) or []
    if not items:
        return None, ""
    state["idx"] = max(0, min(state["idx"], len(items) - 1))
    item = dict(items[state["idx"]])
    item["_video"] = _video_of(session, state)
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
    "inspector_card",
    "monitor_card",
    "safe_payload",
    "status_bar",
    "timeline_card",
    "version_card",
]
