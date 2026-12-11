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

from nicegui import ui

from core import data_utils, oauth_utils, save_state, settings_ops, sheet_constant_sync
from core.contracts import CoreError, NotReady
from core.paths import APP_ROOT, DATA_ROOT, open_file_explorer
from ui_nicegui import oauth, shell, status, widgets
from ui_nicegui.pages import settings_style_panel

SECTIONS = (
    ("library", "曲庫與資料"),
    ("theme", "模板與樣式"),
    ("versions", "版本與定數"),
    ("videos", "逐首來源"),
    ("regen", "素材重生成"),
    ("login", "查分器登入"),
    ("about", "關於"),
)
APP_VERSION = "v2（NiceGUI 工作台）"


def register(session) -> None:
    @ui.page("/settings")
    async def settings_page():
        with shell.frame("⑤ 設定", session=session, active="/settings"):
            view = {"name": "library"}
            # 頁面級編輯器：彈窗只在這裡建一次（放進 refreshable 會每次重畫多一份）。
            style_editor = settings_style_panel.create_editor(session, on_changed=None)

            def on_pick(name: str, refresher) -> None:
                def pick() -> None:
                    view["name"] = name
                    refresher.refresh()
                return pick

            @ui.refreshable
            def panel() -> None:
                builders = {
                    "library": _library,
                    "theme": lambda s, p: _theme(s, p, style_editor),
                    "versions": _versions,
                    "videos": _videos,
                    "regen": _regen,
                    "login": _login,
                    "about": _about,
                }
                builders[view["name"]](session, panel)

            with ui.row().classes("w-full gap-3 items-start"):
                with ui.column().classes("w-[190px] gap-1"):
                    for key, label in SECTIONS:
                        ui.button(label, on_click=on_pick(key, panel)).props(
                            "dense flat no-caps align=left").classes("w-full")
                with ui.column().classes("flex-1 gap-2"):
                    panel()


LIBRARY_COLUMNS = [
    {"name": "server", "label": "歸屬", "field": "server", "align": "left"},
    {"name": "source", "label": "用途", "field": "source", "align": "left"},
    {"name": "count", "label": "曲目數", "field": "count", "align": "right"},
    {"name": "local", "label": "本地資料版本", "field": "local", "align": "left"},
    {"name": "remote", "label": "雲端資料版本", "field": "remote", "align": "left"},
    {"name": "state", "label": "同步狀態", "field": "state", "align": "left"},
]
LIBRARY_KEYS = ("server", "source", "count", "local", "remote", "state")


# ---------------------------------------------------------------- 曲庫
def _library(session, panel) -> None:
    state = data_utils.music_data_state()
    info = data_utils.music_library_status(state.get("note"))
    with widgets.card():
        ui.label("曲庫與資料").classes("text-sm font-bold")
        if state.get("running"):
            ui.label("正在背景更新譜面資料…").classes("text-xs text-amber-300")
        else:
            ui.label(str(info.get("brief") or ("已就緒" if state.get("core_ready")
                                               else "尚未就緒"))).classes("text-xs")
        for problem in (info.get("problems") or [])[:4]:
            ui.label(f"· {problem}").classes("text-[11px] text-amber-300")
        rows = info.get("rows") or []
        if rows:
            table_rows = [dict(zip(LIBRARY_KEYS, r)) for r in rows]
            ui.table(columns=LIBRARY_COLUMNS, rows=table_rows,
                     row_key="server").props("dense flat hide-bottom").classes("w-full")

        async def on_update_all() -> None:
            data_utils.start_music_data_update(force=True)
            session.log("已開始更新全部譜面資料", "run")
            ui.notify("已在背景下載，稍後刷新", type="info")

        async def on_update_jp() -> None:
            result = await widgets.run_task(session, "更新日／國際服", _sync_jp)
            if result["ok"] and widgets.notify_safe("已同步日服／國際服曲庫",
                                                    type="positive"):
                panel.refresh()

        with ui.row().classes("gap-2"):
            ui.button("強制更新全部", on_click=on_update_all).props("dense")
            ui.button("僅更新日／國際服", on_click=on_update_jp).props("dense flat")
        _folder_buttons()

        meta = sheet_constant_sync.read_sheet_sync_meta()
        if meta:
            ui.label(f"日服版本 {meta.get('jp_version') or '未知'}｜國際服 "
                     f"{meta.get('int_version') or '未知'}｜同步時間 {meta.get('updated_at')}"
                     ).classes("text-[11px] wb-muted")


