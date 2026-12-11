"""③ 剪輯 Program 監視器：只掛載一次的 16:9 叠加舞台。

為什麼要獨立成一支（對應 SOP P2／暗雷一）：
`edit.py` 的 0.6 秒輪詢會用 `panels.refresh()` 同步選取；只要舞台在那個 refreshable
裡面，每次換段（含連播自動換段）都會砍掉重建 `<video id="pl-video">`，影片在換段
瞬間黑屏中斷。所以這裡把舞台骨架做成「頁面生命週期內只掛一次」，只有
- 標題列（`header`：曲目名／快速跳轉／⋯ 選單）
- Source tab 內容（`source`：原素材影片）
包成 refreshable，回傳把手給 `edit.py`；輪詢只刷新這兩塊與右側檢查器，`<video>`
元素從頭到尾只有一個，`currentTime` 與已緩衝的流都不會被動到。

舞台的圖層與播放邏輯在 `web/components/player.js`（P3 起含連播與三區間狀態機）；
這裡只提供 DOM 契約（`id` 是兩支資產的契約，改名要同時改）與初始載入。
"""
from __future__ import annotations

import json
import os

from nicegui import ui

from core import clip_edit_ops, danger_ops, paths
from ui_nicegui import confirm_dialog, status, widgets
from ui_nicegui.pages import edit_panels

QUICK_DURATIONS = (8, 10, 12, 15)

# 單一 16:9 叠加舞台＋雙層播放條的骨架（樣式在 web/components/player.css，
# 圖層、連播與出入點邏輯在 web/components/player.js）。id／class 是兩支資產的契約，
# 改名要同時改：`#pl-stage` 是舞台，`#pl-transport` 是下層播放控制條（上／下一段、
# 整條序列連播、設入／出點），`#pl-scrub` 是上層縮略圖進度條（`#pl-scrub-trim` 畫
# 目前 [入,出] 區間、`#pl-mark-in-line`／`#pl-mark-out-line` 是入出點標記、
# `#pl-playhead` 是播放頭）；`#pl-play` 只播本段（入點→出點）。
PLAYER_STAGE_HTML = """
<div class="pl-shell">
  <div class="pl-stage" id="pl-stage">
    <img class="pl-bg" id="pl-bg" alt="" />
    <img class="pl-board" id="pl-board" alt="" />
    <video class="pl-video" id="pl-video" preload="metadata" playsinline></video>
    <img class="pl-text" id="pl-text" alt="" />
    <img class="pl-still" id="pl-still" alt="" />
    <div class="pl-layers" id="pl-layers"></div>
    <button class="pl-play" id="pl-play" type="button" title="只播本段（入點→出點）">▶</button>
    <div class="pl-hud"><span id="pl-time">00:00 / 00:00</span><span id="pl-mode"></span></div>
    <div class="pl-badge" id="pl-badge"></div>
    <div class="pl-tip" id="pl-tip" hidden></div>
  </div>
  <div class="pl-transport" id="pl-transport">
    <button class="pl-tb" id="pl-prev" type="button" title="上一段（←）">⏮</button>
    <button class="pl-tb pl-tb-main" id="pl-playall" type="button" title="播放／暫停整條序列（空白鍵）">▶</button>
    <button class="pl-tb" id="pl-next" type="button" title="下一段（→）">⏭</button>
    <span class="pl-clock" id="pl-clock">00:00 / 00:00</span>
    <span class="pl-spacer"></span>
    <span class="pl-trim" id="pl-trim"></span>
    <button class="pl-tb" id="pl-mark-in" type="button" title="把當前幀設為入點（I）">設入點</button>
    <button class="pl-tb" id="pl-mark-out" type="button" title="把當前幀設為出點（O）">設出點</button>
  </div>
  <div class="pl-scrub" id="pl-scrub" title="點擊或拖曳跳轉（只作用當前這段，不改入出點）">
    <div class="pl-scrub-track" id="pl-scrub-track">
      <div class="pl-scrub-trim" id="pl-scrub-trim"></div>
      <div class="pl-mark pl-mark-in" id="pl-mark-in-line" title="入點"><span>入</span></div>
      <div class="pl-mark pl-mark-out" id="pl-mark-out-line" title="出點"><span>出</span></div>
      <div class="pl-playhead" id="pl-playhead"></div>
    </div>
  </div>
</div>
"""


def monitor_card(session, state: dict, refresh) -> dict:
    """建立監視器卡片骨架（每頁只呼叫一次），回傳兩個可刷新把手。

    `header`：標題列／快速跳轉／⋯ 選單——選取變化時重畫。
    `source`：Source tab 的原素材影片——選取變化時重畫。
    舞台本身（`PLAYER_STAGE_HTML`）不在任何 refreshable 內，因此 0.6 秒輪詢不會
    銷毀 `<video>`。
    """
    handles: dict = {}
    # 確認彈窗在頁面級建一次（不在 refreshable 內），換段只 `.open()` 不重建 DOM。
    dialog = confirm_dialog.create()
    with widgets.card(padding="px-3 py-2"):

        @ui.refreshable
        def header() -> None:
            _header_row(session, state, refresh, dialog)

        header()

        with ui.tabs().classes("w-full") as view_tabs:
            tab_program = ui.tab("Program：合成預覽")
            tab_source = ui.tab("Source：原素材")
        with ui.tab_panels(view_tabs, value=tab_program).classes("w-full"):
            with ui.tab_panel(tab_program):
                _stage_once(session, state)
            with ui.tab_panel(tab_source):

                @ui.refreshable
                def source() -> None:
                    item, _clip_id = edit_panels.current_item(session, state)
                    _source_block(session, item or {})

                source()

    handles["header"] = header
    handles["source"] = source
    return handles


