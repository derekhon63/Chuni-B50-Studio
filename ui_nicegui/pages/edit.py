"""③ 剪輯：照舊版排版的剪輯工作台。

頁面順序照 `st_pages/4_Edit_Video_Content.py`：
  頂部狀態條 → B50 版本 →（左監視器 1.22 ／右檢查器 1.28）→ 底部全寬時間軸 → 進階／危險區域

為什麼不照 Streamlit 的交互：舊頁每次改動都 `st.rerun()` 整頁重畫；這裡
- 拖曳／剪開時間軸 → JS 直接 POST `/api/edit/event`（core 判定＋寫檔），元件就地更新；
- 選取變化由 0.6 秒輪詢同步到監視器標題列與檢查器；
- 改時長／換來源直接呼叫 core 存檔層入口，寫回後只重畫需要的區塊。

**舞台為什麼不在 `panels.refresh()` 裡（SOP P2／暗雷一）**：
`<video id="wb-player">` 一旦被 refreshable 包住，每次選取變化（含連播自動換段）
都會砍掉重建，影片在換段瞬間黑屏中斷。現在版面骨架只在頁面建構時搭一次
（`edit_player.monitor_card`），輪詢只刷新四個「可刷新把手」：
`top_panels`（狀態條／版本）、`monitor.header`（標題列）、`monitor.source`（Source tab）、
`inspector_panel`（右檢查器）。舞台元素從頭到尾只有一個。

Program 監視器的圖層全部照 `/api/player/payload` 既有欄位疊，入出點與播放控制都在
`web/components/player.js`；頁面這邊只渲染骨架並在選取變化時叫播放器換段
（`chugenSelectIfChanged` 會比對頁面側最後一次載入的段落，同一段不重複 load）。
"""
from __future__ import annotations

import inspect
import json

from nicegui import ui

from core import clip_edit_ops, frontend_assets
from ui_nicegui import shell, widgets
from ui_nicegui.pages import edit_panels, edit_player

TIMELINE_JS = r"""
window.chugenUpdateTimeline = async function (payload) {
  if (window.chugenTimeline && payload) window.chugenTimeline.update(payload);
};
// 選取同步：先用「播放器目前正在哪一段」比對，同一段不重複 load。
// 少了這道比對，連播自動換段後 0.6 秒輪詢會把剛換好的影片再重載一次，播放當場中斷。
window.chugenSelectIfChanged = function (section, idx) {
  var wantSection = String(section || 'main');
  var wantIdx = Number(idx == null ? 0 : idx);
  var player = window.chugenPlayer;
  if (player && player.current) {
    var cur = player.current();
    if (cur && cur.section === wantSection && Number(cur.idx) === wantIdx) return false;
  }
  window.__chugenSelKey = wantSection + ':' + wantIdx;
  if (player && player.load) player.load(wantSection, wantIdx);
  return true;
};
"""


def _install_assets() -> None:
    """注入前端資產（CSS＋JS），必須在舞台骨架之前呼叫。

    監視器一建好就會 fire-and-forget 叫 `chugenSelectIfChanged`／`chugenPlayer.load`；
    NiceGUI 的下行訊息有順序，資產先送才不會出現「函式還沒定義就呼叫」而整個舞台空白。
    """
    for name in ("player.css", "timeline.css"):
        ui.add_css(frontend_assets.read_asset(name))
    for name in ("timeline.js", "player.js"):
        ui.run_javascript(frontend_assets.read_asset(name))
    ui.run_javascript(TIMELINE_JS)