def _sync_jp() -> dict:
    return sheet_constant_sync.sync_constants_from_sheet(refresh_jp_from_chunirec=True)


def _folder_buttons() -> None:
    def on_data() -> None:
        open_file_explorer(DATA_ROOT)

    def on_app() -> None:
        open_file_explorer(APP_ROOT)

    with ui.row().classes("gap-2"):
        ui.button("打開資料夾", on_click=on_data).props("dense flat")
        ui.button("打開設定檔目錄", on_click=on_app).props("dense flat")


# ---------------------------------------------------------------- 模板
def _initial_theme_name(current: str, options) -> str:
    """設定頁預設選中：`custom_` 前綴先剝掉再比對，讓自訂樣式存檔也有 chip 高亮。"""
    bare = current[len("custom_"):] if current.startswith("custom_") else current
    names = [str(theme["name"]) for theme in options]
    if bare in names:
        return bare
    return current or (names[0] if names else "")


def _theme(session, panel, style_editor=None) -> None:
    with widgets.card():
        ui.label("模板與樣式").classes("text-sm font-bold")
        paths = session.paths()
        if not paths:
            widgets.empty("尚未選擇存檔", "")
            return
        try:
            options = settings_ops.list_themes()
            current = str(save_state.read_theme(paths) or "")
        except (CoreError, NotReady) as exc:
            ui.label(f"讀不到模板：{exc}").classes("text-xs text-red-300")
            return
        chosen = {"name": _initial_theme_name(current, options)}
        ui.label(f"目前模板：{current or '尚未套用'}").classes("text-xs wb-muted")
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

        ui.switch("套用後重畫已生成素材",
                  value=bool(getattr(session, "regen_on_apply_theme", True)),
                  on_change=on_regen_change)

        async def on_apply_async() -> None:
            result = await widgets.run_task(
                session, "套用模板", settings_ops.apply_theme, dict(paths), chosen["name"],
                regen=bool(getattr(session, "regen_on_apply_theme", True)))
            if result["ok"] and widgets.notify_safe("模板已套用", type="positive"):
                panel.refresh()

        ui.button("套用此模板", on_click=on_apply_async).props(
            "dense unelevated color=primary")
        if style_editor is None:
            widgets.note("未傳入頁面級樣式編輯器：每次重畫會重建一份彈窗（請由 register() 傳入）。")
        settings_style_panel.style_editor_section(session, on_changed=panel.refresh,
                                                  editor=style_editor)


# ---------------------------------------------------------------- 版本
def _versions(session, panel) -> None:
    with widgets.card():
        ui.label("版本與定數").classes("text-sm font-bold")
        paths = session.paths()
        if not paths:
            widgets.empty("尚未選擇存檔", "")
            return
        state = settings_ops.version_state(paths)
        available = list(state.get("available") or [])
        selected = list(state.get("selected") or [])
        if not state.get("ready") or not available:
            ui.label("這份存檔還沒有可選版本（曲庫未就緒）。").classes("text-xs")
            return
        coverage = "／".join(f"{k} {v}" for k, v in (state.get("coverage") or {}).items())
        ui.label(f"區服 {state.get('region')}｜有定數：{coverage}").classes("text-xs wb-muted")
        options = {value: value for value in available}
        with ui.row().classes("items-end gap-3"):
            ref = ui.select(options, value=selected[0] if selected else None,
                            label="基準").classes("w-28")
            cmp1 = ui.select(options, value=selected[1] if len(selected) > 1 else None,
                             label="對比 1").classes("w-28")
            cmp2 = ui.select(options, value=selected[2] if len(selected) > 2 else None,
                             label="對比 2").classes("w-28")

            async def on_apply() -> None:
                result = await widgets.run_task(
                    session, "套用版本", settings_ops.apply_versions, dict(paths),
                    {"version_ref": ref.value, "version_cmp1": cmp1.value,
                     "version_cmp2": cmp2.value})
                if result["ok"] and widgets.notify_safe("版本已更新", type="positive"):
                    panel.refresh()

            ui.button("套用", on_click=on_apply).props("dense")
        widgets.note("只寫版本選擇，不自動重畫；要連圖更新請到「素材重生成」。")


