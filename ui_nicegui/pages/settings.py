"""⑤ 設定：照流程分組的全域工具（曲庫／模板／版本／逐首來源／素材重生成／登入／關於）。

對照舊版 `st_pages/_settings_panel.py`（左分類、右內容）與各進階工具頁：
- 曲庫與資料：狀態、版本表、強制更新、僅更新日／國際服、打開資料夾／設定檔
- 模板與樣式：目前模板、可用模板與能力表、套用（可選重畫）；進階樣式編輯器在下方同區塊
- 版本與定數：基準服＋兩個對比服，寫回 versions_manifest
- 逐首來源：表格＋本機檔／連結換源（與 ② 的檢視器共用同一批 core 入口）
- 素材重生成：重畫成績板
- 查分器登入：水魚／落雪 OAuth 授權與登出
- 關於：資料位置與版本

依 2026-12-09 使用者定案：下載引擎切換與抓取搜尋參數不放進 UI（走 `cli.py settings`）。
"""
from __future__ import annotations

from nicegui import context, ui

from core import data_utils, oauth_utils, save_state, settings_ops, sheet_constant_sync
from core.contracts import CoreError, NotReady
from core.paths import APP_ROOT, DATA_ROOT, open_file_explorer
from ui_nicegui import i18n, oauth, settings_dialog, shell, status, widgets
from ui_nicegui.pages import settings_export_panel, settings_style_panel

APP_VERSION = "v2（NiceGUI 工作台）"


def _requested_section(session) -> str:
    """外部跳轉分頁：`/settings?section=…` 優先，其次 session 上的一次性旗標。

    `/export` 的「進階匯出設定」同時寫 `session.settings_section="export_video"` 並導向
    帶 query string 的網址；這裡兩種都吃，讀完就清掉 session 旗標，避免下次進設定頁
    又被舊值帶去同一個分頁。
    """
    requested = ""
    try:
        request = context.client.request
        if request is not None:
            requested = str(request.query_params.get("section") or "")
    except RuntimeError:
        requested = ""
    if not requested:
        requested = str(getattr(session, "settings_section", "") or "")
    session.settings_section = ""
    return requested or "general"


def register(session) -> None:
    @ui.page("/settings")
    async def settings_page():
        title = i18n.t("settings.page_title", session.language)
        with shell.frame(title, session=session, active="/settings") as ctx:
            # 沿用外殼層已建好的同一份樣式編輯器與 dark_mode（不再另建彈窗）。
            settings_dialog.build_settings_body(session, ctx["style_editor"],
                                                ctx["dark_mode"],
                                                initial_section=_requested_section(session))


LIBRARY_COLUMNS = (
    ("server", "settings.library.col.server", "left"),
    ("source", "settings.library.col.source", "left"),
    ("count", "settings.library.col.count", "right"),
    ("local", "settings.library.col.local", "left"),
    ("remote", "settings.library.col.remote", "left"),
    ("state", "settings.library.col.state", "left"),
)
LIBRARY_KEYS = ("server", "source", "count", "local", "remote", "state")


