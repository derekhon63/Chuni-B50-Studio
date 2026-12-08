"""⑤ 設定頁：模板、版本、逐首來源、素材重生成。

第一版刻意不在界面暴露下載引擎切換與抓取搜尋參數（2026-12-09 使用者定：下載層只按單一
接口處理），那兩類設定仍可用 `cli.py settings show/set` 改。業務全部在 `core.settings_ops`；
這一層只讀輸入、呼叫單個 core 入口、回饋畫面。
"""
from __future__ import annotations

from nicegui import ui

from app_ui import nav, oauth_login, widgets
from app_ui.pages import settings_tools


def register(session, runner) -> None:
    @ui.page("/settings")
    async def settings_page():
        with nav.frame("⑤ 設定", session=session, active="/settings"):
            status = ui.label("").classes("text-xs chugen-muted")

            with ui.tabs().classes("w-full") as tabs:
                theme_panel = ui.tab("模板")
                version_panel = ui.tab("版本")
                video_panel = ui.tab("逐首來源")
                regen_panel = ui.tab("素材重生成")
                login_panel = ui.tab("登入")

            def poll_auth() -> None:
                for server in ("fish", "lxns"):
                    result = oauth_login.pop_auth_result(server)
                    if not result:
                        continue
                    kind = "positive" if result.get("ok") else "negative"
                    ui.notify(result.get("message") or "授權結果", type=kind)
                    status.set_text(result.get("message") or "授權結果")

            with ui.tab_panels(tabs, value=theme_panel).classes("w-full"):
                with ui.tab_panel(theme_panel):
                    await settings_tools.themes_tab(session, status)
                with ui.tab_panel(version_panel):
                    await settings_tools.versions_tab(session, status)
                with ui.tab_panel(video_panel):
                    await settings_tools.videos_tab(session, status)
                with ui.tab_panel(regen_panel):
                    settings_tools.regen_tab(session, status)
                with ui.tab_panel(login_panel):
                    settings_tools.login_tab(status)

            widgets.progress_panel(session)
            ui.timer(2.0, poll_auth)


__all__ = ["register"]
