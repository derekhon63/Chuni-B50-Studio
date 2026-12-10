"""工作台外殼：頁首、左側流程列（帶狀態徽章）、內容區、底部活動列。

版面照「桌面工具」而不是「一排 CLI 參數」來排：
- 左側永遠是同一條流程（① 存檔 → ② 準備 → ③ 剪輯 → ④ 匯出）＋最底下的設定，
  每一項帶一行現況（幾份存檔／幾項待處理／主軌幾段），不必點進去才知道進度。
- 底部活動列常駐：長任務跑到哪、上一次結果、錯誤訊息都在同一條線上，
  所有頁面共用同一份活動記錄（`WorkbenchSession.log`）。
- 這一層只做排版與連結；狀態查詢走 `ui_nicegui.status`（唯讀 core 入口）。
"""
from __future__ import annotations

from contextlib import contextmanager

from nicegui import ui

from ui_nicegui import status, widgets

STAGES = (
    ("①", "存檔", "/save"),
    ("②", "準備", "/prepare"),
    ("③", "剪輯", "/edit"),
    ("④", "匯出", "/export"),
)
SETTINGS = ("⑤", "設定", "/settings")

STYLE = """
.nicegui-content { padding:0; }
.q-btn, .q-tab, .q-item { text-transform:none; }
body { background:#0f1218; }
.wb-main { width:100%; max-width:100%; margin:0; padding:14px 18px 58px 18px; min-width:0; }
.nicegui-content { min-width:0; }
.wb-card { background:#1a1f27; border:1px solid #2a3342; border-radius:10px; min-width:0; }
.wb-muted { color:#93a1b5; }
.wb-stat { background:#151a21; border:1px solid #27303d; border-radius:8px; min-width:96px; }
.wb-chip { border:1px solid #2c3644; border-radius:999px; padding:0 10px; min-height:26px;
           font-size:12px; color:#c7d2e0; }
.wb-chip-on { background:#1d3a6b; border-color:#2f6fbf; color:#fff; }
.wb-step { display:flex; width:100%; text-decoration:none; color:#c7d2e0;
           padding:7px 10px; border-radius:8px; margin-bottom:2px; }
.wb-step:hover { background:#1e2632; }
.wb-step-on { background:#1d4ed8; color:#fff; }
.wb-step-num { width:18px; color:#8fa0b8; font-size:12px; }
.wb-step-on .wb-step-num { color:#dbeafe; }
.wb-step-sub { font-size:11px; color:#8fa0b8; }
.wb-step-on .wb-step-sub { color:#dbeafe; }
.wb-rail-title { font-size:10px; letter-spacing:.14em; color:#6f7f95; margin:6px 0 4px 10px; }
.wb-row-on { background:#1c2634; border-radius:6px; }
.wb-todo { background:#211d16; border:1px dashed #5a4a2a; border-radius:6px; }
.wb-split { height:1px; background:#232b37; width:100%; }
"""


# ---------------------------------------------------------------- 活動記錄
def _log_body(session) -> None:
    lines = session.log_lines()
    if not lines:
        widgets.empty("還沒有活動記錄", "長任務、錯誤、切換存檔都會寫在這裡")
        return
    with ui.column().classes("w-full gap-0"):
        for line in reversed(lines):
            color = {"error": "text-red-300", "ok": "text-emerald-300",
                     "warn": "text-amber-300", "run": "text-sky-300"}.get(
                line["level"], "wb-muted")
            with ui.row().classes("w-full items-baseline gap-2"):
                ui.label(line["ts"]).classes("text-[11px] wb-muted w-16")
                ui.label(line["text"]).classes(f"text-xs {color} flex-1")


