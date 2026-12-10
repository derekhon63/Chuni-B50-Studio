"""③ 剪輯 Program 監視器：只掛載一次的 16:9 叠加舞台。

為什麼要獨立成一支（對應 SOP P2／暗雷一）：
`edit.py` 的 0.6 秒輪詢會用 `panels.refresh()` 同步選取；只要舞台在那個 refreshable
裡面，每次換段（含連播自動換段）都會砍掉重建 `<video id="wb-player">`，影片在換段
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

from core import clip_edit_ops, paths
from ui_nicegui import status, widgets
from ui_nicegui.pages import edit_panels

QUICK_DURATIONS = (8, 10, 12, 15)

# 單一 16:9 叠加舞台＋底部控制條的骨架（樣式在 web/components/player.css，
# 疊圖層、連播與出入點邏輯在 web/components/player.js）。id 是兩支資產的契約，改名要同時改。
# `#wb-band` 是原片進度條上的「目前 [入,出] 區間」高亮；`#wb-seq` 是整條序列連播；
# `#wb-set-in`／`#wb-set-out` 把播放頭當下位置設成入點／出點（只有有原片的正片段可用）。
PLAYER_STAGE_HTML = """
<div id="wb-stage" class="wb-stage">
  <img id="wb-stage-bg" class="wb-layer wb-cover" alt="" />
  <img id="wb-stage-board" class="wb-layer wb-cover" alt="" />
  <video id="wb-player" preload="metadata" playsinline></video>
  <img id="wb-stage-still" class="wb-layer wb-contain" alt="" />
  <img id="wb-stage-text" class="wb-layer wb-contain" alt="" />
  <div id="wb-stage-overlays" class="wb-layer"></div>
  <div id="wb-stage-empty" class="wb-stage-empty">這一段沒有可顯示的畫面（回 ② 準備換源）</div>
</div>
<div class="wb-controls">
  <button id="wb-play" class="wb-play" type="button" aria-label="播放" title="播放">▶</button>
  <button id="wb-seq" class="wb-seq" type="button" aria-label="連播"
          title="從本段開始連播整條序列（空白鍵）">▶▶ 連播</button>
  <div id="wb-seekwrap" class="wb-seekwrap">
    <div id="wb-band" class="wb-band"></div>
    <input id="wb-seek" class="wb-seek" type="range" min="0" max="1000" step="1" value="0"
           aria-label="播放進度" />
  </div>
  <span id="wb-time" class="wb-time">0.0 / 0.0s</span>
  <span id="wb-range" class="wb-range">入 — ｜ 出 —</span>
  <button id="wb-set-in" class="wb-trim" type="button" title="把播放頭位置設為入點">設入點</button>
  <button id="wb-set-out" class="wb-trim" type="button" title="把播放頭位置設為出點">設出點</button>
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
    with widgets.card(padding="px-3 py-2"):

        @ui.refreshable
        def header() -> None:
            _header_row(session, state, refresh)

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
def _header_row(session, state: dict, refresh) -> None:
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
        _ellipsis(session, state, item, clip_id, refresh)


def _jump_options(session, state: dict) -> dict:
    payload = edit_panels.safe_payload(session) or {}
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
    if url:
        ui.html(f'<video controls preload="metadata" style="width:100%;background:#000;'
                f'border-radius:8px" src="{url}"></video>')
        ui.label(os.path.basename(target)).classes("text-[11px] wb-muted")
    else:
        ui.label("這一段沒有指定影片來源（回 ② 準備換源）。").classes("text-xs wb-muted")


__all__ = ["PLAYER_STAGE_HTML", "QUICK_DURATIONS", "monitor_card"]
