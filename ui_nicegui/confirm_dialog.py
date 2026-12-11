"""通用破壞性操作確認彈窗：一份程式、全站複用（每一頁只建一次）。

用法（必須在頁面級 builder 裡建，**不准**放進 `@ui.refreshable` 體內，否則每次重畫
都會多建一個 dialog，舊的還留在 DOM 上）：

    dialog = confirm_dialog.create()
    ...
    dialog.open(title="你要刪除……？", body="不可撤銷", on_confirm=on_confirm)

`on_confirm` 是具名 async 回呼，內部自己用 `ui_nicegui.widgets.run_task` 跑 core；
回傳值決定彈窗怎麼收尾：

- `True`（或任何真值）→ 關閉彈窗（呼叫端在回呼裡已跳 `notify_safe`／寫 log）；
- 非空字串 → 留在彈窗，把這句人話顯在錯誤列（例如 core 的 `CoreError.message`）；
- 其他假值 → 留在彈窗（錯誤已由 `run_task`／`notify_exception` 顯示）。

執行期間確認鈕禁用、取消鈕保持可按；按取消只是關掉彈窗，不會呼叫 `on_confirm`，
零副作用。標題／正文／錯誤列都用 `ui.label` 綁文字，不重建 DOM。

紅線：這裡不做檔案 I/O、不 import 檔案／程序模組（`shutil`／`pathlib`／`subprocess`／
`os` 全不碰）、不判斷路徑存在性；刪不刪、能不能刪一律由 core 決定。
"""
from __future__ import annotations

import inspect

from nicegui import ui

from ui_nicegui import i18n, widgets

DEFAULT_CONFIRM_TEXT = i18n.t("common.confirm_delete", i18n.DEFAULT_LANG)


class ConfirmDialog:
    """一份確認彈窗；`open()` 只換文字與回呼，整頁從頭到尾只有這一套 DOM。"""

    def __init__(self) -> None:
        self._busy = False
        self._on_confirm = None
        lang = i18n.current_lang()
        with ui.dialog().props("persistent") as self._dialog, \
                ui.card().classes("gap-2 w-[30rem] max-w-full"):
            self._title = ui.label("").classes("text-sm font-bold")
            self._body = ui.label("").classes(
                "text-xs whitespace-pre-line wb-muted break-words min-w-0")
            self._error = ui.label("").classes(
                "text-xs wb-err whitespace-pre-line break-words min-w-0")
            self._error.set_visibility(False)
            with ui.row().classes("w-full justify-end gap-2"):
                self._cancel = ui.button(i18n.t("common.cancel", lang),
                                         on_click=self._cancel_clicked).props(
                    "dense flat no-caps")
                self._confirm = ui.button(
                    i18n.t("common.confirm_delete", lang),
                    on_click=self._confirm_clicked).props(
                    "dense unelevated color=negative no-caps")

    # ---------------------------------------------------------------- 對外
    def open(self, *, title: str, body: str = "",
             confirm_text: str | None = None, on_confirm=None) -> None:
        """換上這次的文字與回呼再打開；同一個彈窗一次只處理一個操作。"""
        if self._busy:
            return
        lang = i18n.current_lang()
        self._title.text = str(title or "")
        self._body.text = str(body or "")
        self._body.set_visibility(bool(body))
        self._confirm.text = str(confirm_text or i18n.t("common.confirm_delete", lang))
        self._on_confirm = on_confirm
        self._show_error("")
        self._set_busy(False)
        self._dialog.open()

    def close(self) -> None:
        self._dialog.close()

    @property
    def busy(self) -> bool:
        return self._busy

    # ---------------------------------------------------------------- 內部
    async def _cancel_clicked(self) -> None:
        """取消：只關彈窗，不呼叫回呼（不得有任何副作用）。"""
        self._dialog.close()

    async def _confirm_clicked(self) -> None:
        callback = self._on_confirm
        if self._busy or callback is None:
            return
        self._set_busy(True)
        self._show_error("")
        outcome = False
        try:
            result = callback()
            if inspect.isawaitable(result):
                result = await result
            outcome = result
        except Exception as exc:  # noqa: BLE001 - 例外要留在彈窗上看，不吞
            if widgets.ui_alive():
                widgets.notify_exception(exc)
                self._show_error(str(exc) or i18n.t("common.action_failed"))
        self._set_busy(False)
        if not widgets.ui_alive():
            return
        if outcome is True or (outcome and not isinstance(outcome, str)):
            self._on_confirm = None
            self._dialog.close()
            return
        if isinstance(outcome, str) and outcome.strip():
            self._show_error(outcome)

    def _set_busy(self, busy: bool) -> None:
        """執行期鎖住確認鈕（取消鈕保持可用；`open()` 換操作時再解鎖）。"""
        self._busy = bool(busy)
        if not widgets.ui_alive():
            return
        if busy:
            self._confirm.disable()
        else:
            self._confirm.enable()

    def _show_error(self, text: str) -> None:
        message = str(text or "")
        self._error.text = message
        self._error.set_visibility(bool(message))


def create() -> ConfirmDialog:
    """在頁面級 builder 建一份（每頁只呼叫一次）。"""
    return ConfirmDialog()


__all__ = ["DEFAULT_CONFIRM_TEXT", "ConfirmDialog", "create"]