def _activity_bar(session) -> None:
    state = {"key": None}

    log_dialog = ui.dialog()

    def open_log() -> None:
        log_dialog.open()

    def clear_log() -> None:
        session.clear_log()
        log_dialog.clear()
        _build_log_dialog(session, log_dialog)

    def _build_log_dialog(sess, dialog) -> None:
        with dialog, widgets.card():
            with ui.row().classes("w-full items-center"):
                ui.label("活動記錄").classes("text-sm font-bold")
                ui.space()
                ui.button("清空", on_click=clear_log).props("dense flat no-caps")
            _log_body(sess)

    with ui.footer().classes("wb-footer w-full px-4 py-1").style("background:#12151c"):
        @ui.refreshable
        def bar() -> None:
            paths = session.paths()
            snap = widgets.run_snapshot(paths)
            with ui.row().classes("w-full items-center gap-3"):
                if session.activity:
                    ui.label(f"執行中：{session.activity}").classes(
                        "text-xs text-sky-300")
                elif snap["running"]:
                    ui.label(f"{snap['kind'] or '工作'}｜{snap['done']}/{snap['total']}"
                             ).classes("text-xs text-sky-300")
                else:
                    ui.label(widgets.last_run_text(snap["last_run"])).classes(
                        "text-xs wb-muted")
                if snap["running"] and snap["total"]:
                    ui.linear_progress(
                        value=min(snap["done"] / max(snap["total"], 1), 1.0),
                        show_value=False).props("rounded").classes("w-56")
                    if snap["message"]:
                        ui.label(snap["message"]).classes("text-[11px] wb-muted truncate")
                ui.space()
                ui.button("活動記錄", on_click=open_log).props("dense flat no-caps")

        bar()
        _build_log_dialog(session, log_dialog)

        def tick() -> None:
            paths = session.paths()
            snap = widgets.run_snapshot(paths)
            key = (session.activity, snap["running"], snap["kind"], snap["done"],
                   snap["total"], snap["message"], tuple(sorted(snap["last_run"].items())))
            if key == state["key"]:
                return
            state["key"] = key
            bar.refresh()

        ui.timer(widgets.PROGRESS_INTERVAL, tick)


# ---------------------------------------------------------------- 頁首
def _header(title: str, session) -> None:
    with ui.header().classes("wb-header items-center gap-3 px-4 py-2").style(
            "background:#12151c;border-bottom:1px solid #232b37"):
        ui.label("CHU-GEN").classes("text-[10px] tracking-widest wb-muted")
        ui.label(title).classes("text-base font-bold")
        ui.space()
        if session is not None:
            save_button = ui.button(session.save_text(), on_click=_goto_save).props(
                "dense flat no-caps").classes("text-xs wb-muted")

            def refresh_save() -> None:
                text = session.save_text()
                if save_button.text != text:
                    save_button.set_text(text)

            ui.timer(1.5, refresh_save)
        ui.link("設定", "/settings").classes("text-xs wb-muted")


def _goto_save() -> None:
    ui.navigate.to("/save")


# ---------------------------------------------------------------- 左側流程列
def _rail(session, active: str) -> None:
    with ui.left_drawer(fixed=True, bordered=True).props(
            ":breakpoint=768").style(
            "background:#0d1016;border-right:1px solid #232b37;width:206px"):
        with ui.column().classes("w-full gap-0 p-2"):
            ui.label("流程").classes("wb-rail-title")
            badges = status.rail_badges(session) if session is not None else {}
            for number, label, path in STAGES:
                _step(number, label, path, active, badges.get(path, ""))
            ui.element("div").classes("wb-split my-2")
            _step(*SETTINGS, active, "全域設定與工具")


def _step(number: str, label: str, path: str, active: str, sub: str) -> None:
    classe = "wb-step wb-step-on" if path == active else "wb-step"
    with ui.link(target=path).classes(classe):
        with ui.column().classes("gap-0 w-full"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.label(number).classes("wb-step-num")
                ui.label(label).classes("text-sm")
            if sub:
                ui.label(sub).classes("wb-step-sub pl-5")


# ---------------------------------------------------------------- 入口
@contextmanager
def frame(title: str, *, session=None, active: str = ""):
    """頁面外殼：頁首、左側流程列、內容區、底部活動列。內容區 yield 給頁面填。"""
    ui.add_head_html(f"<style>{STYLE}</style>")
    _header(title, session)
    _rail(session, active)
    with ui.column().classes("wb-main gap-3"):
        yield
    if session is not None:
        _activity_bar(session)


__all__ = ["STAGES", "frame"]
