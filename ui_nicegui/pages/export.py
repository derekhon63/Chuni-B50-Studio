"""④ 匯出：逐段狀態、畫面參數、烘焙／渲染／拼接、成片。

對照舊版 `st_pages/6_Compostie_Videos.py`：覆蓋／只渲染片段／碼率／編碼器／過渡這些
渲染參數，存檔層入口在 `core.settings_ops.read_render_settings`／`apply_render_settings`
（寫回 `global_config.yaml`，無關的鍵原樣保留）。表單初值一律來自 core，不在此寫死。
兩件事分開存，別再混在一起：

- 分辨率／碼率／過渡／**編碼器** → `global_config.yaml`，`export_ops._render_params`
  真的會讀（編碼器非空且合法時以 `hwaccel+codec` 指定，空字串＝自動實探）。
- **背景亮度** → 當前存檔的 `customization.json["darkness"]`
  （`settings_ops.update_customization`），那是渲染器 `eq=brightness` 的唯一真源；
  沒有樣式檔的存檔不能調（先在 ② 準備套用模板）。

表單本身在 `export_params_panel`（避免本檔超過 400 行守門線；下拉選項與亮度讀值都在
`await widgets.run_task(...)` 裡完成，不在頁面構建期同步跑 ffmpeg）。
真正能跑的是烘焙、渲染、拼接與一鍵出片（全部 core 入口）。
"""
from __future__ import annotations

from nicegui import ui

from core import export_ops
from core.contracts import CoreError, NotReady
from core.paths import open_file_explorer
from ui_nicegui import i18n, shell, status, widgets
from ui_nicegui.pages import export_params_panel

FILTERS = ("全部", "要渲染", "可沿用", "缺檔")
FILTER_KEYS = {"全部": "export.filter.all", "要渲染": "export.filter.to_render",
               "可沿用": "export.filter.fresh", "缺檔": "export.filter.missing"}
# core 的逐段狀態（fresh／stale／missing）只在表格顯示成人話，篩選仍用原始值。
STATUS_KEYS = {"fresh": "export.status.fresh", "stale": "export.status.stale",
               "missing": "export.status.missing", "ok": "export.status.ok"}


def register(session) -> None:
    @ui.page("/export")
    async def export_page():
        lang = session.language
        with shell.frame(i18n.t("export.title", lang), session=session, active="/export"):
            state = {"plan": {}, "filter": "全部", "force": False, "limit": None,
                     "threads": 4, "lines": [], "last_output": "", "form": {}, "form_error": ""}

            async def refresh_plan() -> None:
                await plan_block.refresh()
                items_block.refresh()

            async def on_export_all() -> None:
                await _run(session, state, i18n.t("export.task.all", lang),
                           export_ops.export_all,
                           _Refresher(refresh_plan), result_block, force=bool(state["force"]))

            @ui.refreshable
            async def plan_block() -> None:
                paths = session.paths()
                if not paths:
                    widgets.empty(i18n.t("common.no_save", lang),
                                  i18n.t("export.no_save_hint", lang))
                    return
                plan = state["plan"]
                if not plan:
                    loaded = await widgets.run_task(
                        session, i18n.t("export.task.plan", lang), export_ops.plan,
                        dict(paths), force=bool(state["force"]))
                    if not loaded["ok"]:
                        ui.label(i18n.t("export.plan_failed", lang,
                                        error=loaded["error"])).classes("text-xs wb-err")
                        return
                    plan = loaded["result"] or {}
                    state["plan"] = plan
                _plan_card(plan, lang, on_export_all)

            @ui.refreshable
            def items_block() -> None:
                plan = state.get("plan") or {}
                if not plan:
                    return
                _items_block(session, state, plan, refresh_plan, result_block)

            @ui.refreshable
            def result_block() -> None:
                if not state["lines"]:
                    return
                with widgets.card():
                    with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                        ui.label(i18n.t("export.result", lang)).classes("text-sm font-bold")
                        ui.space()
                        target = (
                            state.get("last_output")
                            or str((state.get("plan") or {}).get("output") or "")
                            or str((state.get("plan") or {}).get("clips_dir") or "")
                        )
                        if target:
                            def on_open_result(p: str = target) -> None:
                                open_file_explorer(p)

                            ui.button(
                                i18n.t("export.open_output", lang),
                                on_click=on_open_result,
                                color=None,
                            ).props("outline dense no-caps")
                    for line in state["lines"]:
                        ui.label(line).classes("text-xs")

            @ui.refreshable
            async def form_block() -> None:
                """畫面參數＋背景亮度表單：一次後台讀完（編碼器選項會實探 ffmpeg）。

                讀值全部在 `widgets.run_task` 裡：`render_encoder_choices` 會 spawn ffmpeg，
                不准在事件迴圈同步跑。換存檔時重讀（亮度是「這份存檔」的屬性，不能沿用）。
                """
                loaded = await widgets.run_task(session, i18n.t("export.task.form", lang),
                                                export_params_panel.read_form,
                                                dict(session.paths() or {}))
                if loaded["ok"]:
                    state["form"] = loaded["result"] or {}
                else:
                    state["form_error"] = loaded["error"]
                export_params_panel.params_card(session, state, _Refresher(refresh_plan),
                                                result_block)

            await plan_block()
            await form_block()
            _actions(session, state, _Refresher(refresh_plan), result_block)
            result_block()
            items_block()
            widgets.watch_save(session, _reset(state, _Refresher(refresh_plan), result_block),
                               form_block)