# ---------------------------------------------------------------- 曲庫
def _library(session, panel) -> None:
    lang = session.language
    state = data_utils.music_data_state()
    info = data_utils.music_library_status(state.get("note"))
    with widgets.card():
        ui.label(i18n.t("settings.section.library", lang)).classes("text-sm font-bold")
        if state.get("running"):
            ui.label(i18n.t("settings.library.updating", lang)).classes("text-xs wb-warn")
        else:
            ready = i18n.t("common.ready" if state.get("core_ready")
                           else "common.not_ready", lang)
            ui.label(i18n.library_brief(info, lang, fallback=ready)).classes("text-xs")
        for problem in (info.get("problems") or [])[:4]:
            ui.label(f"· {problem}").classes("text-[11px] wb-warn")
        rows = info.get("rows") or []
        if rows:
            table_rows = [dict(zip(LIBRARY_KEYS, r)) for r in rows]
            columns = [{"name": name, "label": i18n.t(key, lang),
                        "field": name, "align": align}
                       for name, key, align in LIBRARY_COLUMNS]
            ui.table(columns=columns, rows=table_rows,
                     row_key="server").props("dense flat hide-bottom").classes("w-full")

        async def on_update_all() -> None:
            data_utils.start_music_data_update(force=True)
            session.log(i18n.t("settings.library.update_started", lang), "run")
            ui.notify(i18n.t("settings.library.update_notified", lang), type="info")

        async def on_update_jp() -> None:
            result = await widgets.run_task(session,
                                            i18n.t("settings.task.sync_jp", lang),
                                            _sync_jp)
            if result["ok"] and widgets.notify_safe(
                    i18n.t("settings.library.synced", lang), type="positive"):
                panel.refresh()

        with ui.row().classes("gap-2"):
            ui.button(i18n.t("settings.library.update_all", lang),
                      on_click=on_update_all).props("dense")
            ui.button(i18n.t("settings.library.update_jp", lang),
                      on_click=on_update_jp).props("dense flat")
        _folder_buttons(lang)

        meta = sheet_constant_sync.read_sheet_sync_meta()
        if meta:
            ui.label(i18n.t("settings.library.meta", lang,
                            jp=meta.get("jp_version") or i18n.t("common.unknown", lang),
                            intl=meta.get("int_version") or i18n.t("common.unknown", lang),
                            updated=meta.get("updated_at"))).classes("text-[11px] wb-muted")


def _sync_jp() -> dict:
    return sheet_constant_sync.sync_constants_from_sheet(refresh_jp_from_chunirec=True)


def _folder_buttons(lang: str | None = None) -> None:
    lang = lang if lang is not None else i18n.current_lang()

    def on_data() -> None:
        open_file_explorer(DATA_ROOT)

    def on_app() -> None:
        open_file_explorer(APP_ROOT)

    with ui.row().classes("gap-2"):
        ui.button(i18n.t("common.open_folder", lang), on_click=on_data).props("dense flat")
        ui.button(i18n.t("settings.open_app_dir", lang),
                  on_click=on_app).props("dense flat")


# ---------------------------------------------------------------- 影片匯出設定
def _export_video(session, panel) -> None:
    """影片編碼／轉場＋音訊響度均衡；實作在 `settings_export_panel`，本頁只負責掛載。"""
    settings_export_panel.export_video(session, panel)


# ---------------------------------------------------------------- 模板
def _initial_theme_name(current: str, options) -> str:
    """設定頁預設選中：`custom_` 前綴先剝掉再比對，讓自訂樣式存檔也有 chip 高亮。"""
    bare = current[len("custom_"):] if current.startswith("custom_") else current
    names = [str(theme["name"]) for theme in options]
    if bare in names:
        return bare
    return current or (names[0] if names else "")


def _theme(session, panel, style_editor=None) -> None:
    lang = session.language
    with widgets.card():
        ui.label(i18n.t("settings.section.theme", lang)).classes("text-sm font-bold")
        paths = session.paths()
        if not paths:
            widgets.empty(i18n.t("common.no_save", lang), "")
            return
        try:
            options = settings_ops.list_themes()
            current = str(save_state.read_theme(paths) or "")
        except (CoreError, NotReady) as exc:
            ui.label(i18n.t("settings.theme.read_failed", lang, error=exc)).classes(
                "text-xs wb-err")
            return
        chosen = {"name": _initial_theme_name(current, options)}
        ui.label(i18n.t("settings.theme.current", lang,
                        theme=current or i18n.t("settings.theme.not_applied", lang))
                 ).classes("text-xs wb-muted")
        chips = ui.row().classes("gap-2 flex-wrap")

        def redraw() -> None:
            chips.clear()
            with chips:
                for theme in options:
                    widgets.chip(str(theme["name"]), theme["name"] == chosen["name"],
                                 _pick(chosen, theme["name"], redraw))

        def _pick(store: dict, name: str, refresh) -> None:
            def on_pick() -> None:
                store["name"] = name
                refresh()
            return on_pick

        redraw()

        def on_regen_change(e) -> None:
            """設定頁開關即唯一來源：寫回 session，/prepare 與 /settings 共用。"""
            session.regen_on_apply_theme = bool(e.value)

        ui.switch(i18n.t("settings.theme.regen", lang),
                  value=bool(getattr(session, "regen_on_apply_theme", True)),
                  on_change=on_regen_change)

        async def on_apply_async() -> None:
            result = await widgets.run_task(
                session, i18n.t("settings.task.apply_theme", lang),
                settings_ops.apply_theme, dict(paths), chosen["name"],
                regen=bool(getattr(session, "regen_on_apply_theme", True)))
            if result["ok"] and widgets.notify_safe(
                    i18n.t("settings.theme.applied", lang), type="positive"):
                panel.refresh()

        ui.button(i18n.t("settings.theme.apply", lang), on_click=on_apply_async).props(
            "dense unelevated color=primary")
        if style_editor is None:
            widgets.note(i18n.t("settings.theme.editor_missing", lang))
        settings_style_panel.style_editor_section(session, on_changed=panel.refresh,
                                                  editor=style_editor)


