"""③ 剪輯：時間軸（拖曳視覺）＋ 片段清單（順序／起止）＋ 檢視器（監視器、文案）。

對照舊版 `4_Edit_Video_Content.py` / `5_Edit_OpEd_Content.py` 的主線：
- 上：時間軸元件（沿用 `web/components/timeline.js`，事件走 `/api/edit/event`）
- 下：三欄工作台 —— 軌道（主軌／片頭／片尾）、片段清單、檢視器
- 檢視器：監視器合成幀、播放器、入出點（主軌即時套用）、文案分段檢視

core 目前只有「主軌」的 clip_id 存檔層入口（`core.clip_edit_ops`）；片頭／片尾的
新增、刪除、改時長，以及文案文字內容的編輯，缺相應入口 → 就地停用並標 TODO。
"""
from __future__ import annotations

import json
import time

from nicegui import ui

from core import clip_edit_ops, frontend_assets
from core.contracts import CoreError, NotReady
from ui_nicegui import shell, status, widgets

SECTIONS = {"main": "主軌", "intro": "片頭", "ending": "片尾"}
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
      video.pause(); video.style.display = 'none';
      still.style.display = 'block'; still.src = clip.still;
    }
  } catch (err) { console.warn('[player]', err); }
};
"""


def register(session) -> None:
    @ui.page("/edit")
    async def edit_page():
        with shell.frame("③ 剪輯", session=session, active="/edit"):
            state = {"section": "main", "idx": 0, "clips": [], "mounted": False,
                     "dirty": 0}

            @ui.refreshable
            async def body() -> None:
                if not session.paths():
                    widgets.empty("尚未選擇存檔", "先到「① 存檔」建立或載入一份")
                    return
                _timeline_card(session, state, body)
                with ui.row().classes("w-full gap-3 items-start"):
                    with ui.column().classes("w-[132px] gap-1"):
                        _section_rail(state, body)
                    with ui.column().classes("flex-1 gap-1"):
                        await _clip_list(session, state, body)
                    with ui.column().classes("w-[400px] gap-2"):
                        await _inspector(session, state, body)

            await body()
            ui.add_css(frontend_assets.read_asset("timeline.css"))
            await ui.run_javascript(frontend_assets.read_asset("timeline.js"))
            await ui.run_javascript(PLAYER_JS)
            await _mount(session, state)
            widgets.watch_save(session, body)


async def _mount(session, state: dict) -> None:
    payload = _payload(session)
    if payload is None:
        return
    state["mounted"] = True
    await ui.run_javascript(
        "window.chugenTimeline.mount(document.getElementById('nle-host'), %s);"
        % json.dumps(payload, ensure_ascii=False))


def _payload(session):
    try:
        return session.payload()
    except (NotReady, CoreError):
        return None


def _timeline_card(session, state: dict, body) -> None:
    with widgets.card():
        with ui.row().classes("w-full items-center gap-2"):
            ui.label("時間軸").classes("text-sm font-bold")
            summary = status.timeline_summary(session)
            text = "—"
            if summary.get("ready"):
                minutes, seconds = divmod(summary["seconds"], 60)
                text = (f"片頭 {summary['intro']}｜主軌 {summary['main']}｜片尾 {summary['ending']}"
                        f"｜總長 {minutes}:{seconds:02d}")
            ui.label(text).classes("text-xs wb-muted")
            ui.space()
            ui.link("切換存檔（①）", "/save").classes("text-xs")

            async def on_reload() -> None:
                state["clips"] = []
                ui.run_javascript("window.chugenTimeline && location.reload()")

            ui.button("重新載入", on_click=on_reload).props("dense flat")
        ui.html('<div class="w-full overflow-x-auto"><div id="nle-host" style="min-width:1200px"></div></div>')


def _section_rail(state: dict, body) -> None:
    for key, label in SECTIONS.items():
        widgets.chip(label, state["section"] == key,
                     _section_picker(state, key, body))
    widgets.todo_placeholder("新增片尾頁", "core 缺 oped 存檔層（add_oped_page 只吃 config）")


def _section_picker(state: dict, key: str, body):
    async def on_section() -> None:
        state["section"] = key
        state["idx"] = 0
        state["clips"] = []
        await body.refresh()
    return on_section


async def _load_clips(session, state: dict) -> list:
    paths = session.paths()
    if not paths:
        return []
    result = await widgets.run_task(session, "讀片段清單", clip_edit_ops.list_clips,
                                    dict(paths), state["section"])
    return list(result["result"] or []) if result["ok"] else []


async def _clip_list(session, state: dict, body) -> None:
    @ui.refreshable
    async def rows() -> None:
        if not state["clips"]:
            state["clips"] = await _load_clips(session, state)
        clips = state["clips"]
        ui.label(f"{SECTIONS[state['section']]}（{len(clips)} 段）").classes(
            "text-xs wb-muted")
        if not clips:
            widgets.empty("這條軌道還沒有片段", "回 ① 重新生成剪輯配置")
            return
        with ui.column().classes("w-full gap-0 max-h-[460px] overflow-auto"):
            for clip in clips:
                await _clip_row(session, state, clip, rows)

    async def refresh_rows() -> None:
        state["clips"] = []
        await rows.refresh()

    state["refresh_rows"] = refresh_rows
    await rows()


async def _clip_row(session, state: dict, clip: dict, refresher) -> None:
    active = clip["index"] == state["idx"]
    which = state["section"]

    async def on_pick() -> None:
        state["idx"] = clip["index"]
        session.section, session.idx = which, clip["index"]
        await _apply_inspector(session, state)

    async def on_move_up() -> None:
        await _move(session, state, clip, -1, refresher)

    async def on_move_down() -> None:
        await _move(session, state, clip, 1, refresher)

    with ui.row().classes("w-full items-center gap-1 py-1 px-1 cursor-pointer" +
                          (" wb-row-on" if active else "")).on("click", on_pick):
        ui.label(f"{clip['index'] + 1:02d}").classes("text-[11px] wb-muted w-6")
        ui.label(str(clip.get("name") or "")).classes("text-sm flex-1 truncate")
        ui.label(str(clip.get("clip_id") or "")).classes("text-[11px] wb-muted w-20")
        span = (f"{clip.get('start')}–{clip.get('end')}s" if which == "main"
                else f"{clip.get('duration')}s")
        ui.label(span).classes("text-[11px] w-24 text-right")
        if which == "main" and clip.get("clip_id"):
            ui.button("↑", on_click=on_move_up).props("dense flat")
            ui.button("↓", on_click=on_move_down).props("dense flat")


async def _move(session, state: dict, clip: dict, delta: int, refresher) -> None:
    result = await widgets.run_task(
        session, "調整順序", clip_edit_ops.move_clip, dict(session.paths() or {}),
        state["section"], clip["clip_id"], delta)
    if not result["ok"]:
        return
    state["idx"] = int((result["result"] or {}).get("index", state["idx"]))
    session.idx = state["idx"]
    status.forget(session)
    await state["refresh_rows"]()
    await _apply_inspector(session, state)


async def _apply_inspector(session, state: dict) -> None:
    payload = _payload(session)
    if payload is not None:
        await ui.run_javascript("window.chugenTimeline.update(%s);"
                                % json.dumps(payload, ensure_ascii=False))
    refresh = state.get("inspector_refresh")
    if callable(refresh):
        await refresh()


async def _inspector(session, state: dict, body) -> None:
    @ui.refreshable
    async def inspector() -> None:
        payload = _payload(session) or {}
        items = payload.get(state["section"]) or []
        if not items:
            widgets.empty("沒有選中的片段", "")
            return
        index = min(state["idx"], len(items) - 1)
        item = items[index]
        section = state["section"]
        session.section, session.idx = section, index

        ui.label("檢視器").classes("text-xs wb-muted")
        ui.image(f"/api/preview/frame?section={section}&index={index}&max_w=720"
                 f"&_={time.time():.3f}").classes("w-full rounded")
        ui.html('<video id="wb-player" controls preload="metadata" '
                'style="width:100%;display:none;background:#000;border-radius:8px"></video>'
                '<img id="wb-still" alt="片段畫面" style="width:100%;display:none;'
                'border-radius:8px" />')
        ui.run_javascript(f"window.chugenLoadPlayer({json.dumps(section)}, {index});")

        with widgets.card(padding="px-3 py-2"):
            ui.label(str(item.get("label") or "")).classes("text-sm font-bold")
            ui.label(f"clip_id：{_clip_id(session, state, index) or '—'}").classes(
                "text-[11px] wb-muted")
            ui.label(f"{item.get('sub') or ''}｜難度 {item.get('diff') or '—'}"
                     f"｜時長 {item.get('duration') or 0}s").classes("text-[11px] wb-muted")
            if section == "main":
                start = ui.number("開始秒", value=int(item.get("start") or 0), min=0,
                                  precision=0).classes("w-28")
                end = ui.number("結束秒", value=int(item.get("end") or 0), min=1,
                                precision=0).classes("w-28")

                async def on_range() -> None:
                    clip_id = _clip_id(session, state, index)
                    if not clip_id:
                        return
                    await _set_range(session, state, clip_id, start.value, end.value)

                ui.button("套用起止", on_click=on_range).props("dense")
            else:
                ui.label(f"時長 {item.get('duration') or 0} 秒").classes("text-xs")
                widgets.todo_placeholder("改片頭／片尾時長", "core 缺 oped 存檔層入口")

        with widgets.card(padding="px-3 py-2"):
            ui.label("文案").classes("text-xs wb-muted")
            segments = item.get("text_segments") or []
            if segments:
                for seg in segments[:8]:
                    ui.label(f"{seg.get('start')}–{seg.get('end')}s｜{seg.get('text_preview')}"
                             ).classes("text-[11px]")
            elif item.get("text_preview"):
                ui.label(str(item["text_preview"])).classes("text-[11px]")
            else:
                ui.label("這一段還沒有文案").classes("text-[11px] wb-muted")
            widgets.todo_placeholder("改文案／拆段／刪段", "core 缺文案存檔層入口")

        with widgets.card(padding="px-3 py-2"):
            ui.label("樣式與素材").classes("text-xs wb-muted")
            widgets.todo_placeholder("評論 & 貼圖／樣式編輯", "素材庫與樣式寫入尚未搬進 core")
            ui.link("換這首的影片來源 → ② 準備", "/prepare").classes("text-[11px]")

    state["inspector_refresh"] = inspector.refresh
    await inspector()


def _clip_id(session, state: dict, index: int) -> str:
    """目前選取段的穩定 clip_id：時間軸 payload 不帶 clip_id，改從 clip_edit_ops 的清單取。"""
    clips = state.get("clips") or []
    if 0 <= index < len(clips):
        return str(clips[index].get("clip_id") or "")
    if state["section"] == "main":
        rows = session.paths()
        if rows:
            from core import clip_edit_ops

            listed = clip_edit_ops.list_clips(dict(rows), "main")
            if 0 <= index < len(listed):
                return str(listed[index].get("clip_id") or "")
    return ""


async def _set_range(session, state: dict, clip_id: str, start, end) -> None:
    try:
        first, last = int(start), int(end)
    except (TypeError, ValueError):
        ui.notify("起止秒數要是整數", type="warning")
        return
    result = await widgets.run_task(
        session, "改起止", clip_edit_ops.set_range, dict(session.paths() or {}),
        state["section"], clip_id, start=first, end=last)
    if not result["ok"]:
        return
    ui.notify(f"{clip_id} → {first}–{last} 秒", type="positive")
    status.forget(session)
    await state["refresh_rows"]()
    await _apply_inspector(session, state)


__all__ = ["register"]
