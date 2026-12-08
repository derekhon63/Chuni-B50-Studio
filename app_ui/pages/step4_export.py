"""④ 匯出頁：逐段待辦、烘焙／渲染／拼接、成片結果。

業務全部在 `core.export_ops`（`plan`／`bake_backgrounds`／`render_clips`／`combine`／
`export_all`）；這一層只畫統計與逐段表、把長任務丟執行緒池、把失敗清單原樣列出。
「渲染有段落失敗就不拼接」是 core 的既定語義，這裡不重新實作，也不吞訊息。
"""
from __future__ import annotations

from nicegui import ui

from app_ui import nav, widgets
from core import export_ops
from core.contracts import CoreError, NotReady

ITEM_COLUMNS = [
    {"name": "name", "label": "片段", "field": "name", "align": "left"},
    {"name": "section", "label": "段落", "field": "section", "align": "left"},
    {"name": "duration", "label": "時長", "field": "duration", "align": "right"},
    {"name": "status", "label": "狀態", "field": "status", "align": "left"},
]


def _bake_lines(result: dict) -> list[str]:
    lines = [f"圖檔 ok {result.get('ok', 0)}｜文字圖 {result.get('text', 0)}"
             f"｜底圖 {result.get('fullbg', 0)}"]
    for item in (result.get("failed") or [])[:6]:
        lines.append(f"失敗：{item}")
    for item in (result.get("warnings") or [])[:6]:
        lines.append(f"警告：{item}")
    return lines


def _render_lines(result: dict) -> list[str]:
    lines = [f"片段 total {result.get('total', 0)}｜ok {result.get('ok', 0)}"
             f"｜failed {result.get('failed', 0)}｜backend {result.get('backend', '')}"]
    for item in (result.get("failed_items") or [])[:8]:
        lines.append(f"失敗：{item}")
    return lines


def _combine_lines(result: dict) -> list[str]:
    lines = [f"成片：{result.get('output') or '—'}",
             f"時長 {widgets.clock_text(result.get('duration'))}"
             f"｜段數 {result.get('segments', 0)}｜口徑 {result.get('convention', '')}"]
    for item in (result.get("warnings") or [])[:6]:
        lines.append(f"警告：{item}")
    return lines


def _all_lines(result: dict) -> list[str]:
    lines = [f"整體 {'成功' if result.get('ok') else '未完成'}"
             f"｜成片 {result.get('output') or '—'}"
             f"｜時長 {widgets.clock_text(result.get('duration'))}"
             f"｜段數 {result.get('segments', 0)}"]
    for step in result.get("steps") or []:
        mark = "ok" if step.get("ok") else ("skipped" if step.get("skipped") else "failed")
        detail = f"｜{step['error']}" if step.get("error") else ""
        lines.append(f"{step.get('step')}: {mark}{detail}")
    return lines


_FORMATTERS = {
    "bake": _bake_lines,
    "render": _render_lines,
    "combine": _combine_lines,
    "all": _all_lines,
}


