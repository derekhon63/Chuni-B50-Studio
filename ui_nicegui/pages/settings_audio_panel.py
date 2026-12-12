"""⑤ 設定「音訊響度均衡 (EBU R128)」卡片：開關＋三個目標值＋儲存／恢復預設。

## 邊界（與 `ui_nicegui/` 紅線一致）

- 不讀寫 `global_config.yaml`，也不 import `core.paths`：一律經
  `core.settings_ops.read_audio_settings`／`apply_audio_settings`。
- 事件回呼全部具名（`on_save`／`on_reset`），不做內聯 lambda。
- 寫檔走 `widgets.run_task` 丟執行緒池；成功才跳 `type="positive"` 通知，
  失敗由 `run_task` 統一顯示人話，不在這裡吞掉。

## 為什麼是三個數字而不是快捷預設

`-14`（B 站／YouTube）、`-16`（柔和）、`-12`（偏大聲）寫在說明文字裡當參考即可；
真正的目標值是連續量，做成預設按鈕只會多一層「按了預設再微調」的多餘狀態。
"""
from __future__ import annotations

from nicegui import ui

from core import settings_ops
from ui_nicegui import i18n, widgets

# 三個目標值的步進與範圍（與 `core.settings_ops.AUDIO_*_RANGE` 對齊）。
STEP = 0.5
I_RANGE = settings_ops.AUDIO_LOUDNORM_I_RANGE
TP_RANGE = settings_ops.AUDIO_LOUDNORM_TP_RANGE
LRA_RANGE = settings_ops.AUDIO_LOUDNORM_LRA_RANGE


def _as_float(value, fallback: float) -> float:
    """`ui.number` 清空時是 None：回退成目前值，不讓一次誤清變成「不改」。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(fallback)


def _set_values(controls: dict, values: dict) -> None:
    """把一份設定寫回控件（恢復預設用；不觸發 change 事件）。"""
    controls["enable"].value = bool(values["enabled"])
    controls["i"].value = float(values["target_i"])
    controls["tp"].value = float(values["target_tp"])
    controls["lra"].value = float(values["target_lra"])


def audio(session, panel) -> None:
    """在 `/settings` 右欄畫出音訊響度均衡卡片（由 `settings_export_panel` 掛載）。"""
    lang = session.language
    try:
        current = settings_ops.read_audio_settings()
    except Exception as exc:  # noqa: BLE001 - 讀取失敗要在卡片上說清楚，不讓整頁炸掉
        with widgets.card():
            ui.label(i18n.t("settings.audio.title", lang)).classes("text-sm font-bold")
            ui.label(i18n.t("settings.audio.read_failed", lang, error=exc)).classes(
                "text-xs wb-err")
        return

    with widgets.card():
        ui.label(i18n.t("settings.audio.title", lang)).classes("text-sm font-bold")
        enable = ui.switch(i18n.t("settings.audio.enable", lang),
                           value=bool(current["enabled"]))
        with ui.row().classes("items-end gap-3 flex-wrap"):
            i_input = ui.number(label=i18n.t("settings.audio.target_i", lang),
                                value=current["target_i"], min=I_RANGE[0], max=I_RANGE[1],
                                step=STEP, format="%.1f").props("outlined dense").classes("w-36")
            tp_input = ui.number(label=i18n.t("settings.audio.target_tp", lang),
                                 value=current["target_tp"], min=TP_RANGE[0],
                                 max=TP_RANGE[1], step=STEP,
                                 format="%.1f").props("outlined dense").classes("w-40")
            lra_input = ui.number(label=i18n.t("settings.audio.target_lra", lang),
                                  value=current["target_lra"], min=LRA_RANGE[0],
                                  max=LRA_RANGE[1], step=STEP,
                                  format="%.1f").props("outlined dense").classes("w-36")
        widgets.note(i18n.t("settings.audio.hint", lang))

        controls = {"enable": enable, "i": i_input, "tp": tp_input, "lra": lra_input}

        async def _persist(values: dict, done_text: str) -> None:
            result = await widgets.run_task(
                session, i18n.t("settings.audio.task.save", lang),
                settings_ops.apply_audio_settings,
                enabled=bool(values["enabled"]),
                target_i=float(values["target_i"]),
                target_tp=float(values["target_tp"]),
                target_lra=float(values["target_lra"]))
            if result["ok"]:
                widgets.notify_safe(done_text, type="positive")

        async def on_save() -> None:
            values = {
                "enabled": bool(enable.value),
                "target_i": _as_float(i_input.value, current["target_i"]),
                "target_tp": _as_float(tp_input.value, current["target_tp"]),
                "target_lra": _as_float(lra_input.value, current["target_lra"]),
            }
            await _persist(values, i18n.t("settings.audio.saved", lang))

        async def on_reset() -> None:
            _set_values(controls, settings_ops.DEFAULT_AUDIO)
            await _persist(settings_ops.DEFAULT_AUDIO,
                           i18n.t("settings.audio.reset_done", lang))

        with ui.row().classes("gap-2"):
            ui.button(i18n.t("settings.audio.save", lang), on_click=on_save).props(
                "unelevated color=primary no-caps")
            ui.button(i18n.t("settings.audio.reset", lang), on_click=on_reset).props(
                "outline no-caps")


__all__ = ["audio"]
