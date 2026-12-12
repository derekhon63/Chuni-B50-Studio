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

from ui_nicegui import i18n, settings_dialog, status, widgets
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
  --wb-chip-text:#52525b;
  --wb-chip-on:rgba(37,99,235,0.10);
  --wb-chip-on-border:#2563eb;
  --wb-chip-on-text:#1d4ed8;
  --wb-accent:#2563eb;
  --wb-accent-hover:#1d4ed8;
  --q-primary:#2563eb;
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
  --wb-chip:#141418;
  --wb-chip-text:#a1a1aa;
  --wb-chip-on:rgba(59,130,246,0.16);
  --wb-chip-on-border:#3b82f6;
  --wb-chip-on-text:#bfdbfe;
  --wb-accent:#3b82f6;
  --wb-accent-hover:#2563eb;
  --q-primary:#3b82f6;
  --wb-ok:#6ee7b7;
  --wb-warn:#fcd34d;
  --wb-err:#fca5a5;
  --wb-info:#7dd3fc;
  --wb-todo-bg:#141414;
  --wb-todo-border:#404040;
}
@layer overrides {
  /* 全站字體與底色：Quasar 的 Roboto 換成系統字，深淺色沿用上面同一組變數。 */
  body { background:var(--wb-bg); color:var(--wb-text);
         font-family:-apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; }
  .q-btn, .q-tab, .q-item, .q-field, .q-table { font-family:inherit; }
  .nicegui-content { padding:0; min-width:0; }
  .q-btn, .q-tab, .q-item { text-transform:none; }
  .q-btn { border-radius:6px; font-weight:500; }
  .q-btn.bg-primary { background:var(--wb-accent) !important; color:#ffffff !important; font-weight:600; }
  .q-btn.bg-primary:hover { background:var(--wb-accent-hover) !important; }
  .q-btn--outline:before { border:1px solid var(--wb-border); }
  .q-btn--outline:hover { background:var(--wb-hover); }
  .q-tab-panels { background:transparent; }
  /* 去掉 Material 預設的厚重陰影；選單只留一層柔和的分隔陰影。 */
  .q-card, .q-table__container, .q-expansion-item { box-shadow:none !important; }
  .q-menu { border:1px solid var(--wb-border-soft); border-radius:8px;
            box-shadow:0 6px 24px rgba(0,0,0,0.10) !important; }
}
.wb-main { width:100%; max-width:100%; margin:0; padding:16px 22px 58px 22px; min-width:0; }
.wb-header { background:var(--wb-header); border-bottom:1px solid var(--wb-border-soft);
             color:var(--wb-text) !important; }
.wb-rail { background:var(--wb-rail); border-right:1px solid var(--wb-border-soft); }
.wb-footer { background:var(--wb-footer); border-top:1px solid var(--wb-border-soft); }
.wb-card { background:transparent; border:none; border-bottom:1px solid var(--wb-border-soft);
           border-radius:0; box-shadow:none !important; min-width:0; }
.wb-card:last-child { border-bottom:none; }
.wb-muted { color:var(--wb-muted); }
.wb-stat { background:var(--wb-stat); border:1px solid var(--wb-border-soft); border-radius:8px;
           min-width:108px; padding:8px 14px !important; }
.wb-chip { border:1px solid var(--wb-border); border-radius:6px; padding:0 12px; min-height:28px;
           font-size:12.5px; background:var(--wb-chip) !important; color:var(--wb-chip-text) !important; }
.wb-save-seg .wb-chip { border-color:transparent; background:transparent !important; }
.wb-chip-on, .wb-save-seg .wb-chip-on { background:var(--wb-chip-on) !important;
              border-color:var(--wb-chip-on-border) !important;
              color:var(--wb-chip-on-text) !important; font-weight:600; }
.wb-ok { color:var(--wb-ok); }
.wb-warn { color:var(--wb-warn); }
.wb-err { color:var(--wb-err); }
.wb-info { color:var(--wb-info); }
.wb-dialog-card { background:var(--wb-header); border:1px solid var(--wb-border);
                  border-radius:8px; box-shadow:none !important; }
.wb-step { display:flex; width:100%; text-decoration:none; color:var(--wb-step);
           padding:7px 10px; border-radius:8px; margin-bottom:2px; border:1px solid transparent; }
.wb-step:hover { background:var(--wb-hover); }
.wb-step-on { background:var(--wb-stat); border-color:var(--wb-border); color:var(--wb-on-text); }
.wb-step-num { width:18px; color:var(--wb-step-num); font-size:12px; }
.wb-step-on .wb-step-num { color:var(--wb-accent); font-weight:700; }
.wb-step-sub { font-size:11px; color:var(--wb-step-num); }
.wb-step-on .wb-step-sub { color:var(--wb-on-sub); }
.wb-rail-title { font-size:10px; letter-spacing:.14em; color:var(--wb-muted); margin:6px 0 4px 10px; }
.wb-row-on { background:var(--wb-hover); border-radius:6px; }
.wb-todo { background:var(--wb-todo-bg); border:1px dashed var(--wb-todo-border); border-radius:6px; }
.wb-split { height:1px; background:var(--wb-border-soft); width:100%; }
/* 全站 Quasar 元件現代化覆寫：全部放 overrides 層，一般宣告即優先於 Quasar 內建層；
   只有 Quasar 以 !important 寫死的底色／邊框才保留 !important。 */
@layer overrides {
  .wb-main .q-expansion-item { background:var(--wb-header); border:1px solid var(--wb-border);
                               border-radius:8px; overflow:hidden; }
  .wb-main .q-expansion-item__container > .q-item { min-height:38px; padding:4px 14px;
                                                     font-size:12.5px; font-weight:600; color:var(--wb-muted); }
  .wb-main .q-expansion-item--expanded > .q-expansion-item__container > .q-item {
    border-bottom:1px solid var(--wb-border-soft); color:var(--wb-text); }
  .wb-main .q-expansion-item__content { padding:10px 14px 14px; }
  .wb-main .q-table__container { background:var(--wb-header) !important; border:1px solid var(--wb-border);
                                 border-radius:8px; box-shadow:none !important; overflow:hidden; }
  .wb-main .q-table thead tr { background:var(--wb-stat); }
  .wb-main .q-table th { font-size:11.5px; font-weight:600; color:var(--wb-muted);
                         border-bottom:1px solid var(--wb-border); padding:6px 12px; }
  .wb-main .q-table td { font-size:12.5px; border-bottom:1px solid var(--wb-border-soft);
                         padding:6px 12px; line-height:1.45; }
  .wb-main .q-table tbody tr:hover td { background:var(--wb-hover); }
  .wb-main .q-table__bottom { border-top:1px solid var(--wb-border-soft); color:var(--wb-muted);
                              font-size:12px; min-height:36px; }
  .q-field--outlined .q-field__control { background:var(--wb-header); border-radius:6px; }
  .q-field--outlined .q-field__control:before { border:1px solid var(--wb-border); border-radius:6px; }
  .q-field--outlined .q-field__control:hover:before { border-color:var(--wb-muted); }
  .q-field--outlined.q-field--focused .q-field__control {
    box-shadow:0 0 0 2px rgba(59,130,246,0.22); }
  .q-field--outlined.q-field--focused .q-field__control:before { border-color:var(--wb-accent); }
  .q-field--outlined.q-field--focused .q-field__control:after { border-width:1px;
                                                                border-color:var(--wb-accent);
                                                                border-radius:6px; }
  body.body--dark .q-checkbox__bg { border-color:#52525b !important; }
  /* ③ 剪輯檢查器面板（原 .edit-area-inspector 樣式，移入同一覆寫層）。 */
  .edit-area-inspector .q-tab-panels { background:#ffffff; border:1px solid #e2e8f0;
                                       border-radius:8px; margin-top:8px; }
  body.body--dark .edit-area-inspector .q-tab-panels { background:#0a0a0a; border-color:#262626; }
}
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
@media (min-width: 1180px) {
  .edit-workspace { grid-template-columns:minmax(0, calc(clamp(280px, calc(100vh - 360px), 58vh) * 16 / 9 + 34px)) minmax(360px, 1fr);
                    grid-template-areas:"monitor inspector" "timeline timeline";
                    align-items:stretch; }
  .edit-area-monitor, .edit-area-inspector { height:100%; }
  .edit-area-inspector > div { width:100%; height:100%; display:flex; flex-direction:column; }
  .edit-area-monitor > .wb-card, .edit-area-inspector .wb-card { height:100%; display:flex; flex-direction:column; }
  .edit-area-inspector .q-tab-panels { flex:1 1 auto; }
}
"""

_DEFAULTS_CONFIGURED = False


def _configure_modern_defaults() -> None:
    """全站預設 props：去 Material 陰影與冗餘底距；只套一次，不隨 frame() 累加。

    以 add（而非覆寫整串 props）方式設定，頁面自己傳的 `outlined`／`borderless`／
    `filled`／`flat`／`round` 仍會覆蓋同名預設值；dense 類預設只補間距。
    """
    global _DEFAULTS_CONFIGURED
    if _DEFAULTS_CONFIGURED:
        return
    _DEFAULTS_CONFIGURED = True
    for field in (ui.input, ui.number, ui.select):
        field.default_props("dense hide-bottom-space")
    ui.button.default_props("unelevated no-caps")
    ui.card.default_props("flat")
    ui.table.default_props("flat bordered dense")
    ui.expansion.default_props("dense")
    ui.checkbox.default_props("dense")
    ui.switch.default_props("dense")


_configure_modern_defaults()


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

    def open_log() -> None:
        log_dialog.open()

    def clear_log() -> None:
        session.clear_log()
        log_dialog.clear()
        _build_log_dialog(session, log_dialog)

    def _build_log_dialog(sess, dialog) -> None:
        with dialog, widgets.card():
            with ui.row().classes("w-full items-center"):
                ui.label(i18n.t("shell.activity", sess.language)).classes(
                    "text-sm font-bold")
                ui.space()
                ui.button(i18n.t("shell.clear", sess.language), on_click=clear_log,
                          color=None).props("dense flat no-caps")
            _log_body(sess)

    with ui.footer().classes("wb-footer w-full px-4 py-1"):
        @ui.refreshable
        def bar() -> None:
            lang = session.language
            paths = session.paths()
            snap = widgets.run_snapshot(paths)
            with ui.row().classes("w-full items-center gap-3"):
                if session.activity:
                    ui.label(i18n.t("shell.running", lang,
                                    activity=session.activity)).classes(
                        "text-xs wb-info")
                elif snap["running"]:
                    ui.label(f"{snap['kind'] or i18n.t('shell.job', lang)}"
                             f"｜{snap['done']}/{snap['total']}"
                             ).classes("text-xs wb-info")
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
            key = (session.activity, snap["running"], snap["kind"], snap["done"],
                   snap["total"], snap["message"], tuple(sorted(snap["last_run"].items())))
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
        ui.label("CHU-GEN").classes("text-[10px] tracking-widest wb-muted")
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
            badges = status.rail_badges(session) if session is not None else {}
            for number, label, path in STAGES:
                _step(number, i18n.t(label, lang), path, active, badges.get(path, ""))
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
    ui.colors(primary="#3b82f6")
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
    with ui.column().classes("wb-main gap-3"):
        yield {"dark_mode": dark_mode, "style_editor": style_editor}
    if session is not None:
        _activity_bar(session)


__all__ = ["STAGES", "frame"]
