"""④ 匯出：逐段狀態、畫面參數、烘焙／渲染／拼接、成片。

對照舊版 `st_pages/6_Compostie_Videos.py`：覆蓋／只渲染片段／碼率／編碼器／過渡這些
渲染參數，存檔層入口在 `core.settings_ops.read_render_settings`／`apply_render_settings`
（寫回 `global_config.yaml`，無關的鍵原樣保留）。表單初值一律來自 core，不在此寫死；
其中編碼器與亮度是新增的全域鍵，渲染器端還沒接（`export_ops._render_params` 仍實探
編碼器、亮度仍以存檔 `customization.json` 的 `darkness` 為準），卡片上照實標示。
真正能跑的是烘焙、渲染、拼接與一鍵出片（全部 core 入口）。
"""
from __future__ import annotations

from nicegui import ui

from core import export_ops, settings_ops
from core.contracts import CoreError, NotReady
from core.paths import open_file_explorer
from ui_nicegui import shell, status, widgets

FILTERS = ("全部", "要渲染", "可沿用", "缺檔")


def register(session) -> None:
    @ui.page("/export")
    async def export_page():
        with shell.frame("④ 匯出", session=session, active="/export"):
            state = {"plan": {}, "filter": "全部", "force": False, "limit": None,
                     "threads": 4, "lines": [], "params": {}, "params_error": ""}

            @ui.refreshable
            async def plan_block() -> None:
                paths = session.paths()
                if not paths:
                    widgets.empty("尚未選擇存檔", "先到「① 存檔」建立或載入一份")
                    return
                plan = state["plan"]
                if not plan:
                    loaded = await widgets.run_task(
                        session, "讀匯出計畫", export_ops.plan, dict(paths),
                        force=bool(state["force"]))
                    if not loaded["ok"]:
                        ui.label(f"計畫讀取失敗：{loaded['error']}").classes(
                            "text-xs text-red-300")
                        return
                    plan = loaded["result"] or {}
                    state["plan"] = plan
                _plan_card(plan)
                _items_block(session, state, plan, plan_block, result_block)

            @ui.refreshable
            def result_block() -> None:
                if not state["lines"]:
                    return
                with widgets.card():
                    ui.label("結果").classes("text-sm font-bold")
                    for line in state["lines"]:
                        ui.label(line).classes("text-xs")

            await plan_block()
            loaded = await widgets.run_task(session, "讀畫面參數",
                                           settings_ops.read_render_settings)
            if loaded["ok"]:
                state["params"] = loaded["result"] or {}
            else:
                state["params_error"] = loaded["error"]
            _params_card(session, state, plan_block, result_block)
            _actions(session, state, plan_block, result_block)
            result_block()
            widgets.watch_save(session, _reset(state, plan_block, result_block))


def _plan_card(plan: dict) -> None:
    with widgets.card():
        with ui.row().classes("w-full items-center gap-2"):
            ui.label("匯出計畫").classes("text-sm font-bold")
            ui.space()
            output = str(plan.get("output") or "")

            def on_open() -> None:
                open_file_explorer(output or str(plan.get("clips_dir") or ""))

            ui.button("打開輸出文件夾", on_click=on_open).props("dense flat")
        widgets.stat_row([
            ("片段", plan.get("clips_total", 0)),
            ("可沿用", plan.get("fresh", 0)),
            ("要重渲", plan.get("to_render", 0)),
            ("缺檔", plan.get("missing", 0)),
            ("估計耗時", widgets.clock_text(plan.get("estimated_seconds"))),
            ("成片時長", widgets.clock_text(plan.get("duration_total"))),
        ])
        resolution = "×".join(str(x) for x in (plan.get("resolution") or [])) or "—"
        ui.label(f"階段：{plan.get('stage_label') or plan.get('stage') or '—'}"
                 f"｜模式 {plan.get('mode') or ''}｜編碼 {plan.get('encoder') or ''}"
                 f"｜{resolution}｜bitrate {plan.get('bitrate') or ''}").classes(
            "text-xs wb-muted")
        transitions = plan.get("transitions") or {}
        ui.label(f"過渡：{'開' if transitions.get('enabled') else '關'}"
                 f"（{transitions.get('duration', 0)} 秒）").classes("text-xs wb-muted")
        ui.label(f"輸出：{plan.get('output') or '（還沒有成片）'}").classes("text-[11px] wb-muted")
        for line in (plan.get("details") or [])[:4]:
            ui.label(f"· {line}").classes("text-[11px] wb-muted")


