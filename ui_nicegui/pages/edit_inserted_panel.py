"""③ 剪輯「素材庫」的背景下載狀態列與已插入素材管理。

從 `edit_insert_panel` 拆出，讓素材庫主檔維持顯著低於 400 行；背景任務與清單一律走
core（`timeline_ops`／`timeline_commands`），UI 只做呈現、輪詢與通知。
"""
from __future__ import annotations

import json
import re

from nicegui import ui

from core import timeline_commands, timeline_ops
from ui_nicegui import confirm_dialog, i18n, status, widgets

# T13 背景下載的輪詢週期（秒）：任務表是記憶體快照，每 2 秒讀一次很便宜。
BG_POLL_SECONDS = 2.0

KIND_LABEL_KEYS = {
    "song": "edit.inserted.kind.song",
    "template": "edit.inserted.kind.template",
    "custom": "edit.inserted.kind.custom",
    "transition": "edit.inserted.kind.transition",
    "old_card": "edit.inserted.kind.old_card",
}
STATUS_LABEL_KEYS = {
    "ready": "edit.inserted.status.ready",
    "downloading": "edit.inserted.status.downloading",
    "failed": "edit.inserted.status.failed",
    "missing": "edit.inserted.status.missing",
}
STATUS_CSS = {"ready": "wb-ok", "downloading": "wb-info",
              "failed": "wb-err", "missing": "wb-warn"}


# ---------------------------------------------------------------- T13 背景下載狀態列
def background_status_block(session, state: dict, refresh) -> None:
    """背景下載狀態列：每 2 秒看任務表，ok／failed／消失就停；失敗可重新下載。"""
    if not state.get("insert_bg"):
        active = _active_bg_job(session)
        if active is not None:
            state["insert_bg"] = {"save_id": str(session.save_id or ""),
                                  "clip_id": str(active.get("clip_id") or ""),
                                  "job_id": str(active.get("job_id") or "")}
    if not state.get("insert_bg"):
        return
    _watch_bg_notify(session, state, state["insert_bg"])

    @ui.refreshable
    def block() -> None:
        info = dict(state.get("insert_bg") or {})
        if not info:
            return
        job = _find_bg_job(session, info)
        lang = session.language
        text, css, done = _bg_job_view(job, lang)
        prefix = f"[{info.get('clip_id')}] " if info.get("clip_id") else ""
        ui.label(prefix + text).classes(f"text-xs break-all {css}")
        if done:
            with ui.row().classes("gap-1 flex-wrap"):
                ui.button(i18n.t("edit.bg.dismiss", lang),
                          on_click=_bg_dismiss(session, state, info, block)).props(
                    "dense flat no-caps")
                job_status = str((job or {}).get("status") or "")
                if job_status == "ok":
                    ui.button(i18n.t("edit.bg.reload", lang),
                              on_click=_bg_reload(state, refresh)).props(
                        "dense flat no-caps")
                elif job_status == "failed":
                    ui.button(i18n.t("edit.bg.retry", lang),
                              on_click=_bg_retry(session, state, info, block)).props(
                        "dense flat no-caps")
        else:
            ui.timer(BG_POLL_SECONDS, _bg_poll(block), once=True)

    block()


def _active_bg_job(session):
    """本存檔仍在跑（pending/running）的背景下載任務；沒有就回 None。"""
    jobs = timeline_ops.get_background_download_jobs(str(session.save_id or ""))
    return next((dict(j) for j in jobs
                 if str(j.get("status") or "") in ("pending", "running")), None)


def _find_bg_job(session, info: dict):
    jobs = timeline_ops.get_background_download_jobs(str(session.save_id or ""))
    return next((dict(j) for j in jobs
                 if str(j.get("job_id") or "") == str(info.get("job_id") or "")), None)


def _last_log(job: dict) -> str:
    entries = job.get("log") or []
    return str((entries[-1] or {}).get("message") or "") if entries else ""


