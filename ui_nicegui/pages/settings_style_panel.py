"""進階樣式編輯器（② 準備與 ⑤ 設定共用）：座標／顏色／字級編輯＋成績板預覽。

## 接線（照這個用）

    # ⑤ 設定頁：頁面函式內、@ui.refreshable 之外建一次
    editor = settings_style_panel.create_editor(session)
    ...
    settings_style_panel.style_editor_section(session, on_changed=panel.refresh,
                                              editor=editor)

    # ② 準備頁：頁面函式內建一次，按鈕再 open；主代理下一階段接 prepare.py
    editor = settings_style_panel.create_style_dialog(session, on_changed=body)
    ui.button("進階樣式", on_click=editor.open_dialog)

`create_editor()` 一次建好「編輯器彈窗」與「清除確認彈窗」各一份，`open_dialog()`
只清空內容重畫再開，**同一個實例從頭到尾只有一套 DOM**。所以務必在頁面級 builder
（`@ui.refreshable` 之外）呼叫一次；在 refreshable 體內建會每次重畫多出彈窗。

## 三態（core `get_style_editor_state`）

1. `exists=False`（還沒有 customization.json）→ 引導先套模板，其餘控制禁用，不報紅字。
2. `is_custom=False`（模板還沒解鎖）→ 唯讀展示＋一顆「轉為可編輯」。
3. `is_custom=True` → 分組可編輯（座標／顏色／元素尺寸根 size／文字樣式 styleConfig／
   maxWidth／對齊／描邊），底部保存／刷新坐標／清除配置／刷新預覽圖。

## 紅線

- 本檔不碰檔案 I/O、不解析 JSON、不判路徑存在性；全部經 `core.style_ops`。
- 慢操作一律 `widgets.run_task`；`on_*` 具名回調 ≤30 行（表單層在 `settings_style_fields`）。
- 清除配置走 `confirm_dialog`（實例建在 StyleEditor 內，只建一次）。
- 預覽圖由 `GET /api/theme/preview?t=...` 出圖（快取破壞用 `time.time_ns()`）；
  「刷新預覽圖」只換一張 URL 讓瀏覽器重抓，不在 UI 執行緒再畫一次 PNG。
"""
from __future__ import annotations

import inspect
import time

from nicegui import ui

from core import style_ops
from ui_nicegui import confirm_dialog, status, widgets
from ui_nicegui.pages import settings_style_fields as fields_mod

EMPTY_STATE: dict = {"exists": False, "is_custom": False, "theme_name": "",
                     "customization": {}, "fields": []}


