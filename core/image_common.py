"""圖像小工具的唯一實作（2026-12-09 合併散在四個模組的重複函式）。

合併清單：`_save_png_atomic`（image_utils／text_render）、`_file_stamp`（image_utils／
render_cpu）、`board_has_transparency`（preview／render_cpu）、`rgb_to_hex`（preview）。

注意：兩個 file_stamp 的**輸出格式刻意不同**——圖像快取用 `mtime_ns:size`（奈秒），
渲染 manifest 用 `int(mtime):size`（整數秒）。合併成同一個格式會讓既有快取與
render_manifest 全部失效、逼使用者重畫重渲，所以這裡保留兩個語義明確的函式，
只共用同一份實作結構。呼叫端一律用別名接回原本的私有名，行為不變。
"""
from __future__ import annotations

import os
import tempfile
from typing import Optional

from PIL import Image

from core.paths import resolve_data_path


def save_png_atomic(image: Image.Image, output_path: str) -> None:
    """先寫同目錄臨時檔再 os.replace：中斷時保留上一張完整圖，不留半張 PNG。"""
    output_dir = os.path.dirname(output_path) or "."
    os.makedirs(output_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".png", dir=output_dir)
    os.close(fd)
    try:
        image.save(tmp_path, "PNG")
        os.replace(tmp_path, output_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def file_stamp_ns(path: str) -> str:
    """圖像快取用的版本戳：`mtime_ns:size`；讀不到回 "missing"。"""
    if not path:
        return "none"
    try:
        stat = os.stat(path)
        return f"{stat.st_mtime_ns}:{stat.st_size}"
    except OSError:
        return "missing"


def file_stamp_unix(path: Optional[str]) -> str:
    """渲染 manifest 用的版本戳：`int(mtime):size`（整數秒，格式不能改）；空路徑回 "none"。"""
    if not path:
        return "none"
    try:
        stat = os.stat(path)
        return f"{int(stat.st_mtime)}:{stat.st_size}"
    except OSError:
        return "missing"


def board_has_transparency(path: Optional[str], *, resolve_data: bool = False) -> bool:
    """成績板是否帶透明洞（mmj 這類平面模板有，default/init 沒有）。

    有洞的模板要倒過來合成：影片先鋪、卡片再壓上去，否則卡片上的裝飾會被影片蓋掉。
    `resolve_data=True` 時先把存檔內的相對路徑錨到 DATA_ROOT（預覽那邊的用法）。
    """
    if not path:
        return False
    resolved = resolve_data_path(path) if resolve_data else path
    if not os.path.exists(resolved):
        return False
    try:
        with Image.open(resolved) as im:
            if im.mode not in ("RGBA", "LA"):
                return False
            alpha = im.getchannel("A")
            hist = alpha.histogram()
            total = im.width * im.height
            return (sum(hist[:20]) / total) > 0.2
    except Exception:  # noqa: BLE001 - 讀不動就當沒有透明洞（與舊版一致）
        return False


def rgb_to_hex(rgb) -> str:
    """[r, g, b] → #rrggbb；壞輸入回白色（舊版行為）。"""
    if not isinstance(rgb, (list, tuple)) or len(rgb) < 3:
        return "#FFFFFF"
    return "#{:02x}{:02x}{:02x}".format(*[max(0, min(255, int(c))) for c in rgb[:3]])


__all__ = [
    "save_png_atomic",
    "file_stamp_ns",
    "file_stamp_unix",
    "board_has_transparency",
    "rgb_to_hex",
]