_BOT_ERROR_RE = re.compile(
    r"sign\s+in\s+to\s+confirm\b[^\n]{0,120}\bbot\b|detected\s+as\s+a\s+bot|"
    r"bot\s*detection|人[机機][验驗][证證]|bot\s*[检檢][测測]", re.I)
_FAILURE_PREFIXES = ("背景下載失敗", "后台下载失败", "下載失敗", "下载失败")


def _strip_failure_prefix(text) -> str:
    value = str(text or "").strip()
    prefix = next((p for p in _FAILURE_PREFIXES if value.startswith(p)), "")
    return value[len(prefix):].lstrip("：:").strip() if prefix else value


def _bg_failure_text(error, log, lang=None) -> str:
    """失敗文案去重：主文與日誌末條相同／互相包含時只顯示一次；Bot 報錯轉中文提示。"""
    main = _strip_failure_prefix(error) or i18n.t("common.unknown_error", lang)
    tail = _strip_failure_prefix(log)
    if _BOT_ERROR_RE.search(main) or _BOT_ERROR_RE.search(tail):
        return i18n.t("edit.bg.youtube_bot", lang)
    if tail and tail not in main and main not in tail:
        return i18n.t("edit.bg.failed", lang, error=main, log=tail)
    return i18n.t("edit.bg.failed_brief", lang, error=main)


def _bg_job_view(job, lang=None):
    """任務快照 → (顯示文字, 顏色 class, 是否已結束)；結束＝ok／failed／查無任務。"""
    if job is None:
        return (i18n.t("edit.bg.closed", lang), "wb-muted", True)
    job_status = str(job.get("status") or "")
    if job_status == "ok":
        if not job.get("synced", True):
            return (i18n.t("edit.bg.write_failed", lang,
                           error=_last_log(job) or i18n.t("edit.bg.see_log", lang)),
                    "wb-warn", True)
        return (i18n.t("edit.bg.done", lang), "wb-ok", True)
    if job_status == "failed":
        return (_bg_failure_text(job.get("error"), _last_log(job), lang), "wb-err", True)
    return (i18n.t("edit.bg.running", lang), "wb-info", False)


def _arm_job(session, state: dict, clip_id, job: dict) -> dict:
    """把新任務掛回狀態列／通知監聽（重試同一 clip 也要重新通知）。"""
    job_id = str((job or {}).get("job_id") or "")
    info = {"save_id": str(session.save_id or ""), "clip_id": str(clip_id or ""),
            "job_id": job_id}
    state["insert_bg"] = info
    watched = state.setdefault("insert_bg_watched", set())
    watched.discard(job_id)
    seen = state.setdefault("insert_bg_notified", set())
    for key in [k for k in seen if k and str(k[0]) == job_id]:
        seen.discard(key)
    _watch_bg_notify(session, state, info)
    return info


def _bg_retry(session, state: dict, info: dict, block):
    async def on_retry() -> None:
        paths = dict(session.paths() or {})
        lang = session.language
        if not paths:
            widgets.notify_safe(i18n.t("common.no_save", lang), type="warning")
            return
        clip_id = str(info.get("clip_id") or "")
        result = await widgets.run_task(
            session, i18n.t("edit.bg.retry_task", lang),
            timeline_ops.restart_inserted_clip_download, paths, clip_id)
        if not result["ok"]:
            return
        _arm_job(session, state, clip_id, dict(result["result"] or {}))
        widgets.notify_safe(i18n.t("edit.bg.retried", lang), type="positive")
        if widgets.ui_alive():
            block.refresh()
    return on_retry


