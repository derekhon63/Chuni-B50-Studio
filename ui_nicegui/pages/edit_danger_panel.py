"""③ 剪輯頁「高級設置／危險區域」：路徑現況＋破壞性操作（T6／T8／T9）。

T7「遷移舊存檔剪輯數據」已確認是死功能（來源 `old_video_configs.json` 在 v2 從未產生），
依 UI_TODO 直接移除、不留佔位。

分工：
- 檔案存在性、讀寫、刪除一律 `core.danger_ops`／`core.paths`；這裡只用 `session.paths()`
  與 `edit_panels.safe_payload()` 這些現成結果判斷按鈕要不要禁用，不自己做 I/O。
- 確認彈窗由 `confirm_dialog.create()` 建一次（`danger_card` 每頁只呼叫一次），
  T6／T8／T9 共用同一個實例；執行期確認鈕禁用、取消鈕可用。
- 成功後 `notify_safe`＋`session.log(..., "ok")`，並刷新本卡（`body.refresh`）與頁面狀態條
  （`refresh`；可能是 async，一律 await 完再讓彈窗關閉）。
"""
from __future__ import annotations

import inspect

from nicegui import ui

from core import danger_ops, paths, settings_ops
from ui_nicegui import confirm_dialog, widgets
from ui_nicegui.pages import edit_panels


def danger_card(session, state: dict, refresh) -> None:
    """頁面級建一次：確認彈窗在 refreshable 外，按鈕與現況資訊在 `body` 內可重畫。"""
    dialog = confirm_dialog.create()
    with ui.expansion("高級設置 / 存檔遷移 / 危險區域").classes("w-full wb-card"):

        @ui.refreshable
        def body() -> None:
            _body(session, dialog, body, refresh)

        body()


# ---------------------------------------------------------------- 版面
def _body(session, dialog, refresher, refresh) -> None:
    paths_ = dict(session.paths() or {})
    config_path = str(paths_.get("video_config") or "")
    payload = edit_panels.safe_payload(session)
    payload = payload if isinstance(payload, dict) else None
    has_config = payload is not None
    count = len(payload.get("main") or []) if payload else 0

    with ui.row().classes("gap-2 flex-wrap"):
        ui.button("打開配置文件夾", on_click=_open_save_dir(session)).props("dense flat")
        ui.button("打開譜面確認下載文件夾", on_click=_open_downloads).props("dense flat")

    if has_config:
        ui.label(f"剪輯配置：{config_path}").classes(
            "text-[11px] wb-muted whitespace-normal break-words min-w-0")
    else:
        ui.label("這份存檔還沒有剪輯配置"
                 + (f"（預計路徑：{config_path}）" if config_path else "")).classes(
            "text-[11px] text-amber-300 whitespace-normal break-words min-w-0")

    with ui.row().classes("gap-2 flex-wrap items-center"):
        ui.button("更新成績圖存檔路徑", on_click=_relink_picker(
            session, dialog, count, config_path, refresher, refresh)).props(
            "dense no-caps" + ("" if has_config else " disable"))
        ui.button("刪除視頻配置文件", on_click=_delete_config_picker(
            session, dialog, config_path, refresher, refresh)).props(
            "dense no-caps color=negative" + ("" if has_config else " disable"))
        ui.button("刪除所有已下載視頻", on_click=_clear_downloads_picker(
            session, dialog, refresher, refresh)).props(
            "dense no-caps color=negative")
    if not has_config:
        ui.label("這份存檔還沒有剪輯配置；「更新成績圖路徑」與「刪除視頻配置文件」先停用。"
                 ).classes("text-[11px] wb-muted")
    else:
        ui.label("「更新成績圖存檔路徑」會用當前模版重算 main_image 並覆寫 "
                 "video_configs.json；其餘三顆都是刪檔，二次確認後不可撤銷。"
                 ).classes("text-[11px] wb-muted")


def _open_save_dir(session):
    def on_open() -> None:
        target = session.save_dir()
        paths.open_file_explorer(target or paths.DATA_ROOT)
    return on_open


def _open_downloads() -> None:
    paths.open_file_explorer(paths.resolve_data_path(settings_ops.DOWNLOADS_DIR))


# ---------------------------------------------------------------- T6 重指卡片路徑
def _relink_picker(session, dialog, count: int, config_path: str, refresher, refresh):
    async def on_confirm():
        result = await widgets.run_task(
            session, "更新成績圖存檔路徑", danger_ops.relink_main_image_paths,
            dict(session.paths() or {}))
        if not result["ok"]:
            return result["error"] or False
        message = _relink_text(result["result"] or {})
        session.log(message, "ok")
        widgets.notify_safe(message, type="positive")
        await _refresh_all(refresher, refresh)
        return True

    def on_relink() -> None:
        dialog.open(
            title="更新成績圖存檔路徑？",
            body=(f"將用當前模版重算 {count} 筆 main_image，並覆寫：\n"
                  f"{config_path}\n"
                  "缺圖的段落路徑會先指對，待 ② 準備頁生成卡片後即可命中。"),
            confirm_text="確定更新",
            on_confirm=on_confirm)

    return on_relink


