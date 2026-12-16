"""工作台外殼：頁首、左側流程列（帶狀態徽章）、內容區、底部活動列。

版面照「桌面工具」而不是「一排 CLI 參數」來排：
- 左側永遠是同一條流程（① 存檔 → ② 準備 → ③ 剪輯 → ④ 匯出）＋最底下的設定，
  每一項帶一行現況（幾份存檔／幾項待處理／主軌幾段），不必點進去才知道進度。
- 底部活動列常駐：長任務跑到哪、上一次結果、錯誤訊息都在同一條線上，
  所有頁面共用同一份活動記錄（`WorkbenchSession.log`）。
- 這一層只做排版與連結；狀態查詢走 `ui_nicegui.status`（唯讀 core 入口）。
"""
from __future__ import annotations

import json
from contextlib import contextmanager

from nicegui import ui

from ui_nicegui import brand, i18n, settings_dialog, status, widgets
from ui_nicegui.pages import settings_style_panel

STAGES = (
    ("①", "shell.stage.save", "/save"),
    ("②", "shell.stage.prepare", "/prepare"),
    ("③", "shell.stage.edit", "/edit"),
    ("④", "shell.stage.export", "/export"),
)

# 色票一律走 CSS 變數：`:root` 是零藍偏純白盤，`body.body--dark` 是零藍偏純黑盤。
STYLE = """
:root {
  --wb-bg:#ffffff;
  --wb-header:#fafafa;
  --wb-rail:#f5f5f5;
  --wb-footer:#fafafa;
  --wb-card:transparent;
  --wb-stat:#f5f5f5;
  --wb-border:#e5e5e5;
  --wb-border-soft:#ebebeb;
  --wb-text:#111111;
  --wb-muted:#666666;
  --wb-hover:#eeeeee;
  --wb-step:#333333;
  --wb-step-num:#737373;
  --wb-on:#e5e5e5;
  --wb-on-text:#111111;
  --wb-on-sub:#525252;
  --wb-chip:#f5f5f5;
  --wb-chip-text:#333333;
  --wb-chip-on:#e5e5e5;
  --wb-chip-on-text:#111111;
  --wb-ok:#15803d;
  --wb-warn:#b45309;
  --wb-err:#b91c1c;
  --wb-info:#0369a1;
  --wb-todo-bg:#fafafa;
  --wb-todo-border:#cccccc;
}
body.body--dark {
  --wb-bg:#000000;
  --wb-header:#0a0a0a;
  --wb-rail:#0a0a0a;
  --wb-footer:#0a0a0a;
  --wb-card:transparent;
  --wb-stat:#141414;
  --wb-border:#262626;
  --wb-border-soft:#1f1f1f;
  --wb-text:#ffffff;
  --wb-muted:#a3a3a3;
  --wb-hover:#1a1a1a;
  --wb-step:#d4d4d4;
  --wb-step-num:#8c8c8c;
  --wb-on:#262626;
  --wb-on-text:#ffffff;
  --wb-on-sub:#d4d4d4;
  --wb-chip:#141414;
  --wb-chip-text:#d4d4d4;
  --wb-chip-on:#2a2a2a;
  --wb-chip-on-text:#ffffff;
  --wb-ok:#6ee7b7;
  --wb-warn:#fcd34d;
  --wb-err:#fca5a5;
  --wb-info:#7dd3fc;
  --wb-todo-bg:#141414;
  --wb-todo-border:#404040;
}
.nicegui-content { padding:0; min-width:0; }
.q-btn, .q-tab, .q-item { text-transform:none; }
.q-tab-panels { background:transparent !important; }
body { background:var(--wb-bg); color:var(--wb-text); }
.wb-main { width:100%; max-width:100%; margin:0; padding:14px 18px 58px 18px; min-width:0; }
.wb-main-narrow { max-width:960px; margin:0 auto; }
.wb-logo-dark, body.body--dark .wb-logo-light { display:none; }
body.body--dark .wb-logo-dark { display:inline-block; }
.wb-header { background:var(--wb-header); border-bottom:1px solid var(--wb-border-soft);
             color:var(--wb-text) !important; }
.wb-rail { background:var(--wb-rail); border-right:1px solid var(--wb-border-soft); }
.wb-footer { background:var(--wb-footer); border-top:1px solid var(--wb-border-soft);
             color:var(--wb-text) !important; }
.wb-card { background:transparent; border:none; border-bottom:1px solid var(--wb-border-soft);
           border-radius:0; box-shadow:none !important; min-width:0; }
.wb-card:last-child { border-bottom:none; }
.wb-muted { color:var(--wb-muted); }
.wb-stat { background:var(--wb-stat); border:none; border-radius:4px; min-width:96px; }
.wb-chip { border:1px solid var(--wb-border); border-radius:4px; padding:0 10px; min-height:26px;
           font-size:12px; background:var(--wb-chip) !important; color:var(--wb-chip-text) !important; }
.wb-chip-on { background:var(--wb-chip-on) !important; border-color:var(--wb-border);
              color:var(--wb-chip-on-text) !important; font-weight:600; }
.wb-toggle { border:1px solid var(--wb-border); border-radius:6px; overflow:hidden;
             background:var(--wb-chip); box-shadow:none !important; }
.wb-toggle .q-btn { color:var(--wb-chip-text); border-radius:0 !important; padding:2px 12px; }
.wb-toggle .q-btn + .q-btn { border-left:1px solid var(--wb-border); }
.wb-ok { color:var(--wb-ok); }
.wb-warn { color:var(--wb-warn); }
.wb-err { color:var(--wb-err); }
.wb-info { color:var(--wb-info); }
.wb-dialog-card { background:var(--wb-header); border:1px solid var(--wb-border);
                  border-radius:4px; box-shadow:none !important; }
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
/* ① 存檔：窄屏上下單欄、≥900px 左右兩欄；子項 min-width:0 讓長字換行而不是撐寬截斷。 */
.wb-save-grid { display:grid; width:100%; gap:12px; align-items:start;
                grid-template-columns:minmax(0, 1fr); }
.wb-save-grid > * { min-width:0; }
@media (min-width: 900px) {
  .wb-save-grid { grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); }
}
.wb-save-step-head { display:flex; align-items:center; gap:8px; margin-top:4px; }
.wb-save-step-num { width:18px; height:18px; border-radius:999px; background:var(--wb-stat);
                    border:1px solid var(--wb-border); color:var(--wb-info); font-size:11px;
                    font-weight:600; display:inline-flex; align-items:center; justify-content:center;
                    flex-shrink:0; }
.wb-save-seg { display:inline-flex; gap:4px; padding:3px; background:var(--wb-stat);
               border:1px solid var(--wb-border); border-radius:8px; flex-wrap:wrap; }
.wb-save-seg .wb-chip { border:none !important; }
.wb-save-subpanel { width:100%; background:var(--wb-header); border:1px solid var(--wb-border);
                    border-radius:8px; padding:12px 14px; display:flex; flex-direction:column; gap:10px; }
.wb-save-subrow { width:100%; display:flex; align-items:center; justify-content:space-between;
                  gap:10px; flex-wrap:wrap; }
.wb-save-subrow + .wb-save-subrow { padding-top:10px; border-top:1px solid var(--wb-border-soft); }
.wb-save-field-lbl { min-width:58px; font-size:12px; color:var(--wb-muted); flex-shrink:0; }
.wb-save-auth-pill { display:inline-flex; align-items:center; gap:6px; padding:2px 9px;
                     border-radius:999px; font-size:11.5px; font-weight:500;
                     border:1px solid var(--wb-border); background:var(--wb-stat); }
.wb-save-auth-dot { width:6px; height:6px; border-radius:999px; flex-shrink:0; }
.wb-save-auth-dot-ok { background:var(--wb-ok); }
.wb-save-auth-dot-no { background:var(--wb-warn); }
.wb-save-inputs-grid { display:grid; width:100%; gap:12px; grid-template-columns:minmax(0,1fr); }
@media (min-width: 560px) {
  .wb-save-inputs-grid { grid-template-columns:minmax(0,1fr) minmax(0,1fr); }
}
.wb-cat { color:var(--wb-text) !important; justify-content:flex-start; }
.wb-cat-on { background:var(--wb-on) !important; color:var(--wb-on-text) !important; }
.wb-cat-rail { border-right:1px solid var(--wb-border-soft); }
.wb-dialog-head { border-bottom:1px solid var(--wb-border-soft); }
/* ③ 剪輯工作區：窄版單欄（監視器→時間軸→檢查器），≥1180px 雙欄（左監視器／右檢查器，時間軸橫跨）。
   三個 grid 子項只換 grid-area，DOM 順序固定，`#nle-host` 與 `#pl-video` 不因此重建。 */
.edit-workspace { display:grid; width:100%; gap:12px; grid-template-columns:minmax(0,1fr);
                  grid-template-areas:"monitor" "timeline" "inspector"; }
.edit-area-monitor { grid-area:monitor; min-width:0; }
.edit-area-inspector { grid-area:inspector; min-width:0; }
.edit-area-timeline { grid-area:timeline; min-width:0; }
.edit-area-inspector .q-tab-panels { background:#ffffff !important; border:1px solid #e2e8f0;
                                     border-radius:8px; margin-top:8px; }
body.body--dark .edit-area-inspector .q-tab-panels { background:#0a0a0a !important; border-color:#262626; }
@media (min-width: 1180px) {
  .edit-workspace { --edit-top-h:clamp(400px, 50vh, 620px);
                    grid-template-columns:minmax(0, 1fr) minmax(0, 1fr);
                    grid-template-rows:var(--edit-top-h) auto;
                    grid-template-areas:"monitor inspector" "timeline timeline";
                    align-items:stretch; }
  .edit-area-monitor, .edit-area-inspector { height:var(--edit-top-h); min-height:0; overflow:hidden; }
  .edit-area-inspector > div { width:100%; height:100%; min-height:0; display:flex; flex-direction:column; }
  .edit-area-monitor > .wb-card, .edit-area-inspector .wb-card { height:100%; min-height:0; display:flex; flex-direction:column; }
  .edit-area-monitor .q-tab-panels { flex:1 1 auto; min-height:0; display:flex; flex-direction:column; }
  .edit-area-monitor .q-panel,
  .edit-area-monitor .q-tab-panel { height:100%; min-height:0; display:flex; flex-direction:column; }
  .edit-area-monitor .q-tab-panel > div { flex:1 1 auto; min-height:0; display:flex; flex-direction:column; }
  .edit-area-inspector .q-tab-panels { flex:1 1 auto; min-height:0; overflow-y:auto; }
}
"""


