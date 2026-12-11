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
from ui_nicegui import shell, status, widgets
from ui_nicegui.pages import prepare_score_panel, prepare_sources, settings_style_panel

FILTERS = ("全部", "缺卡片", "缺影片", "無來源", "已就緒")
# 「只重跑失敗項」的兩段（順序同產出流程：卡片先、素材後，素材判定看卡片結果）。
# `force=False` 是刻意的：卡片沒產出才會被判失敗，不需要用它去覆蓋已畫好的。
_RERUN_STEPS = (
    ("cards", "重跑失敗卡片", prepare_ops.run_cards, {"force": False}),
    ("videos", "重跑失敗素材", prepare_ops.run_videos, {}),
)


def register(session) -> None:
    @ui.page("/prepare")
    async def prepare_page():
        with shell.frame("② 準備", session=session, active="/prepare"):
            state = {"filter": "全部", "query": "", "clip_id": "", "rows": [],
                     "songs": {}, "theme": "", "busy": False,
                     "filter_chips": None}

            @ui.refreshable
            async def body() -> None:
                paths = session.paths()
                if not paths:
                    widgets.empty("尚未選擇存檔", "先到「① 存檔」建立或載入一份")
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
    with widgets.card():
        with ui.row().classes("w-full items-center gap-2"):
            ui.label("① 模板與分數").classes("text-sm font-bold")
            ui.space()

            def on_open_score() -> None:
                """打開成績編輯面板（T2）：改哪一首由面板內的下拉決定。"""
                score_editor.open()

            ui.button("改 B50 分數", on_click=on_open_score).props("dense flat no-caps")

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
                ui.label(f"讀不到模板：{theme_error}").classes("text-xs text-red-300")
                return
            names = [str(theme["name"]) for theme in options]
            if not chosen["name"] or chosen["name"] not in names:
                chosen["name"] = _initial_theme(session, options)
            paths = session.paths() or {}
            current = str(save_state.read_theme(paths) or "")
            ui.label(f"目前模板：{current or '尚未套用'}").classes("text-xs wb-muted")
            with ui.row().classes("gap-2 flex-wrap items-center"):
                for theme in options:
                    name = str(theme["name"])
                    widgets.chip(name, name == chosen["name"],
                                 _theme_picker(chosen, name, themes))
                regen = ui.switch("套用後重畫已生成素材", value=False)
                ui.button("套用模板", on_click=_apply_theme(session, chosen, regen, themes,
                                                         body)).props(
                    "dense unelevated color=primary")
            if chosen["name"]:
                caps = next((t.get("capabilities") for t in options
                             if t["name"] == chosen["name"]), {}) or {}
                ui.label("會畫：" + "、".join(caps.get("draw") or [])[:120]).classes(
                    "text-[11px] wb-muted")
                ui.label("可調：" + "、".join(caps.get("edit") or [])[:120]).classes(
                    "text-[11px] wb-muted")

        themes()

        def on_open_style() -> None:
            """打開進階樣式編輯彈窗（T3）：與 ⑤ 設定頁共用同一份面板。"""
            style_editor.open_dialog()

        ui.button("進階樣式編輯（座標／顏色）", on_click=on_open_style).props(
            "dense flat no-caps")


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


def _apply_theme(session, chosen: dict, regen_switch, refresher, body):
    async def on_apply() -> None:
        paths = session.paths()
        if not paths or not chosen["name"]:
            ui.notify("先選一個模板", type="warning")
            return
        result = await widgets.run_task(
            session, "套用模板", settings_ops.apply_theme, dict(paths), chosen["name"],
            regen=bool(regen_switch.value))
        if not result["ok"]:
            return
        payload = result["result"] or {}
        regen = payload.get("regen") or {}
        session.log(f"模板 {payload.get('theme')} 已套用；重畫 {regen.get('regen', 0)} 張",
                    "ok")
        if not widgets.notify_safe("模板已套用", type="positive"):
            return
        refresher.refresh()
        await body.refresh()
    return on_apply


