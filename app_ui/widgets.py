"""共用小元件：存檔文字、長任務執行、進度卡、統計卡、錯誤提示。

UI 與 core 的分界（2026-12-09 紅線）：
- 這裡不做檔案 I/O、不解析 JSON；進度一律讀 `core.save_state` 的正規化結果。
- 長任務一律經 `run_blocking`（NiceGUI 的 `run.io_bound`）丟到執行緒池，
  避免同步 core 呼叫卡住事件迴圈（卡片／渲染動輒數十秒到數分鐘）。
- 進度來源只有一個：`save_manifest.json` 的 `run` 欄位由 core 自己寫，
  這裡只把「跑到第幾首／在做什麼」翻成畫面。
"""
from __future__ import annotations

from typing import Any, Callable

from nicegui import run, ui

from core import save_index, save_state
from core.contracts import CoreError, NotReady

PROGRESS_INTERVAL = 1.0
WATCH_INTERVAL = 1.0


def save_key(session) -> tuple[str, str]:
    return (
        str(getattr(session, "username", "") or ""),
        str(getattr(session, "save_id", "") or ""),
    )


def limit_or_none(value) -> int | None:
    """number 輸入 → int 或 None（空值／0＝不限制）。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 1 else None


def clock_text(value) -> str:
    """秒數 → m:ss（給時長欄位用；不是時鐘時間）。"""
    try:
        total = int(float(value or 0))
    except (TypeError, ValueError):
        return "—"
    return f"{total // 60}:{total % 60:02d}"


def save_text(session) -> str:
    """頁首與各頁共用的一行存檔字串。"""
    username, save_id = save_key(session)
    return f"{username}/{save_id}" if username and save_id else "尚未選擇存檔"


def paths_or_raise(session) -> dict:
    """目前存檔的路徑；沒選存檔是「還沒就緒」，不是錯誤。"""
    paths = session.paths()
    if not paths:
        raise NotReady("尚未選擇存檔", hint="先到「① 存檔」選一份存檔")
    return dict(paths)


def remember_save(session) -> None:
    username, save_id = save_key(session)
    if username and save_id:
        save_index.remember_last_save(username, save_id, root=session.root)


async def run_blocking(fn: Callable[..., Any], *args, **kwargs) -> Any:
    """把同步 core 呼叫丟執行緒池；例外照原樣往上丟，由頁面決定怎麼顯示。"""
    return await run.io_bound(fn, *args, **kwargs)


def notify_exception(exc: BaseException) -> None:
    if isinstance(exc, NotReady):
        ui.notify(str(exc), type="info")
    elif isinstance(exc, CoreError):
        ui.notify(exc.message, type="negative")
    else:
        ui.notify(f"未預期錯誤：{exc}", type="negative")


def run_snapshot(paths: dict | None) -> dict:
    """目前生成工作的正規化快照（唯讀；判定「還在跑」用 core.save_state.is_running）。"""
    manifest = save_state.load_manifest(paths) if paths else {}
    info = dict(manifest.get("run") or {})
    return {
        "running": bool(paths) and save_state.is_running(paths, info),
        "kind": str(info.get("kind") or ""),
        "done": int(info.get("done") or 0),
        "total": int(info.get("total") or 0),
        "message": str(info.get("message") or ""),
        "last_run": dict(manifest.get("last_run") or {}),
    }


def last_run_text(last: dict) -> str:
    if not last:
        return "閒置"
    kind = str(last.get("kind") or "")
    parts = [f"上次：{kind}" if kind else "上次"]
    for key in ("total", "ok", "failed"):
        value = last.get(key)
        if isinstance(value, int):
            parts.append(f"{key} {value}")
    if last.get("error"):
        parts.append(f"錯誤：{last['error']}")
    return "｜".join(parts)


def stat(label: str, value) -> None:
    """一張小統計卡（標籤＋數值）。"""
    with ui.card().classes("chugen-card px-3 py-2 min-w-[130px] gap-0"):
        ui.label(str(label)).classes("text-xs chugen-muted")
        ui.label(str(value)).classes("text-xl font-bold")


def stat_row(items) -> None:
    with ui.row().classes("gap-3 flex-wrap"):
        for label, value in items:
            stat(label, value)


def _progress_key(session) -> tuple:
    """進度卡要不要重畫的判準：只在真正變了才動 DOM。"""
    snap = run_snapshot(session.paths())
    last = snap["last_run"]
    return (
        snap["running"], snap["done"], snap["total"], snap["message"],
        last.get("kind"), last.get("total"), last.get("ok"), last.get("failed"),
        last.get("error"),
    )


def progress_panel(session) -> None:
    """進度卡：讀 save_manifest.run，每 1 秒檢查一次（有變才重畫）。

    任務本身在執行緒池跑，這裡只是旁觀；沒有存檔或閒置時顯示上次結果。
    """

    @ui.refreshable
    def panel() -> None:
        paths = session.paths()
        snap = run_snapshot(paths)
        with ui.card().classes("chugen-card w-full px-3 py-2 gap-1"):
            if not paths:
                ui.label("尚未選擇存檔").classes("text-xs chugen-muted")
                return
            if snap["running"]:
                kind = snap["kind"] or "工作"
                ui.label(f"進行中：{kind}｜{snap['done']}/{snap['total']}").classes("text-sm")
                total = max(snap["total"], 1)
                ui.linear_progress(
                    value=min(snap["done"] / total, 1.0), show_value=False
                ).props("rounded")
                ui.label(snap["message"] or "…").classes("text-xs chugen-muted")
            else:
                ui.label(last_run_text(snap["last_run"])).classes("text-xs chugen-muted")

    panel()
    state = {"key": None}

    def tick() -> None:
        key = _progress_key(session)
        if key == state["key"]:
            return
        state["key"] = key
        panel.refresh()

    ui.timer(PROGRESS_INTERVAL, tick)


def watch_save(session, *refreshers) -> None:
    """存檔被 ① 頁切換時，重畫傳進來的 refreshable 或呼叫具名重整函式。

    收 refreshable（有 `.refresh()`）或零參數 callable，兩種都行；這樣「換存檔要清掉
    上一份結果」這種一次性動作也能掛在同一個 timer 上，不必再多一個輪詢。
    """
    state = {"key": save_key(session)}

    def tick() -> None:
        key = save_key(session)
        if key == state["key"]:
            return
        state["key"] = key
        for refresher in refreshers:
            refresh = getattr(refresher, "refresh", None)
            if callable(refresh):
                refresh()
            else:
                refresher()

    ui.timer(WATCH_INTERVAL, tick)


__all__ = [
    "PROGRESS_INTERVAL",
    "save_key",
    "save_text",
    "paths_or_raise",
    "remember_save",
    "run_blocking",
    "notify_exception",
    "run_snapshot",
    "last_run_text",
    "stat",
    "stat_row",
    "progress_panel",
    "watch_save",
    "limit_or_none",
    "clock_text",
]
