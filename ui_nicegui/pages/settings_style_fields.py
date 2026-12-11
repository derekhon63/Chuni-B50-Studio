"""樣式編輯器的欄位小工具（`settings_style_panel.py` 拆出來的表單層）。

只做「值 ↔ 文字」轉換與欄位繪製：不讀檔、不呼叫 core、不知道 session 存在。
入口只有四個，都吃純資料：

- `paint_fields(fields, inputs, colors)`：分組畫出可編輯欄位，並把 widget／顏色值
  登記進呼叫端給的兩個 dict（key 一律是 field["key"]）。
- `paint_readonly(fields, on_enable, on_preview)`：`is_custom=False` 的唯讀展示。
- `collect_patch(fields, inputs, colors)`：把 widget 值收成 flat patch（只帶改動的 key）
  與錯誤清單；顏色非 6 位 hex 或數字空白都進錯誤清單，呼叫端據此不送出。
- `error_label()`：一行預設隱藏的紅字（用 `.text` 更新，不重建 DOM）。

顏色在 UI 一律 hex 進出（`#RRGGBB` ↔ `[r, g, b]`），純字串／整數運算，不算 I/O。
"""
from __future__ import annotations

from typing import Callable

from nicegui import ui

from ui_nicegui import i18n

GROUPS: tuple[str, ...] = ("position", "color", "size_root", "size_style",
                           "maxWidth", "align", "stroke")
# 分組標題寫明來源：根 size 是元素像素、size_style 是該段文字樣式，兩者不准混在一起。
GROUP_TITLE_KEYS = {
    "position": "settings.style.group.position",
    "color": "settings.style.group.color",
    "size_root": "settings.style.group.size_root",
    "size_style": "settings.style.group.size_style",
    "maxWidth": "settings.style.group.max_width",
    "align": "settings.style.group.align",
    "stroke": "settings.style.group.stroke",
}
SWATCH_STYLE = "border:1px solid #334155"


# ---------------------------------------------------------------- 值 ↔ 文字
def as_rgb(value) -> list:
    """任何輸入 → `[r, g, b]`（壞值退回黑；純字串／整數運算）。"""
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            return [max(0, min(255, int(channel))) for channel in value]
        except (TypeError, ValueError):
            pass
    return [0, 0, 0]


def hex_of(value) -> str:
    channels = as_rgb(value)
    return "#{:02X}{:02X}{:02X}".format(*channels)


def rgb_of(text) -> list | None:
    """`#RRGGBB`／`RRGGBB` → `[r, g, b]`；非 6 位 hex 回 None（紅字、不送出）。"""
    raw = str(text or "").strip().lstrip("#")
    if len(raw) != 6:
        return None
    try:
        return [int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)]
    except ValueError:
        return None


def value_text(field: dict, lang=None) -> str:
    """唯讀展示的一行文字。"""
    value = field.get("value")
    if field.get("kind") == "rgb":
        channels = as_rgb(value)
        return i18n.t("settings.style.rgb_text", lang, hex=hex_of(channels),
                      r=channels[0], g=channels[1], b=channels[2])
    if isinstance(value, bool):
        return i18n.t("common.on" if value else "common.off", lang)
    unit = str(field.get("unit") or "")
    return f"{value}{(' ' + unit) if unit else ''}"


def options_of(field: dict, lang=None) -> dict:
    """欄位選項 → `{值: 標籤}`；布林（描邊開關）給人話標籤。"""
    options = list(field.get("options") or ())
    if options and all(isinstance(option, bool) for option in options):
        return {True: i18n.t("common.on", lang), False: i18n.t("common.off", lang)}
    return {option: str(option) for option in options}


def group_order(fields) -> tuple[str, ...]:
    """分組順序：先照 GROUPS，模板多出來的分組接在後面（不吞）。"""
    seen: list[str] = []
    for field in fields:
        group = str(field.get("group") or "")
        if group and group not in seen:
            seen.append(group)
    head = [group for group in GROUPS if group in seen]
    return tuple(head + [group for group in seen if group not in head])


def changed(original, value) -> bool:
    """值是否真的改了（清單逐項、bool 照型別、數字照數值比）。"""
    if isinstance(value, list):
        return [int(item) for item in (original or [])] != [int(item) for item in value]
    if isinstance(value, bool) or isinstance(original, bool):
        return not (type(original) is type(value) and original == value)
    if isinstance(value, (int, float)) and isinstance(original, (int, float)):
        return float(original) != float(value)
    return str(original) != str(value)


# ---------------------------------------------------------------- 小元件
def number_input(field: dict, label: str):
    """數字段：px 步進 1、ratio 步進 0.1；`allow_decimal` 才收小數。"""
    allow_decimal = bool(field.get("allow_decimal")) or field.get("kind") == "ratio"
    kwargs = {"label": label, "value": field.get("value"), "step": field.get("step") or 1}
    if field.get("min") is not None:
        kwargs["min"] = field["min"]
    if field.get("max") is not None:
        kwargs["max"] = field["max"]
    if not allow_decimal:
        kwargs["precision"] = 0
        kwargs["format"] = "%.0f"
    return ui.number(**kwargs).props("dense outlined").classes("w-full")


def error_label():
    """一行紅字（預設隱藏）；呼叫端只改 `.text`／`set_visibility`。"""
    label = ui.label("").classes(
        "text-xs wb-err whitespace-pre-line break-words min-w-0")
    label.set_visibility(False)
    return label


