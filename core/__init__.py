"""core：純 Python 功能層。

規則（硬性，tests/test_no_ui_imports.py 會擋）：
- 不准 import streamlit、nicegui。
- 不准 import utils（舊模組已從 v2 移除，要對照去凍結舊倉庫）。
- 不准依賴「當前工作目錄」以外的隱式狀態；資料根走 core.paths.DATA_ROOT。
"""
