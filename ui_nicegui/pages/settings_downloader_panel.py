"""設定彈窗「影片下載器」面板：下載器、代理、B 站掃碼登入、搜尋與並行。

邊界（與 `ui_nicegui/` 紅線一致）：
- 不碰檔案、不 import `yt_dlp`／`pathlib`／`subprocess`；B 站憑證檢查／掃碼登入／登出
  一律呼叫 `core.settings_ops`，QR 只拿 PNG data URL 直接顯示，不落地。
- 事件回呼全部具名且 ≤30 行；`ui.timer` 每 2 秒輪詢一次，輪詢本身丟 `run.io_bound`，
  不在 async 回呼裡同步卡網路或 `time.sleep`。
- 儲存走 `settings_ops.apply_settings`，與 CLI 的 `settings apply` 是同一個驗證／寫回入口。
"""
from __future__ import annotations

from nicegui import run, ui

from core import settings_ops
from core.contracts import CoreError
from ui_nicegui import i18n, widgets

# 下載器下拉只留這兩個；舊設定 `youtube`（pytubefix）不再列選項，讀到時自動改選 yt-dlp。
DOWNLOADER_OPTIONS = {"bilibili": "Bilibili", "yt-dlp": "YouTube (yt-dlp)"}
QR_POLL_SECONDS = 2.0
WAIT_RANGE = (1, 60)


def _downloader_choice(saved: str) -> str:
    """舊值 `youtube` 一律顯示成 `yt-dlp`（pytubefix 方案已退役）。"""
    if saved == "youtube":
        return "yt-dlp"
    return saved if saved in DOWNLOADER_OPTIONS else "bilibili"


