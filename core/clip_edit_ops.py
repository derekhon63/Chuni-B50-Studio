"""剪輯清單的存檔層入口：按穩定 `clip_id` 列片段、換順序、改起止秒、換影片來源。

為什麼要有這一層：`timeline_ops` 的 ID 版函式只動記憶體裡的 `video_config`；UI／CLI 需要
「讀檔 → 改 → 原子寫回」的單一入口，否則每個回呼都要自己拼 load/save（兩個入口同時寫
同一個檔就等著壞）。所有函式回傳的是給畫面用的純 dict，不含 UI 物件。

區段代號沿用存檔格式：`main`／`intro`／`ending`。
"""
from __future__ import annotations

from core import timeline_ops, video_source_ops
from core.contracts import CoreError
from core.schema import SECTIONS


def _config_file(save_paths) -> str:
    path = str((save_paths or {}).get("video_config") or "")
    if not path:
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 video_configs.json）")
    return path


def _section(section) -> str:
    name = str(section or "").strip() or "main"
    if name not in SECTIONS:
        raise CoreError("section_invalid",
                        f"軌道只接受 {'／'.join(SECTIONS)}（收到 {section!r}）")
    return name


def _load(save_paths) -> dict:
    return dict(timeline_ops.load_video_config(_config_file(save_paths)))


def _save(save_paths, config: dict) -> None:
    timeline_ops.save_video_config(_config_file(save_paths), config)


def _clip_key(item: dict) -> str:
    """一段的穩定識別碼：main 用 `clip_id`，intro／ending 只有 `id`（見 schema.OpEdClip）。"""
    return str((item or {}).get("clip_id") or (item or {}).get("id") or "")


def _name_of(item: dict, index: int) -> str:
    for key in ("song_name", "text", "clip_id", "id"):
        value = str((item or {}).get(key) or "").strip()
        if value:
            return value[:24]
    return f"片段 {index + 1}"


def list_clips(save_paths, section="main") -> list[dict]:
    """列出一條軌道的片段（依目前順序），給清單式編輯器畫表用。"""
    name = _section(section)
    config = _load(save_paths)
    clips = []
    for index, item in enumerate(config.get(name) or []):
        item = item if isinstance(item, dict) else {}
        clips.append({
            "index": index,
            "clip_id": _clip_key(item),
            "name": _name_of(item, index),
            "start": item.get("start"),
            "end": item.get("end"),
            "duration": item.get("duration"),
            "video": str(item.get("video") or ""),
            "is_transition": bool(item.get("is_transition")),
        })
    return clips


def move_clip(save_paths, section, clip_id, delta) -> dict:
    """依 clip_id 上下移動一段並寫回；回 `{"clip_id","index"}`。"""
    name = _section(section)
    config = _load(save_paths)
    index = timeline_ops.move_clip_by_id(config, name, clip_id, delta)
    _save(save_paths, config)
    return {"clip_id": str(clip_id or ""), "index": index}


def set_range(save_paths, section, clip_id, *, start=None, end=None,
              duration=None) -> dict:
    """依 clip_id 改入出點／時長並寫回；回改後的 `{"clip_id","start","end","duration"}`。"""
    name = _section(section)
    config = _load(save_paths)
    item = timeline_ops.set_clip_range_by_id(
        config, name, clip_id, start=start, end=end, duration=duration)
    _save(save_paths, config)
    return {"clip_id": _clip_key(item) or str(clip_id or ""),
            "start": item.get("start"), "end": item.get("end"),
            "duration": item.get("duration")}


def set_video_file(save_paths, section, clip_id, path) -> dict:
    """把某段換成本機檔案並寫回；回 `{"clip_id","video"}`（絕對路徑）。"""
    name = _section(section)
    config = _load(save_paths)
    item = timeline_ops.set_clip_video(config, name, clip_id, path)
    _save(save_paths, config)
    return {"clip_id": str(item.get("clip_id") or clip_id),
            "video": str(item.get("video") or "")}


def set_video_url(save_paths, section, clip_id, url) -> dict:
    """下載一條 YouTube／Bilibili 連結並把某段換成它；回 `{"clip_id","video",...}`。

    先確認 clip 真的存在才下載（不然白等幾分鐘才發現 clip_id 打錯）。
    """
    name = _section(section)
    config = _load(save_paths)
    timeline_ops.get_clip_by_id(config, name, clip_id)
    downloaded = video_source_ops.download_url(url)
    item = timeline_ops.set_clip_video(config, name, clip_id, downloaded["path"])
    _save(save_paths, config)
    return {"clip_id": str(item.get("clip_id") or clip_id),
            "video": str(item.get("video") or ""),
            "platform": downloaded.get("platform"),
            "video_id": downloaded.get("video_id"),
            "url": downloaded.get("url")}


__all__ = ["list_clips", "move_clip", "set_range", "set_video_file", "set_video_url"]
