"""③ 剪輯頁：時間軸元件 ＋ 監視器 ＋ 播放器。

這一層只做版面與事件線路；資料在 core，時間軸事件走 `/api/edit/event`（app_ui/edit_api），
監視器走 `/api/preview/frame`，播放器資料走 `/api/player/payload`。

時間軸前端資產在 `web/components/timeline.{css,js,html}`：由 `core.frontend_assets`
讀成字串再注入（app_ui 不直接開檔）；JS 對 `#nle-host` 掛載，事件由 JS 直接 POST 回後端，
回應帶新 payload 就地重繪，所以拖曳／剪開之後不用整頁重載。頁面另一邊用 0.6 秒輪詢把
「目前選取」同步到監視器與播放器（單一使用者本機工具，輪詢比跨層事件簡單可靠）。

切換存檔只留在 ① 頁；這裡跟著 `session` 的目前存檔走，換存檔會自動重掛時間軸。
"""
from __future__ import annotations

import json
import time

from nicegui import ui

from app_ui import nav
from app_ui.pages import edit_list
from core import frontend_assets, timeline_ops
from core.contracts import CoreError, NotReady

PLAYER_JS = r"""
window.chugenLoadPlayer = async function (section, index) {
  const video = document.getElementById('chugen-player');
  const still = document.getElementById('chugen-still');
  if (!video || !still) return;
  try {
    const resp = await fetch(`/api/player/payload?section=${encodeURIComponent(section)}&index=${index}`);
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    const payload = await resp.json();
    const clip = (payload.clips || [])[payload.current];
    if (!clip) return;
    if (clip.src) {
      still.style.display = 'none';
      video.style.display = 'block';
      if (video.dataset.src !== clip.src) {
        video.dataset.src = clip.src;
        video.src = clip.src;
        video.onloadedmetadata = () => {
          try { video.currentTime = Number(clip.in || 0); } catch (e) {}
        };
      }
      video.play().catch(() => {});
    } else if (clip.still) {
      video.pause();
      video.style.display = 'none';
      still.style.display = 'block';
      still.src = clip.still;
    } else {
      video.style.display = 'none';
      still.style.display = 'none';
    }
  } catch (err) {
    console.warn('[player]', err);
  }
};

window.chugenRefreshTimeline = async function () {
  try {
    const resp = await fetch('/api/edit/state');
    const data = await resp.json();
    if (data && data.ok && data.payload) {
      window.chugenTimeline.update(data.payload);
      return true;
    }
    if (data && data.message) window.__chugenToast ? window.__chugenToast(data.message) : console.warn(data.message);
  } catch (err) {
    console.warn('[refresh]', err);
  }
  return false;
};
"""


def _summary_text(session) -> str:
    paths = session.paths()
    if not paths:
        return ""
    try:
        config = timeline_ops.load_video_config(paths["video_config"])
        summary = timeline_ops.calc_timeline_summary(config)
    except (CoreError, NotReady) as exc:
        return f"讀取時間軸失敗：{exc}"
    except Exception as exc:  # noqa: BLE001 - 頁面統計不該把整頁弄掛
        return f"讀取時間軸失敗：{exc}"
    minutes, seconds = divmod(int(summary.get("total_seconds") or 0), 60)
    return (
        f"片頭 {summary.get('intro_count', 0)} 段｜主軌 {summary.get('main_count', 0)} 段｜"
        f"片尾 {summary.get('ending_count', 0)} 段｜總長 {minutes}:{seconds:02d}"
    )