class _Refresher:
    """把無參 async 刷新包裝成具 `.refresh()` 介面的輕量轉接器。"""
    def __init__(self, fn) -> None:
        self._fn = fn

    async def refresh(self) -> None:
        await self._fn()


def _plan_card(plan: dict, lang: str, on_export_all) -> None:
    with widgets.card():
        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            ui.label(i18n.t("export.plan_title", lang)).classes("text-sm font-bold")
            ui.space()
            output = str(plan.get("output") or "")

            def on_open() -> None:
                open_file_explorer(output or str(plan.get("clips_dir") or ""))

            ui.button(i18n.t("export.open_output", lang), on_click=on_open,
                      color=None).props("outline no-caps")
            ui.button(i18n.t("export.btn.all", lang), on_click=on_export_all).props(
                "unelevated color=primary no-caps")
        widgets.stat_row([
            (i18n.t("export.stat.clips", lang), plan.get("clips_total", 0)),
            (i18n.t("export.stat.fresh", lang), plan.get("fresh", 0)),
            (i18n.t("export.stat.to_render", lang), plan.get("to_render", 0)),
            (i18n.t("export.stat.missing", lang), plan.get("missing", 0)),
            (i18n.t("export.stat.estimated", lang),
             widgets.clock_text(plan.get("estimated_seconds"))),
            (i18n.t("export.stat.duration", lang),
             widgets.clock_text(plan.get("duration_total"))),
        ])
        resolution = "×".join(str(x) for x in (plan.get("resolution") or [])) or "—"
        ui.label(i18n.t("export.stage_line", lang,
                        stage=plan.get("stage_label") or plan.get("stage") or "—",
                        mode=plan.get("mode") or "", encoder=plan.get("encoder") or "",
                        resolution=resolution,
                        bitrate=plan.get("bitrate") or "")).classes("text-xs wb-muted")
        transitions = plan.get("transitions") or {}
        ui.label(i18n.t("export.transitions", lang,
                        state=i18n.t("common.on" if transitions.get("enabled")
                                     else "common.off", lang),
                        seconds=transitions.get("duration", 0))).classes("text-xs wb-muted")
        ui.label(i18n.t("export.output_line", lang,
                        output=plan.get("output")
                        or i18n.t("export.no_output", lang))).classes("text-[11px] wb-muted")
        for line in (plan.get("details") or [])[:4]:
            ui.label(f"· {line}").classes("text-[11px] wb-muted")


