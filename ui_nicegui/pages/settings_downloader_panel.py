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
from ui_nicegui import widgets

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


def _login_text(payload: dict) -> str:
    """`bilibili_*` 的結構化結果 → 一行狀態文字。"""
    if payload.get("logged_in"):
        name = str(payload.get("username") or "").strip()
        return f"已登入：{name}" if name else "已登入（未取得帳號名）"
    return str(payload.get("message") or "未登入")


def _credential_text() -> str:
    """不連網的初始狀態：只說有沒有憑證檔，真正有效性交給「檢查登入狀態」。"""
    try:
        exists = bool(settings_ops.credential_state()[0])
    except OSError:
        exists = False
    if exists:
        return "已檢測到本機 B 站憑證（按「檢查登入狀態」連網驗證）"
    return "未登入（掃碼登入後才能下載 480P 以上畫質）"


def _sync_visibility(value: str, ytdlp_box, bili_box) -> None:
    ytdlp_box.visible = value == "yt-dlp"
    bili_box.visible = value == "bilibili"


def _stop_timer(store: dict) -> None:
    handle = store.get("handle")
    if handle is not None:
        handle.active = False


def _open_qr_dialog(session, started: dict, on_success) -> None:
    """顯示 QR 圖並每 2 秒輪詢；成功／過期／錯誤就停 timer。"""
    qr_session = started.get("session")
    timer = {"handle": None}
    guard = {"busy": False}
    dialog = ui.dialog()
    with dialog, ui.card().classes("items-center gap-2 w-80"):
        ui.label("B 站掃碼登入").classes("text-sm font-bold")
        ui.image(str(started.get("qr_data_url") or "")).classes("w-56 h-56")
        status = ui.label("請用 B 站手機 App 掃碼；每 2 秒自動檢查。").classes(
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
                status.set_text(f"查詢掃碼狀態失敗：{exc}")
                return
            finally:
                guard["busy"] = False
            state = str(result.get("state") or "")
            status.set_text(str(result.get("message") or ""))
            if state in ("success", "timeout", "error"):
                _stop_timer(timer)
            if state == "success":
                on_success(result)
                session.log("B 站掃碼登入成功", "ok")
                dialog.close()

        timer["handle"] = ui.timer(QR_POLL_SECONDS, poll, active=True)
        ui.button("關閉", on_click=close).props("dense flat")
    dialog.open()


def downloader(session, panel) -> None:
    """「影片下載器」分組：下載器／代理／平台選項／搜尋與並行／儲存。"""
    try:
        current = settings_ops.read_settings()["settings"]
    except CoreError as exc:
        with widgets.card():
            ui.label(f"讀不到下載器設定：{exc.message}").classes("text-xs text-red-300")
        return

    saved = str(current.get("downloader") or "bilibili")
    choice = {"value": _downloader_choice(saved)}

    with widgets.card():
        ui.label("影片下載器").classes("text-sm font-bold")
        if saved == "youtube":
            ui.label("偵測到舊設定 youtube（pytubefix）：該方案已不再提供，這裡會改用 yt-dlp。"
                     ).classes("text-[11px] text-amber-600")
        downloader_select = ui.select(DOWNLOADER_OPTIONS, value=choice["value"],
                                      label="下載器").props(
            "dense outlined").classes("w-64")
    with widgets.card():
        ui.label("代理").classes("text-sm font-bold")
        proxy_switch = ui.switch("使用代理", value=bool(current.get("use_proxy")))
        proxy_input = ui.input("代理位址", value=str(current.get("proxy_address") or "")).props(
            "dense outlined").classes("w-64")
        proxy_input.set_enabled(bool(proxy_switch.value))

        def on_proxy_change(event) -> None:
            proxy_input.set_enabled(bool(event.value))

        proxy_switch.on_value_change(on_proxy_change)
        widgets.note("格式可寫 127.0.0.1:7890；未勾選時代理欄位停用。")

    with widgets.card() as ytdlp_box:
        ui.label("YouTube (yt-dlp)").classes("text-sm font-bold")
        channel = ui.input("優先從頻道搜尋（留空＝全站搜尋）",
                           value=str(current.get("youtube_channel") or "")
                           or "@chunithm_humen").props("dense outlined").classes("w-80")
        widgets.note("yt-dlp 方案免 OAuth／PO Token／API Key，也不需要登入 YouTube 帳號。")

    with widgets.card() as bili_box:
        ui.label("Bilibili").classes("text-sm font-bold")
        visitor = ui.switch("不登錄 B 站帳號（遊客模式）",
                            value=bool(current.get("no_credential")))
        high_res = ui.switch("下載高解析度影片",
                             value=bool(current.get("download_high_res")))
        high_res.set_enabled(not visitor.value)

        def on_visitor_change(event) -> None:
            high_res.set_enabled(not bool(event.value))

        visitor.on_value_change(on_visitor_change)
        login_label = ui.label(_credential_text()).classes("text-xs")

        def apply_login_result(payload: dict) -> None:
            login_label.set_text(_login_text(payload))

        async def on_check_login() -> None:
            result = await widgets.run_task(
                session, "檢查 B 站登入狀態", settings_ops.bilibili_check_login)
            if result["ok"]:
                apply_login_result(dict(result["result"] or {}))

        async def on_qr_login() -> None:
            proxy = str(proxy_input.value or "") if proxy_switch.value else None
            result = await widgets.run_task(
                session, "取得 B 站登入二維碼",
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
            session.log("已登出 B 站", "warn")
            ui.notify(str(result.get("message") or "已登出"), type="info")

        with ui.row().classes("gap-2"):
            ui.button("掃碼登入", on_click=on_qr_login).props("dense")
            ui.button("檢查登入狀態", on_click=on_check_login).props("dense flat")
            ui.button("登出", on_click=on_logout).props("dense flat")
        widgets.note("憑證只寫本機 cred_datas/；掃碼成功後下載器會在下一輪重新建立。")

    with widgets.card():
        ui.label("搜尋與並行").classes("text-sm font-bold")
        wait = list(current.get("search_wait_time") or [5, 10])
        with ui.row().classes("gap-3 flex-wrap items-end"):
            max_results = ui.number("保留候選條數",
                                    value=_as_int(current.get("search_max_results"), 5),
                                    min=1, max=20, precision=0).props(
                "dense outlined").classes("w-36")
            scan_pages = ui.number("掃描頁數",
                                   value=_as_int(current.get("search_scan_pages"), 2),
                                   min=1, max=3, precision=0).props(
                "dense outlined").classes("w-32")
            wait_low = ui.number("搜尋間隔下限（秒）", value=_as_float(wait[0], 5),
                                 min=WAIT_RANGE[0], max=WAIT_RANGE[1]).props(
                "dense outlined").classes("w-40")
            wait_high = ui.number("搜尋間隔上限（秒）", value=_as_float(wait[1], 10),
                                  min=WAIT_RANGE[0], max=WAIT_RANGE[1]).props(
                "dense outlined").classes("w-40")
        with ui.row().classes("gap-3 flex-wrap items-end"):
            search_concurrency = ui.number(
                "併發搜尋數", value=_as_int(current.get("search_concurrency"), 3),
                min=settings_ops.SEARCH_CONCURRENCY_RANGE[0],
                max=settings_ops.SEARCH_CONCURRENCY_RANGE[1], precision=0).props(
                "dense outlined").classes("w-36")
            download_concurrency = ui.number(
                "併發下載數", value=_as_int(current.get("download_concurrency"), 4),
                min=settings_ops.DOWNLOAD_CONCURRENCY_RANGE[0],
                max=settings_ops.DOWNLOAD_CONCURRENCY_RANGE[1], precision=0).props(
                "dense outlined").classes("w-36")
        widgets.note("併發搜尋數：YouTube 建議 3、B 站建議 1（風控較嚴，過高容易被限流）。")
        widgets.note("併發下載數預設 4；頻寬吃緊時可調低，調高不一定更快。")

        def on_save() -> None:
            payload = dict(current)
            payload.update({
                "downloader": choice["value"],
                "use_proxy": bool(proxy_switch.value),
                "proxy_address": str(proxy_input.value or ""),
                "no_credential": bool(visitor.value),
                "download_high_res": bool(high_res.value),
                "youtube_channel": str(channel.value or ""),
                "search_max_results": _as_int(max_results.value, 5),
                "search_scan_pages": _as_int(scan_pages.value, 2),
                "search_wait_time": [_as_float(wait_low.value, 5),
                                     _as_float(wait_high.value, 10)],
                "search_concurrency": _as_int(search_concurrency.value, 3),
                "download_concurrency": _as_int(download_concurrency.value, 4),
            })
            try:
                settings_ops.apply_settings(payload)
            except CoreError as exc:
                ui.notify(exc.message, type="negative")
                return
            session.log("下載器設定已儲存", "ok")
            ui.notify("下載器設定已儲存", type="positive")

        ui.button("儲存下載器設定", on_click=on_save).props(
            "dense unelevated color=primary")

    def on_downloader_change(event) -> None:
        value = str(event.value or "bilibili")
        choice["value"] = value
        _sync_visibility(value, ytdlp_box, bili_box)

    downloader_select.on_value_change(on_downloader_change)
    _sync_visibility(choice["value"], ytdlp_box, bili_box)


__all__ = ["DOWNLOADER_OPTIONS", "QR_POLL_SECONDS", "downloader"]