# ---------------------------------------------------------------- 活動記錄
def _log_body(session) -> None:
    lines = session.log_lines()
    if not lines:
        widgets.empty(i18n.t("shell.activity_empty", session.language),
                      i18n.t("shell.activity_empty_hint", session.language))
        return
    with ui.column().classes("w-full gap-0"):
        for line in reversed(lines):
            color = {"error": "wb-err", "ok": "wb-ok",
                     "warn": "wb-warn", "run": "wb-info"}.get(
                line["level"], "wb-muted")
            with ui.row().classes("w-full items-baseline gap-2"):
                ui.label(line["ts"]).classes("text-[11px] wb-muted w-16")
                ui.label(line["text"]).classes(f"text-xs {color} flex-1")


def _activity_bar(session) -> None:
    state = {"key": None}

    log_dialog = ui.dialog()

    @ui.refreshable
    def log_content() -> None:
        _log_body(session)

    def open_log() -> None:
        log_content.refresh()
        log_dialog.open()

    def clear_log() -> None:
        session.clear_log()
        log_content.refresh()

    def _build_log_dialog(sess, dialog) -> None:
        with dialog, ui.card().props("flat").classes(
                "wb-dialog-card w-[560px] max-w-[92vw] max-h-[75vh] overflow-y-auto px-4 py-3 gap-2"):
            with ui.row().classes("w-full items-center"):
                ui.label(i18n.t("shell.activity", sess.language)).classes(
                    "text-sm font-bold")
                ui.space()
                ui.button(i18n.t("shell.clear", sess.language), on_click=clear_log,
                          color=None).props("dense flat no-caps")
            log_content()

    with ui.footer().classes("wb-footer w-full px-4 py-1"):
        @ui.refreshable
        def bar() -> None:
            lang = session.language
            paths = session.paths()
            snap = widgets.run_snapshot(paths)
            with ui.row().classes("w-full items-center gap-3"):
                if snap["running"]:
                    stage_text = (i18n.run_stage_label(snap["stage"], lang, snap["stage_label"])
                                  or snap["kind"] or i18n.t("shell.job", lang))
                    ui.label(f"{stage_text}｜{snap['done']}/{snap['total']}"
                             ).classes("text-xs wb-info")
                elif session.activity:
                    ui.label(i18n.t("shell.running", lang,
                                    activity=session.activity)).classes(
                        "text-xs wb-info")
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
                ui.button(i18n.t("shell.activity", lang), on_click=open_log,
                          color=None).props("dense flat no-caps")

        bar()
        _build_log_dialog(session, log_dialog)

        def tick() -> None:
            paths = session.paths()
            snap = widgets.run_snapshot(paths)
            key = (session.activity, snap["running"], snap["kind"], snap["stage"],
                   snap["stage_label"], snap["done"], snap["total"], snap["message"],
                   tuple(sorted(snap["last_run"].items())))
            if key == state["key"]:
                return
            state["key"] = key
            bar.refresh()

        ui.timer(widgets.PROGRESS_INTERVAL, tick)