def _items_block(session, state: dict, plan: dict, refresher, result_block) -> None:
    lang = session.language
    items = list(plan.get("items") or [])
    with widgets.card():
        with ui.row().classes("items-center gap-2 flex-wrap"):
            ui.label(i18n.t("export.items_title", lang)).classes("text-sm font-bold")
            for name in FILTERS:
                widgets.chip(f"{i18n.t(FILTER_KEYS[name], lang)} "
                             f"{_count(state, plan, name)}",
                             state["filter"] == name,
                             _filter_picker(state, name, refresher))
            ui.label(i18n.t("export.showing", lang, shown=len(_filtered(state, plan)),
                            total=len(items))).classes("text-xs wb-muted")
        table = ui.table(columns=[
            {"name": "name", "label": i18n.t("export.col.clip", lang),
             "field": "name", "align": "left"},
            {"name": "section", "label": i18n.t("export.col.section", lang),
             "field": "section", "align": "left"},
            {"name": "duration", "label": i18n.t("export.col.duration", lang),
             "field": "duration", "align": "right"},
            {"name": "status", "label": i18n.t("export.col.status", lang),
             "field": "status", "align": "left"},
        ], rows=_table_rows(state, plan, lang), row_key="name", selection="multiple",
            pagination=12).props(
            f'dense flat rows-per-page-label="{i18n.t("export.rows_per_page", lang)}"'
        ).classes("w-full")
        with ui.row().classes("items-center gap-2 flex-wrap"):
            force_selected = ui.switch(i18n.t("export.force_selected", lang), value=False)
            ui.button(i18n.t("export.render_selected", lang),
                      on_click=_render_selected(session, state, table, force_selected,
                                                _Refresher(refresher), result_block),
                      color=None).props("outline no-caps")
            widgets.note(i18n.t("export.select_hint", lang))


def _render_selected(session, state: dict, table, force_switch, refresher, result_block):
    """「渲染選中片段」：把勾選列的 name 清單交給 `render_clips(keys=...)`。"""
    async def on_render_selected() -> None:
        lang = session.language
        names = [str((row or {}).get("name") or "") for row in (table.selected or [])]
        names = [name for name in names if name]
        if not names:
            ui.notify(i18n.t("export.select_first", lang), type="warning")
            return
        await _run(session, state,
                   i18n.t("export.task.render_selected", lang, count=len(names)),
                   export_ops.render_clips, refresher, result_block,
                   force=bool(force_switch.value), keys=names)
    return on_render_selected


def _filtered(state: dict, plan: dict | None = None) -> list:
    plan = plan if plan is not None else state["plan"]
    items = list(plan.get("items") or [])
    if state["filter"] == "要渲染":
        return [i for i in items if i.get("status") != "fresh"]
    if state["filter"] == "可沿用":
        return [i for i in items if i.get("status") == "fresh"]
    if state["filter"] == "缺檔":
        return [i for i in items if i.get("status") == "missing"]
    return items


def _status_text(value, lang: str) -> str:
    """逐段狀態 → 表格顯示字（未知值原樣保留，避免吞掉新狀態）。"""
    raw = str(value or "")
    key = STATUS_KEYS.get(raw)
    return i18n.t(key, lang) if key else (raw or "—")


def _table_rows(state: dict, plan: dict, lang: str) -> list:
    """表格列：只把 status 換成人話，其他欄位與篩選邏輯不動。"""
    return [{**item, "status": _status_text(item.get("status"), lang)}
            for item in _filtered(state, plan)]


def _count(state: dict, plan: dict, name: str) -> int:
    saved = state["filter"]
    state["filter"] = name
    try:
        return len(_filtered(state, plan))
    finally:
        state["filter"] = saved


def _filter_picker(state: dict, name: str, refresher) -> None:
    async def on_filter() -> None:
        state["filter"] = name
        await refresher()
    return on_filter


def _reset(state: dict, plan_block, result_block) -> None:
    async def on_save_changed() -> None:
        state["plan"] = {}
        state["lines"] = []
        result_block.refresh()
        await plan_block.refresh()
    return on_save_changed