def _params_card(session, state: dict, plan_block, result_block) -> None:
    """「改畫面參數」表單：初值全部來自 `settings_ops.read_render_settings()`。

    保存成功 → 清掉 `state["plan"]` 再 refresh `plan_block`（只重畫計畫與逐段表，不整頁重繪）；
    失敗 → CoreError 的人話由 `widgets.run_task` 直接跳通知，同時留一行在結果卡上。
    """
    values = state["params"]
    with widgets.card():
        ui.label("畫面參數（存進 global_config.yaml）").classes("text-sm font-bold")
        if not values:
            ui.label(f"讀不到目前的畫面參數：{state.get('params_error') or '內容不完整'}"
                     ).classes("text-xs text-red-300")
            return
        low, high = settings_ops.RENDER_BITRATE_RANGE
        dim, bright = settings_ops.RENDER_BRIGHTNESS_RANGE
        choices = {item["codec"]: item["label"]
                   for item in settings_ops.render_encoder_choices()}
        resolution = list(values.get("resolution") or [])
        with ui.row().classes("items-center gap-3 flex-wrap"):
            width = ui.number("寬", value=resolution[0] if resolution else None,
                              min=16, step=2, precision=0).classes("w-24")
            height = ui.number("高", value=resolution[1] if len(resolution) > 1 else None,
                               min=16, step=2, precision=0).classes("w-24")
            bitrate = ui.number("碼率 (kbps)", value=values.get("bitrate"), min=low,
                                max=high, step=100, precision=0).classes("w-32")
            brightness = ui.number("背景亮度", value=values.get("brightness"), min=dim,
                                   max=bright, step=0.05).classes("w-32")
        with ui.row().classes("items-center gap-3 flex-wrap"):
            trans_on = ui.switch("啟用過渡", value=bool(values.get("trans_enabled")))
            trans_time = ui.number("過渡時長 (秒)", value=values.get("trans_duration"),
                                   min=0, step=0.1).classes("w-32")
            encoder = ui.select(choices, value=str(values.get("encoder") or ""),
                                label="編碼器").classes("w-96")

        async def on_save_params() -> None:
            result = await widgets.run_task(
                session, "保存畫面參數", settings_ops.apply_render_settings,
                _param_payload(width, height, bitrate, trans_on, trans_time, encoder,
                               brightness))
            if not result["ok"]:
                state["lines"] = [f"保存畫面參數失敗：{result['error']}"]
            else:
                state["params"] = result["result"] or {}
                state["plan"] = {}  # 參數變了，計畫要重讀（指紋會跟著變）
                state["lines"] = [_params_line(state["params"])]
                if widgets.ui_alive():
                    ui.notify("畫面參數已保存", type="positive")
            if not widgets.ui_alive():
                return
            result_block.refresh()
            await plan_block.refresh()

        with ui.row().classes("items-center gap-2 flex-wrap"):
            ui.button("保存畫面參數", on_click=on_save_params).props("outline")
        widgets.note("分辨率／碼率／過渡存檔後立刻進匯出計畫；編碼器與亮度目前只記錄"
                     "（渲染器仍實探編碼器，亮度以存檔 customization.json 的 darkness 為準）。")
        widgets.note("保存會由 core 整份重寫 global_config.yaml（鍵值保留，既有註解不保留）。")


def _param_payload(width, height, bitrate, trans_on, trans_time, encoder,
                   brightness) -> dict:
    """控件值 → `apply_render_settings` 的入參（型別不在此收斂：驗證與人話由 core 出）。"""
    return {
        "resolution": [width.value, height.value],
        "bitrate": bitrate.value,
        "trans_enabled": bool(trans_on.value),
        "trans_duration": trans_time.value,
        "encoder": str(encoder.value or ""),
        "brightness": brightness.value,
    }


def _params_line(values: dict) -> str:
    resolution = "×".join(str(value) for value in (values.get("resolution") or []))
    return (f"畫面參數已保存：{resolution or '—'}｜碼率 {values.get('bitrate')} kbps"
            f"｜過渡 {'開' if values.get('trans_enabled') else '關'} "
            f"{values.get('trans_duration')} 秒"
            f"｜編碼器 {values.get('encoder') or '自動'}"
            f"｜亮度 {values.get('brightness')}")


def _items_block(session, state: dict, plan: dict, refresher, result_block) -> None:
    items = list(plan.get("items") or [])
    with widgets.card():
        with ui.row().classes("items-center gap-2 flex-wrap"):
            ui.label("逐段狀態").classes("text-sm font-bold")
            for name in FILTERS:
                widgets.chip(f"{name} {_count(state, plan, name)}",
                             state["filter"] == name,
                             _filter_picker(state, name, refresher))
            ui.label(f"顯示 {len(_filtered(state, plan))}／{len(items)}").classes(
                "text-xs wb-muted")
        table = ui.table(columns=[
            {"name": "name", "label": "片段", "field": "name", "align": "left"},
            {"name": "section", "label": "段落", "field": "section", "align": "left"},
            {"name": "duration", "label": "時長", "field": "duration", "align": "right"},
            {"name": "status", "label": "狀態", "field": "status", "align": "left"},
        ], rows=_filtered(state, plan), row_key="name", selection="multiple",
            pagination=12).props("dense flat").classes("w-full")
        with ui.row().classes("items-center gap-2 flex-wrap"):
            force_selected = ui.switch("覆蓋已存在的選中片段", value=False)
            ui.button("渲染選中片段",
                      on_click=_render_selected(session, state, table, force_selected,
                                                refresher, result_block)).props("outline")
            widgets.note("在上面勾選要（重）渲的段落，可多選；只渲勾中的，編號與背景起點照完整順序。")


