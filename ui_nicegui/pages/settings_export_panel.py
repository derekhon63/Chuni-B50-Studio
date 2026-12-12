"""⑤ 設定「影片匯出設定」：影片編碼與轉場卡片＋音訊響度均衡卡片。

## 邊界

- 取值／寫回一律經 `core.settings_ops`，本檔不開檔、不解析 JSON。
- `render_encoder_choices()` 會真的 spawn ffmpeg 實探（`probe_hw_encoders()`），
  所以只在 `read_form()` 裡呼叫，而 `read_form()` 只能經
  `await widgets.run_task(...)` 在執行緒池跑。入口 `export_video()` 先畫骨架，
  再用一次性 timer 背景載入後重畫，頁面建構期不會同步探測。
- 儲存只送 `encoder`／`bitrate`／`trans_enabled`／`trans_duration`；
  `apply_render_settings()` 是局部更新，既有 `resolution` 原樣保留
  （解析度只在 ④ 匯出頁調）。
- 背景亮度綁「當前存檔」的 `customization.json["darkness"]`（唯一真源），
  沒有樣式檔時控件禁用並提示先在 ② 準備套用模板。
- 事件回呼全部具名；音訊卡沿用 `settings_audio_panel.audio()`。
"""
from __future__ import annotations

from nicegui import ui

from core import settings_ops
from core.contracts import CoreError
from ui_nicegui import i18n, widgets
from ui_nicegui.pages import settings_audio_panel


def read_form(paths: dict) -> dict:
    """後台讀一次表單初值：渲染參數＋編碼器選項＋存檔的 `darkness`。

    **會 spawn ffmpeg**（`render_encoder_choices` → `core.ffmpeg.probe_hw_encoders`），
    只能在 `await widgets.run_task(...)` 裡呼叫。回傳：

        {
          "settings": {...read_render_settings()},
          "choices": [{"codec", "label"}, …],
          "darkness": 0.0 或 None,
          "darkness_available": bool,
          "darkness_hint": str,
        }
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
    """讀當前存檔 `customization.json` 的 `darkness`；缺檔不是錯誤，是「還不能調」。"""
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


def export_video(session, panel) -> None:
    """在 `/settings` 右欄掛載「影片匯出設定」的兩張卡片。"""
    lang = session.language
    state = {"loading": True, "form": {}, "error": ""}

    @ui.refreshable
    def video_card() -> None:
        _paint_video_card(session, state)

    async def on_load() -> None:
        loaded = await widgets.run_task(
            session, i18n.t("settings.export.task.load", lang), read_form,
            dict(session.paths() or {}))
        state["loading"] = False
        if loaded["ok"]:
            state["form"] = loaded["result"] or {}
        else:
            state["error"] = str(loaded["error"])
        if not widgets.ui_alive():
            return
        try:
            video_card.refresh()
        except RuntimeError:
            # 分頁在讀取期間被切走：容器已被回收，安靜收手。
            return

    video_card()
    ui.timer(0.01, on_load, once=True)
    settings_audio_panel.audio(session, panel)


def _paint_video_card(session, state: dict) -> None:
    lang = session.language
    form = state.get("form") or {}
    values = form.get("settings") or {}
    with widgets.card():
        ui.label(i18n.t("settings.export.title", lang)).classes("text-sm font-bold")
        if state.get("loading"):
            ui.label(i18n.t("settings.export.loading", lang)).classes("text-xs wb-muted")
            return
        if not values:
            ui.label(i18n.t(
                "settings.export.read_failed", lang,
                error=state.get("error") or i18n.t("settings.export.incomplete", lang)
            )).classes("text-xs wb-err")
            return

        low, high = settings_ops.RENDER_BITRATE_RANGE
        choices = {item["codec"]: item["label"] for item in form.get("choices") or []}
        with ui.row().classes("items-end gap-3 flex-wrap"):
            encoder = ui.select(
                choices, value=str(values.get("encoder") or ""),
                label=i18n.t("settings.export.encoder", lang)).props(
                "outlined dense").classes("w-80")
            bitrate = ui.number(
                i18n.t("settings.export.bitrate", lang), value=values.get("bitrate"),
                min=low, max=high, step=100, precision=0).props(
                "outlined dense").classes("w-36")

        with ui.row().classes("items-center gap-4 flex-wrap"):
            trans_on = ui.switch(i18n.t("settings.export.trans_enabled", lang),
                                 value=bool(values.get("trans_enabled")))
            trans_time = ui.number(
                i18n.t("settings.export.trans_duration", lang),
                value=values.get("trans_duration"), min=0, step=0.1).props(
                "outlined dense").classes("w-28")
            darkness = _darkness_control(form, lang)

        widgets.note(i18n.t("settings.export.note", lang))

        async def on_save() -> None:
            payload = {
                "encoder": str(encoder.value or ""),
                "bitrate": bitrate.value,
                "trans_enabled": bool(trans_on.value),
                "trans_duration": trans_time.value,
            }
            await _save(session, state, payload, darkness, form)

        ui.button(i18n.t("settings.export.save", lang), on_click=on_save).props(
            "unelevated color=primary no-caps")


async def _save(session, state: dict, payload: dict, darkness, form: dict) -> None:
    """先存編碼／碼率／轉場；成功且存檔有樣式時再存背景亮度。"""
    lang = session.language
    result = await widgets.run_task(
        session, i18n.t("settings.export.task.save", lang),
        settings_ops.apply_render_settings, payload)
    if not result["ok"]:
        return
    state["form"] = dict(state.get("form") or {}, settings=result["result"] or {})
    if not widgets.notify_safe(i18n.t("settings.export.saved", lang), type="positive"):
        return
    if not (form.get("darkness_available") and session.paths()):
        return
    saved = await widgets.run_task(
        session, i18n.t("export.darkness.task.save", lang),
        settings_ops.update_customization, dict(session.paths()),
        {"darkness": darkness.value})
    if not saved["ok"]:
        return
    value = (saved["result"] or {}).get("darkness")
    state["form"] = dict(state.get("form") or {}, darkness=value,
                         darkness_available=True, darkness_hint="")
    widgets.notify_safe(i18n.t("export.darkness.saved_line", lang, value=value),
                        type="positive")


def _darkness_control(form: dict, lang: str):
    """背景亮度控件（存檔 `customization.json["darkness"]`）；不可用時禁用並提示。"""
    available = bool(form.get("darkness_available"))
    dim, bright = settings_ops.DARKNESS_RANGE
    with ui.row().classes("items-center gap-2"):
        ui.label(i18n.t("export.darkness.label", lang)).classes("text-xs wb-muted")
        darkness = ui.number(value=float(form.get("darkness") or 0.0),
                             min=dim, max=bright, step=0.05).props(
            "outlined dense").classes("w-24")
        if not available:
            darkness.disable()
            hint = str(form.get("darkness_hint") or "").strip()
            if hint:
                ui.label(hint).classes("text-[11px] wb-muted")
    return darkness


__all__ = ["export_video", "read_form"]