# ---------------------------------------------------------------- 頁首
def _header(title: str, session, open_settings, drawer) -> None:
    lang = session.language if session is not None else i18n.current_lang()

    def on_menu() -> None:
        drawer.toggle()

    with ui.header().classes("wb-header items-center gap-3 px-4 py-2"):
        ui.button(icon="menu", on_click=on_menu, color=None).props(
            "dense flat round").classes("md:hidden").tooltip(i18n.t("shell.menu", lang))
        ui.html(brand.HEADER_LOGO_HTML, sanitize=False).classes("inline-flex items-center shrink-0")
        ui.label("CHUNI B50 STUDIO").classes("text-[10px] tracking-widest wb-muted")
        ui.label(title).classes("text-base font-bold")
        ui.space()
        if session is not None:
            save_button = ui.button(session.save_text(), on_click=_goto_save,
                                    color=None).props(
                "dense flat no-caps").classes("text-xs wb-muted")

            def refresh_save() -> None:
                text = session.save_text()
                if save_button.text != text:
                    save_button.set_text(text)

            ui.timer(1.5, refresh_save)
        ui.button(icon="settings", on_click=open_settings, color=None).props(
            "dense flat round").tooltip(i18n.t("shell.settings", lang))


def _goto_save() -> None:
    ui.navigate.to("/save")


