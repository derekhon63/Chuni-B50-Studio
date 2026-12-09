"""③ 剪輯：照舊版排版的剪輯工作台。

頁面順序照 `st_pages/4_Edit_Video_Content.py`：
  頂部狀態條 → B50 版本 →（左監視器 1.22 ／右檢查器 1.28）→ 底部全寬時間軸 → 進階／危險區域

為什麼不照 Streamlit 的交互：舊頁每次改動都 `st.rerun()` 整頁重畫；這裡
- 拖曳／剪開時間軸 → JS 直接 POST `/api/edit/event`（core 判定＋寫檔），元件就地更新；
- 選取變化由 0.6 秒輪詢同步到監視器與檢查器（只重畫上半塊，時間軸不動，不會掉掛載）；
- 改時長／換來源直接呼叫 core 存檔層入口，寫回後只重畫需要的區塊。
"""
from __future__ import annotations

import json

from nicegui import ui

from core import clip_edit_ops, frontend_assets
from ui_nicegui import shell, status, widgets
from ui_nicegui.pages import edit_panels

PLAYER_JS = r"""
window.chugenLoadPlayer = async function (section, index) {
  const video = document.getElementById('wb-player');
  const still = document.getElementById('wb-still');
  if (!video || !still) return;
  try {
    const resp = await fetch(`/api/player/payload?section=${encodeURIComponent(section)}&index=${index}`);
    if (!resp.ok) return;
    const payload = await resp.json();
    const clip = (payload.clips || [])[payload.current];
    if (!clip) return;
    if (clip.src) {
      still.style.display = 'none'; video.style.display = 'block';
      if (video.dataset.src !== clip.src) {
        video.dataset.src = clip.src; video.src = clip.src;
        video.onloadedmetadata = () => { try { video.currentTime = Number(clip.in || 0); } catch (e) {} };
      }
      video.play().catch(() => {});
    } else if (clip.still) {
      video.style.display = 'none'; still.style.display = 'block'; still.src = clip.still;
    }
  } catch (err) { console.warn('[player]', err); }
};

window.chugenUpdateTimeline = async function (payload) {
  if (window.chugenTimeline && payload) window.chugenTimeline.update(payload);
};
"""


def register(session) -> None:
    @ui.page("/edit")
    async def edit_page():
        with shell.frame("③ 剪輯", session=session, active="/edit"):
            state = {"section": "main", "idx": 0, "text_seg": 0, "clips": [],
                     "clips_key": None, "mounted": False}

            @ui.refreshable
            async def panels() -> None:
                if not session.paths():
                    widgets.empty("尚未選擇存檔", "先到「① 存檔」建立或載入一份")
                    return
                await _load_clips(session, state)
                if not widgets.ui_alive():
                    return
                edit_panels.status_bar(session, state, edit_panels.jump_to_export)
                edit_panels.version_card(session)
                refresh = _refresh(session, state, panels)
                with ui.row().classes("w-full gap-3 items-start"):
                    with ui.column().classes("w-[48%] min-w-0 gap-2"):
                        await edit_panels.monitor_card(session, state, refresh)
                    with ui.column().classes("flex-1 min-w-0 gap-2"):
                        edit_panels.inspector_card(session, state, refresh)

            await panels()
            if session.paths():
                edit_panels.timeline_card(session, state)
                edit_panels.advanced_card(session)
                _install_frontend(session, state)
                ui.timer(0.6, _poll(session, state, panels))


async def _load_clips(session, state: dict) -> None:
    key = (session.username, session.save_id, state["section"])
    if state["clips_key"] == key and state["clips"]:
        return
    result = await widgets.run_task(session, "讀片段清單", clip_edit_ops.list_clips,
                                   dict(session.paths() or {}), state["section"])
    state["clips"] = list(result["result"] or []) if result["ok"] else []
    state["clips_key"] = key


def _install_frontend(session, state: dict) -> None:
    """注入前端資產並掛載時間軸。

    一律 fire-and-forget（不 await）：頁面建構階段客戶端還沒連上，
    `await ui.run_javascript` 會等 1 秒然後丟 TimeoutError。訊息本身有順序，
    資產先送、掛載後送即可。
    """
    ui.add_css(frontend_assets.read_asset("timeline.css"))
    ui.run_javascript(frontend_assets.read_asset("timeline.js"))
    ui.run_javascript(PLAYER_JS)
    payload = edit_panels.safe_payload(session)
    if payload is None:
        return
    state["mounted"] = True
    ui.run_javascript(
        "window.chugenTimeline && window.chugenTimeline.mount("
        "document.getElementById('nle-host'), %s);"
        % json.dumps(payload, ensure_ascii=False))


def _refresh(session, state: dict, panels):
    """子面板的重畫入口：把選取同步到 session、推新 payload 給時間軸，再重畫上半塊。"""
    async def on_refresh() -> None:
        session.section, session.idx = state["section"], state["idx"]
        payload = edit_panels.safe_payload(session)
        if payload is not None:
            ui.run_javascript(
                "window.chugenUpdateTimeline(%s);" % json.dumps(payload, ensure_ascii=False))
        await panels.refresh()
    return on_refresh


def _poll(session, state: dict, panels):
    """時間軸（JS→core）改到的選取同步回監視器／檢查器；沒變就不動 DOM。"""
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
        await panels.refresh()

    return on_tick


__all__ = ["register"]
