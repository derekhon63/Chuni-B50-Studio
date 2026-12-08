"""時間軸元件的純資料 payload（從舊 Streamlit 雙向元件抽出）。

舊版 `_tmp/legacy_src/NleTimelineComponent.py` 把「video_config 精簡序列化」直接寫在
Streamlit 元件模組裡；v2 拆成三層後，這一層只做資料轉換：

- `serialize_text_segments()`：V2 評論軌的文字分段預覽。
- `build_timeline_payload()`：把 video_config 轉成前端 JS 直接吃的 JSON（key 名沿用舊版，
  JS 不用改）。

硬規則：這個模組不 import streamlit / nicegui / utils，只碰 core（core.paths 的
is_artifact_valid、core.variables 的 REVERSE_LEVEL_LABELS）。payload 結構與舊版逐欄一致，
改 key 名會直接壞掉前端，不要動。
"""
from __future__ import annotations

import time

from core.paths import is_artifact_valid, resolve_data_path
from core.variables import REVERSE_LEVEL_LABELS


def serialize_text_segments(item: dict) -> list:
    """把 item["text_segments"] 精簡成前端要的 [{start,end,dur,text_preview}]。"""
    raw_segs = item.get("text_segments")
    if not isinstance(raw_segs, list) or not raw_segs:
        return []
    out = []
    for sg in raw_segs:
        s = max(0, int(sg.get("start") or 0))
        e = max(s + 1, int(sg.get("end") or (s + 1)))
        txt = str(sg.get("text") or "").replace("\n", " ").strip()
        out.append({
            "start": s,
            "end": e,
            "dur": max(1, e - s),
            "text_preview": txt[:16],
        })
    return out


def build_timeline_payload(
    video_config: dict,
    sel_section: str,
    sel_idx: int,
    sel_text_seg_idx: int = 0,
) -> dict:
    """將 video_config 精簡序列化為水平多軌時間軸元件所需資料（結構照舊版，不改 key）。"""
    def _oped_list(sec: str) -> list:
        out = []
        for i, pg in enumerate(video_config.get(sec) or []):
            raw_txt = str(pg.get("text") or "").replace("\n", " ").strip()
            out.append({
                "label": f"{'片头' if sec == 'intro' else '片尾'} #{i + 1}",
                "sub": "Intro" if sec == "intro" else "Ending",
                "duration": max(1, int(pg.get("duration") or 10)),
                "text_preview": raw_txt[:22],
                "text_segments": serialize_text_segments(pg),
                "no_sound": bool(pg.get("no_sound")),
                "no_overlay": bool(pg.get("no_overlay")),
            })
        return out

    main_list = []
    for i, mc in enumerate(video_config.get("main") or []):
        diff = REVERSE_LEVEL_LABELS.get(mc.get("level_index"), "MASTER")
        raw_txt = str(mc.get("text") or "").replace("\n", " ").strip()
        img_path = resolve_data_path(str(mc.get("main_image") or ""))
        vid_path = resolve_data_path(str(mc.get("video") or ""))
        main_list.append({
            "label": str(mc.get("song_name") or mc.get("clip_id") or f"Clip {i + 1}"),
            "sub": f"{i + 1:02d}·{'过渡' if mc.get('is_transition') else (mc.get('clip_id') or '')}",
            "diff": diff,
            "is_transition": bool(mc.get("is_transition")),
            "duration": max(1, int(mc.get("duration") or 10)),
            "start": int(mc.get("start") or 0),
            "end": int(mc.get("end") or 10),
            "text_preview": raw_txt[:22],
            "text_segments": serialize_text_segments(mc),
            "has_image": bool(img_path and is_artifact_valid(img_path)),
            "has_video": bool(vid_path and is_artifact_valid(vid_path)),
            "no_sound": bool(mc.get("no_sound")),
        })

    return {
        "intro": _oped_list("intro"),
        "main": main_list,
        "ending": _oped_list("ending"),
        "sel_section": sel_section,
        "sel_idx": int(sel_idx),
        "sel_text_seg_idx": int(sel_text_seg_idx),
        "ts": time.time(),
    }
