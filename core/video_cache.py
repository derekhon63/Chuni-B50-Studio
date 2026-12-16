"""影片下載快取索引：記住「這個檔名當時是從哪個影片、哪個分P 下的」。

從舊 `utils/DataUtils.py` 的「下载缓存索引」區塊搬入
（`_tmp/legacy_src/DataUtils.py` 第 895–1027 行：`VIDEO_CACHE_INDEX_FILE`、
`video_clip_name`、`load_video_cache_index`、`infer_video_source`、
`describe_video_source`、`is_video_cached`、`_video_cache_lock`、`mark_video_cached`）。
只搬索引本身；網路下載（`download_one_video`、`apply_local_handcam_video` 等）留在舊倉庫，P2 再處理。

與舊版的差別只有兩點：
1. `load_config`／`save_config`／`is_artifact_valid` 改走 `core.paths`，難度標籤改走
   `core.variables.REVERSE_LEVEL_LABELS`（不再沿用舊版 PathUtils 的 star import）。
2. 讀寫函式多一個可選的 `index_file`：預設值仍是舊版的 `./cache/video_cache_index.json`，
   但呼叫方可以傳絕對路徑，讓索引位置不隨行程 cwd 漂移（GUI／CLI 共用同一份索引）；
   函式內部不對預設路徑做 `os.getcwd()` 拼接。
"""

import os
import re
import threading
from datetime import datetime

from core.paths import is_artifact_valid, load_config, save_config
from core.variables import REVERSE_LEVEL_LABELS

# 缓存文件名（曲ID-难度.mp4）是 README 与下游剪辑环节的既定约定，不能往文件名里塞分P信息；
# 但改选候选视频或改选分P后，同名文件可能是按旧选择下的素材。索引用 <clip_name> ->
# {video_id, p_index} 记录"这个文件当时下的是什么"，放在 ./cache 下避免污染 downloads 目录。
VIDEO_CACHE_INDEX_FILE = os.path.join("./cache", "video_cache_index.json")


def _cache_index_path(index_file=None):
    """解析索引路徑：顯式傳入的優先（建議傳絕對路徑），否則用模組預設值。

    預設值保留舊版的相對語義；要脫離 cwd 就由呼叫方傳絕對路徑。
    """
    return index_file or VIDEO_CACHE_INDEX_FILE


def video_clip_name(song):
    """下载缓存与下游剪辑共用的素材文件名（不含扩展名）：曲ID-难度"""
    return f"{song['id']}-{REVERSE_LEVEL_LABELS.get(song['level_index'])}"


def load_video_cache_index(index_file=None):
    """读取下载缓存索引；文件缺失或损坏都当作空索引（最多多重下一次，不挡流程）"""
    path = _cache_index_path(index_file)
    if not os.path.exists(path):
        return {}
    try:
        return load_config(path)
    except (OSError, ValueError):
        return {}


def infer_video_source(video_info):
    """推断视频来源类型及可读标签: (source_type, source_label)"""
    if not isinstance(video_info, dict) or not video_info:
        return ("none", "未指定")
    src = str(video_info.get("source") or "").strip().lower()
    if src == "local":
        return ("local", "本地手元影片")
    if src in ("youtube", "yt-dlp"):
        return ("youtube", "YouTube")
    if src == "bilibili":
        return ("bilibili", "Bilibili")

    vid = str(video_info.get("id") or "").strip()
    url = str(video_info.get("url") or "").lower()
    if vid.startswith("local:"):
        return ("local", "本地手元影片")
    if "bilibili.com" in url or "b23.tv" in url or re.match(r"^BV[0-9A-Za-z]{10}$", vid):
        return ("bilibili", "Bilibili")
    if "youtube.com" in url or "youtu.be" in url or vid:
        return ("youtube", "YouTube")
    return ("none", "未指定")


def describe_video_source(song, video_download_path, cache_index=None, index_file=None):
    """汇总曲目当前视频下载源及本地缓存状态，供界面和日志展示。"""
    clip_name = video_clip_name(song)
    clip_file = f"{clip_name}.mp4"
    video_path = os.path.join(video_download_path, clip_file)
    video_info = song.get("video_info_match") or {}
    source_type, source_label = infer_video_source(video_info)
    source_id = str(video_info.get("id") or "")
    title = str(video_info.get("title") or "")

    if cache_index is None:
        cache_index = load_video_cache_index(index_file)
    record = cache_index.get(clip_name) if isinstance(cache_index, dict) else None
    cached_video_id = record.get("video_id") if isinstance(record, dict) else None

    if not video_info:
        if is_artifact_valid(video_path):
            cache_status = "cached_other"
            cache_status_label = "✅ 已有本地缓存（其他来源／先前下载）"
        else:
            cache_status = "none"
            cache_status_label = "❌ 未指定来源"
    elif source_type == "local":
        if is_artifact_valid(video_path):
            cache_status = "local_ok"
            cache_status_label = "✅ 本地手元已就绪"
        else:
            cache_status = "local_missing"
            cache_status_label = "❌ 本地手元文件缺失"
    else:
        if is_video_cached(song, video_download_path, cache_index):
            cache_status = "cached"
            cache_status_label = "✅ 已缓存（与当前来源一致）"
        elif is_artifact_valid(video_path):
            cache_status = "stale"
            cache_status_label = "⚠️ 本地已有旧缓存，下载时将替换为当前来源"
        else:
            cache_status = "missing"
            cache_status_label = "⏳ 尚未下载"

    return {
        "clip_name": clip_name,
        "clip_file": clip_file,
        "source_type": source_type,
        "source_label": source_label,
        "source_id": source_id,
        "title": title,
        "cache_status": cache_status,
        "cache_status_label": cache_status_label,
        "cached_video_id": cached_video_id,
    }


def is_video_cached(song, video_download_path, cache_index=None, index_file=None):
    """缓存命中 = 视频文件存在，且索引记录与当前选定的视频/分P一致

    索引没有记录的旧缓存：未指定分P（p_index=0）时按旧行为信任文件，避免老用户全部重下；
    指定了分P却查不到记录时宁可重下，防止把别的分P当成已缓存。
    """
    clip_name = video_clip_name(song)
    video_path = os.path.join(video_download_path, f"{clip_name}.mp4")
    if not is_artifact_valid(video_path):
        return False
    video_info = song.get('video_info_match') or {}
    if video_info.get('source') == 'local':
        return True
    p_index = video_info.get('p_index') or 0
    if cache_index is None:
        cache_index = load_video_cache_index(index_file)
    record = cache_index.get(clip_name)
    if record is None:
        return p_index == 0
    return record.get('video_id') == video_info.get('id') and (record.get('p_index') or 0) == p_index


_video_cache_lock = threading.Lock()


def mark_video_cached(song, cache_index=None, index_file=None):
    """下载成功后记录缓存来源（视频 ID + 分P），供 is_video_cached 校验是否过期

    传入 cache_index 时直接更新调用方持有的字典（批量循环里避免反复读盘），否则自行加载。
    index_file 供顯式指定索引位置（建議絕對路徑）；不傳時沿用模組預設的相對路徑。
    """
    path = _cache_index_path(index_file)
    video_info = song.get('video_info_match') or {}
    with _video_cache_lock:
        if cache_index is None:
            cache_index = load_video_cache_index(index_file)
        cache_index[video_clip_name(song)] = {
            'video_id': video_info.get('id'),
            'p_index': video_info.get('p_index') or 0,
            'cached_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        }
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        save_config(path, cache_index)
        return cache_index