class StyleEditor:
    """一份頁面級樣式編輯器（區塊與彈窗共用同一份狀態與同一套 DOM）。"""

    def __init__(self, session, on_changed=None) -> None:
        self.session = session
        self.on_changed = on_changed
        self.state: dict = dict(EMPTY_STATE)
        self.inputs: dict = {}
        self.colors: dict = {}
        self._loading = False
        self._load_error = ""
        self._section_host = None
        self._dialog_host = None
        self._preview_host = None
        self._preview_error = None
        self._error_label = None
        self._confirm = confirm_dialog.create()
        with ui.dialog() as self._dialog, ui.card().classes("w-[56rem] max-w-full gap-2"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.label("進階樣式編輯器").classes("text-sm font-bold")
                ui.space()
                ui.button("關閉", on_click=self._on_close).props("dense flat no-caps")
            self._dialog_host = ui.column().classes("w-full gap-2")

    # ---------------------------------------------------------------- 對外
    def render_section(self) -> None:
        """在目前 UI 容器內畫「樣式編輯器」區塊（⑤ 設定頁用）。"""
        with widgets.card():
            ui.label("樣式編輯器（進階）").classes("text-sm font-bold")
            widgets.note("座標／顏色／字級與成績板預覽；改完按「保存」才會寫檔。")
            self._section_host = ui.column().classes("w-full gap-2")
            self._schedule_load()
            self._paint(self._section_host)

    def open_dialog(self) -> None:
        """打開編輯器彈窗（② 準備頁用）：清空內容重畫再開，不重建彈窗。"""
        if getattr(self._dialog, "is_deleted", False):
            widgets.notify_safe("編輯器已失效，請重新整理頁面", type="warning")
            return
        self._schedule_load()
        self._paint(self._dialog_host)
        self._dialog.open()

    async def refresh(self) -> None:
        """重讀狀態並重畫目前顯示的區塊（存檔／切換後的非同步收尾路徑）。"""
        await self._load()
        self._repaint()

    def set_state(self, state) -> None:
        """吃一份 `get_style_editor_state` 的結果（走 run_task 的非同步路徑用）。"""
        self.state = state if isinstance(state, dict) else dict(EMPTY_STATE)
        self._load_error = ""
        self._repaint()

    # ---------------------------------------------------------------- 讀狀態
    async def _load(self) -> None:
        """經 run_task 讀樣式狀態（不在 UI 執行緒同步跑 core）；失敗留下人話錯誤。"""
        self._loading = True
        self._load_error = ""
        try:
            paths = self.session.paths()
            if not paths:
                self.state = dict(EMPTY_STATE)
                return
            result = await widgets.run_task(self.session, "讀樣式狀態",
                                            style_ops.get_style_editor_state,
                                            dict(paths))
            if not widgets.ui_alive():
                return
            if not result["ok"]:
                self.state = dict(EMPTY_STATE)
                self._load_error = str(result["error"])
                return
            state = result["result"]
            self.state = state if isinstance(state, dict) else dict(EMPTY_STATE)
        finally:
            self._loading = False

    def _schedule_load(self) -> None:
        """同步入口不能 await：排一次性 timer 做非同步載入（已在載入就跳過）。"""
        if self._loading:
            return
        self._loading = True
        ui.timer(0.01, self._load_and_paint, once=True)

    async def _load_and_paint(self) -> None:
        """timer 回呼：載入完成後重畫；頁面已釋放就安靜收手。"""
        await self._load()
        if not widgets.ui_alive():
            return
        self._repaint()

    def _repaint(self) -> None:
        dialog_alive = self._dialog_host is not None and not getattr(
            self._dialog, "is_deleted", False)
        if dialog_alive and self._dialog.value:
            self._paint(self._dialog_host)
            return
        self._paint(self._section_host)

    def _paint(self, host) -> None:
        if host is None or getattr(host, "is_deleted", False):
            return
        host.clear()
        with host:
            self._paint_content()

    def _paint_content(self) -> None:
        if not self.session.paths():
            widgets.empty("尚未選擇存檔", "先到「① 存檔」建立或載入一份")
            return
        if self._loading:
            ui.label("讀取樣式狀態……").classes("text-xs wb-muted")
            return
        if self._load_error:
            ui.label(f"讀不到樣式狀態：{self._load_error}").classes("text-xs wb-err")
            return
        if not self.state.get("exists"):
            self._paint_missing()
        elif not self.state.get("is_custom"):
            self._paint_readonly()
        else:
            self._paint_editable()

    # ---------------------------------------------------------------- 三態畫面
    def _paint_missing(self) -> None:
        ui.label("這份存檔還沒有樣式檔，先在 ② 準備「套用模板」。").classes("text-xs")
        widgets.note("套用模板後回來這裡，就會出現座標／顏色／字級欄位。")
        ui.button("轉為可編輯（尚無樣式檔）").props("dense disable no-caps")

    def _paint_readonly(self) -> None:
        theme = str(self.state.get("theme_name") or "未命名")
        ui.label(f"目前模板：{theme}（唯讀；要改請先轉為可編輯）").classes("text-xs wb-muted")
        widgets.note("轉為可編輯會把模板複製成 custom_ 樣式檔，之後的改動只影響這份存檔。")
        with ui.row().classes("gap-2 flex-wrap items-center"):
            ui.button("轉為可編輯", on_click=self._on_enable).props(
                "dense unelevated color=primary")
            ui.button("刷新預覽圖", on_click=self._on_preview).props("dense flat")
        rows = list(self.state.get("fields") or ())
        with ui.expansion("查看目前模板座標明細", value=False).classes("w-full"):
            if not rows:
                widgets.note("這份模板沒有可展示的座標欄位。")
            else:
                with ui.grid(columns=2).classes("w-full gap-x-3 gap-y-1"):
                    for field in rows:
                        ui.label(
                            f"{field.get('label')}：{fields_mod.value_text(field)}"
                        ).classes("text-[11px]")
        self._error_label = fields_mod.error_label()
        self._paint_preview()

    def _paint_editable(self) -> None:
        rows = list(self.state.get("fields") or ())
        if not rows:
            widgets.note("這份模板沒有可編輯的樣式欄位（模板 JSON 沒有對應結構）。")
            return
        self.inputs, self.colors = {}, {}
        ui.label(f"自訂樣式：{self.state.get('theme_name') or 'custom'}（改完按「保存」寫檔）"
                 ).classes("text-xs wb-muted")
        fields_mod.paint_fields(rows, self.inputs, self.colors)
        self._error_label = fields_mod.error_label()
        with ui.row().classes("gap-2 flex-wrap items-center"):
            ui.button("保存", on_click=self._on_save).props("dense unelevated color=primary")
            ui.button("刷新坐標", on_click=self._on_reload).props("dense flat")
            ui.button("清除配置", on_click=self._on_clear).props("dense flat color=negative")
            ui.button("刷新預覽圖", on_click=self._on_preview).props("dense flat")
        widgets.note("保存只寫樣式檔，不會自動重畫已生成的成績板（到「素材重生成」重畫）。")
        self._paint_preview()

    def _paint_preview(self) -> None:
        with ui.column().classes("w-full gap-1"):
            ui.label("成績板預覽（用存檔第一筆成績實畫）").classes("text-xs font-bold")
            widgets.note("顯示空白＝還沒有成績資料或樣式檔；按「刷新預覽圖」看原因。")
            self._preview_error = fields_mod.error_label()
            self._preview_host = ui.column().classes("w-full")
        self._show_preview_image()

    # ---------------------------------------------------------------- 回饋
    def _show_errors(self, errors) -> None:
        text = "\n".join(str(item) for item in errors if str(item))
        if not text:
            return
        label = self._error_label
        if label is not None and not getattr(label, "is_deleted", False):
            label.text = text
            label.set_visibility(True)
        ui.notify(text.splitlines()[0], type="negative")

    def _set_preview_error(self, text: str) -> None:
        label = self._preview_error
        if label is None or getattr(label, "is_deleted", False):
            return
        label.text = str(text or "")
        label.set_visibility(bool(text))

    def _show_preview_image(self) -> None:
        host = self._preview_host
        if host is None or getattr(host, "is_deleted", False):
            return
        host.clear()
        with host:
            ui.image(f"/api/theme/preview?t={time.time_ns()}").classes(
                "w-[520px] max-w-full rounded")

    async def _changed(self) -> None:
        callback = self.on_changed
        if not callable(callback):
            return
        result = callback()
        if inspect.isawaitable(result):
            await result

    # ---------------------------------------------------------------- 動作
    def _on_close(self) -> None:
        self._dialog.close()

    async def _on_save(self) -> None:
        paths = self.session.paths()
        if not paths:
            ui.notify("尚未選擇存檔", type="warning")
            return
        patch, errors = fields_mod.collect_patch(
            list(self.state.get("fields") or ()), self.inputs, self.colors)
        if errors:
            self._show_errors(errors)
            return
        if not patch:
            ui.notify("沒有改動", type="info")
            return
        result = await widgets.run_task(self.session, "保存樣式",
                                        style_ops.update_style_params, dict(paths), patch)
        if not result["ok"]:
            self._show_errors([result["error"]])
            return
        status.forget(self.session)
        await self.refresh()
        await self._changed()
        widgets.notify_safe("樣式已保存；已生成的成績板需要重畫", type="positive")

    async def _on_enable(self) -> None:
        paths = self.session.paths()
        if not paths:
            ui.notify("尚未選擇存檔", type="warning")
            return
        result = await widgets.run_task(self.session, "轉為可編輯樣式",
                                        style_ops.enable_custom_style, dict(paths),
                                        regen=False)
        if not result["ok"]:
            self._show_errors([result["error"]])
            return
        payload = result["result"] or {}
        if not payload.get("ok"):
            self._show_errors([str(payload.get("message") or "轉為可編輯失敗")])
            return
        status.forget(self.session)
        await self.refresh()
        await self._changed()
        widgets.notify_safe("已轉為可編輯樣式", type="positive")

    async def _on_reload(self) -> None:
        paths = self.session.paths()
        if not paths:
            ui.notify("尚未選擇存檔", type="warning")
            return
        result = await widgets.run_task(self.session, "重讀樣式狀態",
                                        style_ops.get_style_editor_state, dict(paths))
        if not result["ok"]:
            self._show_errors([result["error"]])
            return
        self.set_state(result["result"])
        ui.notify("已重讀樣式；未保存的輸入已丟棄", type="info")

    def _on_clear(self) -> None:
        theme = self.state.get("theme_name") or "—"
        try:
            self._confirm.open(
                title="清除樣式配置？",
                body=f"會刪除這份存檔的 customization.json（模板：{theme}）。\n"
                     "之後要再編樣式得重新套模板；已生成的成績板不受影響。",
                confirm_text="清除樣式檔",
                on_confirm=self._on_clear_confirmed,
            )
        except RuntimeError:
            widgets.notify_safe("確認彈窗已失效，請重新整理頁面", type="warning")

    async def _on_clear_confirmed(self):
        paths = self.session.paths()
        if not paths:
            return "尚未選擇存檔"
        result = await widgets.run_task(self.session, "清除樣式配置",
                                        style_ops.clear_custom_style, dict(paths))
        if not result["ok"]:
            return result["error"] or "清除失敗"
        status.forget(self.session)
        await self.refresh()
        await self._changed()
        widgets.notify_safe("樣式配置已清除", type="positive")
        return True

    def _on_preview(self) -> None:
        if not self.session.paths():
            ui.notify("尚未選擇存檔", type="warning")
            return
        self._set_preview_error("")
        self._show_preview_image()


# ---------------------------------------------------------------- 對外工廠
def create_editor(session, *, on_changed=None) -> StyleEditor:
    """建一份頁面級編輯器（含彈窗與確認彈窗各一份）；請在 refreshable 之外呼叫。"""
    return StyleEditor(session, on_changed=on_changed)


def style_editor_section(session, on_changed=None, *, editor=None) -> None:
    """在目前容器內畫「樣式編輯器」區塊（⑤ 設定頁用）。

    頁面級請傳同一份 `editor`（由 `create_editor()` 在頁面函式、refreshable 之外建）：
    不傳時每次呼叫都新建一份，等於每次 refresh 都多建一個彈窗（舊的還留在 DOM 上）。
    """
    target = editor if editor is not None else create_editor(session, on_changed=on_changed)
    if on_changed is not None:
        target.on_changed = on_changed
    target.render_section()


def create_style_dialog(session, on_changed=None) -> StyleEditor:
    """建一份可直接 `.open_dialog()` 的編輯器（② 準備頁用）。"""
    return create_editor(session, on_changed=on_changed)


__all__ = [
    "StyleEditor",
    "create_editor",
    "create_style_dialog",
    "style_editor_section",
]
