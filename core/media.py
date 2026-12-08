"""NLE 播放器媒體供應的純邏輯（與 web 框架、UI 無關）。

舊版 `utils/PreviewMedia.py` 在行程內另起一個隨機埠、一次性 token 的 `http.server`
（Streamlit 的 /app/static 有 1GB 上限，掛不進 50 多條影片）。v2 改成同一 FastAPI
應用的 `/media` 路由，這個檔只留「跟 HTTP 無關」的部分，給路由層與測試共用：

- 路徑白名單：URL 解碼 → 正規化 → 只認 DATA_ROOT / APP_ROOT 底下的真檔案；
- Range 語義（206／416／200 整檔）與 1MB 分塊讀檔；
- 生成物快取目錄（`cache/nle_player/`）與 token。

邊界（硬性，tests/test_no_ui_imports.py 擋）：不准 import streamlit、nicegui、utils，
也不准 import fastapi／starlette——core 保持與 web 框架無關。
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import posixpath
import secrets
import time
import urllib.parse
from collections.abc import Iterator, Sequence

from core import paths
from core.contracts import CoreError

# 1MB/次寫入，避免一次把大檔讀進記憶體（沿舊版硬規則）。
CHUNK_SIZE = 1024 * 1024

# 舊版映射照搬；其餘交給 mimetypes，最後退回 octet-stream。
_CONTENT_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


# ---------------------------------------------------------------- 生成物快取


def media_cache_dir() -> str:
    """`APP_ROOT/cache/nle_player`；不存在就建，回絕對路徑。"""
    cache_dir = os.path.join(paths.APP_ROOT, "cache", "nle_player")
    os.makedirs(cache_dir, exist_ok=True)
    return os.path.abspath(cache_dir)


def store_bytes(data: bytes, ext: str, tag: str = "") -> str:
    """把記憶體生成的圖檔寫進快取目錄，回絕對路徑；同內容只寫一次。

    sha1 前 16 位當檔名（內容定址），`tag` 只加前綴方便人眼辨識。空資料或寫入失敗
    回空字串（舊版語義：播放器退回沒有媒體，不炸整頁）。
    """
    if not data:
        return ""
    digest = hashlib.sha1(data).hexdigest()[:16]
    name = f"{tag}_{digest}{ext}" if tag else f"{digest}{ext}"
    try:
        target = os.path.join(media_cache_dir(), name)
        if not os.path.exists(target):
            with open(target, "wb") as handle:
                handle.write(data)
    except OSError:
        return ""
    return target


def prune_cache(max_age_sec: int = 5 * 86400) -> int:
    """清掉 `cache/nle_player/` 底下超過 max_age_sec 沒更新的檔案，回刪除數量。"""
    try:
        cache_dir = media_cache_dir()
        names = os.listdir(cache_dir)
    except OSError:
        return 0
    now = time.time()
    removed = 0
    for name in names:
        target = os.path.join(cache_dir, name)
        try:
            if os.path.isfile(target) and now - os.path.getmtime(target) > max_age_sec:
                os.remove(target)
                removed += 1
        except OSError:
            continue
    return removed


# ---------------------------------------------------------------- 路徑白名單


def _normalize_rel(rel_path: str) -> str:
    """URL 解碼＋正規化成 posix 風格相對路徑；明顯越界／空路徑回空字串。"""
    text = urllib.parse.unquote(str(rel_path or "")).replace("\\", "/")
    if not text or "\x00" in text:
        return ""
    normalized = posixpath.normpath(text)
    if normalized in ("", ".", "..") or normalized.startswith("../") or normalized.startswith("/"):
        return ""
    return normalized


def _is_within(path: str, root: str) -> bool:
    """path 是否真的落在 root 底下（Windows 大小寫不敏感，跨磁碟直接 False）。"""
    try:
        path_norm = os.path.normcase(os.path.abspath(path))
        root_norm = os.path.normcase(os.path.abspath(root))
        common = os.path.commonpath([path_norm, root_norm])
    except (OSError, ValueError):
        return False
    return common == root_norm and path_norm != root_norm


def resolve_media_path(rel_path: str, roots: Sequence[str] | None = None) -> str:
    """把 URL 的 `p` 解析成白名單內的真實檔案絕對路徑；越界或不存在回空字串。

    `roots` 省略時用 `(core.paths.DATA_ROOT, core.paths.APP_ROOT)`；app_ui 路由會把
    它自己的 `data_root` / `app_root` 注入進來（測試用暫存目錄，不動真實資料根）。
    """
    normalized = _normalize_rel(rel_path)
    if not normalized:
        return ""
    candidates = roots if roots is not None else (paths.DATA_ROOT, paths.APP_ROOT)
    for root in candidates:
        if not root:
            continue
        try:
            full = os.path.abspath(os.path.join(os.path.abspath(root), normalized))
        except (OSError, ValueError):
            continue
        if not _is_within(full, root):
            continue
        try:
            if os.path.isfile(full):
                return full
        except (OSError, ValueError):
            continue
    return ""


# ---------------------------------------------------------------- 檔案大小


def file_size(path) -> int | None:
    """檔案大小；不是檔案或讀不到回 None（路由層據此回 404）。

    給 `/media` 路由用：app_ui 只准呼叫 core，不自己在 UI 層 stat 檔案。
    """
    try:
        if not os.path.isfile(path):
            return None
        return os.path.getsize(path)
    except OSError:
        return None


# ---------------------------------------------------------------- 內容型別


def guess_content_type(path: str) -> str:
    """沿用舊版映射；認不出就 mimetypes，再不行 application/octet-stream。"""
    ext = os.path.splitext(path)[1].lower()
    return _CONTENT_TYPES.get(ext) or (mimetypes.guess_type(path)[0] or "application/octet-stream")


# ---------------------------------------------------------------- Range


def parse_range_header(header: str | None, file_size: int) -> tuple[int, int] | None:
    """解析單一 `Range: bytes=a-b`；回 `(start, end)`（含頭尾）或 None。

    語義照舊版：沒 header／不是 `bytes=`／格式壞 → None（路由回 200 整檔）；
    `start >= size` 或 `start > end` → 丟 `CoreError("range_not_satisfiable")`
    （路由轉 416，帶 `bytes */size`）。舊版不支援 suffix range，`bytes=-N` 照舊
    視為從 0 開始；多重 range 只取第一段。
    """
    if not header:
        return None
    value = header.strip()
    if not value.lower().startswith("bytes="):
        return None
    part = value[len("bytes="):].split(",", 1)[0].strip()
    if not part:
        return None
    raw_start, separator, raw_end = part.partition("-")
    if not separator:
        return None
    try:
        start = int(raw_start) if raw_start else 0
        end = int(raw_end) if raw_end else file_size - 1
    except ValueError:
        return None
    if not raw_start:
        start = 0  # 舊版不支援 suffix range（bytes=-N），照舊當「從 0 開始」
    if raw_end:
        end = min(end, file_size - 1)
    if start < 0 or end < 0 or start >= file_size or start > end:
        raise CoreError("range_not_satisfiable", f"無法滿足的 Range：{header}")
    return start, end


def iter_file_chunks(
    path: str,
    start: int,
    length: int,
    chunk_size: int = CHUNK_SIZE,
) -> Iterator[bytes]:
    """從 start 起讀 length 個位元組，每次最多 chunk_size，邊讀邊送。"""
    remaining = max(0, int(length))
    offset = max(0, int(start))
    if remaining <= 0:
        return
    with open(path, "rb") as handle:
        handle.seek(offset)
        while remaining > 0:
            chunk = handle.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


# ---------------------------------------------------------------- token


def new_token() -> str:
    """一次性的媒體 URL token（16 個 hex 字元，同舊版）。"""
    return secrets.token_hex(8)


def token_ok(candidate: str | None, token: str) -> bool:
    """常數時間比對 token；空值或非 ASCII 一律不通過。"""
    if not candidate or not token:
        return False
    try:
        return secrets.compare_digest(str(candidate), str(token))
    except TypeError:
        return False
