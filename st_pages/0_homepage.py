"""「設定」頁（備援入口／深連結）。

正式入口是側欄最左下的「⚙ 設定」按鈕開的**彈窗**（utils/SettingsPanel.settings_dialog）。
這個頁面保留給直接開 `/homepage`、或舊連結；內容與彈窗共用同一份 render_settings_panel，
兩邊不會長歪。
"""
from utils.SettingsPanel import render_settings_panel

render_settings_panel()