# ---------------------------------------------------------------- 逐首來源
def _videos(session, panel) -> None:
    with widgets.card():
        ui.label("逐首來源").classes("text-sm font-bold")
        paths = session.paths()
        if not paths:
            widgets.empty("尚未選擇存檔", "")
            return
        rows = settings_ops.list_videos(paths)
        ui.label(f"{len(rows)} 首；來源＝自動配到的影片，實際檔案＝渲染會讀的檔").classes(
            "text-xs wb-muted")
        ui.table(columns=[
            {"name": "clip_id", "label": "clip", "field": "clip_id", "align": "left"},
            {"name": "song", "label": "曲目", "field": "song_name", "align": "left"},
            {"name": "level", "label": "難度", "field": "level_label", "align": "left"},
            {"name": "source", "label": "來源", "field": "source_label", "align": "left"},
            {"name": "cache", "label": "快取", "field": "cache_status_label", "align": "left"},
            {"name": "file", "label": "實際檔案", "field": "clip_file", "align": "left"},
        ], rows=rows, row_key="clip_id", pagination=10).props("dense flat").classes("w-full")
        widgets.note("換源用「② 準備」的逐首檢視器（那裡有候選清單、貼連結、本機檔）。")


# ---------------------------------------------------------------- 素材重生成
def _regen(session, panel) -> None:
    with widgets.card():
        ui.label("素材重生成").classes("text-sm font-bold")
        paths = session.paths()
        if not paths:
            widgets.empty("尚未選擇存檔", "")
            return
        force = ui.switch("連已存在的卡片一起重畫", value=True)

        async def on_regen() -> None:
            result = await widgets.run_task(session, "重畫成績板",
                                           settings_ops.regen_resources, dict(paths),
                                           force=bool(force.value))
            if result["ok"]:
                payload = result["result"] or {}
                session.log(f"重畫 ok {payload.get('ok', 0)}／{payload.get('total', 0)}", "ok")
                if widgets.notify_safe("素材重生成完成", type="positive"):
                    panel.refresh()

        ui.button("重新生成卡片", on_click=on_regen).props("dense unelevated color=primary")
        widgets.note("只畫成績板，不動文字圖；進度在底部活動列。")


# ---------------------------------------------------------------- 登入
def _login(session, panel) -> None:
    with widgets.card():
        ui.label("查分器登入（水魚／落雪）").classes("text-sm font-bold")
        for server, name, logged in (
                ("fish", "水魚 fish", oauth_utils.is_fish_logged_in()),
                ("lxns", "落雪 lxns", oauth_utils.is_lxns_logged_in())):
            with ui.row().classes("w-full items-center gap-2"):
                ui.label(f"{name}：{'已授權' if logged else '未授權'}").classes(
                    "text-xs " + ("text-emerald-300" if logged else "text-amber-300"))

                def on_auth(server=server) -> None:
                    url, error = oauth.begin_auth(server)
                    if error:
                        ui.notify(error, type="negative")
                        return
                    ui.navigate.to(url, new_tab=True)
                    ui.notify("已開授權頁，完成後回來重新整理", type="info")

                def on_out(server=server) -> None:
                    oauth_utils.clear_fish_token() if server == "fish" \
                        else oauth_utils.clear_lxns_token()
                    session.log(f"已清除 {server} 憑證", "warn")
                    panel.refresh()

                ui.button("授權" if not logged else "重新授權",
                          on_click=on_auth).props("dense")
                if logged:
                    ui.button("登出", on_click=on_out).props("dense flat")
        widgets.note("憑證只寫本機；下載引擎與抓取參數仍走 CLI。")


# ---------------------------------------------------------------- 關於
def _about(session, panel) -> None:
    with widgets.card():
        ui.label(f"chu-gen {APP_VERSION}").classes("text-sm font-bold")
        ui.label("把 CHUNITHM 的 Best 30／New 20 成績做成展示影片。").classes("text-xs")
        ui.label(f"資料根：{DATA_ROOT}").classes("text-[11px] wb-muted")
        ui.label(f"程式根：{APP_ROOT}").classes("text-[11px] wb-muted")
        ui.label("存檔：b30_datas/<玩家>/<時間>/；譜面影片：videos/downloads/（所有存檔共用）"
                 ).classes("text-[11px] wb-muted")
        _folder_buttons()


__all__ = ["register"]
