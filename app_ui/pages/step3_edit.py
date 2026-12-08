"""③ 剪輯頁：存檔選擇 ＋ 時間軸元件 ＋ 監視器 ＋ 播放器。

這一層只做版面與事件線路；資料在 core，時間軸事件走 `/api/edit/event`（app_ui/edit_api），
監視器走 `/api/preview/frame`，播放器資料走 `/api/player/payload`。

時間軸前端資產在 `web/components/timeline.{css,js,html}`：CSS/JS 由頁面注入，
JS 對 `#nle-host` 掛載；事件由 JS 直接 POST 回後端，回應帶新 payload 就地重繪，
所以拖曳／剪開之後不用整頁重載。頁面另一邊用 0.6 秒輪詢把「目前選取」同步到
監視器與播放器（單一使用者本機工具，輪詢比跨層事件簡單可靠）。
"""
from __future__ import annotations

import json
import pathlib
import time

from nicegui import ui

from core import save_index, timeline_ops
from core.contracts import CoreError, NotReady

WEB_COMPONENTS = pathlib.Path(__file__).resolve().parents[2] / "web" / "components"


def _asset(name: str) -> str:
    return (WEB_COMPONENTS / name).read_text(encoding="utf-8")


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


def _save_options(save_root: str) -> dict[str, str]:
    options: dict[str, str] = {}
    for entry in save_index.list_saves(root=save_root):
        key = f"{entry['username']}/{entry['save_id']}"
        options[key] = key
    return options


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


def register(session, ui_state, runner, media_url_for) -> None:
    """註冊 /edit 頁。session 是 app_ui.edit_api.EditSession（伺服器共用）。"""

    @ui.page("/edit")
    async def edit_page():
        ui.add_css(_asset("timeline.css"))
        ui.add_head_html(
            "<style>body{background:#0f1115;color:#e5e7eb}"
            ".nicegui-content{padding:0}.chugen-card{background:#161a22;border:1px solid #263041;"
            "border-radius:10px;padding:10px}"
            "</style>"
        )

        mount_state = {"mounted": False}
        poll_state: dict[str, object] = {"key": None}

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
                "window.chugenTimeline.update(%s);" % json.dumps(payload, ensure_ascii=False)
            )

        def refresh_inspector() -> None:
            section = session.section
            index = int(session.idx)
            sel_label.set_text(f"{section} #{index + 1}")
            stats_label.set_text(_summary_text(session))
            monitor.set_source(
                f"/api/preview/frame?section={section}&index={index}&max_w=960&_={time.time():.3f}"
            )
            ui.run_javascript(
                f"window.chugenLoadPlayer({json.dumps(section)}, {index});"
            )

        def poll() -> None:
            key = (session.username, session.save_id, session.section, session.idx,
                   session.text_seg_idx)
            if key != poll_state["key"]:
                poll_state["key"] = key
                refresh_inspector()

        def on_save_change(event) -> None:
            value = event.value or ""
            if "/" not in value:
                return
            username, save_id = value.split("/", 1)
            session.select_save(username, save_id)
            payload = _current_payload()
            if "__error__" not in payload:
                if mount_state["mounted"]:
                    _apply_payload(payload)
                poll_state["key"] = (session.username, session.save_id, session.section,
                                     session.idx, session.text_seg_idx)
                refresh_inspector()

        with ui.column().classes("w-full gap-2 p-3"):
            with ui.row().classes("w-full items-center gap-3"):
                ui.label("③ 剪輯").classes("text-lg font-bold")
                options = _save_options(session.root)
                ui.select(
                    options=options,
                    value=(f"{session.username}/{session.save_id}"
                           if session.username and session.save_id else None),
                    label="存檔",
                    on_change=on_save_change,
                ).classes("min-w-[300px]").props("dense outlined")
                ui.button("重新載入", on_click=lambda: ui.run_javascript("window.chugenRefreshTimeline()")) \
                    .props("dense")
                sel_label = ui.label("—").classes("text-sm opacity-80")
                stats_label = ui.label("").classes("text-sm opacity-70")

            ui.html('<div id="nle-host" class="w-full"></div>')

            with ui.row().classes("w-full gap-3 items-start"):
                with ui.column().classes("flex-1 gap-1"):
                    ui.label("監視器").classes("text-sm opacity-80")
                    monitor = ui.image("").classes("w-full rounded")
                with ui.column().classes("w-[520px] gap-1"):
                    ui.label("播放器").classes("text-sm opacity-80")
                    ui.html(
                        '<video id="chugen-player" controls preload="metadata" '
                        'style="width:100%;display:none;background:#000;border-radius:8px">'
                        "</video>"
                        '<img id="chugen-still" alt="片段畫面" '
                        'style="width:100%;display:none;border-radius:8px" />'
                    )

        # 前端資產與初始掛載
        await ui.run_javascript(_asset("timeline.js"))
        await ui.run_javascript(PLAYER_JS)
        payload = _current_payload()
        if "__error__" in payload:
            ui.notify(payload["__error__"], type="warning")
        else:
            mount_state["mounted"] = True
            await ui.run_javascript(
                "window.chugenTimeline.mount(document.getElementById('nle-host'), %s);"
                % json.dumps(payload, ensure_ascii=False)
            )
        refresh_inspector()
        ui.timer(0.6, poll)
