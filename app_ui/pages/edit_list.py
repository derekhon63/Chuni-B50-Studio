"""③ 剪輯頁的清單式編輯器：按穩定 `clip_id` 操作，不依賴列表位置。

這裡只畫清單與事件；讀寫一律走 `core.clip_edit_ops`（讀檔→改→原子寫回）。
主軌用入出點（start／end 秒），片頭／片尾只有 duration；換影片來源在「⑤ 設定 → 逐首來源」。
"""
from __future__ import annotations

from nicegui import ui

from app_ui import widgets
from core import clip_edit_ops
from core.contracts import CoreError, NotReady

SECTIONS = {"main": "主軌", "intro": "片頭", "ending": "片尾"}


def _seconds(value):
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


async def list_panel(session, status) -> None:
    view = {"section": "main", "clip_id": ""}

    def on_section(event) -> None:
        view["section"] = event.value or "main"
        view["clip_id"] = ""
        body.refresh()

    @ui.refreshable
    async def body() -> None:
        paths = session.paths()
        if not paths:
            ui.label("尚未選擇存檔，先到「① 存檔」選一份。").classes("text-sm")
            return
        try:
            clips = await widgets.run_blocking(
                clip_edit_ops.list_clips, dict(paths), view["section"])
        except (CoreError, NotReady) as exc:
            widgets.notify_exception(exc)
            return
        ids = {clip["clip_id"] for clip in clips}
        if view["clip_id"] not in ids:
            view["clip_id"] = clips[0]["clip_id"] if clips else ""

        def mover(clip_id: str, delta: int):
            async def on_move() -> None:
                try:
                    result = await widgets.run_blocking(
                        clip_edit_ops.move_clip, dict(paths), view["section"],
                        clip_id, delta)
                except (CoreError, NotReady) as exc:
                    widgets.notify_exception(exc)
                    return
                view["clip_id"] = clip_id
                status.set_text(f"{clip_id} 移到第 {result['index'] + 1} 段")
                await body.refresh()

            return on_move

        def picker(clip_id: str):
            def on_pick() -> None:
                view["clip_id"] = clip_id
                body.refresh()

            return on_pick

        with ui.row().classes("items-center gap-2"):
            ui.select(SECTIONS, value=view["section"], label="軌道",
                      on_change=on_section).classes("w-32")
            ui.label(f"{len(clips)} 段｜順序用穩定 clip_id 指同一段").classes(
                "text-xs chugen-muted")
            ui.button("重新讀取", on_click=body.refresh).props("dense flat")

        with ui.column().classes("w-full gap-0"):
            for clip in clips:
                with ui.row().classes("w-full items-center gap-2 py-0.5"):
                    ui.label(f"{clip['index'] + 1:02d}").classes("text-xs chugen-muted w-8")
                    ui.label(clip["name"]).classes("flex-1 truncate text-sm")
                    ui.label(clip["clip_id"]).classes("text-xs chugen-muted w-44")
                    ui.label(f"{clip.get('duration') or 0}s").classes("text-xs w-14")
                    ui.button("↑", on_click=mover(clip["clip_id"], -1)).props("dense flat")
                    ui.button("↓", on_click=mover(clip["clip_id"], 1)).props("dense flat")
                    ui.button("編輯", on_click=picker(clip["clip_id"])).props("dense flat")

        selected = next((c for c in clips if c["clip_id"] == view["clip_id"]), None)
        if not selected:
            return
        with ui.card().classes("chugen-card w-full px-4 py-3 gap-2"):
            ui.label(f"編輯 {selected['clip_id']}（{selected['name']}）").classes(
                "text-sm font-bold")

            if view["section"] == "main":
                with ui.row().classes("items-center gap-2"):
                    start_input = ui.number("開始秒數", value=_seconds(selected.get("start")) or 0,
                                            min=0, precision=0).classes("w-32")
                    end_input = ui.number("結束秒數", value=_seconds(selected.get("end")) or 0,
                                          min=0, precision=0).classes("w-32")

                    async def on_apply_range() -> None:
                        start = _seconds(start_input.value)
                        end = _seconds(end_input.value)
                        if start is None or end is None:
                            ui.notify("起止秒數要是整數", type="warning")
                            return
                        try:
                            result = await widgets.run_blocking(
                                clip_edit_ops.set_range, dict(paths), view["section"],
                                selected["clip_id"], start=start, end=end)
                        except (CoreError, NotReady) as exc:
                            widgets.notify_exception(exc)
                            return
                        status.set_text(f"{selected['clip_id']} 改為 "
                                        f"{result['start']}–{result['end']} 秒")
                        await body.refresh()

                    ui.button("套用起止", on_click=on_apply_range).props("dense")
            else:
                with ui.row().classes("items-center gap-2"):
                    duration_input = ui.number("秒數",
                                               value=_seconds(selected.get("duration")) or 1,
                                               min=1, precision=0).classes("w-28")

                    async def on_apply_duration() -> None:
                        duration = _seconds(duration_input.value)
                        if not duration:
                            ui.notify("秒數要是整數", type="warning")
                            return
                        try:
                            result = await widgets.run_blocking(
                                clip_edit_ops.set_range, dict(paths), view["section"],
                                selected["clip_id"], duration=duration)
                        except (CoreError, NotReady) as exc:
                            widgets.notify_exception(exc)
                            return
                        status.set_text(f"{selected['clip_id']} 改為 {result['duration']} 秒")
                        await body.refresh()

                    ui.button("套用秒數", on_click=on_apply_duration).props("dense")

            ui.label(f"目前影片：{selected.get('video') or '（空）'}").classes(
                "text-xs chugen-muted")
            ui.label("換影片來源：⑤ 設定 → 逐首來源（本機檔或貼連結）。").classes(
                "text-xs chugen-muted")

    await body()
    widgets.watch_save(session, body)


__all__ = ["list_panel"]