# ---------------------------------------------------------------- 一鍵產出
def _produce_card(session, state: dict, body) -> None:
    with widgets.card():
        ui.label("② 一鍵產出").classes("text-sm font-bold")

        @ui.refreshable
        def plan_block() -> None:
            plan = status.prepare_summary(session)
            if not plan.get("ready"):
                ui.label(f"計畫讀不到：{plan.get('note') or '—'}").classes(
                    "text-xs text-amber-300")
                return
            widgets.stat_row([
                ("曲目", plan["total"]),
                ("階段", plan["stage_label"] or plan["stage"] or "—"),
                ("卡片待生成", plan["cards_missing"]),
                ("素材已完成", plan["videos_ok"]),
                ("素材缺", plan["videos_missing"]),
                ("無來源", plan["videos_no_source"]),
            ])
            for line in (plan.get("details") or [])[:4]:
                ui.label(f"· {line}").classes("text-[11px] wb-muted")

        plan_block()
        force = ui.switch("強制重畫全部卡片（忽略已存在的底圖）", value=False)

        async def on_all() -> None:
            await _run_prepare(session, "一鍵產出（續跑）", prepare_ops.prepare_all,
                               force=bool(force.value), body=body, plan_block=plan_block)

        async def on_cards() -> None:
            await _run_prepare(session, "生成卡片", prepare_ops.run_cards,
                               force=bool(force.value), body=body, plan_block=plan_block)

        async def on_videos() -> None:
            await _run_prepare(session, "下載譜面影片", prepare_ops.run_videos,
                               body=body, plan_block=plan_block)

        async def on_failed() -> None:
            await _rerun_failed(session, body=body, plan_block=plan_block)

        with ui.row().classes("items-center gap-2 flex-wrap"):
            ui.button("一鍵產出（續跑）", on_click=on_all).props(
                "unelevated color=primary")
            ui.button("只生成卡片", on_click=on_cards).props("outline")
            ui.button("只下載影片", on_click=on_videos).props("outline")
            ui.button("只重跑失敗項", on_click=on_failed).props("outline")
        widgets.note("按每首現況補：缺卡片就畫、有配源沒下載就抓、已快取就跳過。")


def _failed_keys(paths: dict) -> dict:
    """一次讀出兩類失敗項（core 只讀入口；UI 不做 I/O）。"""
    return {"cards": prepare_ops.failed_keys(paths, "cards"),
            "videos": prepare_ops.failed_keys(paths, "videos")}


async def _rerun_failed(session, *, body, plan_block) -> None:
    """只重跑上次失敗的曲目：先讀失敗清單，空就提示，有就分兩類傳 `keys=` 重跑。

    兩類分開跑（卡片／素材是不同的產出與下載器），任何一類沒有失敗項就整段跳過，
    絕不把 `keys=[]` 傳下去（core 對空集合回 total=0，不會誤跑全量）。
    """
    paths = session.paths()
    if not paths:
        ui.notify("尚未選擇存檔", type="warning")
        return
    scan = await widgets.run_task(session, "檢查失敗項", _failed_keys, dict(paths))
    if not scan["ok"]:
        return
    found = scan["result"] or {}
    if not (found.get("cards") or found.get("videos")):
        widgets.notify_safe("目前沒有失敗項", type="info")
        return
    for kind, label, fn, extra in _RERUN_STEPS:
        keys = list(found.get(kind) or [])
        if not keys:
            continue
        done = await widgets.run_task(session, label, fn, dict(paths), keys=keys, **extra)
        if not widgets.ui_alive():
            return
        if done["ok"]:
            payload = done["result"] or {}
            counts = payload.get("counts") or {}
            session.log(f"{label}：ok {counts.get('ok', 0)}／{payload.get('total', 0)}", "ok")
            widgets.notify_safe(f"{label}完成（{len(keys)} 首）", type="positive")
    status.forget(session)
    if not widgets.ui_alive():
        return
    plan_block.refresh()
    await body.refresh()


async def _run_prepare(session, label: str, fn, *, force=None, body, plan_block) -> None:
    paths = session.paths()
    if not paths:
        ui.notify("尚未選擇存檔", type="warning")
        return
    kwargs = {} if force is None else {"force": bool(force)}
    result = await widgets.run_task(session, label, fn, dict(paths), **kwargs)
    alive = widgets.ui_alive()
    if result["ok"]:
        payload = result["result"] or {}
        counts = payload.get("counts") or payload
        session.log(f"{label}：ok {counts.get('ok', 0)}／{counts.get('total', payload.get('total', 0))}",
                    "ok")
        if alive:
            ui.notify(f"{label}完成", type="positive")
    status.forget(session)
    if not alive:
        return
    plan_block.refresh()
    await body.refresh()
