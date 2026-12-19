"""② 準備：模板與分數 → 一鍵產出 → 逐首來源確認 → 問題清單。

對照舊版 `st_pages/2_Prepare.py`＋`3_Confirm_Videos.py`：
- 模板／分數（換模板、改 B50 分數入口）
- 一鍵產出（卡片＋譜面影片），強制重畫開關、只跑缺的、進度
- 逐首來源確認（舊版的「搜索、檢查和下載視頻」）：左清單右檢視器，可套用候選、
  貼連結下載、指定本機檔、單首重畫卡片
- 問題清單（缺卡片／缺影片／無來源）

狀態一律讀 core（`prepare_ops.plan`、`settings_ops.list_videos`、`save_state.card_status`），
長任務走 `widgets.run_task`（run.io_bound）。
"""
from __future__ import annotations

from nicegui import ui

from core import card_jobs, clip_edit_ops, prepare_ops, save_state, settings_ops
from core.contracts import CoreError, NotReady
from ui_nicegui import i18n, shell, status, widgets
from ui_nicegui.pages import prepare_score_panel, prepare_sources, settings_style_panel

# 「只重跑失敗項」的兩段（順序同產出流程：卡片先、素材後，素材判定看卡片結果）。
# `force=False` 是刻意的：卡片沒產出才會被判失敗，不需要用它去覆蓋已畫好的。
_RERUN_STEPS = (
    ("cards", "prepare.produce.rerun_cards", prepare_ops.run_cards, {"force": False}),
    ("videos", "prepare.produce.rerun_videos", prepare_ops.run_videos, {}),
)


def _invalidate_rows(state: dict) -> None:
    """整頁刷新前讓逐首清單快取失效，重建的 sources_block 會重新載入。"""
    state["rows_loaded"] = False
    state["rows"] = []


def register(session) -> None:
    @ui.page("/prepare")
    async def prepare_page():
        lang = session.language
        with shell.frame(i18n.t("prepare.title", lang), session=session, active="/prepare"):
            state = {"filter": "all", "query": "", "clip_id": "", "rows": [],
                     "songs": {}, "theme": "", "busy": False,
                     "filter_chips": None}

            @ui.refreshable
            async def body() -> None:
                paths = session.paths()
                if not paths:
                    widgets.empty(i18n.t("common.no_save", lang),
                                  i18n.t("prepare.empty_hint", lang))
                    return
                _template_card(session, state, body, score_editor, style_editor)
                _produce_card(session, state, body)
                await prepare_sources.sources_block(session, state, body)

            def forget_save_status() -> None:
                """切存檔時只清當前存檔的徽章快取（watch_save 對無 .refresh 的
                callable 是無參呼叫，不能直接傳 status.forget）。"""
                status.forget(session)

            # 兩份面板都必須在 page builder 這一層建一次（refreshable 內建會多掛一份 DOM）。
            # 分數面板存檔後重畫整頁（body.refresh 由 ScoreEditor 自行處理 async）。
            score_editor = prepare_score_panel.create_score_editor(session,
                                                                   on_saved=body.refresh)
            style_editor = settings_style_panel.create_editor(session,
                                                              on_changed=body.refresh)

            await body()
            widgets.watch_save(session, forget_save_status, body)


# ---------------------------------------------------------------- 模板與分數
def _template_card(session, state: dict, body, score_editor, style_editor) -> None:
    lang = session.language
    with widgets.card():
        with ui.row().classes("w-full items-center gap-2"):
            ui.label(i18n.t("prepare.template.title", lang)).classes("text-sm font-bold")
            ui.space()

            def on_open_score() -> None:
                """打開成績編輯面板（T2）：改哪一首由面板內的下拉決定。"""
                score_editor.open()

            ui.button(i18n.t("prepare.score.title", lang), on_click=on_open_score,
                      color=None).props("dense flat no-caps")

        try:
            options = settings_ops.list_themes()
            theme_error = ""
        except (CoreError, NotReady) as exc:
            options, theme_error = [], str(exc)
        # 選取狀態必須活在 refreshable 之外：點其他 chip 觸發 themes.refresh() 時，
        # 不能又被存檔裡的舊 current（帶 custom_）重置回原本套用的模板。
        chosen = {"name": _initial_theme(session, options)}

        @ui.refreshable
        def themes() -> None:
            if theme_error:
                ui.label(i18n.t("prepare.template.load_failed", lang,
                                error=theme_error)).classes("text-xs wb-err")
                return
            names = [str(theme["name"]) for theme in options]
            if not chosen["name"] or chosen["name"] not in names:
                chosen["name"] = _initial_theme(session, options)
            paths = session.paths() or {}
            raw_current = str(save_state.read_theme(paths) or "")
            bare_current = (raw_current[len("custom_"):]
                            if raw_current.startswith("custom_") else raw_current)
            current = raw_current or i18n.t("prepare.template.not_applied", lang)
            ui.label(i18n.t("prepare.template.current", lang, name=current)).classes(
                "text-xs wb-muted")
            with ui.row().classes("gap-2 flex-wrap items-center"):
                for theme in options:
                    name = str(theme["name"])
                    widgets.chip(name, name == chosen["name"],
                                 _theme_picker(chosen, name, themes))
                if raw_current and chosen["name"] == bare_current:
                    ui.label(i18n.t("prepare.template.already_applied", lang)).classes(
                        "text-xs wb-muted")
                else:
                    ui.button(i18n.t("prepare.template.apply", lang),
                              on_click=_apply_theme(session, chosen, body, state)).props(
                        "dense unelevated color=primary no-caps")
            if chosen["name"]:
                caps = next((t.get("capabilities") for t in options
                             if t["name"] == chosen["name"]), {}) or {}
                draws = "、".join(i18n.theme_capability_label(x, lang)
                                  for x in (caps.get("draw") or []))[:120]
                edits = "、".join(i18n.theme_capability_label(x, lang)
                                  for x in (caps.get("edit") or []))[:120]
                ui.label(i18n.t("prepare.template.draws", lang, list=draws)).classes(
                    "text-[11px] wb-muted")
                ui.label(i18n.t("prepare.template.edits", lang, list=edits)).classes(
                    "text-[11px] wb-muted")

        themes()

        def on_open_style() -> None:
            """打開進階樣式編輯彈窗（T3）：與 ⑤ 設定頁共用同一份面板。"""
            style_editor.open_dialog()

        ui.button(i18n.t("prepare.template.advanced_style", lang),
                  on_click=on_open_style,
                  color=None).props("dense flat no-caps")


