"""④ 匯出「畫面參數」子面板：`global_config.yaml` 的渲染鍵＋當前存檔的背景亮度。

從 `export.py` 拆出來，讓那支頁面留在 400 行守門線內。邊界與職責：

- **取值與寫回全部走 core**：`core.settings_ops.read_render_settings`／
  `render_encoder_choices`／`apply_render_settings`（寫 `global_config.yaml`）；
  背景亮度走 `read_customization`／`update_customization`（寫當前存檔的
  `customization.json["darkness"]`）。本檔不開檔、不解析 JSON。
- `read_form` 是**阻塞讀**（`render_encoder_choices` 會叫 `probe_hw_encoders()` 實探，
  那會 spawn ffmpeg），呼叫端必須用 `await widgets.run_task(session, ..., read_form, paths)`
  在後台跑，**不准**在頁面構建期同步呼叫。
- 背景亮度綁「當前存檔」的 `customization.json["darkness"]`（唯一真源；`VIDEO_BRIGHTNESS`
  是已刪除的死鍵）。存檔還沒有這份樣式檔時控件禁用並提示「先在 ② 準備套用模板」，
  本檔不代寫預設樣式檔（那會讓渲染器失去 `themes`）。
- 保存成功後由呼叫端傳進來的 `plan_block` 刷新計畫、`result_block` 顯示結果，不整頁重繪。
"""
from __future__ import annotations

from nicegui import ui

from core import settings_ops
from core.contracts import CoreError
from ui_nicegui import i18n, widgets


def read_form(paths: dict) -> dict:
    """後台讀一次表單初值：`global_config` 參數＋編碼器選項＋存檔的 `darkness`。

    **會 spawn ffmpeg**（`render_encoder_choices` → `core.ffmpeg.probe_hw_encoders`），
    只能在 `await widgets.run_task(...)` 裡呼叫。回傳：

        {
          "settings": {...read_render_settings()},   # 五個渲染鍵
          "choices": [{"codec", "label"}, …],        # 一定包含目前保存的那個編碼器
          "darkness": 0.0 或 None,                   # None＝這份存檔還沒有 customization.json
          "darkness_available": bool,
          "darkness_hint": str,                      # 不能調的原因（人話）
        }

    `paths` 是 `session.paths()`（可能是 `{}`：還沒選存檔）。
    """
    values = settings_ops.read_render_settings()
    choices = settings_ops.render_encoder_choices(str(values.get("encoder") or ""))
    darkness, hint = _read_darkness(paths)
    return {
        "settings": values,
        "choices": choices,
        "darkness": darkness,
        "darkness_available": darkness is not None,
        "darkness_hint": hint,
    }


def _read_darkness(paths: dict) -> tuple:
    """讀當前存檔 `customization.json` 的 `darkness`；缺檔不是錯誤，是「還不能調」。

    缺鍵／壞值一律回渲染器的退讓值 0.0（`preview`／`render_cpu` 讀的是
    `float(cfg.get("darkness") or 0)`，0＝不修改）。
    """
    lang = i18n.current_lang()
    if not paths:
        return None, i18n.t("export.darkness.no_save", lang)
    try:
        style = settings_ops.read_customization(paths)
    except CoreError as exc:
        hint = (i18n.t("export.darkness.apply_theme_hint", lang)
                if exc.code == "customization_missing" else exc.message)
        return None, hint
    value = style.get("darkness")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0, ""
    return float(value), ""


