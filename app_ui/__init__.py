"""app_ui：NiceGUI 介面層（只可以由入口組裝，core／cli 不 import 它）。

這一層可以直接 import nicegui；但 `app_ui/media_route.py` 是例外——它是純
FastAPI 路由，刻意不 import nicegui，測試用 TestClient 就能驗，不必啟動 UI。
"""