def _as_int(value, fallback: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return fallback


def _as_float(value, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _login_text(payload: dict, lang) -> str:
    """`bilibili_*` 的結構化結果 → 一行狀態文字。"""
    if payload.get("logged_in"):
        name = str(payload.get("username") or "").strip()
        return (i18n.t("settings.downloader.logged_in", lang, name=name) if name
                else i18n.t("settings.downloader.logged_in_no_name", lang))
    return str(payload.get("message")
               or i18n.t("settings.downloader.not_logged_in", lang))


def _credential_text(lang) -> str:
    """不連網的初始狀態：只說有沒有憑證檔，真正有效性交給「檢查登入狀態」。"""
    try:
        exists = bool(settings_ops.credential_state()[0])
    except OSError:
        exists = False
    if exists:
        return i18n.t("settings.downloader.credential_found", lang)
    return i18n.t("settings.downloader.credential_missing", lang)


def _sync_visibility(value: str, ytdlp_box, bili_box) -> None:
    ytdlp_box.visible = value == "yt-dlp"
    bili_box.visible = value == "bilibili"


def _stop_timer(store: dict) -> None:
    handle = store.get("handle")
    if handle is not None:
        handle.active = False


def _open_qr_dialog(session, started: dict, on_success) -> None:
    """顯示 QR 圖並每 2 秒輪詢；成功／過期／錯誤就停 timer。"""
    lang = session.language
    qr_session = started.get("session")
    timer = {"handle": None}
    guard = {"busy": False}
    dialog = ui.dialog()
    with dialog, ui.card().classes("items-center gap-2 w-80"):
        ui.label(i18n.t("settings.downloader.qr_title", lang)).classes(
            "text-sm font-bold")
        ui.image(str(started.get("qr_data_url") or "")).classes("w-56 h-56")
        status = ui.label(i18n.t("settings.downloader.qr_hint", lang)).classes(
            "text-xs text-center")

        def close() -> None:
            _stop_timer(timer)
            dialog.close()

        async def poll() -> None:
            if guard["busy"]:
                return
            guard["busy"] = True
            try:
                result = await run.io_bound(settings_ops.bilibili_poll_qr_login, qr_session)
            except CoreError as exc:
                status.set_text(exc.message)
                _stop_timer(timer)
                return
            except Exception as exc:  # noqa: BLE001 - 輪詢失敗只顯示，不關掉對話框
                status.set_text(i18n.t("settings.downloader.qr_poll_failed", lang,
                                       error=exc))
                return
            finally:
                guard["busy"] = False
            state = str(result.get("state") or "")
            status.set_text(str(result.get("message") or ""))
            if state in ("success", "timeout", "error"):
                _stop_timer(timer)
            if state == "success":
                on_success(result)
                session.log(i18n.t("settings.downloader.qr_success", lang), "ok")
                dialog.close()

        timer["handle"] = ui.timer(QR_POLL_SECONDS, poll, active=True)
        ui.button(i18n.t("common.close", lang), on_click=close).props("dense flat")
    dialog.open()


def downloader(session, panel) -> None:
    """「影片下載器」分組：下載器／代理／平台選項／搜尋與並行／儲存。"""
    lang = session.language
    try:
        current = settings_ops.read_settings()["settings"]
    except CoreError as exc:
        with widgets.card():
            ui.label(i18n.t("settings.downloader.read_failed", lang,
                            error=exc.message)).classes("text-xs wb-err")
        return

    saved = str(current.get("downloader") or "bilibili")
    choice = {"value": _downloader_choice(saved)}

    with widgets.card():
        ui.label(i18n.t("settings.section.downloader", lang)).classes("text-sm font-bold")
        if saved == "youtube":
            ui.label(i18n.t("settings.downloader.legacy_youtube", lang)
                     ).classes("text-[11px] text-amber-600")
        downloader_select = ui.select(DOWNLOADER_OPTIONS, value=choice["value"],
                                      label=i18n.t("settings.downloader.select_label",
                                                   lang)).props(
            "dense outlined").classes("w-64")
    with widgets.card():
        ui.label(i18n.t("settings.downloader.proxy_title", lang)).classes(
            "text-sm font-bold")
        proxy_switch = ui.switch(i18n.t("settings.downloader.use_proxy", lang),
                                 value=bool(current.get("use_proxy")))
        proxy_input = ui.input(i18n.t("settings.downloader.proxy_address", lang),
                               value=str(current.get("proxy_address") or "")).props(
            "dense outlined").classes("w-64")
        proxy_input.set_enabled(bool(proxy_switch.value))

        def on_proxy_change(event) -> None:
            proxy_input.set_enabled(bool(event.value))

        proxy_switch.on_value_change(on_proxy_change)
        widgets.note(i18n.t("settings.downloader.proxy_note", lang))

    with widgets.card() as ytdlp_box:
        ui.label("YouTube (yt-dlp)").classes("text-sm font-bold")
        channel = ui.input(i18n.t("settings.downloader.channel", lang),
                           value=str(current.get("youtube_channel") or "")
                           or "@chunithm_humen").props("dense outlined").classes("w-80")
        browser_options = {
            "": i18n.t("settings.downloader.cookies_browser_none", lang),
            "chrome": "Chrome",
            "edge": "Edge",
            "firefox": "Firefox",
            "brave": "Brave",
        }
        saved_browser = str(current.get("cookies_from_browser") or "").strip().lower()
        if saved_browser and saved_browser not in browser_options:
            browser_options[saved_browser] = saved_browser
        cookies_browser = ui.select(
            browser_options, value=saved_browser,
            label=i18n.t("settings.downloader.cookies_browser", lang),
        ).props("dense outlined").classes("w-64")
        cookies_state = {"path": str(current.get("cookies_file") or "").strip()}
        cookies_uploader = {"el": None}
        with ui.row().classes("items-center gap-2"):
            cookies_status = ui.label("").classes("text-xs")
            clear_btn = ui.button(
                i18n.t("settings.downloader.cookies_clear", lang),
                color=None,
            ).props("dense flat no-caps")

        def sync_cookies_status() -> None:
            has_file = bool(cookies_state["path"])
            cookies_status.set_text(i18n.t(
                "settings.downloader.cookies_status_set" if has_file
                else "settings.downloader.cookies_status_none", lang))
            cookies_status.classes(
                replace="text-xs " + ("wb-ok" if has_file else "wb-muted"))
            clear_btn.set_visibility(has_file)

        def on_clear_cookies() -> None:
            cookies_state["path"] = ""
            sync_cookies_status()

        clear_btn.on_click(on_clear_cookies)
        sync_cookies_status()

        async def on_upload_cookies(event) -> None:
            up_file = getattr(event, "file", None)
            raw = await up_file.read() if up_file is not None else event.content.read()
            result = await widgets.run_task(
                session, i18n.t("settings.downloader.cookies_upload_task", lang),
                settings_ops.save_youtube_cookies, raw)
            if not result["ok"] or not widgets.ui_alive():
                return
            saved_path = str(result["result"] or "")
            if saved_path:
                cookies_state["path"] = saved_path
                sync_cookies_status()
                widgets.notify_safe(
                    i18n.t("settings.downloader.cookies_uploaded", lang),
                    type="positive")
            if cookies_uploader["el"] is not None:
                cookies_uploader["el"].reset()

        cookies_uploader["el"] = ui.upload(
            on_upload=on_upload_cookies, auto_upload=True,
            max_file_size=2 * 1024 * 1024,
            label=i18n.t("settings.downloader.cookies_upload", lang),
        ).props("flat dense accept=.txt").classes("w-full max-w-lg")
        with ui.expansion(
            i18n.t("settings.downloader.cookies_guide_title", lang),
        ).props("dense").classes("w-full max-w-lg text-xs"):
            for step_key in (
                "settings.downloader.cookies_guide_step1",
                "settings.downloader.cookies_guide_step2",
                "settings.downloader.cookies_guide_step3",
                "settings.downloader.cookies_guide_step4",
                "settings.downloader.cookies_guide_step5",
            ):
                ui.label(i18n.t(step_key, lang)).classes("text-[11px] wb-muted")
        widgets.note(i18n.t("settings.downloader.ytdlp_note", lang))

    with widgets.card() as bili_box:
        ui.label("Bilibili").classes("text-sm font-bold")
        visitor = ui.switch(i18n.t("settings.downloader.visitor", lang),
                            value=bool(current.get("no_credential")))
        high_res = ui.switch(i18n.t("settings.downloader.high_res", lang),
                             value=bool(current.get("download_high_res")))
        high_res.set_enabled(not visitor.value)

        def on_visitor_change(event) -> None:
            high_res.set_enabled(not bool(event.value))

        visitor.on_value_change(on_visitor_change)
        login_label = ui.label(_credential_text(lang)).classes("text-xs")

        def apply_login_result(payload: dict) -> None:
            login_label.set_text(_login_text(payload, lang))

        async def on_check_login() -> None:
            result = await widgets.run_task(
                session, i18n.t("settings.downloader.task.check_login", lang),
                settings_ops.bilibili_check_login)
            if result["ok"]:
                apply_login_result(dict(result["result"] or {}))

        async def on_qr_login() -> None:
            proxy = str(proxy_input.value or "") if proxy_switch.value else None
            result = await widgets.run_task(
                session, i18n.t("settings.downloader.task.qr", lang),
                settings_ops.bilibili_start_qr_login, proxy)
            if result["ok"]:
                _open_qr_dialog(session, dict(result["result"] or {}), apply_login_result)

        def on_logout() -> None:
            try:
                result = settings_ops.bilibili_logout()
            except CoreError as exc:
                ui.notify(exc.message, type="negative")
                return
            apply_login_result(result)
            session.log(i18n.t("settings.downloader.logged_out", lang), "warn")
            ui.notify(str(result.get("message")
                          or i18n.t("settings.downloader.logout_done", lang)),
                      type="info")

        with ui.row().classes("gap-2"):
            ui.button(i18n.t("settings.downloader.qr_login", lang),
                      on_click=on_qr_login).props("dense")
            ui.button(i18n.t("settings.downloader.check_login", lang),
                      on_click=on_check_login).props("dense flat")
            ui.button(i18n.t("settings.downloader.logout", lang),
                      on_click=on_logout).props("dense flat")
        widgets.note(i18n.t("settings.downloader.cred_note", lang))

    with widgets.card():
        ui.label(i18n.t("settings.downloader.search_title", lang)).classes(
            "text-sm font-bold")
        wait = list(current.get("search_wait_time") or [5, 10])
        with ui.row().classes("gap-3 flex-wrap items-end"):
            max_results = ui.number(
                i18n.t("settings.downloader.max_results", lang),
                value=_as_int(current.get("search_max_results"), 5),
                min=1, max=20, precision=0).props(
                "dense outlined").classes("w-36")
            scan_pages = ui.number(
                i18n.t("settings.downloader.scan_pages", lang),
                value=_as_int(current.get("search_scan_pages"), 2),
                min=1, max=3, precision=0).props(
                "dense outlined").classes("w-32")
            wait_low = ui.number(
                i18n.t("settings.downloader.wait_low", lang),
                value=_as_float(wait[0], 5),
                min=WAIT_RANGE[0], max=WAIT_RANGE[1]).props(
                "dense outlined").classes("w-40")
            wait_high = ui.number(
                i18n.t("settings.downloader.wait_high", lang),
                value=_as_float(wait[1], 10),
                min=WAIT_RANGE[0], max=WAIT_RANGE[1]).props(
                "dense outlined").classes("w-40")
        with ui.row().classes("gap-3 flex-wrap items-end"):
            search_concurrency = ui.number(
                i18n.t("settings.downloader.search_concurrency", lang),
                value=_as_int(current.get("search_concurrency"), 3),
                min=settings_ops.SEARCH_CONCURRENCY_RANGE[0],
                max=settings_ops.SEARCH_CONCURRENCY_RANGE[1], precision=0).props(
                "dense outlined").classes("w-36")
            download_concurrency = ui.number(
                i18n.t("settings.downloader.download_concurrency", lang),
                value=_as_int(current.get("download_concurrency"), 1),
                min=settings_ops.DOWNLOAD_CONCURRENCY_RANGE[0],
                max=settings_ops.DOWNLOAD_CONCURRENCY_RANGE[1], precision=0).props(
                "dense outlined").classes("w-36")
        widgets.note(i18n.t("settings.downloader.search_note", lang))
        widgets.note(i18n.t("settings.downloader.download_note", lang))

        def on_save() -> None:
            payload = dict(current)
            payload.update({
                "downloader": choice["value"],
                "use_proxy": bool(proxy_switch.value),
                "proxy_address": str(proxy_input.value or ""),
                "no_credential": bool(visitor.value),
                "download_high_res": bool(high_res.value),
                "youtube_channel": str(channel.value or ""),
                "cookies_from_browser": str(cookies_browser.value or ""),
                "cookies_file": cookies_state["path"],
                "search_max_results": _as_int(max_results.value, 5),
                "search_scan_pages": _as_int(scan_pages.value, 2),
                "search_wait_time": [_as_float(wait_low.value, 5),
                                     _as_float(wait_high.value, 10)],
                "search_concurrency": _as_int(search_concurrency.value, 3),
                "download_concurrency": _as_int(download_concurrency.value, 1),
            })
            try:
                settings_ops.apply_settings(payload)
            except CoreError as exc:
                ui.notify(exc.message, type="negative")
                return
            session.log(i18n.t("settings.downloader.saved", lang), "ok")
            ui.notify(i18n.t("settings.downloader.saved", lang), type="positive")

        ui.button(i18n.t("settings.downloader.save", lang), on_click=on_save).props(
            "dense unelevated color=primary")

    def on_downloader_change(event) -> None:
        value = str(event.value or "bilibili")
        choice["value"] = value
        _sync_visibility(value, ytdlp_box, bili_box)

    downloader_select.on_value_change(on_downloader_change)
    _sync_visibility(choice["value"], ytdlp_box, bili_box)


__all__ = ["DOWNLOADER_OPTIONS", "QR_POLL_SECONDS", "downloader"]
