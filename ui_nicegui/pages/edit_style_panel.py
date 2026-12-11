"""③ 剪輯「樣式」tab：文本渲染參數（字體／字號／描邊開關與線寬／水平與垂直對齊）。

為什麼獨立一支（與 `edit_overlay_panel` 同一個理由）：`edit_inspector.py` 已 300 行上下，
六個控件＋保存鍵再塞進去會撞 400 行守門線（`tests/test_ui_structure.py`）。共用的小工具
（重抓 Program 預覽幀）借自 `edit_inspector`，不複製第二份。

紅線：
- 字體選項一律問 `core.settings_ops.available_fonts()`（UI 嚴禁掃目錄）；初值一律由
  `read_customization` + `text_render_params` 從存檔的 `customization.json` 取，畫面不寫死預設。
- 保存走 `await widgets.run_task(...)` → `settings_ops.update_customization`：深度合併、
  `custom_` 前綴、`.bak` 備份、原子寫入、schema 校驗全部在 core；UI 只把控件值湊成 flat patch。
- 成功後只重抓左側 Program 預覽幀，不整頁重畫（時間軸 DOM 與元素樹都沒動）。
- 這段寫的是「全片樣式」（`styleConfig`／`layoutConfig` 的 content／intro 段）；單段覆寫
  （`clip["text_style"]`）不在本輪範圍。存檔沒有 `customization.json` 時照 core 的人話顯示，
  UI 不自己造一份空樣式檔。
"""
from __future__ import annotations

from nicegui import ui

from core import settings_ops
from core.contracts import CoreError, NotReady
from ui_nicegui import i18n, widgets
from ui_nicegui.pages.edit_inspector import _refresh_preview

# 對齊下拉：鍵＝寫進存檔的值（渲染器只認這幾個），值＝顯示文案 key。
H_ALIGN_CHOICES = {"left": "edit.align.left", "center": "edit.align.center",
                   "right": "edit.align.right"}
V_ALIGN_CHOICES = {"top": "edit.align.top", "center": "edit.align.center",
                   "bottom": "edit.align.bottom"}


def style_tab(session, state: dict) -> None:
    """樣式 tab：先顯示存檔目前的參數，改完按「保存文本渲染參數」寫回 customization.json。"""
    save_paths = dict(session.paths() or {})
    section = str(state.get("section") or "main")
    try:
        style = settings_ops.read_customization(save_paths)
    except (CoreError, NotReady) as exc:
        ui.label(_error_text(exc)).classes("text-xs wb-warn")
        return
    current = settings_ops.text_render_params(style, section=section)
    tag = i18n.t("edit.style.main" if section == "main" else "edit.style.intro_ending",
                 session.language)
    ui.label(i18n.t("edit.style.title", session.language, tag=tag)).classes(
        "text-xs wb-muted")
    controls = _form(current, session.language)
    ui.button(i18n.t("edit.style.save", session.language),
              on_click=_save(session, state, controls)).props("dense no-caps")
    ui.label(i18n.t("edit.style.hint", session.language,
                    size_low=settings_ops.TEXT_FONT_SIZE_RANGE[0],
                    size_high=settings_ops.TEXT_FONT_SIZE_RANGE[1],
                    width_low=settings_ops.TEXT_STROKE_WIDTH_RANGE[0],
                    width_high=settings_ops.TEXT_STROKE_WIDTH_RANGE[1])).classes(
        "text-[11px] wb-muted")


def _form(current: dict, lang=None) -> dict:
    """六個控件（初值全部來自 current，不寫死預設）；回傳控件 handle 給保存回呼讀值。"""
    options = {name: name for name in settings_ops.available_fonts()}
    if current["font"]:
        # 存檔指定的字體已不在 assets/fonts 時也要顯示得出來（否則下拉會空著、一保存就換字）
        options.setdefault(current["font"], current["font"])
    size_low, size_high = settings_ops.TEXT_FONT_SIZE_RANGE
    width_low, width_high = settings_ops.TEXT_STROKE_WIDTH_RANGE
    with ui.row().classes("w-full gap-2 items-center"):
        font = ui.select(options, value=current["font"] or None,
                         label=i18n.t("edit.style.font", lang)).props(
            "dense options-dense").classes("flex-1")
        if not options:
            font.disable()
            ui.label(i18n.t("edit.style.no_fonts", lang)).classes("text-[11px] wb-warn")
        size = ui.number(i18n.t("edit.style.size", lang), value=current["size"],
                         min=size_low, max=size_high, step=1).classes("w-24")
    with ui.row().classes("w-full gap-2 items-center"):
        stroke_on = ui.checkbox(i18n.t("edit.style.stroke_on", lang),
                                value=current["stroke_enable"]).classes("text-xs")
        width = ui.number(i18n.t("edit.style.stroke_width", lang), value=current["stroke_width"],
                          min=width_low, max=width_high, step=1).classes("w-24")
    with ui.row().classes("w-full gap-2 items-center"):
        horizontal = ui.select({name: i18n.t(key, lang)
                                for name, key in H_ALIGN_CHOICES.items()},
                               value=current["horizontal"],
                               label=i18n.t("edit.style.h_align", lang)).props(
            "dense").classes("flex-1")
        vertical = ui.select({name: i18n.t(key, lang) for name, key in V_ALIGN_CHOICES.items()},
                             value=current["vertical"],
                             label=i18n.t("edit.style.v_align", lang)).props(
            "dense").classes("flex-1")
    return {"font": font, "size": size, "stroke_enable": stroke_on,
            "stroke_width": width, "horizontal": horizontal, "vertical": vertical}


def _save(session, state: dict, controls: dict):
    async def on_save() -> None:
        patch = {
            "section": str(state.get("section") or "main"),
            "font": str(controls["font"].value or ""),
            "size": controls["size"].value,
            "stroke_enable": bool(controls["stroke_enable"].value),
            "stroke_width": controls["stroke_width"].value,
            "horizontal": str(controls["horizontal"].value or ""),
            "vertical": str(controls["vertical"].value or ""),
        }
        result = await widgets.run_task(
            session, i18n.t("edit.style.save", session.language),
            settings_ops.update_customization, dict(session.paths() or {}), patch)
        if not result["ok"] or not widgets.notify_safe(
                i18n.t("edit.style.saved", session.language), type="positive"):
            return
        _refresh_preview()
    return on_save


def _error_text(exc: BaseException) -> str:
    """讀樣式失敗的人話（CoreError 帶 .message；NotReady 的 str 本身就是人話）。"""
    return exc.message if isinstance(exc, CoreError) else str(exc)


__all__ = ["style_tab"]