def params_card(session, state: dict, plan_block, result_block) -> None:
    """「畫面參數」卡片：`global_config.yaml` 的五個鍵＋存檔的 `darkness`（背景亮度）。

    `state["form"]` 由呼叫端的 `read_form` 預先填好（初值一律來自 core，這裡不寫死）。
    保存成功 → 清 `state["plan"]` 並 refresh `plan_block`：參數變了全局指紋就變，
    但不整頁重繪；失敗的人話由 `widgets.run_task` 直接跳通知，同時留一行在結果卡。
    """
    lang = session.language
    form = state.get("form") or {}
    values = form.get("settings") or {}
    with widgets.card():
        ui.label(i18n.t("export.params.title", lang)).classes("text-sm font-bold")
        if not values:
            ui.label(i18n.t("export.params.read_failed", lang,
                            error=state.get("form_error")
                            or i18n.t("export.params.incomplete", lang))
                     ).classes("text-xs wb-err")
            return
        low, high = settings_ops.RENDER_BITRATE_RANGE
        choices = {item["codec"]: item["label"] for item in form.get("choices") or []}
        resolution = list(values.get("resolution") or [])
        with ui.row().classes("items-center gap-3 flex-wrap"):
            width = ui.number(i18n.t("export.params.width", lang),
                              value=resolution[0] if resolution else None,
                              min=16, step=2, precision=0).classes("w-24")
            height = ui.number(i18n.t("export.params.height", lang),
                               value=resolution[1] if len(resolution) > 1 else None,
                               min=16, step=2, precision=0).classes("w-24")
            bitrate = ui.number(i18n.t("export.params.bitrate", lang),
                                value=values.get("bitrate"), min=low,
                                max=high, step=100, precision=0).classes("w-32")
        with ui.row().classes("items-center gap-3 flex-wrap"):
            trans_on = ui.switch(i18n.t("export.params.trans_enabled", lang),
                                 value=bool(values.get("trans_enabled")))
            trans_time = ui.number(i18n.t("export.params.trans_duration", lang),
                                   value=values.get("trans_duration"),
                                   min=0, step=0.1).classes("w-32")
            encoder = ui.select(choices, value=str(values.get("encoder") or ""),
                                label=i18n.t("export.params.encoder", lang)).classes("w-96")
        darkness = _darkness_row(form, lang)

        async def on_save_params() -> None:
            result = await widgets.run_task(
                session, i18n.t("export.params.task.save", lang),
                settings_ops.apply_render_settings,
                _payload(width, height, bitrate, trans_on, trans_time, encoder))
            if not result["ok"]:
                state["lines"] = [i18n.t("export.params.save_failed", lang,
                                         error=result["error"])]
            else:
                state["form"] = dict(state.get("form") or {},
                                     settings=result["result"] or {})
                state["plan"] = {}
                state["lines"] = [_params_line(result["result"] or {}, lang)]
                if widgets.ui_alive():
                    ui.notify(i18n.t("export.params.saved", lang), type="positive")
            if not widgets.ui_alive():
                return
            result_block.refresh()
            await plan_block.refresh()

        with ui.row().classes("items-center gap-2 flex-wrap"):
            ui.button(i18n.t("export.params.save", lang),
                      on_click=on_save_params).props("outline")
            if form.get("darkness_available"):
                ui.button(i18n.t("export.darkness.save", lang),
                          on_click=darkness_saver(session, state, darkness, plan_block,
                                                  result_block)).props("outline")
        widgets.note(i18n.t("export.params.note_fingerprint", lang))
        widgets.note(i18n.t("export.params.note_rewrite", lang))


def _darkness_row(form: dict, lang: str):
    """背景亮度控件（存檔 `customization.json["darkness"]`）；回控件本身供保存用。

    沒有樣式檔的存檔 → 控件禁用＋人話提示：亮度是「這份存檔」的屬性，沒套模板時寫不進去，
    假裝能調只會讓使用者白按一次。
    """
    available = bool(form.get("darkness_available"))
    dim, bright = settings_ops.DARKNESS_RANGE
    with ui.row().classes("items-center gap-3 flex-wrap"):
        darkness = ui.number(i18n.t("export.darkness.label", lang),
                             value=float(form.get("darkness") or 0.0),
                             min=dim, max=bright, step=0.05).classes("w-32")
        if not available:
            darkness.disable()
        hint = str(form.get("darkness_hint") or "").strip()
        if hint:
            widgets.note(i18n.t("export.darkness.unavailable", lang, hint=hint))
    widgets.note(i18n.t("export.darkness.note", lang))
    return darkness


def _payload(width, height, bitrate, trans_on, trans_time, encoder) -> dict:
    """控件值 → `apply_render_settings` 的入參（型別不在此收斂：驗證與人話由 core 出）。"""
    return {
        "resolution": [width.value, height.value],
        "bitrate": bitrate.value,
        "trans_enabled": bool(trans_on.value),
        "trans_duration": trans_time.value,
        "encoder": str(encoder.value or ""),
    }


def _params_line(values: dict, lang: str) -> str:
    resolution = "×".join(str(value) for value in (values.get("resolution") or []))
    return i18n.t(
        "export.params.saved_line", lang,
        resolution=resolution or "—",
        bitrate=values.get("bitrate"),
        transition=i18n.t("common.on" if values.get("trans_enabled")
                          else "common.off", lang),
        duration=values.get("trans_duration"),
        encoder=values.get("encoder") or i18n.t("export.params.encoder_auto", lang))


def darkness_saver(session, state: dict, number, plan_block, result_block):
    """產生「保存背景亮度」的具名回呼（寫當前存檔的 `darkness`，不碰 global_config）。"""

    async def on_save_darkness() -> None:
        lang = session.language
        paths = session.paths()
        if not paths:
            ui.notify(i18n.t("common.no_save", lang), type="warning")
            return
        result = await widgets.run_task(
            session, i18n.t("export.darkness.task.save", lang),
            settings_ops.update_customization, dict(paths), {"darkness": number.value})
        if not result["ok"]:
            state["lines"] = [i18n.t("export.darkness.save_failed", lang,
                                     error=result["error"])]
        else:
            saved = result["result"] or {}
            state["form"] = dict(state.get("form") or {}, darkness=saved.get("darkness"),
                                 darkness_available=True, darkness_hint="")
            state["plan"] = {}
            state["lines"] = [i18n.t("export.darkness.saved_line", lang,
                                     value=saved.get("darkness"))]
            if widgets.ui_alive():
                ui.notify(i18n.t("export.darkness.saved", lang), type="positive")
        if not widgets.ui_alive():
            return
        result_block.refresh()
        await plan_block.refresh()

    return on_save_darkness


__all__ = ["read_form", "params_card", "darkness_saver"]