def color_handler(store: dict, swatch, error, lang=None) -> Callable:
    """顏色輸入回呼：合法 → 更新 store 與色塊；非法 → 紅字且不送出。"""
    def on_color(event) -> None:
        channels = rgb_of(getattr(event, "value", ""))
        if channels is None:
            store["value"] = None
            error.text = i18n.t("settings.style.hex_invalid", lang)
            error.set_visibility(True)
            return
        store["value"] = channels
        error.set_visibility(False)
        swatch.style(f"background:{hex_of(channels)};{SWATCH_STYLE}")

    return on_color


# ---------------------------------------------------------------- 欄位繪製
def paint_fields(fields, inputs: dict, colors: dict, lang=None) -> None:
    """分組畫出所有可編輯欄位（欄位 widget 登記進 `inputs`／`colors`）。"""
    for group in group_order(fields):
        rows = [field for field in fields if field.get("group") == group]
        if not rows:
            continue
        ui.label(i18n.t(GROUP_TITLE_KEYS.get(group, group), lang)).classes(
            "text-xs font-bold")
        with ui.grid(columns=2).classes("w-full gap-x-3 gap-y-1"):
            for field in rows:
                paint_field(field, inputs, colors, lang)


def paint_field(field: dict, inputs: dict, colors: dict, lang=None) -> None:
    key = str(field.get("key") or "")
    label = str(field.get("label") or key)
    kind = field.get("kind")
    with ui.column().classes("w-full gap-0"):
        if kind == "rgb":
            paint_color(field, inputs, colors, lang)
        elif kind == "enum":
            inputs[key] = ui.select(options_of(field, lang), value=field.get("value"),
                                    label=label).props("dense outlined").classes("w-full")
        elif kind == "text":
            inputs[key] = ui.input(label=label, value=str(field.get("value") or "")
                                   ).props("dense outlined").classes("w-full")
        else:
            inputs[key] = number_input(field, label)
        if field.get("note"):
            ui.label(str(field["note"])).classes("text-[10px] wb-muted")


def paint_color(field: dict, inputs: dict, colors: dict, lang=None) -> None:
    """一個 rgb 欄＝一個 hex 文字輸入＋一塊顏色預覽（值存進 `colors`）。"""
    key = str(field.get("key") or "")
    channels = as_rgb(field.get("value"))
    store = {"value": channels}
    with ui.row().classes("w-full items-center gap-2"):
        text = ui.input(label=str(field.get("label") or key), value=hex_of(channels)
                        ).props("dense outlined").classes("flex-1")
        swatch = ui.element("div").classes("w-6 h-6 rounded shrink-0").style(
            f"background:{hex_of(channels)};{SWATCH_STYLE}")
    error = ui.label("").classes("text-[10px] wb-err")
    error.set_visibility(False)
    text.on_value_change(color_handler(store, swatch, error, lang))
    colors[key] = store


def paint_readonly(fields, on_enable, on_preview, lang=None) -> None:
    """`is_custom=False`：只展示目前模板值＋兩顆動作鈕。"""
    with ui.grid(columns=2).classes("w-full gap-x-3 gap-y-1"):
        for field in fields:
            ui.label(i18n.t("settings.style.field_line", lang,
                            label=field.get("label"),
                            value=value_text(field, lang))).classes("text-[11px]")
    with ui.row().classes("gap-2 flex-wrap items-center"):
        ui.button(i18n.t("settings.style.make_editable", lang),
                  on_click=on_enable).props("dense unelevated color=primary")
        ui.button(i18n.t("settings.style.refresh_preview", lang),
                  on_click=on_preview).props("dense flat")


# ---------------------------------------------------------------- 收值
def read_value(field: dict, inputs: dict, colors: dict, lang=None):
    """單一欄位的 widget 值 → (ok, 值或錯誤字串)。"""
    key = str(field.get("key") or "")
    kind = field.get("kind")
    if kind == "rgb":
        value = (colors.get(key) or {}).get("value")
        if value is None:
            return False, i18n.t("settings.style.color_invalid", lang)
        return True, list(value)
    widget = inputs.get(key)
    value = getattr(widget, "value", None) if widget is not None else None
    if kind == "enum":
        if value is None:
            return False, i18n.t("settings.style.need_choice", lang)
        return True, value
    if kind == "text":
        text = str(value or "").strip()
        return ((True, text) if text
                else (False, i18n.t("settings.style.need_text", lang)))
    if value is None or value == "":
        return False, i18n.t("settings.style.need_number", lang)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False, i18n.t("settings.style.need_number", lang)
    if kind == "ratio":
        return True, round(number, 4)
    if field.get("allow_decimal"):
        return True, number
    if number != int(number):
        return False, i18n.t("settings.style.need_integer", lang)
    return True, int(number)


def collect_patch(fields, inputs: dict, colors: dict, lang=None) -> tuple[dict, list]:
    """收集改動值 → (flat patch, 錯誤清單)；只帶與原值不同的 key。"""
    patch: dict = {}
    errors: list = []
    for field in fields:
        ok, value = read_value(field, inputs, colors, lang)
        if not ok:
            errors.append(i18n.t("settings.style.field_error", lang,
                                 label=field.get("label") or field.get("key"),
                                 error=value))
            continue
        if changed(field.get("value"), value):
            patch[str(field.get("key"))] = value
    return patch, errors


__all__ = [
    "GROUPS",
    "GROUP_TITLE_KEYS",
    "collect_patch",
    "error_label",
    "paint_fields",
    "paint_readonly",
    "read_value",
]