def _watch_bg_notify(session, state: dict, info: dict) -> None:
    """背景下載結束時全域彈窗＋活動記錄，切離素材庫分頁也不漏報；同任務只裝一次。"""
    job_id = str(info.get("job_id") or "")
    watched = state.setdefault("insert_bg_watched", set())
    if job_id in watched:
        return
    watched.add(job_id)

    def on_check() -> None:
        if not widgets.ui_alive():
            return
        job = _find_bg_job(session, info)
        text, css, done = _bg_job_view(job, session.language)
        if not done:
            ui.timer(BG_POLL_SECONDS, on_check, once=True)
            return
        job_status = str((job or {}).get("status") or "")
        key = (job_id, str((job or {}).get("started_at") or ""), job_status,
               bool((job or {}).get("synced", True)))
        seen = state.setdefault("insert_bg_notified", set())
        if job_status not in ("ok", "failed") or key in seen:
            return
        seen.add(key)
        msg = (f"[{info.get('clip_id')}] " if info.get("clip_id") else "") + text
        level, kind, ms = (("error", "negative", 0) if job_status == "failed"
                           else ("warn", "warning", 0) if css == "wb-warn"
                           else ("ok", "positive", 5000))
        session.log(msg, level)
        ui.notify(msg, type=kind, close_button=True, timeout=ms)
    ui.timer(BG_POLL_SECONDS, on_check, once=True)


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
                % (json.dumps(state.get("section") or "main"),
                   int(state.get("idx") or 0)))
    return on_reload


def _bg_dismiss(session, state: dict, info: dict, block):
    def on_dismiss() -> None:
        timeline_ops.dismiss_background_download_job(
            str(session.save_id or ""), str(info.get("clip_id") or ""))
        state["insert_bg"] = None
        block.refresh()
    return on_dismiss


# ---------------------------------------------------------------- 已插入素材管理
def inserted_management_block(session, state: dict, refresh) -> None:
    """素材庫上方的已插入素材管理：列表、定位、重新下載、刪除與狀態輪詢。"""
    @ui.refreshable
    def block() -> None:
        if not widgets.ui_alive():
            return
        paths = dict(session.paths() or {})
        if not paths:
            return
        rows = timeline_ops.list_inserted_clips(
            paths, save_id=str(session.save_id or ""))
        dialog = _dialog_for(state)
        _render_inserted_rows(session, state, rows, block, refresh, dialog)
        if any(str(r.get("status") or "") == "downloading" for r in rows):
            ui.timer(BG_POLL_SECONDS, _inserted_poll(block), once=True)
    block()


def _inserted_poll(block):
    async def on_poll() -> None:
        if widgets.ui_alive():
            block.refresh()
    return on_poll


def _dialog_for(state: dict):
    dialog = state.get("inserted_confirm")
    if dialog is None or not _dialog_alive(dialog):
        dialog = confirm_dialog.create()
        state["inserted_confirm"] = dialog
    return dialog


def _dialog_alive(dialog) -> bool:
    inner = getattr(dialog, "_dialog", None)
    return inner is not None and not getattr(inner, "is_deleted", True)


def _render_inserted_rows(session, state: dict, rows: list, block, refresh,
                          dialog) -> None:
    lang = session.language
    with ui.column().classes("w-full gap-1"):
        ui.label(i18n.t("edit.inserted.title", lang)).classes("text-xs font-bold")
        if not rows:
            ui.label(i18n.t("edit.inserted.empty", lang)).classes(
                "text-[11px] wb-muted")
            return
        for row in rows:
            _inserted_row(session, state, row, block, refresh, dialog)


def _status_text(row: dict, lang) -> str:
    key = STATUS_LABEL_KEYS.get(str(row.get("status") or "missing"),
                                "edit.inserted.status.missing")
    text = i18n.t(key, lang)
    error = str(row.get("error_summary") or "").strip()
    return f"{text}｜{error[:80]}" if error else text


def _kind_label(row: dict, lang) -> str:
    key = KIND_LABEL_KEYS.get(str(row.get("kind") or ""), "edit.inserted.kind.song")
    return i18n.t(key, lang)


