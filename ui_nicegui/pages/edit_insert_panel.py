"""③ 剪輯「素材庫」新增片段的編排層：類型派發、插入位置、插入收口與 T13 背景下載狀態。

為什麼拆兩支：存檔曲目／過渡影片／B30 模版卡／舊卡四套表單加起來超過 400 行守門線
（`tests/test_ui_structure.py`），所以本檔只留「模式選擇後的派發」與共用小工具，表單本體
在 `edit_insert_forms`。

紅線：
- 不碰檔案、不解析 JSON、不叫外部命令：插入一律
  `core.timeline_commands.insert_main_clip`（失敗不拋、回人話），讀清單走
  `core.timeline_ops`／`core.card_library`；
- 慢操作（ffmpeg 轉碼、出圖、讀大 JSON）一律 `widgets.run_task`（run.io_bound）；
- 事件回呼具名；成功後統一走 `after_insert`：清 `state["clips"]` → 選中新片段 →
  同步 `session.section`／`session.idx` → `refresh()`。
"""
from __future__ import annotations

import json
import os

from nicegui import ui

from core import timeline_commands, timeline_ops
from core.variables import REVERSE_LEVEL_LABELS
from ui_nicegui import widgets

# 插入位置三選：UI 文案 → `timeline_ops.resolve_insert_index` 的 mode。
INSERT_MODE_OPTIONS = {
    "after_current": "當前段之後",
    "n1_b30_boundary": "N1 與 B30 交界",
    "end": "軌道末尾",
}

# T13 背景下載的輪詢週期（秒）：任務表是記憶體快照，每 2 秒讀一次很便宜。
BG_POLL_SECONDS = 2.0


# ---------------------------------------------------------------- 派發
def insert_form(kind: str, session, state: dict, refresh) -> None:
    """按「新增類型」掛對應表單；未知類型顯示可見提示，不留空白。"""
    from ui_nicegui.pages import edit_insert_forms as forms

    builder = {
        "b30_song": forms.b30_song_form,
        "transition": forms.transition_form,
        "b30_template": forms.b30_template_form,
        "old_card": forms.old_card_form,
    }.get(str(kind or ""))
    if builder is None:
        widgets.empty("未知的新增類型", "請改選「存檔曲目／過渡影片／B30 模版卡／舊卡」")
        return
    builder(session, state, refresh)


# ---------------------------------------------------------------- 頁面級狀態
def sync_insert_state(session, state: dict) -> None:
    """素材庫表單的頁面級快取（跨 refresh 保留）；換存檔就整個清掉，避免拿舊存檔的資料。"""
    if state.get("insert_save") == session.save_id:
        if not state.get("insert_kind"):
            state["insert_kind"] = "b30_song"
        return
    state.update({
        "insert_save": session.save_id,
        "insert_kind": state.get("insert_kind") or "b30_song",
        "insert_songs": None,
        "insert_songs_error": "",
        "insert_cards": None,
        "insert_cards_error": "",
        "insert_scores": None,
        "insert_json_records": None,
        "insert_record_pick": 0,
        "insert_song_pick": 0,
        "insert_card_pick": 0,
        "insert_score_source": "save",
        "insert_bg": None,
    })


def save_paths(session) -> dict:
    """`session.paths()` 的純 dict 副本（core 命令只收 dict）。"""
    return dict(session.paths() or {})


def save_dir_of(session) -> str:
    """存檔目錄：由 `video_config` 的父目錄推（純路徑運算，不碰磁碟）。"""
    return os.path.dirname(str(save_paths(session).get("video_config") or ""))


# ---------------------------------------------------------------- 共用小工具
def int_or(value, default: int) -> int:
    """控件值 → 整數（number 控件可能給 "1009000.0" 這種字串，先轉 float 再截斷）。"""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return int(default)


