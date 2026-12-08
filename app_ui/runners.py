"""JobRunner：UI 只認這個介面，不直接呼叫長任務。

交接檔 D2：
- `InlineRunner`：同進程直接呼叫 core，開發與快速操作用。
- `SubprocessRunner`：用 `CREATE_NO_WINDOW` 起 cli.py，關掉 UI 也照跑（P2 才接）。
哪一個當預設是設定，不是架構；之後要換不用重寫頁面。

進度一律由被呼叫的 core 函式寫進 save_manifest.json 的 run 欄位，UI 用 ui.timer 重讀檔案；
這裡不另外做記憶體進度、也不捕子進程 stdout（Windows 上容易卡死管線）。
"""
from __future__ import annotations

import subprocess
import sys
from typing import Any, Callable

from core.contracts import CoreError


class JobRunner:
    """長任務介面。`fn` 必須是可在 core 內獨立跑完的函式（cli 也用它）。"""

    def run(self, kind: str, fn: Callable[..., Any], *args, **kwargs) -> Any:
        raise NotImplementedError


class InlineRunner(JobRunner):
    """同進程直接執行。例外照原樣往上丟，讓頁面決定顯示方式。"""

    def run(self, kind: str, fn: Callable[..., Any], *args, **kwargs) -> Any:
        return fn(*args, **kwargs)


class SubprocessRunner(JobRunner):
    """子進程執行 cli.py。P2 實作；現在明確拒絕，不要靜默退回同進程。"""

    def __init__(self, cli_path: str, python_executable: str | None = None) -> None:
        self.cli_path = cli_path
        self.python_executable = python_executable or sys.executable

    def run(self, kind: str, fn: Callable[..., Any], *args, **kwargs) -> Any:
        raise CoreError(
            "subprocess_runner_todo",
            "SubprocessRunner 還沒實作（P2）；目前請用 InlineRunner。",
        )