# ---------------------------------------------------------------- 版本
def _versions(session, panel) -> None:
    lang = session.language
    with widgets.card():
        ui.label(i18n.t("settings.section.versions", lang)).classes("text-sm font-bold")
        paths = session.paths()
        if not paths:
            widgets.empty(i18n.t("common.no_save", lang), "")
            return
        state = widgets.section_async(session, panel, "versions",
                                      settings_ops.version_state, paths)
        if state is None:
            return
        available = list(state.get("available") or [])
        selected = list(state.get("selected") or [])
        if not state.get("ready") or not available:
            ui.label(i18n.t("settings.versions.not_ready", lang)).classes("text-xs")
            return
        coverage = "／".join(f"{k} {v}" for k, v in (state.get("coverage") or {}).items())
        ui.label(i18n.t("settings.versions.coverage", lang, region=state.get("region"),
                        coverage=coverage)).classes("text-xs wb-muted")
        options = {value: value for value in available}
        with ui.row().classes("items-end gap-3"):
            ref = ui.select(options, value=selected[0] if selected else None,
                            label=i18n.t("settings.versions.ref", lang)).classes("w-28")
            cmp1 = ui.select(options, value=selected[1] if len(selected) > 1 else None,
                             label=i18n.t("settings.versions.cmp1", lang)).classes("w-28")
            cmp2 = ui.select(options, value=selected[2] if len(selected) > 2 else None,
                             label=i18n.t("settings.versions.cmp2", lang)).classes("w-28")

            async def on_apply() -> None:
                result = await widgets.run_task(
                    session, i18n.t("settings.task.apply_versions", lang),
                    settings_ops.apply_versions, dict(paths),
                    {"version_ref": ref.value, "version_cmp1": cmp1.value,
                     "version_cmp2": cmp2.value})
                if result["ok"] and widgets.notify_safe(
                        i18n.t("settings.versions.updated", lang), type="positive"):
                    panel.refresh()

            ui.button(i18n.t("settings.versions.apply", lang),
                      on_click=on_apply).props("dense")
        widgets.note(i18n.t("settings.versions.note", lang))


# ---------------------------------------------------------------- 逐首來源
def _videos(session, panel) -> None:
    lang = session.language
    with widgets.card():
        ui.label(i18n.t("settings.section.videos", lang)).classes("text-sm font-bold")
        paths = session.paths()
        if not paths:
            widgets.empty(i18n.t("common.no_save", lang), "")
            return
        rows = widgets.section_async(session, panel, "videos",
                                     settings_ops.list_videos, paths)
        if rows is None:
            return
        ui.label(i18n.t("settings.videos.summary", lang, count=len(rows))).classes(
            "text-xs wb-muted")
        ui.table(columns=[
            {"name": "clip_id", "label": "clip", "field": "clip_id", "align": "left"},
            {"name": "song", "label": i18n.t("settings.videos.col.song", lang),
             "field": "song_name", "align": "left"},
            {"name": "level", "label": i18n.t("settings.videos.col.level", lang),
             "field": "level_label", "align": "left"},
            {"name": "source", "label": i18n.t("settings.videos.col.source", lang),
             "field": "source_label", "align": "left"},
            {"name": "cache", "label": i18n.t("settings.videos.col.cache", lang),
             "field": "cache_status_label", "align": "left"},
            {"name": "file", "label": i18n.t("settings.videos.col.file", lang),
             "field": "clip_file", "align": "left"},
        ], rows=rows, row_key="clip_id", pagination=10).props("dense flat").classes("w-full")
        widgets.note(i18n.t("settings.videos.note", lang))