def float_or(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def pick_changed(state: dict, key: str, select):
    """下拉 on_value_change：把選中索引（客戶端回傳可能字串化）轉 int 寫回 state。"""
    def on_change(event) -> None:
        state[key] = int_or(event.value, 0)
    return on_change


def selected_index(select, total: int) -> int:
    """下拉目前選中的索引（越界或壞值一律回 0，避免壞索引直接打進 payload）。"""
    index = int_or(getattr(select, "value", 0), 0)
    return index if 0 <= index < total else 0


# ---------------------------------------------------------------- 共用控件
def insert_mode_select(label: str = "插入位置"):
    """插入位置三選；回傳的 select 值就是 core 的 `insert_mode`。"""
    return ui.select(INSERT_MODE_OPTIONS, value="after_current", label=label).props(
        "dense").classes("w-full")


def insert_mode_of(select) -> str:
    return str(getattr(select, "value", "") or "after_current")


def level_index_of(item) -> int:
    try:
        return int((item or {}).get("level_index", 3))
    except (TypeError, ValueError, AttributeError):
        return 3


def diff_label(item) -> str:
    return REVERSE_LEVEL_LABELS.get(level_index_of(item), "MASTER")


def song_label(record: dict) -> str:
    """T11 下拉標籤（舊版口徑）：`[clip_id] 歌名 (難度)`；沒有 clip_id 就省前綴。"""
    name = str(record.get("song_name") or record.get("title") or "—")
    clip_id = str(record.get("clip_id") or "").strip()
    return f"[{clip_id}] {name} ({diff_label(record)})" if clip_id \
        else f"{name} ({diff_label(record)})"


def record_label(record: dict) -> str:
    """T13 成績下拉標籤：曲名 · 難度 · 分數。"""
    try:
        score = int(record.get("score") or 0)
    except (TypeError, ValueError):
        score = 0
    return f"{record.get('song_name') or record.get('title') or '—'} · {diff_label(record)} · {score}"


# ---------------------------------------------------------------- T13 成績下拉與模版卡收口
def record_picker(session, state: dict, refresh, records: list) -> None:
    """T13 成績下拉＋插入位置＋插入鈕（存檔成績／JSON 兩條來源共用）。"""
    labels = {i: record_label(rec) for i, rec in enumerate(records)}
    pick = state.get("insert_record_pick")
    pick = pick if isinstance(pick, int) and 0 <= pick < len(records) else 0
    select = ui.select(labels, value=pick, label="選擇成績記錄").props(
        "dense options-dense").classes("w-full")
    select.on_value_change(pick_changed(state, "insert_record_pick", select))
    mode = insert_mode_select("插入位置（模版卡）")
    button = ui.button("插入 B30 模版卡").props("dense no-caps")
    button.on_click(insert_handler(
        session, state, refresh, "插入 B30 模版卡", "b30_template",
        _template_payload(records, select, mode), button, template_finish(session, state)))


def _template_payload(records: list, select, mode):
    def build() -> dict:
        index = selected_index(select, len(records))
        record = dict(records[index])
        payload = {"record": record, "insert_mode": insert_mode_of(mode)}
        video_path = str(record.get("video_path") or "").strip()
        if video_path:
            payload["video_path"] = video_path
        return payload
    return build


def template_finish(session, state: dict):
    """成功後的兩種回饋：有 download_job_id＝缺片背景下載；沒有＝已匹配本地影片。"""
    def on_finish(data: dict) -> str:
        job_id = str(data.get("download_job_id") or "")
        if not job_id:
            return "已匹配本地影片並插入"
        state["insert_bg"] = {"save_id": str(session.save_id or ""),
                              "clip_id": str(data.get("clip_id") or ""),
                              "job_id": job_id}
        return "本地沒有影片，已開始背景下載（素材庫上方會自動更新）"
    return on_finish


# ---------------------------------------------------------------- 插入命令與收口
async def do_insert(session, state: dict, label: str, kind: str, payload: dict) -> dict:
    """跑一次插入命令；`run_task` 成功但 core 回 ok=False 也算失敗（人話在 message/error）。"""
    # 插入只支援 main；目前若停在片頭／片尾，「當前段之後」沒有意義，用 -1 讓 core 收到末尾。
    current_idx = int(state.get("idx") or 0) if state.get("section") == "main" else -1
    result = await widgets.run_task(
        session, label, timeline_commands.insert_main_clip,
        save_paths(session), kind, payload, current_idx=current_idx)
    if not result["ok"]:
        return {"ok": False, "index": -1, "clip_id": "", "download_job_id": None,
                "message": "", "error": str(result.get("error") or "未知錯誤")}
    data = dict(result["result"] or {})
    data.setdefault("download_job_id", None)
    data.setdefault("message", "")
    data.setdefault("error", "")
    return data


def insert_error_text(data: dict) -> str:
    """插入失敗要顯示的人話：core 的 `message` 優先（可能補充原因），其次 `error`。"""
    return str((data or {}).get("message") or (data or {}).get("error") or "未知錯誤")


async def after_insert(session, state: dict, refresh, result: dict) -> None:
    """插入成功後的統一收口：清片段快取 → 選中新片段 → 同步 session → 刷新各面板。"""
    state["clips"] = []
    state["section"] = "main"
    state["idx"] = int(result.get("index") or 0)
    session.section = "main"
    session.idx = state["idx"]
    await refresh()


def insert_handler(session, state: dict, refresh, label: str, kind: str,
                   build_payload, button, finish=None):
    """通用插入回呼：`build_payload()` 回 None 就中止（它自己跳提示）；成功走統一收口。"""
    async def on_insert() -> None:
        payload = build_payload()
        if payload is None:
            return
        button.disable()
        data = await do_insert(session, state, label, kind, payload)
        if not data.get("ok"):
            button.enable()
            widgets.notify_safe(f"{label}失敗：{insert_error_text(data)}", type="negative")
            return
        text = finish(data) if finish is not None else f"{label}完成"
        if not widgets.notify_safe(text, type="positive"):
            return
        await after_insert(session, state, refresh, data)
    return on_insert


# ---------------------------------------------------------------- T13 背景下載狀態列
def background_status_block(session, state: dict, refresh) -> None:
    """T13 背景下載狀態列：每 2 秒看一次任務表，ok／failed／任務消失就停（不再排下一輪）。

    頁面重載後 `state["insert_bg"]` 是空的；這裡順手把本存檔仍在跑（pending/running）的
    任務接回來，避免「下載完成但畫面永遠不更新」。只接在跑的任務：已失敗或被 dismiss 的
    不復活（不然使用者永遠關不掉）。
    """
    if not state.get("insert_bg"):
        active = _active_bg_job(session)
        if active is not None:
            state["insert_bg"] = {"save_id": str(session.save_id or ""),
                                  "clip_id": str(active.get("clip_id") or ""),
                                  "job_id": str(active.get("job_id") or "")}
    if not state.get("insert_bg"):
        return

    @ui.refreshable
    def block() -> None:
        info = dict(state.get("insert_bg") or {})
        if not info:
            return
        job = _find_bg_job(session, info)
        text, css, done = _bg_job_view(job)
        prefix = f"[{info.get('clip_id')}] " if info.get("clip_id") else ""
        ui.label(prefix + text).classes(f"text-xs break-all {css}")
        if done:
            with ui.row().classes("gap-1 flex-wrap"):
                ui.button("知道了", on_click=_bg_dismiss(session, state, info, block)).props(
                    "dense flat no-caps")
                if str((job or {}).get("status") or "") == "ok":
                    ui.button("重新載入片段", on_click=_bg_reload(state, refresh)).props(
                        "dense flat no-caps")
        else:
            ui.timer(BG_POLL_SECONDS, _bg_poll(block), once=True)

    block()


def _active_bg_job(session):
    """本存檔仍在跑（pending/running）的背景下載任務；沒有就回 None。"""
    for job in timeline_ops.get_background_download_jobs(str(session.save_id or "")):
        if str(job.get("status") or "") in ("pending", "running"):
            return dict(job)
    return None


def _find_bg_job(session, info: dict):
    jobs = timeline_ops.get_background_download_jobs(str(session.save_id or ""))
    return next((dict(job) for job in jobs
                 if str(job.get("job_id") or "") == str(info.get("job_id") or "")), None)


def _last_log(job: dict) -> str:
    entries = job.get("log") or []
    return str((entries[-1] or {}).get("message") or "") if entries else ""


def _bg_job_view(job):
    """任務快照 → (顯示文字, 顏色 class, 是否已結束)；結束＝ok／failed／查無任務。"""
    if job is None:
        return ("背景下載任務已結束或被關閉；請回時間軸確認該片段的影片欄。",
                "wb-muted", True)
    status = str(job.get("status") or "")
    if status == "ok":
        if job.get("synced", True):
            return ("下載完成並已寫回片段。", "text-emerald-300", True)
        return ("下載完成，但回寫剪輯配置失敗：" + (_last_log(job) or "見活動記錄"),
                "text-amber-300", True)
    if status == "failed":
        return (f"下載失敗：{job.get('error') or '未知錯誤'}"
                f"（日誌末條：{_last_log(job) or '—'}）", "text-red-300", True)
    return ("背景下載中…（每 2 秒更新；完成後自動寫回片段）", "text-sky-300", False)


def _bg_poll(block):
    async def on_tick() -> None:
        if widgets.ui_alive():
            block.refresh()
    return on_tick


def _bg_reload(state: dict, refresh):
    """下載完成後清片段快取並重載畫面與播放器，讓剛寫回的 video 欄立刻生效。"""
    async def on_reload() -> None:
        state["clips"] = []
        await refresh()
        if widgets.ui_alive():
            ui.run_javascript(
                "window.chugenLoadPlayer && window.chugenLoadPlayer(%s, %d);"
                % (json.dumps(state.get("section") or "main"), int(state.get("idx") or 0)))
    return on_reload


def _bg_dismiss(session, state: dict, info: dict, block):
    def on_dismiss() -> None:
        timeline_ops.dismiss_background_download_job(
            str(session.save_id or ""), str(info.get("clip_id") or ""))
        state["insert_bg"] = None
        block.refresh()
    return on_dismiss


__all__ = [
    "BG_POLL_SECONDS",
    "INSERT_MODE_OPTIONS",
    "after_insert",
    "background_status_block",
    "diff_label",
    "do_insert",
    "float_or",
    "insert_error_text",
    "insert_form",
    "insert_handler",
    "insert_mode_of",
    "insert_mode_select",
    "int_or",
    "pick_changed",
    "record_label",
    "record_picker",
    "save_dir_of",
    "save_paths",
    "selected_index",
    "song_label",
    "sync_insert_state",
    "template_finish",
]