def _stage_once(session, state: dict) -> None:
    """舞台只建一次；影片載入走頁面側去重的 `chugenSelectIfChanged`（見 edit.py）。"""
    stage = ui.html(PLAYER_STAGE_HTML)
    stage.style("display:block;width:100%")
    ui.run_javascript(
        "window.chugenSelectIfChanged && window.chugenSelectIfChanged(%s, %d);"
        % (json.dumps(state["section"]), int(state["idx"])))


# ---------------------------------------------------------------- 標題列（可刷新）
def _header_row(session, state: dict, refresh, dialog) -> None:
    item, clip_id = edit_panels.current_item(session, state)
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
            await edit_panels.refresh_selection(session, state, refresh)

        pick.on_value_change(on_jump)
        _ellipsis(session, state, item, clip_id, refresh, dialog)


def _jump_options(session, state: dict) -> dict:
    payload = edit_panels.safe_payload(session) or {}
    items = payload.get(state["section"]) or []
    return {index: f"{index + 1:02d}｜{item.get('label') or ''}"
            for index, item in enumerate(items[:200])}


def _ellipsis(session, state: dict, item: dict, clip_id: str, refresh, dialog) -> None:
    with ui.button("⋯", color=None).props("dense flat no-caps").classes(
            "w-9 shrink-0"):
        with ui.menu():
            ui.label("快速設定本段時長").classes("text-[11px] wb-muted px-2")
            with ui.row().classes("gap-1 px-2"):
                for duration in QUICK_DURATIONS:
                    ui.button(f"{duration}s", on_click=_quick_duration(
                        session, state, clip_id, duration, refresh)).props("dense flat")
            ui.separator()
            ui.button("打開影片目錄", on_click=_open_video_dir(item)).props(
                "dense flat no-caps align=left w-full")
            has_video = bool(item.get("video_exists"))
            ui.button("刪除本地視頻", on_click=_delete_video_picker(
                session, state, item, clip_id, refresh, dialog)).props(
                "dense flat no-caps align=left w-full color=negative"
                + ("" if has_video else " disable"))
            if not has_video:
                ui.label("這一段沒有指定影片來源").classes(
                    "text-[11px] wb-muted px-2 whitespace-normal break-words")


def _delete_video_picker(session, state: dict, item: dict, clip_id: str, refresh,
                         dialog):
    """開確認彈窗；確認後刪單檔（core 判存在性／白名單，UI 不碰檔案）。"""
    section = str(state.get("section") or "main")

    async def on_confirm():
        paths_ = dict(session.paths() or {})
        if not paths_:
            return "尚未選擇存檔"
        result = await widgets.run_task(
            session, "刪除本地視頻", danger_ops.delete_clip_video,
            paths_, section, clip_id)
        if not result["ok"]:
            return result["error"] or False
        outcome = result["result"] or {}
        if not outcome.get("ok"):
            return str(outcome.get("error") or "刪除失敗")
        session.log(f"刪除本地視頻：{outcome.get('path') or clip_id}", "ok")
        widgets.notify_safe("已刪除本地視頻檔", type="positive")
        status.forget(session)
        await edit_panels.refresh_selection(session, state, refresh)
        if widgets.ui_alive():
            ui.run_javascript(
                "window.chugenLoadPlayer && window.chugenLoadPlayer(%s, %d);"
                % (json.dumps(state["section"]), int(state["idx"])))
        return True

    def on_delete() -> None:
        raw = str(item.get("_video") or "")
        name = raw.replace("\\", "/").rsplit("/", 1)[-1] or clip_id or "（未指定）"
        dialog.open(
            title="刪除本地視頻？",
            body=(f"目標檔名：{name}\n"
                  "只刪這一個影片檔（不會改剪輯設定）；刪掉後這一段會變成"
                  "「沒有指定影片來源」，不可撤銷。"),
            on_confirm=on_confirm)

    return on_delete


def _quick_duration(session, state: dict, clip_id: str, duration: int, refresh):
    async def on_quick() -> None:
        section = state["section"]
        if not clip_id:
            ui.notify("請先在下方時間軸選定一段", type="warning")
            return
        result = await widgets.run_task(
            session, f"設為 {duration}s", clip_edit_ops.set_range,
            dict(session.paths() or {}), section, clip_id, duration=duration)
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


# ---------------------------------------------------------------- Source tab（可刷新）
def _source_block(session, item: dict) -> None:
    raw = str(item.get("_video") or "")
    target = paths.resolve_data_path(raw) if raw else ""
    url = session.media_url(target) if target else ""
    # 存在性由 core `list_clips` 的 `video_exists` 回報（UI 不准自己 os.path.exists）；
    # 檔案被刪／指向不存在時不再掛一個空黑框，直接顯示原因。
    if item.get("video_exists") and url:
        ui.html(f'<video controls preload="metadata" style="width:100%;background:#000;'
                f'border-radius:8px" src="{url}"></video>')
        ui.label(os.path.basename(target)).classes("text-[11px] wb-muted")
    else:
        ui.label("這一段沒有指定影片來源（回 ② 準備頁換源）。").classes("text-xs wb-muted")


__all__ = ["PLAYER_STAGE_HTML", "QUICK_DURATIONS", "monitor_card"]
