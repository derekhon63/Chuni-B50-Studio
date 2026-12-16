"""設定彈窗：一般設定＋原本 7 個分組（左分類、右詳情）。

- 由 `shell.frame()` 一次性建立（不放進 `@ui.refreshable`），頁首齒輪與左下角設定鈕共用。
- `/settings` 頁與彈窗都重用 `build_settings_body()`，避免兩套版面分岔。
- 分組 builder 在 `ui_nicegui.pages.settings`；這裡延遲 import，避免模組循環。
- 主題三態：`auto`→`None`、`light`→`False`、`dark`→`True`；
  切換一律走 `dark_mode.auto()`／`disable()`／`enable()`，不直接寫 `.value`。
"""
from __future__ import annotations

from nicegui import ui

from core import settings_ops
from ui_nicegui import i18n, widgets

SECTIONS = (
    ("general", "settings.section.general"),
    ("downloader", "settings.section.downloader"),
    ("library", "settings.section.library"),
    ("theme", "settings.section.theme"),
    ("export_video", "settings.section.export_video"),
    ("versions", "settings.section.versions"),
    ("videos", "settings.section.videos"),
    ("regen", "settings.section.regen"),
    ("login", "settings.section.login"),
    ("about", "settings.section.about"),
)
# 舊網址／舊程式碼可能還在用 `audio`：一律映射到新的「影片匯出設定」分頁。
SECTION_ALIASES = {"audio": "export_video"}
THEME_MODES = {"auto": "settings.theme.auto", "light": "settings.theme.light",
               "dark": "settings.theme.dark"}
LANGUAGES = {"zh-CN": "简体中文", "zh-TW": "繁體中文"}


def initial_dark_value(session):
    """`frame()` 建 `ui.dark_mode` 的初始值：auto→None、light→False、dark→True。"""
    mode = str(getattr(session, "theme_mode", "auto") or "auto")
    if mode == "light":
        return False
    if mode == "dark":
        return True
    return None


def apply_theme_mode(session, dark_mode, mode: str) -> str:
    """寫回 session 並同步這一頁的 `ui.dark_mode`；未知值一律回退「跟隨系統」。"""
    value = mode if mode in THEME_MODES else "auto"
    session.theme_mode = value
    if dark_mode is not None:
        if value == "light":
            dark_mode.disable()
        elif value == "dark":
            dark_mode.enable()
        else:
            dark_mode.auto()
    return value


def _save_prefs(**changes) -> None:
    """持久化 UI 偏好；失敗只跳通知，不假裝已寫入。"""
    try:
        settings_ops.save_ui_prefs(**changes)
    except Exception as exc:  # noqa: BLE001 - 設定頁要把失敗變成人話
        widgets.notify_exception(exc)


def _general(session, dark_mode) -> None:
    """一般設定：外觀主題三態＋介面語言（切換後全站重載）。"""
    lang = session.language
    with widgets.card():
        ui.label(i18n.t("settings.general", lang)).classes("text-sm font-bold")
        ui.label(i18n.t("settings.appearance", lang)).classes("text-xs font-bold")
        mode = str(getattr(session, "theme_mode", "auto") or "auto")
        labels = {key: i18n.t(value, lang) for key, value in THEME_MODES.items()}

        def on_theme_change(event) -> None:
            value = apply_theme_mode(session, dark_mode, str(event.value or "auto"))
            _save_prefs(theme_mode=value)

        ui.toggle(labels, value=mode if mode in THEME_MODES else "auto",
                  on_change=on_theme_change).props("dense unelevated no-caps").classes("wb-toggle")
        widgets.note(i18n.t("settings.theme.auto_hint", lang))

        ui.label(i18n.t("settings.language", lang)).classes("text-xs font-bold mt-2")

        def on_language_change(event) -> None:
            value = i18n.normalize_lang(event.value)
            if value == session.language:
                return
            _save_prefs(language=value)
            session.language = value
            ui.navigate.reload()

        ui.select(LANGUAGES, value=session.language,
                  label=i18n.t("settings.language_label", lang),
                  on_change=on_language_change).props("dense outlined").classes("w-56")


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
        "export_video": page_settings._export_video,
        "versions": page_settings._versions,
        "videos": page_settings._videos,
        "regen": page_settings._regen,
        "login": page_settings._login,
        "about": page_settings._about,
    }
    builder = builders.get(name)
    if builder is None:
        widgets.empty(i18n.t("settings.section_missing", session.language), "")
        return
    builder(session, panel)


def build_settings_body(session, style_editor, dark_mode, initial_section: str = "general") -> None:
    """左欄 190px 大分類（高亮選中項）＋右欄可捲動詳情；彈窗與 /settings 共用。

    `initial_section` 支援 `/settings?section=export_video` 這類外部跳轉；舊鍵
    `audio` 經 `SECTION_ALIASES` 對到 `export_video`，未知值一律回 `general`。
    """
    valid = {key for key, _label in SECTIONS}
    requested = SECTION_ALIASES.get(initial_section, initial_section)
    state = {"name": requested if requested in valid else "general"}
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
                    ui.button(i18n.t(label, session.language), on_click=pick(key),
                              color=None).props(
                        "dense flat no-caps align=left").classes(classes)
            with ui.column().classes("flex-1 min-w-0 overflow-y-auto gap-2 p-4"):
                _paint_section(session, style_editor, dark_mode, state["name"], body)

    refresh["fn"] = body.refresh
    body()


def create_settings_dialog(session, style_editor, dark_mode):
    """建唯一一份設定彈窗：寬 92vw／上限 960px、高 82vh，頂列標題＋關閉鈕。"""
    dialog = ui.dialog()
    lang = session.language
    with dialog, ui.card().props("flat").classes(
            "wb-dialog-card w-[92vw] max-w-[960px] h-[82vh] p-0 gap-0 "
            "flex flex-col overflow-hidden"):
        with ui.row().classes("w-full items-center gap-2 px-4 py-2 wb-dialog-head"):
            ui.label(i18n.t("settings.title", lang)).classes("text-base font-bold")
            ui.space()

            def on_close() -> None:
                dialog.close()

            ui.button(icon="close", on_click=on_close, color=None).props(
                "dense flat round").tooltip(i18n.t("settings.close", lang))
        build_settings_body(session, style_editor, dark_mode)
    return dialog


__all__ = [
    "LANGUAGES",
    "SECTION_ALIASES",
    "SECTIONS",
    "THEME_MODES",
    "apply_theme_mode",
    "build_settings_body",
    "create_settings_dialog",
    "initial_dark_value",
]