# ---------------------------------------------------------------- 素材重生成
def _regen(session, panel) -> None:
    lang = session.language
    with widgets.card():
        ui.label(i18n.t("settings.section.regen", lang)).classes("text-sm font-bold")
        paths = session.paths()
        if not paths:
            widgets.empty(i18n.t("common.no_save", lang), "")
            return
        force = ui.switch(i18n.t("settings.regen.force", lang), value=True)

        async def on_regen() -> None:
            result = await widgets.run_task(session, i18n.t("settings.task.regen", lang),
                                            settings_ops.regen_resources, dict(paths),
                                            force=bool(force.value))
            if result["ok"]:
                payload = result["result"] or {}
                session.log(i18n.t("settings.regen.log", lang, ok=payload.get("ok", 0),
                                   total=payload.get("total", 0)), "ok")
                if widgets.notify_safe(i18n.t("settings.regen.done", lang),
                                       type="positive"):
                    panel.refresh()

        ui.button(i18n.t("settings.regen.button", lang),
                  on_click=on_regen).props("dense unelevated color=primary")
        widgets.note(i18n.t("settings.regen.note", lang))


# ---------------------------------------------------------------- 登入
def _login(session, panel) -> None:
    lang = session.language
    with widgets.card():
        ui.label(i18n.t("settings.login.title", lang)).classes("text-sm font-bold")
        for server, name, logged in (
                ("fish", i18n.t("settings.login.server.fish", lang),
                 oauth_utils.is_fish_logged_in()),
                ("lxns", i18n.t("settings.login.server.lxns", lang),
                 oauth_utils.is_lxns_logged_in())):
            with ui.row().classes("w-full items-center gap-2"):
                status_key = ("settings.login.authorized" if logged
                              else "settings.login.unauthorized")
                ui.label(i18n.t("settings.login.status", lang, name=name,
                                status=i18n.t(status_key, lang))).classes(
                    "text-xs " + ("wb-ok" if logged else "wb-warn"))

                def on_auth(server=server) -> None:
                    url, error = oauth.begin_auth(server)
                    if error:
                        ui.notify(error, type="negative")
                        return
                    ui.navigate.to(url, new_tab=True)
                    ui.notify(i18n.t("settings.login.opened", lang), type="info")

                def on_out(server=server) -> None:
                    oauth_utils.clear_fish_token() if server == "fish" \
                        else oauth_utils.clear_lxns_token()
                    session.log(i18n.t("settings.login.cleared", lang, server=server),
                                "warn")
                    panel.refresh()

                ui.button(i18n.t("settings.login.authorize" if not logged
                                 else "settings.login.reauthorize", lang),
                          on_click=on_auth).props("dense")
                if logged:
                    ui.button(i18n.t("settings.login.logout", lang),
                              on_click=on_out).props("dense flat")
        widgets.note(i18n.t("settings.login.note", lang))


# ---------------------------------------------------------------- 關於
def _about(session, panel) -> None:
    lang = session.language
    with widgets.card():
        ui.label(f"Chuni B50 Studio {i18n.t('settings.about.version', lang)}").classes(
            "text-sm font-bold")
        ui.label(i18n.t("settings.about.tagline", lang)).classes("text-xs")
        ui.label(i18n.t("settings.about.data_root", lang, root=DATA_ROOT)).classes(
            "text-[11px] wb-muted")
        ui.label(i18n.t("settings.about.app_root", lang, root=APP_ROOT)).classes(
            "text-[11px] wb-muted")
        ui.label(i18n.t("settings.about.paths", lang)).classes("text-[11px] wb-muted")
        _folder_buttons(lang)


__all__ = [
    "APP_VERSION",
    "register",
    "_about",
    "_export_video",
    "_library",
    "_login",
    "_regen",
    "_theme",
    "_versions",
    "_videos",
]
