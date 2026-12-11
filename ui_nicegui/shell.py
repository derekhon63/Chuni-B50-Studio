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

from ui_nicegui import settings_dialog, status, widgets
from ui_nicegui.pages import settings_style_panel

STAGES = (
    ("①", "存檔", "/save"),
    ("②", "準備", "/prepare"),
    ("③", "剪輯", "/edit"),
    ("④", "匯出", "/export"),
)

# 色票一律走 CSS 變數：`:root` 是淺色盤，`body.body--dark` 保留原本深色票。
STYLE = """
:root {
  --wb-bg:#f4f6f9;
  --wb-header:#ffffff;
  --wb-rail:#f8fafc;
  --wb-footer:#ffffff;
  --wb-card:#ffffff;
  --wb-stat:#f1f5f9;
  --wb-border:#dbe2ea;
  --wb-border-soft:#e6ecf3;
  --wb-text:#1e293b;
  --wb-muted:#64748b;
  --wb-hover:#eef2f7;
  --wb-step:#334155;
  --wb-step-num:#64748b;
  --wb-on:#1d4ed8;
  --wb-on-text:#ffffff;
  --wb-on-sub:#dbeafe;
  --wb-chip:#f1f5f9;
  --wb-chip-text:#334155;
  --wb-chip-on:#1d3a6b;
  --wb-todo-bg:#fff8e6;
  --wb-todo-border:#d9b96a;
}
body.body--dark {
  --wb-bg:#0f1218;
  --wb-header:#12151c;
  --wb-rail:#0d1016;
  --wb-footer:#12151c;
  --wb-card:#1a1f27;
  --wb-stat:#151a21;
  --wb-border:#2a3342;
  --wb-border-soft:#232b37;
  --wb-text:#e2e8f0;
  --wb-muted:#93a1b5;
  --wb-hover:#1e2632;
  --wb-step:#c7d2e0;
  --wb-step-num:#8fa0b8;
  --wb-on:#1d4ed8;
  --wb-on-text:#ffffff;
  --wb-on-sub:#dbeafe;
  --wb-chip:#151a21;
  --wb-chip-text:#c7d2e0;
  --wb-chip-on:#1d3a6b;
  --wb-todo-bg:#211d16;
  --wb-todo-border:#5a4a2a;
}
.nicegui-content { padding:0; min-width:0; }
.q-btn, .q-tab, .q-item { text-transform:none; }
body { background:var(--wb-bg); color:var(--wb-text); }
.wb-main { width:100%; max-width:100%; margin:0; padding:14px 18px 58px 18px; min-width:0; }
.wb-header { background:var(--wb-header); border-bottom:1px solid var(--wb-border-soft); }
.wb-rail { background:var(--wb-rail); border-right:1px solid var(--wb-border-soft); }
.wb-footer { background:var(--wb-footer); border-top:1px solid var(--wb-border-soft); }
.wb-card { background:var(--wb-card); border:1px solid var(--wb-border); border-radius:10px; min-width:0; }
.wb-muted { color:var(--wb-muted); }
.wb-stat { background:var(--wb-stat); border:1px solid var(--wb-border); border-radius:8px; min-width:96px; }
.wb-chip { border:1px solid var(--wb-border); border-radius:999px; padding:0 10px; min-height:26px;
           font-size:12px; color:var(--wb-chip-text); }
.wb-chip-on { background:var(--wb-chip-on); border-color:#2f6fbf; color:#fff; }
.wb-step { display:flex; width:100%; text-decoration:none; color:var(--wb-step);
           padding:7px 10px; border-radius:8px; margin-bottom:2px; }
.wb-step:hover { background:var(--wb-hover); }
.wb-step-on { background:var(--wb-on); color:var(--wb-on-text); }
.wb-step-num { width:18px; color:var(--wb-step-num); font-size:12px; }
.wb-step-on .wb-step-num { color:var(--wb-on-sub); }
.wb-step-sub { font-size:11px; color:var(--wb-step-num); }
.wb-step-on .wb-step-sub { color:var(--wb-on-sub); }
.wb-rail-title { font-size:10px; letter-spacing:.14em; color:var(--wb-muted); margin:6px 0 4px 10px; }
.wb-row-on { background:var(--wb-hover); border-radius:6px; }
.wb-todo { background:var(--wb-todo-bg); border:1px dashed var(--wb-todo-border); border-radius:6px; }
.wb-split { height:1px; background:var(--wb-border-soft); width:100%; }
.wb-cat { color:var(--wb-text); justify-content:flex-start; }
.wb-cat-on { background:var(--wb-on) !important; color:var(--wb-on-text) !important; }
.wb-cat-rail { border-right:1px solid var(--wb-border-soft); }
.wb-dialog-head { border-bottom:1px solid var(--wb-border-soft); }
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

    with ui.footer().classes("wb-footer w-full px-4 py-1"):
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
def _header(title: str, session, open_settings) -> None:
    with ui.header().classes("wb-header items-center gap-3 px-4 py-2"):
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
        ui.button(icon="settings", on_click=open_settings).props(
            "dense flat round").tooltip("設定")


def _goto_save() -> None:
    ui.navigate.to("/save")


# ---------------------------------------------------------------- 左側流程列
def _rail(session, active: str, open_settings) -> None:
    with ui.left_drawer(fixed=True, bordered=True).props(
            ":breakpoint=768").classes("wb-rail").style("width:206px"):
        with ui.column().classes("w-full h-full gap-0 p-2"):
            ui.label("流程").classes("wb-rail-title")
            badges = status.rail_badges(session) if session is not None else {}
            for number, label, path in STAGES:
                _step(number, label, path, active, badges.get(path, ""))
            ui.space()
            ui.element("div").classes("wb-split my-2")
            ui.button("設定", icon="settings", on_click=open_settings).props(
                "dense flat no-caps align=left").classes("w-full wb-cat")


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
    """頁面外殼：頁首、左側流程列、內容區、底部活動列。內容區 yield 給頁面填。

    yield 一個 dict（`dark_mode`／`style_editor`）：只有 ⑤ 設定頁需要拿同一份實例
    再畫一次內容；其他頁照舊 `with shell.frame(...)` 即可。
    """
    ui.add_head_html(f"<style>{STYLE}</style>")
    dark_mode = None
    style_editor = None
    dialog = None
    if session is not None:
        dark_mode = ui.dark_mode(settings_dialog.initial_dark_value(session))
        # 樣式編輯器與設定彈窗都在 frame 層級各建一次（不放進 refreshable）。
        style_editor = settings_style_panel.create_editor(session, on_changed=None)
        dialog = settings_dialog.create_settings_dialog(session, style_editor, dark_mode)

    def open_settings() -> None:
        if dialog is not None:
            dialog.open()

    _header(title, session, open_settings)
    _rail(session, active, open_settings)
    with ui.column().classes("wb-main gap-3"):
        yield {"dark_mode": dark_mode, "style_editor": style_editor}
    if session is not None:
        _activity_bar(session)


__all__ = ["STAGES", "frame"]