def _relink_text(result: dict) -> str:
    names = [_basename(item) for item in (result.get("missing_files") or [])]
    text = (f"已更新 {int(result.get('updated') or 0)} 筆／跳過 "
            f"{int(result.get('skipped') or 0)} 筆／缺圖 {len(names)} 張")
    if names:
        text += f"（{'、'.join(names[:3])}{'…' if len(names) > 3 else ''}）"
    return text


# ---------------------------------------------------------------- T8 刪剪輯配置
def _delete_config_picker(session, dialog, config_path: str, refresher, refresh):
    async def on_confirm():
        result = await widgets.run_task(
            session, "刪除視頻配置文件", danger_ops.delete_video_config,
            dict(session.paths() or {}))
        if not result["ok"]:
            return _config_error_text(result.get("error") or "")
        session.log("已刪除視頻配置文件", "ok")
        widgets.notify_safe("已刪除視頻配置文件；需要時回 ② 準備頁重新生成。", type="positive")
        await _refresh_all(refresher, refresh)
        return True

    def on_delete() -> None:
        name = _basename(config_path) or "video_configs.json"
        dialog.open(
            title="刪除視頻配置文件？",
            body=(f"檔名：{name}\n路徑：{config_path}\n"
                  "會刪掉整份剪輯時間軸（片段、文案、貼圖設定），不可撤銷。"),
            on_confirm=on_confirm)

    return on_delete


def _config_error_text(message: str) -> str:
    """`video_config_missing` 已經是人話；這裡再把「沒有剪輯配置」收斂成一句。"""
    text = str(message or "")
    if "video_config_missing" in text or "沒有剪輯配置" in text:
        return "這份存檔還沒有剪輯配置，不用刪。"
    return text or False


# ---------------------------------------------------------------- T9 清下載暫存
def _clear_downloads_picker(session, dialog, refresher, refresh):
    async def on_confirm():
        result = await widgets.run_task(
            session, "刪除所有已下載視頻", danger_ops.clear_downloads)
        if not result["ok"]:
            return result["error"] or False
        message = _clear_text(result["result"] or {})
        session.log(message, "ok")
        widgets.notify_safe(message, type="positive")
        await _refresh_all(refresher, refresh)
        return True

    async def on_scan() -> None:
        result = await widgets.run_task(
            session, "檢查已下載視頻", danger_ops.inspect_downloads)
        if not result["ok"]:
            return
        info = result["result"] or {}
        files = int(info.get("files") or 0)
        if files <= 0:
            widgets.notify_safe("目前沒有已下載視頻")
            return
        if not widgets.ui_alive():
            return
        dialog.open(
            title=f"刪除所有已下載視頻？（{files} 個檔案）",
            body=(f"將刪除 {files} 個檔案、共 {_size_text(info.get('bytes'))}：\n"
                  f"{info.get('path') or ''}\n"
                  "只刪下載暫存，不動任何存檔的成品影片；此操作不可撤銷。"),
            on_confirm=on_confirm)

    return on_scan


def _clear_text(result: dict) -> str:
    failed = [item for item in (result.get("failed") or []) if isinstance(item, dict)]
    names = [str(item.get("name") or "") for item in failed]
    text = (f"已刪 {int(result.get('deleted') or 0)} 個檔案／釋放 "
            f"{_size_text(result.get('bytes_freed'))}")
    if failed:
        text += (f"；失敗 {len(failed)} 個"
                 f"（{'、'.join(names[:3])}{'…' if len(names) > 3 else ''}）")
    return text


def _size_text(value) -> str:
    """bytes → 人看的 MB／GB（純數字換算，不碰檔案）。"""
    try:
        size = float(value or 0)
    except (TypeError, ValueError):
        size = 0.0
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.2f} GB"
    return f"{size / 1024 ** 2:.1f} MB"


def _basename(raw: str) -> str:
    return str(raw or "").replace("\\", "/").rsplit("/", 1)[-1]


# ---------------------------------------------------------------- 共用
async def _refresh_all(refresher, refresh) -> None:
    """重畫本卡＋頁面狀態條；`refresh` 是 `edit.py` 的 async 回呼（可能是同步 callable）。"""
    refresh_self = getattr(refresher, "refresh", None)
    if callable(refresh_self):
        refresh_self()
    if not callable(refresh):
        return
    result = refresh()
    if inspect.isawaitable(result):
        await result


__all__ = ["danger_card"]