def register(session) -> None:
    @ui.page("/edit")
    async def edit_page():
        with shell.frame("③ 剪輯", session=session, active="/edit"):
            state = {"section": "main", "idx": 0, "text_seg": 0, "clips": [],
                     "clips_key": None, "mounted": False}
            _install_assets()
            targets: list = []

            @ui.refreshable
            async def top_panels() -> None:
                """狀態條＋B50 版本：換存檔／改片段後重畫，不含舞台。"""
                if not session.paths():
                    widgets.empty("尚未選擇存檔", "先到「① 存檔」建立或載入一份")
                    return
                await _load_clips(session, state)
                if not widgets.ui_alive():
                    return
                edit_panels.status_bar(session, state, edit_panels.jump_to_export)
                edit_panels.version_card(session)

            await top_panels()

            if session.paths():
                refresh = _refresh(session, state, targets)
                with ui.row().classes("w-full gap-3 items-start"):
                    with ui.column().classes("w-[48%] min-w-0 gap-2"):
                        monitor = edit_player.monitor_card(session, state, refresh)
                    with ui.column().classes("flex-1 min-w-0 gap-2"):

                        @ui.refreshable
                        def inspector_panel() -> None:
                            edit_panels.inspector_card(session, state, refresh)

                        inspector_panel()
                targets.extend((top_panels, monitor["header"], monitor["source"],
                                inspector_panel))
                edit_panels.timeline_card(session, state)
                edit_panels.advanced_card(session)
                _mount_timeline(session, state)
                ui.timer(0.6, _poll(session, state, targets))


async def _load_clips(session, state: dict) -> None:
    key = (session.username, session.save_id, state["section"])
    if state["clips_key"] == key and state["clips"]:
        return
    result = await widgets.run_task(session, "讀片段清單", clip_edit_ops.list_clips,
                                    dict(session.paths() or {}), state["section"])
    state["clips"] = list(result["result"] or []) if result["ok"] else []
    state["clips_key"] = key


def _mount_timeline(session, state: dict) -> None:
    """把目前 payload 掛到 `#nle-host`（時間軸資產已在 `_install_assets` 送過）。

    一律 fire-and-forget（不 await）：頁面建構階段客戶端還沒連上，
    `await ui.run_javascript` 會等 1 秒然後丟 TimeoutError。訊息本身有順序，
    `timeline_card` 的 `#nle-host` 先建、這條後送，掛得到。
    """
    payload = edit_panels.safe_payload(session)
    if payload is None:
        return
    state["mounted"] = True
    ui.run_javascript(
        "window.chugenTimeline && window.chugenTimeline.mount("
        "document.getElementById('nle-host'), %s);"
        % json.dumps(payload, ensure_ascii=False))


def _push_timeline(session) -> None:
    payload = edit_panels.safe_payload(session)
    if payload is not None:
        ui.run_javascript(
            "window.chugenUpdateTimeline(%s);" % json.dumps(payload, ensure_ascii=False))


def _push_selection(state: dict) -> None:
    """叫播放器換到目前選取的段落；頁面側去重，同一段不重載。"""
    ui.run_javascript(
        "window.chugenSelectIfChanged && window.chugenSelectIfChanged(%s, %d);"
        % (json.dumps(state["section"]), int(state["idx"])))


async def _refresh_targets(targets) -> None:
    """逐一呼叫 refreshable 的 `.refresh()`（可能是 async，一律等它跑完）。"""
    if not widgets.ui_alive():
        return
    for target in targets:
        refresher = getattr(target, "refresh", None)
        if not callable(refresher):
            continue
        result = refresher()
        if inspect.isawaitable(result):
            await result


async def _sync_panels(session, state: dict, targets) -> None:
    """選取同步的唯一出口：重讀片段清單 → 推時間軸 → 叫播放器換段 → 刷新可刷新區塊。"""
    await _load_clips(session, state)
    _push_timeline(session)
    _push_selection(state)
    await _refresh_targets(targets)


def _refresh(session, state: dict, targets):
    """子面板的重畫入口：把選取同步到 session，再走同一個同步出口。"""
    async def on_refresh() -> None:
        session.section, session.idx = state["section"], state["idx"]
        await _sync_panels(session, state, targets)
    return on_refresh


def _poll(session, state: dict, targets):
    """時間軸（JS→core）改到的選取同步回監視器標題列／Source／檢查器；沒變就不動 DOM。"""
    seen = {"key": (session.username, session.save_id, session.section, session.idx,
                    session.text_seg_idx)}

    async def on_tick() -> None:
        current = (session.username, session.save_id, session.section, session.idx,
                   session.text_seg_idx)
        if current == seen["key"]:
            return
        seen["key"] = current
        state["section"] = session.section or "main"
        state["text_seg"] = int(session.text_seg_idx or 0)
        state["idx"] = int(session.idx or 0)
        state["clips"] = []
        await _sync_panels(session, state, targets)

    return on_tick


__all__ = ["register"]
