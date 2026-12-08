"""「設定」頁（備援入口／深連結）。

正式入口是側欄最左下的「⚙ 設定」按鈕開的**彈窗**（st_pages/_settings_panel.py）。
這個頁面保留給直接開 `/homepage`、或舊連結。

面板本體放在頁面腳本層並用 load_fresh 每次重新執行：改完存檔、刷新頁面就生效，
不用重啟程式（Streamlit 的模組快取不會卡住它）。
"""
from utils.hotload import load_fresh

load_fresh("st_pages/_settings_panel.py").render_settings_panel()