def _actions(session, state: dict, plan_block, result_block) -> None:
    lang = session.language
    with widgets.card():
        with ui.expansion(i18n.t("export.actions_advanced", lang), value=False).props(
                "dense").classes("w-full"):
            with ui.column().classes("w-full gap-2 pt-2"):
                def on_force_change(e) -> None:
                    state["force"] = bool(e.value)

                with ui.row().classes("items-center gap-3 flex-wrap"):
                    force = ui.switch(i18n.t("export.force", lang), value=bool(state["force"]),
                                      on_change=on_force_change)
                    limit = ui.number(i18n.t("export.limit", lang), value=None, min=1,
                                      precision=0).props("outlined dense").classes("w-48")
                    threads = ui.number(i18n.t("export.threads", lang), value=4, min=1, max=8,
                                        precision=0).props("outlined dense").classes("w-28")
                state["threads"] = 4

                async def on_bake() -> None:
                    await _run(session, state, i18n.t("export.task.bake", lang),
                               export_ops.bake_backgrounds,
                               plan_block, result_block, force=bool(force.value))

                async def on_render() -> None:
                    await _run(session, state, i18n.t("export.task.render", lang),
                               export_ops.render_clips,
                               plan_block, result_block, force=bool(force.value),
                               limit=widgets.int_or_none(limit.value),
                               threads=int(threads.value or 4))

                async def on_combine() -> None:
                    await _run(session, state, i18n.t("export.task.combine", lang),
                               export_ops.combine, plan_block, result_block)

                with ui.row().classes("items-center gap-2 flex-wrap"):
                    ui.button(i18n.t("export.btn.bake", lang), on_click=on_bake,
                              color=None).props("outline no-caps")
                    ui.button(i18n.t("export.btn.render", lang), on_click=on_render,
                              color=None).props("outline no-caps")
                    ui.button(i18n.t("export.btn.combine", lang), on_click=on_combine,
                              color=None).props("outline no-caps")
                widgets.note(i18n.t("export.note", lang))


async def _run(session, state: dict, label: str, fn, plan_block, result_block,
               **kwargs) -> None:
    lang = session.language
    paths = session.paths()
    if not paths:
        ui.notify(i18n.t("common.no_save", lang), type="warning")
        return
    session.log(i18n.t("widgets.log_start", lang, label=label), "run")
    result = await widgets.run_task(session, label, fn, dict(paths), **kwargs)
    alive = widgets.ui_alive()
    if result["ok"]:
        payload = result["result"] or {}
        state["last_output"] = _extract_output_path(payload)
        state["lines"] = _lines(label, payload, lang)
        session.log(i18n.t("widgets.log_done", lang, label=label), "ok")
        if alive:
            ui.notify(i18n.t("widgets.log_done", lang, label=label), type="positive")
    else:
        state["last_output"] = ""
        state["lines"] = [i18n.t("widgets.task_failed", lang, label=label,
                                 error=result["error"])]
    status.forget(session)
    state["plan"] = {}
    if not alive:
        return
    result_block.refresh()
    await plan_block.refresh()


def _extract_output_path(result: dict) -> str:
    """從任務結果（含 export_all 的 steps）提取成片或片段目錄路徑。"""
    if result.get("output"):
        return str(result["output"])
    for step in reversed(result.get("steps") or []):
        if isinstance(step, dict) and step.get("output"):
            return str(step["output"])
    if result.get("clips_dir"):
        return str(result["clips_dir"])
    return ""


def _lines(label: str, result: dict, lang: str) -> list:
    out = [f"{label}｜" + "｜".join(
        f"{key} {result[key]}" for key in ("ok", "total", "failed", "segments")
        if isinstance(result.get(key), (int, str)) and result[key] != "")]
    output_path = _extract_output_path(result)
    if output_path:
        out.append(i18n.t("export.line.output", lang, output=output_path))
    if result.get("duration"):
        out.append(i18n.t("export.line.duration", lang,
                          duration=widgets.clock_text(result["duration"])))
    for item in (result.get("failed_items") or [])[:6]:
        out.append(i18n.t("export.line.failed", lang, item=item))
    for item in (result.get("warnings") or [])[:6]:
        out.append(i18n.t("export.line.warning", lang, item=item))
    for step in (result.get("steps") or []):
        mark = "ok" if step.get("ok") else ("skipped" if step.get("skipped") else "failed")
        out.append(f"{step.get('step')}: {mark} {step.get('error') or ''}".strip())
    return out


__all__ = ["register"]