# ---------------------------------------------------------------- 左側流程列
def _rail(session, active: str, open_settings):
    lang = session.language if session is not None else i18n.current_lang()
    with ui.left_drawer(fixed=True, bordered=True).props(
            ":breakpoint=768").classes("wb-rail").style("width:206px") as drawer:
        with ui.column().classes("w-full h-full gap-0 p-2"):
            ui.label(i18n.t("shell.flow", lang)).classes("wb-rail-title")

            @ui.refreshable
            def steps() -> None:
                badges = status.rail_badges(session) if session is not None else {}
                for number, label, path in STAGES:
                    _step(number, i18n.t(label, lang), path, active, badges.get(path, ""))

            steps()
            if session is not None:
                seen = {"badges": None}

                def tick_badges() -> None:
                    badges = status.rail_badges(session)
                    key = tuple(sorted(badges.items()))
                    if key == seen["badges"]:
                        return
                    seen["badges"] = key
                    steps.refresh()

                ui.timer(status.TTL_SECONDS, tick_badges)
            ui.space()
            ui.element("div").classes("wb-split my-2")
            ui.button(i18n.t("shell.settings", lang), icon="settings",
                      on_click=open_settings, color=None).props(
                "dense flat no-caps align=left").classes("w-full wb-cat")
    return drawer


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
    if session is not None:
        lang = i18n.set_current_lang(getattr(session, "language", None))
    else:
        lang = i18n.set_current_lang(None)
    lang_json = json.dumps(lang)
    messages_json = json.dumps(i18n.js_messages(lang), ensure_ascii=False)
    ui.add_head_html(
        "<script>window.__chugenLang=" + lang_json
        + ";window.__chugenI18n=" + messages_json + ";</script>")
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

    _header(title, session, open_settings, _rail(session, active, open_settings))
    main_cls = ("wb-main wb-main-narrow gap-3"
                if active in {"/save", "/prepare", "/export"} else "wb-main gap-3")
    with ui.column().classes(main_cls):
        yield {"dark_mode": dark_mode, "style_editor": style_editor}
    if session is not None:
        _activity_bar(session)


__all__ = ["STAGES", "frame"]
