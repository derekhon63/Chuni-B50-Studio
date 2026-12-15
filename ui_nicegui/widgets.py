"""工作台共用小元件：長任務入口、進度條、統計卡、篩選 chip、TODO 佔位。

紅線（與舊包同一條）：
- 這裡不做檔案 I/O、不解析 JSON、不呼叫外部命令；資料一律經 core。
- 長任務只經過 `run_task`（NiceGUI `run.io_bound`）丟執行緒池，回主執行緒再更新畫面，
  所以按鈕按下去不會凍住整頁。
- 進度來源只有一個：`save_manifest.json` 的 `run` 欄位（core 自己寫），這裡只讀。
"""
from __future__ import annotations

import inspect
from typing import Any, Callable

from nicegui import context, run, ui

from core import save_state
from core.contracts import CoreError, NotReady
from ui_nicegui import i18n

PROGRESS_INTERVAL = 1.0


# ---------------------------------------------------------------- 數字／文字
def int_or_none(value) -> int | None:
    """輸入框 → 整數；空值或 0 視為「不限制」。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 1 else None


def clock_text(value) -> str:
    """秒數 → m:ss（時長欄位用，不是時鐘時間）。"""
    try:
        total = int(float(value or 0))
    except (TypeError, ValueError):
        return "—"
    return f"{total // 60}:{total % 60:02d}"


# ---------------------------------------------------------------- 錯誤回饋
def notify_exception(exc: BaseException) -> None:
    if isinstance(exc, NotReady):
        ui.notify(str(exc), type="info")
    elif isinstance(exc, CoreError):
        ui.notify(exc.message, type="negative")
    else:
        ui.notify(i18n.t("widgets.unexpected_error", error=exc), type="negative")


# ---------------------------------------------------------------- 安全更新
def ui_alive() -> bool:
    """這條回呼所在的頁面還在不在：頁面被釋放（slot 的父元素被回收）→ False。

    長任務跑完才回主執行緒更新畫面時，使用者可能已經離開該頁；那時建立元素／
    跳通知都會拋 `RuntimeError: The parent element this slot belongs to has been
    deleted.`。判準只看畫面：客戶端本身被刪、或 slot 的父元素已被回收，都算離開。
    """
    try:
        parent = context.slot.parent
    except RuntimeError:
        return False
    return not bool(getattr(parent.client, "is_deleted", False))


def notify_safe(text: str, *, type: str = "info") -> bool:
    """跳通知，但頁面已釋放就安靜跳過（活動記錄由呼叫端照寫，不經過這裡）。

    頁面還在 → 與 `ui.notify` 完全一樣（同樣文字、同樣 type）。回傳頁面是否還在，
    呼叫端據此一併跳過後面的 refresh／rebuild，免得同一個例外換個地方爆。
    """
    if not ui_alive():
        return False
    ui.notify(text, type=type)
    return True


# ---------------------------------------------------------------- 長任務
async def run_task(session, label: str, fn: Callable[..., Any],
                   *args, **kwargs) -> dict:
    """把一次同步 core 呼叫丟執行緒池，回 `{"ok", "result", "error"}`。

    錯誤不吞：寫活動記錄、跳通知、回傳錯誤字串，讓呼叫端決定畫面怎麼收尾
    （例如重新整理清單或停在原狀）。執行中會把 label 放進 session.activity，
    工作台底部那條活動列據此顯示「現在在做什麼」。
    """
    session.activity = label
    session.log(i18n.t("widgets.log_start", label=label), "run")
    try:
        result = await run.io_bound(fn, *args, **kwargs)
    except (NotReady, CoreError) as exc:
        message = str(exc) if isinstance(exc, NotReady) else exc.message
        session.log(i18n.t("widgets.log_error", label=label, error=message), "error")
        if ui_alive():
            notify_exception(exc)
        return {"ok": False, "result": None, "error": message}
    except Exception as exc:  # noqa: BLE001 - 不能讓畫面停在「執行中」的假狀態
        session.log(i18n.t("widgets.log_unexpected", label=label, error=repr(exc)), "error")
        if ui_alive():
            ui.notify(i18n.t("widgets.task_failed", label=label, error=exc), type="negative")
        return {"ok": False, "result": None, "error": str(exc)}
    finally:
        session.activity = ""
    session.log(i18n.t("widgets.log_done", label=label), "ok")
    return {"ok": True, "result": result, "error": ""}


# ---------------------------------------------------------------- 進度（讀 manifest）
def run_snapshot(paths: dict | None) -> dict:
    """目前工作進度的正規化快照（唯讀）。"""
    if not paths:
        return {"running": False, "kind": "", "done": 0, "total": 0,
                "stage": "", "stage_label": "", "message": "", "last_run": {}}
    manifest = save_state.load_manifest(paths)
    info = dict(manifest.get("run") or {})
    return {
        "running": save_state.is_running(paths, info),
        "kind": str(info.get("kind") or ""),
        "done": int(info.get("done") or 0),
        "total": int(info.get("total") or 0),
        "stage": str(info.get("stage") or ""),
        "stage_label": str(info.get("stage_label") or ""),
        "message": str(info.get("message") or ""),
        "last_run": dict(manifest.get("last_run") or {}),
    }


def last_run_text(last: dict) -> str:
    if not last:
        return i18n.t("widgets.idle")
    parts = [i18n.t("widgets.last_run", kind=last.get("kind") or i18n.t("shell.job"))]
    for key in ("total", "ok", "failed"):
        value = last.get(key)
        if isinstance(value, int):
            parts.append(f"{key} {value}")
    if last.get("error"):
        parts.append(i18n.t("widgets.last_error", error=last["error"]))
    return "｜".join(parts)


# ---------------------------------------------------------------- 版面小件
def heading(text: str, caption: str = "") -> None:
    with ui.column().classes("gap-0"):
        ui.label(text).classes("text-sm font-bold")
        if caption:
            ui.label(caption).classes("text-xs wb-muted")


def card(*, padding: str = "px-4 py-3") -> ui.card:
    return ui.card().props("flat").classes(f"wb-card w-full gap-2 {padding}")


def stat(label: str, value) -> None:
    with ui.column().classes("wb-stat px-3 py-1 gap-0"):
        ui.label(str(label)).classes("text-[11px] wb-muted")
        ui.label(str(value)).classes("text-base font-bold")


def stat_row(items) -> None:
    with ui.row().classes("gap-2 flex-wrap"):
        for label, value in items:
            stat(label, value)


def chip(label: str, on: bool, on_click=None):
    """一整排用的篩選 chip（不用下拉；保留「顯示 N/M」的計數）。"""
    return ui.button(label, on_click=on_click, color=None).props(
        "dense flat no-caps").classes(
        "wb-chip" + (" wb-chip-on" if on else ""))


def empty(text: str, hint: str = "") -> None:
    with ui.column().classes("w-full items-center gap-1 py-6"):
        ui.label(text).classes("text-sm wb-muted")
        if hint:
            ui.label(hint).classes("text-xs wb-muted")


def todo_placeholder(what: str, why: str) -> None:
    """core 還沒有這個入口時的可見佔位：按鈕禁用 + 寫明缺什麼，不做假動作。"""
    with ui.row().classes("items-center gap-2 wb-todo px-2 py-1 flex-wrap"):
        ui.button(i18n.t("widgets.todo", what=what)).props("dense disable no-caps")
        ui.label(i18n.t("widgets.todo_reason", why=why)).classes(
            "text-[11px] wb-muted whitespace-normal break-words min-w-0 flex-1")


def watch_save(session, *refreshers) -> None:
    """① 頁換存檔時重畫各頁的子面板（1 秒比對一次，沒變就不動 DOM）。

    refresher 可能是同步函式、async 函式，或帶 `.refresh` 的 refreshable（其 refresh
    本身也可能是 async）。一律先呼叫，回傳可 await 的才 await：只判斷 `callable`
    會讓 async 函式變成沒人 await 的 coroutine，畫面就不會重畫。
    """
    state = {"key": (session.username, session.save_id)}

    async def tick() -> None:
        key = (session.username, session.save_id)
        if key == state["key"]:
            return
        state["key"] = key
        for refresher in refreshers:
            refresh = getattr(refresher, "refresh", None)
            target = refresh if callable(refresh) else refresher
            if not callable(target):
                continue
            result = target()
            if inspect.isawaitable(result):
                await result

    ui.timer(1.0, tick)


# ---------------------------------------------------------------- 分頁慢讀
def section_async(session, panel, name: str, fn: Callable[..., Any], paths: dict) -> Any:
    """先畫載入狀態，再一次性 timer 丟執行緒池讀；頁面已釋放就安靜收手。

    回快取資料；還沒好（或讀取失敗）回 None，呼叫端直接 return 讓下次 refresh 接手。
    同一存檔只讀一次，切分頁／重畫不會同步卡住 UI 執行緒或重複打 core。
    """
    store = getattr(session, "_section_loads", None)
    if not isinstance(store, dict):
        store = {}
        session._section_loads = store
    key = (str(session.root), session.username, session.save_id, name)
    cache = store.setdefault(key, {})
    if cache.get("data") is not None:
        return cache["data"]
    if cache.get("error"):
        ui.label(i18n.t("settings.load.failed", session.language,
                        error=cache["error"])).classes("text-xs wb-err")
        return None
    ui.label(i18n.t("settings.load.loading", session.language)).classes("text-xs wb-muted")
    if not cache.get("loading"):
        cache["loading"] = True
        label = i18n.t("common.loading", session.language)

        async def on_load() -> None:
            result = await run_task(session, label, fn, dict(paths))
            cache["loading"] = False
            if result["ok"]:
                cache["data"] = result["result"]
            else:
                cache["error"] = str(result.get("error") or "")
            if ui_alive():
                panel.refresh()

        ui.timer(0.05, on_load, once=True)
    return None


def note(text: str) -> None:
    ui.label(text).classes("text-[11px] wb-muted")


__all__ = [
    "PROGRESS_INTERVAL",
    "clock_text",
    "chip",
    "card",
    "empty",
    "heading",
    "int_or_none",
    "last_run_text",
    "note",
    "notify_exception",
    "notify_safe",
    "run_snapshot",
    "run_task",
    "section_async",
    "stat",
    "stat_row",
    "ui_alive",
    "watch_save",
    "todo_placeholder",
]