def _inserted_row(session, state: dict, row: dict, block, refresh, dialog) -> None:
    lang = session.language
    clip_id = str(row.get("clip_id") or "")
    song = str(row.get("song_name") or "")
    level = str(row.get("level_label") or "")
    css = STATUS_CSS.get(str(row.get("status") or ""), "wb-muted")
    with ui.column().classes("w-full gap-1 p-1 rounded").style("background:var(--wb-stat)"):
        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            ui.label(_kind_label(row, lang)).classes("text-[10px] px-1 rounded wb-muted")
            ui.label(f"{clip_id}｜{song}（{level}）").classes(
                "text-[11px] flex-1 truncate")
            ui.label(_status_text(row, lang)).classes(f"text-[11px] {css} break-all")
        with ui.row().classes("gap-1 flex-wrap"):
            ui.button(i18n.t("edit.inserted.locate", lang),
                      on_click=_locate_handler(session, state, row, refresh)).props(
                "dense flat no-caps")
            if row.get("can_redownload"):
                ui.button(i18n.t("edit.inserted.redownload", lang),
                          on_click=_redownload_handler(
                              session, state, row, block)).props(
                    "dense flat no-caps")
            ui.button(i18n.t("edit.inserted.delete", lang),
                      on_click=_delete_handler(
                          session, state, row, dialog, refresh)).props(
                "dense flat no-caps color=negative")


def _locate_handler(session, state: dict, row: dict, refresh):
    async def on_locate() -> None:
        index = int(row.get("index") or 0)
        state.update(section="main", idx=index, clips=[])
        session.section, session.idx = "main", index
        await refresh()
        if widgets.ui_alive():
            ui.run_javascript(
                "window.chugenLoadPlayer && window.chugenLoadPlayer('main', %d);"
                % index)
    return on_locate


def _redownload_handler(session, state: dict, row: dict, block):
    async def on_redownload() -> None:
        paths = dict(session.paths() or {})
        lang = session.language
        if not paths:
            widgets.notify_safe(i18n.t("common.no_save", lang), type="warning")
            return
        clip_id = str(row.get("clip_id") or "")
        result = await widgets.run_task(
            session, i18n.t("edit.inserted.redownload_task", lang),
            timeline_ops.restart_inserted_clip_download, paths, clip_id)
        if not result["ok"]:
            return
        _arm_job(session, state, clip_id, dict(result["result"] or {}))
        widgets.notify_safe(
            i18n.t("edit.inserted.redownload_started", lang), type="positive")
        if widgets.ui_alive():
            block.refresh()
    return on_redownload


def _delete_handler(session, state: dict, row: dict, dialog, refresh):
    clip_id = str(row.get("clip_id") or "")
    song = str(row.get("song_name") or clip_id)

    async def on_confirm():
        paths = dict(session.paths() or {})
        lang = session.language
        if not paths:
            return i18n.t("common.no_save", lang)
        result = await widgets.run_task(
            session, i18n.t("edit.inserted.delete_task", lang),
            timeline_commands.delete_clip_by_id, paths, clip_id)
        if not result["ok"]:
            return result["error"] or False
        data = result["result"] or {}
        timeline_ops.dismiss_background_download_job(
            str(session.save_id or ""), clip_id)
        state.update(section="main", idx=int(data.get("index") or 0), clips=[])
        session.section, session.idx = "main", state["idx"]
        session.log(i18n.t("edit.inserted.deleted_log", lang, clip_id=clip_id), "ok")
        widgets.notify_safe(
            i18n.t("edit.inserted.deleted", lang, clip_id=clip_id), type="positive")
        status.forget(session)
        await refresh()
        return True

    def on_delete() -> None:
        dialog.open(
            title=i18n.t("edit.inserted.delete_title", session.language),
            body=i18n.t("edit.inserted.delete_body", session.language,
                        clip_id=clip_id, song=song),
            confirm_text=i18n.t("common.delete", session.language),
            on_confirm=on_confirm)
    return on_delete


__all__ = [
    "BG_POLL_SECONDS", "background_status_block", "inserted_management_block",
]