def register(session, runner, media_url_for) -> None:
    """註冊 /edit 頁。session 是 app_ui.edit_api.EditSession（伺服器共用）。"""

    @ui.page("/edit")
    async def edit_page():
        with nav.frame("③ 剪輯", session=session, active="/edit"):
            mount_state = {"mounted": False}
            poll_state: dict = {"key": None, "save": None}

            def _current_payload():
                try:
                    return session.payload()
                except NotReady as exc:
                    return {"__error__": str(exc)}
                except CoreError as exc:
                    return {"__error__": exc.message}

            def _apply_payload(payload: dict) -> None:
                if "__error__" in payload:
                    ui.notify(payload["__error__"], type="warning")
                    return
                mount_state["mounted"] = True
                ui.run_javascript(
                    "window.chugenTimeline.update(%s);"
                    % json.dumps(payload, ensure_ascii=False))

            def _mount_payload(payload: dict) -> None:
                """第一次掛載（或換存檔後重新掛載）：update() 需要先 mount 過才有目標。"""
                if "__error__" in payload:
                    ui.notify(payload["__error__"], type="warning")
                    return
                mount_state["mounted"] = True
                ui.run_javascript(
                    "window.chugenTimeline.mount(document.getElementById('nle-host'), %s);"
                    % json.dumps(payload, ensure_ascii=False))

            def _clear_host() -> None:
                """讀不到時間軸時把舊畫面清掉，不要讓人以為那是新存檔的內容。"""
                ui.run_javascript(
                    "const host=document.getElementById('nle-host');"
                    "if (host) { host.innerHTML = ''; }")
                mount_state["mounted"] = False

            def refresh_inspector() -> None:
                section = session.section
                index = int(session.idx)
                sel_label.set_text(f"{section} #{index + 1}")
                stats_label.set_text(_summary_text(session))
                monitor.set_source(
                    f"/api/preview/frame?section={section}&index={index}&max_w=960"
                    f"&_={time.time():.3f}")
                ui.run_javascript(
                    f"window.chugenLoadPlayer({json.dumps(section)}, {index});")

            def on_reload() -> None:
                ui.run_javascript("window.chugenRefreshTimeline()")

            def poll() -> None:
                key = (session.username, session.save_id, session.section, session.idx,
                       session.text_seg_idx)
                if key == poll_state["key"]:
                    return
                poll_state["key"] = key
                save_now = (session.username, session.save_id)
                save_changed = save_now != poll_state["save"]
                poll_state["save"] = save_now
                payload = _current_payload()
                if "__error__" in payload:
                    hint_label.set_text(payload["__error__"])
                    if save_changed:
                        _clear_host()
                    return
                hint_label.set_text("")
                if not mount_state["mounted"]:
                    _mount_payload(payload)
                elif save_changed:
                    _apply_payload(payload)
                refresh_inspector()

            with ui.tabs().classes("w-full") as tabs:
                timeline_tab = ui.tab("時間軸")
                list_tab = ui.tab("清單（clip_id）")

            def on_tab_change(event) -> None:
                """從清單改完順序／起止回來時，時間軸要重讀，不然看到的是舊資料。"""
                if event.value == timeline_tab:
                    ui.run_javascript("window.chugenRefreshTimeline()")

            tabs.on_value_change(on_tab_change)

            with ui.tab_panels(tabs, value=timeline_tab).classes("w-full"):
                with ui.tab_panel(timeline_tab):
                    with ui.column().classes("w-full gap-2"):
                        with ui.row().classes("w-full items-center gap-3"):
                            ui.label("時間軸").classes("text-sm font-bold")
                            sel_label = ui.label("—").classes("text-xs chugen-muted")
                            stats_label = ui.label("").classes("text-xs chugen-muted")
                            ui.space()
                            ui.button("重新載入", on_click=on_reload).props("dense")
                            ui.link("切換存檔（①）", "/save").classes("text-xs")

                        hint_label = ui.label("").classes("text-xs text-amber-300")
                        ui.html('<div id="nle-host" class="w-full"></div>')

                        with ui.row().classes("w-full gap-3 items-start"):
                            with ui.column().classes("flex-1 gap-1"):
                                ui.label("監視器").classes("text-xs chugen-muted")
                                monitor = ui.image("").classes("w-full rounded")
                            with ui.column().classes("w-[520px] gap-1"):
                                ui.label("播放器").classes("text-xs chugen-muted")
                                ui.html(
                                    '<video id="chugen-player" controls preload="metadata" '
                                    'style="width:100%;display:none;background:#000;'
                                    'border-radius:8px"></video>'
                                    '<img id="chugen-still" alt="片段畫面" '
                                    'style="width:100%;display:none;border-radius:8px" />')
                with ui.tab_panel(list_tab):
                    list_status = ui.label("").classes("text-xs chugen-muted")
                    await edit_list.list_panel(session, list_status)

            # 前端資產與初始掛載
            ui.add_css(frontend_assets.read_asset("timeline.css"))
            await ui.run_javascript(frontend_assets.read_asset("timeline.js"))
            await ui.run_javascript(PLAYER_JS)
            payload = _current_payload()
            if "__error__" in payload:
                hint_label.set_text(payload["__error__"])
                ui.notify(payload["__error__"], type="warning")
            else:
                mount_state["mounted"] = True
                await ui.run_javascript(
                    "window.chugenTimeline.mount(document.getElementById('nle-host'), %s);"
                    % json.dumps(payload, ensure_ascii=False))
            refresh_inspector()
            ui.timer(0.6, poll)