def register(session, runner) -> None:
    @ui.page("/export")
    async def export_page():
        with nav.frame("④ 匯出", session=session, active="/export"):
            busy = {"on": False}
            planning = {"on": False}
            outcome: dict = {"title": "", "lines": []}
            status = ui.label("").classes("text-xs chugen-muted")

            @ui.refreshable
            async def plan_block() -> None:
                paths = session.paths()
                with ui.card().classes("chugen-card w-full px-4 py-3 gap-2"):
                    if not paths:
                        ui.label("尚未選擇存檔，先到「① 存檔」選一份。").classes("text-sm")
                        return
                    try:
                        plan = await widgets.run_blocking(
                            export_ops.plan, dict(paths), force=bool(force_switch.value))
                    except NotReady as exc:
                        ui.label(f"還沒就緒：{exc}").classes("text-sm text-amber-300")
                        return
                    except CoreError as exc:
                        ui.label(f"計畫讀取失敗：{exc.message}").classes("text-sm text-red-300")
                        return
                    widgets.stat_row([
                        ("片段", plan.get("clips_total", 0)),
                        ("可沿用", plan.get("fresh", 0)),
                        ("判廢", plan.get("stale", 0)),
                        ("缺檔", plan.get("missing", 0)),
                        ("本次要渲", plan.get("to_render", 0)),
                        ("估計時長", widgets.clock_text(plan.get("estimated_seconds"))),
                        ("成片總長", widgets.clock_text(plan.get("duration_total"))),
                    ])
                    resolution = "×".join(str(x) for x in (plan.get("resolution") or [])) or "—"
                    ui.label(
                        f"階段：{plan.get('stage_label') or plan.get('stage') or '—'}"
                        f"｜模式 {plan.get('mode', '')}｜編碼 {plan.get('encoder', '')}"
                        f"｜{resolution}｜bitrate {plan.get('bitrate', '')}").classes("text-sm")
                    ui.label(f"輸出：{plan.get('output') or '（還沒有成片）'}").classes(
                        "text-xs chugen-muted")
                    for line in (plan.get("details") or [])[:6]:
                        ui.label(f"· {line}").classes("text-xs chugen-muted")
                    ui.table(columns=ITEM_COLUMNS, rows=list(plan.get("items") or []),
                             row_key="name", pagination=12).classes("w-full").props(
                        "dense flat")

            @ui.refreshable
            def result_block() -> None:
                if not outcome["lines"]:
                    return
                with ui.card().classes("chugen-card w-full px-4 py-3 gap-1"):
                    ui.label(outcome["title"] or "結果").classes("text-sm font-bold")
                    for line in outcome["lines"]:
                        ui.label(line).classes("text-xs")

            async def refresh_plan() -> None:
                """重畫計畫卡；同時間只允許一份，避免 refresh 疊加把卡片畫成兩份。"""
                if planning["on"]:
                    return
                planning["on"] = True
                try:
                    await plan_block.refresh()
                except Exception as exc:  # noqa: BLE001 - 重畫失敗不該蓋掉原始結果
                    widgets.notify_exception(exc)
                finally:
                    planning["on"] = False

            def reset_outcome() -> None:
                """換存檔時清掉上一份存檔的結果卡（不然會被當成新存檔的產物）。"""
                outcome["title"] = ""
                outcome["lines"] = []
                result_block.refresh()

            async def _run(kind: str, fn, **kwargs) -> None:
                if busy["on"]:
                    ui.notify("已經有一個工作在跑，等它結束或看下面的進度", type="warning")
                    return
                busy["on"] = True
                status.set_text(f"{kind}：執行中…（進度看下面）")
                try:
                    paths = widgets.paths_or_raise(session)
                    result = await widgets.run_blocking(fn, paths, **kwargs)
                except (CoreError, NotReady) as exc:
                    widgets.notify_exception(exc)
                    status.set_text(f"{kind}：失敗（{exc}）")
                except Exception as exc:  # noqa: BLE001 - 不讓畫面停在「執行中」的假狀態
                    widgets.notify_exception(exc)
                    status.set_text(f"{kind}：未預期錯誤（{exc}）")
                else:
                    outcome["title"] = f"{kind}結果"
                    outcome["lines"] = _FORMATTERS[kind](result)
                    result_block.refresh()
                    failed = result.get("failed") if isinstance(result.get("failed"), int) else 0
                    status.set_text(f"{kind}：完成" + (f"（{failed} 項失敗）" if failed else ""))
                    ui.notify(f"{kind}完成" + ("，有失敗項目" if failed else ""),
                              type="warning" if failed else "positive")
                finally:
                    busy["on"] = False
                    await refresh_plan()

            with ui.card().classes("chugen-card w-full px-4 py-3 gap-2"):
                with ui.row().classes("items-center gap-4"):
                    force_switch = ui.switch("忽略快取重做", value=False)
                    limit_input = ui.number("只渲前 N 段", value=None, min=1, precision=0) \
                        .classes("w-32")
                    threads_input = ui.number("檢查執行緒", value=4, min=1, max=8, precision=0) \
                        .classes("w-28")
                    ui.label("limit 是試渲用途；正式出片要再跑一次全量。").classes(
                        "text-xs chugen-muted")

                async def on_bake() -> None:
                    await _run("bake", export_ops.bake_backgrounds,
                               force=bool(force_switch.value))

                async def on_render() -> None:
                    await _run("render", export_ops.render_clips,
                               force=bool(force_switch.value),
                               limit=widgets.limit_or_none(limit_input.value),
                               threads=int(threads_input.value or 4))

                async def on_combine() -> None:
                    await _run("combine", export_ops.combine)

                async def on_all() -> None:
                    await _run("all", export_ops.export_all, force=bool(force_switch.value))

                with ui.row().classes("items-center gap-2"):
                    ui.button("重新讀計畫", on_click=refresh_plan).props("dense")
                    ui.button("烘焙", on_click=on_bake).props("dense")
                    ui.button("渲染片段", on_click=on_render).props("dense")
                    ui.button("拼接成片", on_click=on_combine).props("dense")
                    ui.button("一鍵全部", on_click=on_all).props("dense unelevated color=primary")

            await plan_block()
            result_block()
            widgets.progress_panel(session)
            widgets.watch_save(session, reset_outcome, plan_block)


__all__ = ["register"]
