"""各階段的輕量狀態查詢（給左側導航徽章與頁首用）。

只呼叫 core 的唯讀入口，結果有 8 秒 TTL 快取：換頁時不必為了幾顆徽章重算 49 首的
卡片／影片狀態。④ 匯出刻意不在這裡算——`export_ops.plan` 會探測硬件編碼器（真的跑
ffmpeg），放進導航會讓每次換頁多等一兩秒，改由 ④ 頁自己算。
"""
from __future__ import annotations

import time

from core import prepare_ops, save_index, timeline_ops
from core.contracts import CoreError, NotReady
from core.paths import is_artifact_valid
from ui_nicegui import i18n

TTL_SECONDS = 8.0
_cache: dict[tuple, tuple[float, dict]] = {}


def _cached(key: tuple, producer) -> dict:
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL_SECONDS:
        return hit[1]
    value = producer()
    _cache[key] = (time.time(), value)
    return value


def forget(session=None) -> None:
    """清掉快取（換存檔、跑完長任務後呼叫）。session 給定時只清該存檔的鍵。"""
    if session is None:
        _cache.clear()
        return
    prefix = (session.root, session.username, session.save_id)
    for key in [k for k in _cache if k[:3] == prefix]:
        _cache.pop(key, None)


# ---------------------------------------------------------------- ② 準備
def _prepare_plan(session) -> dict:
    try:
        plan = prepare_ops.plan(dict(session.paths() or {}))
    except NotReady as exc:
        return {"ready": False, "note": str(exc)}
    except CoreError as exc:
        return {"ready": False, "note": exc.message}
    except Exception as exc:  # noqa: BLE001 - 徽章不該把整頁弄掛
        return {"ready": False,
                "note": i18n.t("status.prepare_read_failed", session.language, error=exc)}
    cards = plan.get("cards") or {}
    videos = plan.get("videos") or {}
    return {
        "ready": True,
        "total": int(plan.get("total") or 0),
        "stage": str(plan.get("stage") or ""),
        "stage_label": str(plan.get("stage_label") or ""),
        "cards_missing": int(cards.get("to_generate") or 0),
        "cards_existing": int(cards.get("existing") or 0),
        "videos_ok": int(videos.get("ok") or 0),
        "videos_missing": int(videos.get("missing") or 0),
        "videos_no_source": int(videos.get("no_source") or 0),
        "details": list(plan.get("details") or []),
        "detail_items": list(plan.get("detail_items") or []),
        "failed_reasons": list(plan.get("failed_reasons") or []),
        "versions": list(cards.get("versions") or []),
    }


def prepare_summary(session) -> dict:
    if not session.paths():
        return {"ready": False, "note": i18n.t("common.no_save", session.language)}
    key = (session.root, session.username, session.save_id, "prepare")
    return _cached(key, lambda: _prepare_plan(session))


# ---------------------------------------------------------------- ③ 剪輯
def _timeline_summary(session) -> dict:
    paths = session.paths() or {}
    try:
        config = timeline_ops.load_video_config(paths.get("video_config") or "")
        summary = timeline_ops.calc_timeline_summary(config)
    except NotReady as exc:
        return {"ready": False, "note": str(exc)}
    except CoreError as exc:
        return {"ready": False, "note": exc.message}
    except Exception as exc:  # noqa: BLE001 - 同上
        return {"ready": False,
                "note": i18n.t("status.timeline_read_failed", session.language, error=exc)}
    return {
        "ready": True,
        "main": int(summary.get("main_count") or 0),
        "intro": int(summary.get("intro_count") or 0),
        "ending": int(summary.get("ending_count") or 0),
        "seconds": int(summary.get("total_seconds") or 0),
    }


def timeline_summary(session) -> dict:
    if not session.paths():
        return {"ready": False, "note": i18n.t("common.no_save", session.language)}
    key = (session.root, session.username, session.save_id, "timeline")
    return _cached(key, lambda: _timeline_summary(session))


# ---------------------------------------------------------------- ① 存檔
def save_rows(session) -> list[dict]:
    """存檔清單（含「有沒有剪輯配置」這種一眼可見的事實）。"""
    rows = []
    current = f"{session.username}/{session.save_id}"
    for entry in save_index.list_saves(root=session.root):
        paths = entry.get("paths") or {}
        key = f"{entry['username']}/{entry['save_id']}"
        rows.append({
            "username": entry["username"],
            "save_id": entry["save_id"],
            "text": key,
            "active": key == current,
            "has_config": is_artifact_valid(str(paths.get("video_config") or "")),
        })
    return rows


def rail_badges(session) -> dict[str, str]:
    """左側導航要顯示的一行小字（拿不到就留空，不擋導航）。"""
    badges: dict[str, str] = {}
    lang = session.language
    rows = save_rows(session)
    badges["/save"] = (i18n.t("status.saves", lang, count=len(rows)) if rows
                       else i18n.t("status.no_save_created", lang))

    prepare = prepare_summary(session)
    if not prepare.get("ready"):
        badges["/prepare"] = i18n.t("status.pick_save", lang)
    else:
        pending = prepare["cards_missing"] + prepare["videos_missing"]
        badges["/prepare"] = (i18n.t("status.pending", lang, count=pending) if pending
                              else i18n.t("status.ready", lang, count=prepare["total"]))

    timeline = timeline_summary(session)
    if not timeline.get("ready"):
        badges["/edit"] = i18n.t("status.pick_save", lang)
    else:
        minutes, seconds = divmod(timeline["seconds"], 60)
        badges["/edit"] = (i18n.t("status.main_track", lang, count=timeline["main"],
                                  time=f"{minutes}:{seconds:02d}")
                           if timeline["main"] or timeline["intro"]
                           else i18n.t("status.no_clips", lang))

    badges["/export"] = badges.get("/edit", "")
    return badges


__all__ = [
    "TTL_SECONDS",
    "forget",
    "prepare_summary",
    "save_rows",
    "timeline_summary",
    "rail_badges",
]
