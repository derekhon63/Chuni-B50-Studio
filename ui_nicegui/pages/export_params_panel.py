"""④ 匯出「輸出解析度」子面板：一般使用者最常調的清晰度與自訂寬高。

進階／技術向參數（編碼器、碼率、轉場開關與時長、背景亮度）已搬到 ⑤ 設定 →
「影片匯出設定」，本卡只留解析度與一個導向該分頁的輕量捷徑。邊界：

- 讀寫全部經 `core.settings_ops.read_render_settings`／`apply_render_settings`；
  本檔不開檔、不解析 JSON。
- 儲存只送 `{"resolution": [w, h]}`：`apply_render_settings` 是局部更新，
  既有 `bitrate`／`trans_enabled`／`trans_duration`／`encoder` 原樣保留。
- 事件回呼全部具名；導向設定分頁時同步寫 `session.settings_section`，
  讓 `/settings` 即使沒有 query string 也能選中「影片匯出設定」。
"""
from __future__ import annotations

from nicegui import ui

from core import settings_ops
from ui_nicegui import i18n, widgets

RESOLUTION_PRESETS = (
    ("720P", 1280, 720),
    ("1080P", 1920, 1080),
    ("2K", 2560, 1440),
    ("4K", 3840, 2160),
)


def _match_res_preset(width_val, height_val) -> str:
    try:
        w, h = int(width_val), int(height_val)
    except (TypeError, ValueError):
        return "custom"
    for label, pw, ph in RESOLUTION_PRESETS:
        if w == pw and h == ph:
            return label
    return "custom"


def read_form(paths: dict | None = None) -> dict:
    """後台讀一次表單初值（純讀 `global_config`，不 spawn ffmpeg）。

    呼叫端仍用 `await widgets.run_task(...)` 丟執行緒池，維持與其他子面板一致的
    非阻塞讀取路徑。`paths` 保留給呼叫端介面相容，解析度本身是全域設定。
    """
    return {"settings": settings_ops.read_render_settings()}


def params_card(session, state: dict, plan_block, result_block) -> None:
    """「輸出解析度」卡片：快捷選項／自訂寬高＋儲存＋進階匯出設定捷徑。"""
    lang = session.language
    form = state.get("form") or {}
    values = form.get("settings") or {}
    with widgets.card():
        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            ui.label(i18n.t("export.params.title", lang)).classes("text-sm font-bold")
            ui.space()

            def on_advanced() -> None:
                session.settings_section = "export_video"
                ui.navigate.to("/settings?section=export_video")

            ui.button(i18n.t("export.params.advanced", lang),
                      on_click=on_advanced, color=None).props("outline dense no-caps")
        if not values:
            ui.label(i18n.t("export.params.read_failed", lang,
                            error=state.get("form_error")
                            or i18n.t("export.params.incomplete", lang))
                     ).classes("text-xs wb-err")
            return

        resolution = list(values.get("resolution") or [])
        res_state = {
            "w": resolution[0] if resolution else 1920,
            "h": resolution[1] if len(resolution) > 1 else 1080,
            "preset": _match_res_preset(
                resolution[0] if resolution else 1920,
                resolution[1] if len(resolution) > 1 else 1080),
        }
        res_inputs = {"w": None, "h": None}

        with ui.element("div").classes("wb-save-subpanel"):
            @ui.refreshable
            def res_row() -> None:
                with ui.element("div").classes("wb-save-subrow"):
                    with ui.row().classes("items-center gap-2 flex-wrap"):
                        ui.label(i18n.t("export.params.res_label", lang)).classes(
                            "wb-save-field-lbl")
                        with ui.element("div").classes("wb-save-seg"):
                            for label, pw, ph in RESOLUTION_PRESETS:
                                widgets.chip(label, res_state["preset"] == label,
                                             _res_picker(res_state, label, pw, ph, res_row))
                            widgets.chip(i18n.t("export.params.res_custom", lang),
                                         res_state["preset"] == "custom",
                                         _res_picker(res_state, "custom", None, None, res_row))
                        if res_state["preset"] == "custom":
                            res_inputs["w"] = ui.number(
                                i18n.t("export.params.width", lang), value=res_state["w"],
                                min=16, step=2, precision=0).props(
                                "outlined dense").classes("w-24")
                            res_inputs["h"] = ui.number(
                                i18n.t("export.params.height", lang), value=res_state["h"],
                                min=16, step=2, precision=0).props(
                                "outlined dense").classes("w-24")
                        else:
                            res_inputs["w"] = None
                            res_inputs["h"] = None
                            ui.label(f"{res_state['w']} × {res_state['h']}").classes(
                                "text-xs wb-muted")

            res_row()

            with ui.element("div").classes("wb-save-subrow"):
                async def on_save() -> None:
                    w_val = (res_inputs["w"].value if res_inputs["w"] is not None
                             else res_state["w"])
                    h_val = (res_inputs["h"].value if res_inputs["h"] is not None
                             else res_state["h"])
                    res_state["w"], res_state["h"] = w_val, h_val
                    await _save_resolution(session, state, {"resolution": [w_val, h_val]},
                                           plan_block, result_block)

                ui.button(i18n.t("export.params.save_resolution", lang),
                          on_click=on_save).props("unelevated color=primary no-caps")

        widgets.note(i18n.t("export.params.note_resolution", lang))


async def _save_resolution(session, state: dict, payload: dict, plan_block,
                           result_block) -> None:
    """只寫解析度；其餘渲染鍵由 core 的局部更新原樣保留。"""
    lang = session.language
    result = await widgets.run_task(
        session, i18n.t("export.params.task.save_resolution", lang),
        settings_ops.apply_render_settings, payload)
    state["plan"] = {}
    if not result["ok"]:
        state["lines"] = [i18n.t("export.params.save_failed", lang,
                                 error=result["error"])]
        if widgets.ui_alive():
            result_block.refresh()
        return
    state["form"] = dict(state.get("form") or {}, settings=result["result"] or {})
    saved = result["result"] or {}
    resolution = "×".join(str(value) for value in (saved.get("resolution") or [])) or "—"
    state["lines"] = [i18n.t("export.params.resolution_saved_line", lang,
                             resolution=resolution)]
    if not widgets.ui_alive():
        return
    ui.notify(i18n.t("export.params.resolution_saved", lang), type="positive")
    result_block.refresh()
    await plan_block.refresh()


def _res_picker(res_state: dict, preset: str, pw, ph, refresher):
    def on_pick() -> None:
        res_state["preset"] = preset
        if pw is not None and ph is not None:
            res_state["w"] = pw
            res_state["h"] = ph
        refresher.refresh()
    return on_pick


__all__ = ["read_form", "params_card"]
