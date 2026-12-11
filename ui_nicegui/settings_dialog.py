"""設定彈窗：一般設定＋原本 7 個分組（左分類、右詳情）。

- 由 `shell.frame()` 一次性建立（不放進 `@ui.refreshable`），頁首齒輪與左下角設定鈕共用。
- `/settings` 頁與彈窗都重用 `build_settings_body()`，避免兩套版面分岔。
- 分組 builder 在 `ui_nicegui.pages.settings`；這裡延遲 import，避免模組循環。
- 主題三態：`auto`→`None`、`light`→`False`、`dark`→`True`；
  切換一律走 `dark_mode.auto()`／`disable()`／`enable()`，不直接寫 `.value`。
"""
from __future__ import annotations

from nicegui import ui

from ui_nicegui import widgets

SECTIONS = (
    ("general", "一般設定"),
    ("downloader", "影片下載器"),
    ("library", "曲庫與資料"),
    ("theme", "模板與樣式"),
    ("versions", "版本與定數"),
    ("videos", "逐首來源"),
    ("regen", "素材重生成"),
    ("login", "查分器登入"),
    ("about", "關於"),
)
THEME_MODES = {"auto": "跟隨系統", "light": "淺色", "dark": "深色"}
LANGUAGES = {"zh-TW": "繁體中文", "zh-CN": "簡體中文"}


def initial_dark_value(session):
    """`frame()` 建 `ui.dark_mode` 的初始值：auto→None、light→False、dark→True。"""
    mode = str(getattr(session, "theme_mode", "auto") or "auto")
    if mode == "light":
        return False
    if mode == "dark":
        return True
    return None


def apply_theme_mode(session, dark_mode, mode: str) -> None:
    """寫回 session 並同步這一頁的 `ui.dark_mode`；未知值一律回退「跟隨系統」。"""
    value = mode if mode in THEME_MODES else "auto"
    session.theme_mode = value
    if dark_mode is None:
        return
    if value == "light":
        dark_mode.disable()
    elif value == "dark":
        dark_mode.enable()
    else:
        dark_mode.auto()


def _general(session, dark_mode) -> None:
    """一般設定：外觀主題三態＋介面語言（TODO，先禁用）。"""
    with widgets.card():
        ui.label("一般設定").classes("text-sm font-bold")
        ui.label("外觀主題").classes("text-xs font-bold")
        mode = str(getattr(session, "theme_mode", "auto") or "auto")

        def on_theme_change(event) -> None:
            apply_theme_mode(session, dark_mode, str(event.value or "auto"))

        ui.toggle(THEME_MODES, value=mode if mode in THEME_MODES else "auto",
                  on_change=on_theme_change).props("dense")
        widgets.note("「跟隨系統」會隨作業系統的淺／深色設定即時切換。")

        ui.label("介面語言").classes("text-xs font-bold mt-2")
        ui.select(LANGUAGES, value=str(getattr(session, "language", "zh-TW") or "zh-TW"),
                  label="語言").props("dense outlined disable").classes("w-56")
        ui.label("TODO（發布前實作）：目前只記錄語言偏好，介面文字仍固定繁體中文。"
                 ).classes("text-[11px] text-amber-600")


def _paint_section(session, style_editor, dark_mode, name: str, panel) -> None:
    """把選中的分類畫進右欄；一般設定在本檔，其餘走 pages.settings 的 builder。"""
    if name == "general":
        _general(session, dark_mode)
        return
    if name == "downloader":
        from ui_nicegui.pages import settings_downloader_panel

        settings_downloader_panel.downloader(session, panel)
        return
    from ui_nicegui.pages import settings as page_settings

    if name == "theme":
        page_settings._theme(session, panel, style_editor=style_editor)
        return
    builders = {
        "library": page_settings._library,
        "versions": page_settings._versions,
        "videos": page_settings._videos,
        "regen": page_settings._regen,
        "login": page_settings._login,
        "about": page_settings._about,
    }
    builder = builders.get(name)
    if builder is None:
        widgets.empty("找不到這個設定分組", "")
        return
    builder(session, panel)


def build_settings_body(session, style_editor, dark_mode, initial_section: str = "general") -> None:
    """左欄 190px 大分類（高亮選中項）＋右欄可捲動詳情；彈窗與 /settings 共用。"""
    valid = {key for key, _label in SECTIONS}
    state = {"name": initial_section if initial_section in valid else "general"}
    refresh = {"fn": None}

    def pick(name: str) -> None:
        def on_pick() -> None:
            state["name"] = name
            if refresh["fn"] is not None:
                refresh["fn"]()
        return on_pick

    @ui.refreshable
    def body() -> None:
        with ui.row().classes("w-full flex-1 min-h-0 gap-0 items-stretch"):
            with ui.column().classes(
                    "w-[190px] shrink-0 gap-1 p-3 overflow-y-auto wb-cat-rail"):
                for key, label in SECTIONS:
                    classes = "w-full wb-cat"
                    if key == state["name"]:
                        classes += " wb-cat-on"
                    ui.button(label, on_click=pick(key), color=None).props(
                        "dense flat no-caps align=left").classes(classes)
            with ui.column().classes("flex-1 min-w-0 overflow-y-auto gap-2 p-4"):
                _paint_section(session, style_editor, dark_mode, state["name"], body)

    refresh["fn"] = body.refresh
    body()


def create_settings_dialog(session, style_editor, dark_mode):
    """建唯一一份設定彈窗：寬 92vw／上限 960px、高 82vh，頂列標題＋關閉鈕。"""
    dialog = ui.dialog()
    with dialog, ui.card().props("flat").classes(
            "wb-dialog-card w-[92vw] max-w-[960px] h-[82vh] p-0 gap-0 "
            "flex flex-col overflow-hidden"):
        with ui.row().classes("w-full items-center gap-2 px-4 py-2 wb-dialog-head"):
            ui.label("設定").classes("text-base font-bold")
            ui.space()

            def on_close() -> None:
                dialog.close()

            ui.button(icon="close", on_click=on_close, color=None).props(
                "dense flat round").tooltip("關閉")
        build_settings_body(session, style_editor, dark_mode)
    return dialog


__all__ = [
    "LANGUAGES",
    "SECTIONS",
    "THEME_MODES",
    "apply_theme_mode",
    "build_settings_body",
    "create_settings_dialog",
    "initial_dark_value",
]