def _initial_theme(session, options) -> str:
    """預設選中的模板：存檔的 `custom_` 前綴先剝掉再比對，對不上就退回第一個。"""
    paths = session.paths() or {}
    current = str(save_state.read_theme(paths) or "")
    if current.startswith("custom_"):
        current = current[len("custom_"):]
    names = [str(theme["name"]) for theme in options]
    return current if current in names else (names[0] if names else "")


def _theme_picker(chosen: dict, name: str, refresher) -> None:
    def on_pick() -> None:
        chosen["name"] = name
        refresher.refresh()
    return on_pick


def _apply_theme(session, chosen: dict, body, state: dict):
    async def on_apply() -> None:
        lang = session.language
        paths = session.paths()
        if not paths or not chosen["name"]:
            ui.notify(i18n.t("prepare.template.need_theme", lang), type="warning")
            return
        result = await widgets.run_task(
            session, i18n.t("prepare.template.apply", lang), settings_ops.apply_theme,
            dict(paths), chosen["name"],
            regen=bool(getattr(session, "regen_on_apply_theme", True)))
        if not result["ok"]:
            return
        payload = result["result"] or {}
        regen = payload.get("regen") or {}
        session.log(i18n.t("prepare.template.log_applied", lang,
                           theme=payload.get("theme"),
                           count=regen.get("regen", 0)), "ok")
        if not widgets.notify_safe(i18n.t("prepare.template.applied", lang),
                                   type="positive"):
            return
        # body.refresh() 會整塊重建模板卡，不可先呼叫子 refreshable（會排進背景任務撞已刪除容器）
        _invalidate_rows(state)
        await body.refresh()
    return on_apply