def _render_selected(session, state: dict, table, force_switch, refresher, result_block):
    """「渲染選中片段」：把勾選列的 name 清單交給 `render_clips(keys=...)`。"""
    async def on_render_selected() -> None:
        names = [str((row or {}).get("name") or "") for row in (table.selected or [])]
        names = [name for name in names if name]
        if not names:
            ui.notify("先在表裡勾選要渲染的片段", type="warning")
            return
        await _run(session, state, f"渲染選中 {len(names)} 段", export_ops.render_clips,
                   refresher, result_block, force=bool(force_switch.value), keys=names)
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
        await refresher.refresh()
    return on_filter


def _reset(state: dict, plan_block, result_block) -> None:
    async def on_save_changed() -> None:
        state["plan"] = {}
        state["lines"] = []
        result_block.refresh()
        await plan_block.refresh()
    return on_save_changed


def _actions(session, state: dict, plan_block, result_block) -> None:
    with widgets.card():
        ui.label("執行").classes("text-sm font-bold")
        with ui.row().classes("items-center gap-3 flex-wrap"):
            force = ui.switch("忽略快取重做", value=False)
            limit = ui.number("只渲前 N 段（留空＝全部）", value=None, min=1,
                              precision=0).classes("w-56")
            threads = ui.number("檢查執行緒", value=4, min=1, max=8,
                                precision=0).classes("w-32")
        state["threads"] = 4

        async def on_bake() -> None:
            await _run(session, state, "烘焙", export_ops.bake_backgrounds,
                       plan_block, result_block, force=bool(force.value))

        async def on_render() -> None:
            await _run(session, state, "渲染片段", export_ops.render_clips,
                       plan_block, result_block, force=bool(force.value),
                       limit=widgets.int_or_none(limit.value),
                       threads=int(threads.value or 4))

        async def on_combine() -> None:
            await _run(session, state, "拼接成片", export_ops.combine,
                       plan_block, result_block)

        async def on_all() -> None:
            await _run(session, state, "一鍵出片", export_ops.export_all,
                       plan_block, result_block, force=bool(force.value))

        with ui.row().classes("items-center gap-2 flex-wrap"):
            ui.button("一鍵出片", on_click=on_all).props("unelevated color=primary")
            ui.button("烘焙底圖", on_click=on_bake).props("outline")
            ui.button("渲染片段", on_click=on_render).props("outline")
            ui.button("拼接成片", on_click=on_combine).props("outline")
        widgets.note("渲染有片段失敗就不會拼接（core 的既定語義）；失敗清單會原樣列在下面。")


async def _run(session, state: dict, label: str, fn, plan_block, result_block,
               **kwargs) -> None:
    paths = session.paths()
    if not paths:
        ui.notify("尚未選擇存檔", type="warning")
        return
    session.log(f"{label}：開始", "run")
    result = await widgets.run_task(session, label, fn, dict(paths), **kwargs)
    alive = widgets.ui_alive()
    if result["ok"]:
        state["lines"] = _lines(label, result["result"] or {})
        session.log(f"{label}：完成", "ok")
        if alive:
            ui.notify(f"{label}完成", type="positive")
    else:
        state["lines"] = [f"{label}失敗：{result['error']}"]
    status.forget(session)
    state["plan"] = {}
    if not alive:
        return
    result_block.refresh()
    await plan_block.refresh()


def _lines(label: str, result: dict) -> list:
    out = [f"{label}｜" + "｜".join(
        f"{key} {result[key]}" for key in ("ok", "total", "failed", "segments")
        if isinstance(result.get(key), (int, str)) and result[key] != "")]
    if result.get("output"):
        out.append(f"成片：{result['output']}")
    if result.get("duration"):
        out.append(f"時長：{widgets.clock_text(result['duration'])}")
    for item in (result.get("failed_items") or [])[:6]:
        out.append(f"失敗：{item}")
    for item in (result.get("warnings") or [])[:6]:
        out.append(f"警告：{item}")
    for step in (result.get("steps") or []):
        mark = "ok" if step.get("ok") else ("skipped" if step.get("skipped") else "failed")
        out.append(f"{step.get('step')}: {mark} {step.get('error') or ''}".strip())
    return out


__all__ = ["register"]
