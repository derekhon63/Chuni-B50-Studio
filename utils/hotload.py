"""讓「頁面腳本層」的模組改完即生效（不用重啟程式）。

背景：Streamlit 只會熱載入頁面腳本；被 import 過的 utils 模組會留在 Python 的模組快取裡，
改了檔案也要重啟才生效（2026-12-08 就因此讓使用者看到舊的設定頁）。

做法：需要熱改的 UI 模組放在 st_pages/ 底下，每次 rerun 用 importlib 重新執行一次原始碼，
模組不以 import 方式進快取，所以檔案一存、頁面一刷新就是新的。
純函式庫（路徑、資料處理等）仍然正常 import，不受影響。
"""
from __future__ import annotations

import itertools
import os
import types
from pathlib import Path

_counter = itertools.count(1)


def load_fresh(rel_path: str, root: str | None = None):
    """重新執行一份 .py 並回傳模組物件。rel_path 相對 app 根目錄（或給絕對路徑）。

    直接 compile 原始碼再 exec，不走 importlib 的載入器：載入器會用 __pycache__ 的 .pyc，
    而 .pyc 的失效判斷是「mtime ＋ 檔案大小」——同一秒內改成長度相同的內容會拿到舊 bytecode
    （熱載入測試就踩過）。這裡每次從磁碟讀原文，沒有快取問題。
    """
    base = root or os.getcwd()
    path = rel_path if os.path.isabs(rel_path) else os.path.join(base, rel_path)
    if not os.path.exists(path):
        raise FileNotFoundError(f"找不到熱載入模組：{path}")
    source = Path(path).read_text(encoding="utf-8")
    code = compile(source, path, "exec")
    # 每次給唯一模組名：避免與舊版本互相覆蓋，也不進入 sys.modules 讓下一次拿到舊碼
    module_name = f"_hot_{os.path.splitext(os.path.basename(path))[0]}_{next(_counter)}"
    module = types.ModuleType(module_name)
    module.__file__ = path
    module.__dict__["__name__"] = module_name
    exec(code, module.__dict__)  # noqa: S102 - 只執行本專案自己的檔案
    return module