# ---------------------------------------------------------------- 一鍵產出
def _produce_card(session, state: dict, body) -> None:
    lang = session.language
    with widgets.card():
        ui.label(i18n.t("prepare.produce.title", lang)).classes("text-sm font-bold")

        @ui.refreshable
        def plan_block() -> None:
            plan = status.prepare_summary(session)
            if not plan.get("ready"):
                note = plan.get("note") or "—"
                ui.label(i18n.t("prepare.produce.plan_failed", lang, note=note)).classes(
                    "text-xs wb-warn")
                return
            stage = i18n.stage_label(plan.get("stage"), lang,
                                     fallback=plan.get("stage_label") or "—")
            widgets.stat_row([
                (i18n.t("prepare.produce.stat.songs", lang), plan["total"]),
                (i18n.t("prepare.produce.stat.stage", lang), stage),
                (i18n.t("prepare.produce.stat.cards_missing", lang), plan["cards_missing"]),
                (i18n.t("prepare.produce.stat.videos_ok", lang), plan["videos_ok"]),
                (i18n.t("prepare.produce.stat.videos_missing", lang),
                 plan["videos_missing"]),
                (i18n.t("prepare.produce.stat.no_source", lang),
                 plan["videos_no_source"]),
            ])
            for line in i18n.save_details(plan, lang)[:4]:
                ui.label(f"· {line}").classes("text-[11px] wb-muted")
            for item in (plan.get("failed_reasons") or [])[:3]:
                reason = str((item or {}).get("reason") or "").strip()
                count = int((item or {}).get("count") or 0)
                if reason:
                    ui.label(i18n.t("prepare.produce.failed_reason", lang,
                                    count=count, reason=reason)).classes(
                        "text-[11px] wb-err break-all")

        plan_block()
        force = ui.switch(i18n.t("prepare.produce.force", lang), value=False)

        async def on_all() -> None:
            await _run_prepare(session, "prepare.produce.run_all", prepare_ops.prepare_all,
                               force=bool(force.value), body=body, state=state)

        async def on_cards() -> None:
            await _run_prepare(session, "prepare.produce.run_cards", prepare_ops.run_cards,
                               force=bool(force.value), body=body, state=state)

        async def on_search() -> None:
            await _run_prepare(session, "prepare.produce.run_search",
                               prepare_ops.run_search, body=body, state=state)

        async def on_videos() -> None:
            await _run_prepare(session, "prepare.produce.run_videos",
                               prepare_ops.run_videos, body=body, state=state)

        async def on_failed() -> None:
            await _rerun_failed(session, body=body, state=state)

        def on_go_edit() -> None:
            ui.navigate.to("/edit")

        with ui.row().classes("items-center gap-2 flex-wrap"):
            ui.button(i18n.t("prepare.produce.btn_all", lang), on_click=on_all).props(
                "unelevated color=primary no-caps")
            ui.button(i18n.t("prepare.next_edit", lang), on_click=on_go_edit,
                      color=None).props("outline no-caps")
            ui.button(i18n.t("prepare.produce.btn_cards", lang), on_click=on_cards,
                      color=None).props("outline no-caps")
            ui.button(i18n.t("prepare.produce.btn_search", lang), on_click=on_search,
                      color=None).props("outline no-caps")
            ui.button(i18n.t("prepare.produce.btn_videos", lang), on_click=on_videos,
                      color=None).props("outline no-caps")
            ui.button(i18n.t("prepare.produce.btn_failed", lang), on_click=on_failed,
                      color=None).props("outline no-caps")
        widgets.note(i18n.t("prepare.produce.hint", lang))


def _failed_keys(paths: dict) -> dict:
    """一次讀出兩類失敗項（core 只讀入口；UI 不做 I/O）。"""
    return {"cards": prepare_ops.failed_keys(paths, "cards"),
            "videos": prepare_ops.failed_keys(paths, "videos")}


async def _rerun_failed(session, *, body, state: dict) -> None:
    """只重跑上次失敗的曲目：先讀失敗清單，空就提示，有就分兩類傳 `keys=` 重跑。

    兩類分開跑（卡片／素材是不同的產出與下載器），任何一類沒有失敗項就整段跳過，
    絕不把 `keys=[]` 傳下去（core 對空集合回 total=0，不會誤跑全量）。
    """
    lang = session.language
    paths = session.paths()
    if not paths:
        ui.notify(i18n.t("common.no_save", lang), type="warning")
        return
    scan = await widgets.run_task(session, i18n.t("prepare.produce.check_failed_task", lang),
                                  _failed_keys, dict(paths))
    if not scan["ok"]:
        return
    found = scan["result"] or {}
    if not (found.get("cards") or found.get("videos")):
        widgets.notify_safe(i18n.t("prepare.produce.no_failed", lang), type="info")
        return
    for kind, label_key, fn, extra in _RERUN_STEPS:
        keys = list(found.get(kind) or [])
        if not keys:
            continue
        label = i18n.t(label_key, lang)
        done = await widgets.run_task(session, label, fn, dict(paths), keys=keys, **extra)
        if not widgets.ui_alive():
            return
        if done["ok"]:
            payload = done["result"] or {}
            counts = payload.get("counts") or {}
            session.log(i18n.t("prepare.produce.log_ok", lang, label=label,
                               ok=counts.get("ok", 0), total=payload.get("total", 0)), "ok")
            widgets.notify_safe(i18n.t("prepare.produce.done_count", lang, label=label,
                                       count=len(keys)), type="positive")
    status.forget(session)
    if not widgets.ui_alive():
        return
    # body.refresh() 會重建整張產出卡與 plan_block，先叫 plan_block.refresh() 會排入背景任務撞已刪容器
    _invalidate_rows(state)
    await body.refresh()


async def _run_prepare(session, label_key: str, fn, *, force=None, body, state: dict) -> None:
    lang = session.language
    paths = session.paths()
    if not paths:
        ui.notify(i18n.t("common.no_save", lang), type="warning")
        return
    label = i18n.t(label_key, lang)
    kwargs = {} if force is None else {"force": bool(force)}
    result = await widgets.run_task(session, label, fn, dict(paths), **kwargs)
    alive = widgets.ui_alive()
    if result["ok"]:
        payload = result["result"] or {}
        counts = payload.get("counts") or payload
        total = counts.get("total", payload.get("total", 0))
        session.log(i18n.t("prepare.produce.log_ok", lang, label=label,
                           ok=counts.get("ok", 0), total=total), "ok")
        if alive:
            ui.notify(i18n.t("prepare.produce.done", lang, label=label), type="positive")
    status.forget(session)
    if not alive:
        return
    _invalidate_rows(state)
    await body.refresh()
