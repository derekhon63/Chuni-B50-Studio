"""core 與 cli / app_ui 之間的固定契約。

為什麼要有這一個檔：舊版把「未就緒」與「真錯誤」混在 streamlit 的 st.stop() / st.error()
裡，UI 依賴一拔掉就分不清。這裡定死兩種回報：

- `NotReady(reason)`：正常狀態，只是前置資料還沒到（沒有存檔、還沒建曲目、圖還沒生成）。
  呼叫方要顯示提示／引導，不是紅色錯誤。它**既能回傳也能丟**（是 Exception 子類），
  所以純函式可以 `return NotReady(...)`，深層函式可以 `raise NotReady(...)`，cli 兩者都接。
- `CoreError`：真錯誤（IO、解析、外部 API）。訊息是能直接顯示給使用者的人話。
"""
from __future__ import annotations

from typing import Callable

# 進度回報：cli 用它印日誌；UI 不靠它（進度一律看 save_manifest.json 的 run 欄位）。
ProgressFn = Callable[[int, int, str], None]


class NotReady(Exception):
    """前置資料不足，但不是錯誤。呼叫方應顯示提示，不應顯示失敗。"""

    def __init__(self, reason: str, hint: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.hint = hint

    def __bool__(self) -> bool:
        return False

    def __str__(self) -> str:
        return self.reason


class CoreError(Exception):
    """真錯誤。message 是人話，可以直接顯示。"""

    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def __str__(self) -> str:  # pragma: no cover - 只是給日誌用
        return self.message
