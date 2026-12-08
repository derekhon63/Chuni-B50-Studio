"""FFmpeg 可執行檔解析：core 內唯一的 ffmpeg 定位入口。

由舊 `utils/Quadrants/RenderIO.py` 抽出 `get_ffmpeg_binary`（2026-12-08）。與舊版的差別
只有「應用根目錄怎麼來」：舊版靠 `__file__` 往上三層推（它當時在 utils/Quadrants/ 底下），
這裡改用 `core.paths.APP_ROOT`，不再把目錄層數寫死在程式裡。

解析順序與行為維持原樣：cwd → 應用根目錄 → PATH，三檔都不中就丟 FileNotFoundError。
cwd 那一檔是刻意保留的（有人把 ffmpeg 放在執行目錄），不是漏改。

不 import streamlit / nicegui / utils（tests/test_no_ui_imports.py 會擋）。
"""
from __future__ import annotations

import os
import shutil

from core.paths import APP_ROOT


def get_ffmpeg_binary(tool_name: str = 'ffmpeg') -> str:
    """解析 FFmpeg 工具路徑：運行目錄 → 應用根目錄 → PATH。

    只信 os.getcwd() 不夠：隨包的 ffmpeg.exe 放在應用根，而 cwd 取決於用戶怎麼啟動
    （快捷方式"起始於"填錯、從別的目錄啟動都不一樣）。PATH 上沒有 ffmpeg 的機器
    於是會在這一步默默拿不到工具。以前 B 站下載合併還會把 cwd 切到 videos/downloads
    （現已取消，見 video_crawler.bilibili_download），那時連頁面其它環節的解析都不一致。
    """
    executable = f"{tool_name}.exe" if os.name == 'nt' else tool_name
    for candidate in (os.path.join(os.getcwd(), executable), os.path.join(APP_ROOT, executable)):
        if os.path.exists(candidate):
            return candidate

    resolved = shutil.which(tool_name)
    if resolved:
        return resolved

    raise FileNotFoundError(f"未找到 {executable}")
