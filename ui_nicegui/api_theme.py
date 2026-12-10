"""樣式預覽的 FastAPI 路由（不 import nicegui）。

`GET /api/theme/preview?t=<cache-bust>` → `image/png`：用存檔第一筆成績真的畫一張成績板，
給 ② 準備／⑤ 設定共用的「進階樣式編輯器」即時看改動結果（`ui.image` 直接吃這個 URL）。

切分邊界（同 `api_preview.py`）：
1. 本檔不 import nicegui；`tests/test_theme_api.py` 之類可用 TestClient 直接驗，不必起 UI。
2. 本檔**不做任何檔案 I/O**：狀態、繪圖、錯誤一律經 `core.style_ops`；
   連「有沒有存檔」都只問 `session.paths()`（duck typing，不碰路徑）。
3. 錯誤一律回人話 JSON：`error` 是機器碼（`no_save`／`not_ready`／core 的 code），
   `message` 是給人看的句子。缺檔、缺成績、畫失敗都不准變成裸 500 堆棧。
4. 成功一律 `Cache-Control: no-store`：樣式剛改完就該看到新圖，中間任何一層都不該快取。

`session` 是 `ui_nicegui.session.WorkbenchSession` 的實例；本模組只讀它的 `paths()`。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response

from core import style_ops
from core.contracts import CoreError, NotReady

# CoreError.code → HTTP 狀態。沒列到的視為真錯誤（500，但仍帶人話訊息）。
_CORE_STATUS = {
    "save_paths_invalid": 409,
    "customization_missing": 404,
    "customization_unreadable": 500,
    "customization_invalid": 500,
    "preview_failed": 500,
}
# 幾個碼換成人話（其餘用 core 自己的 message：它本來就是給人看的）。
_HUMAN = {
    "save_paths_invalid": "這份存檔的路徑不完整，無法產生樣式預覽。",
    "customization_missing": "這份存檔還沒有樣式檔：請先在 ② 準備頁「套用模板」。",
    "customization_unreadable": "樣式檔讀不到（可能損壞或權限不足）。",
    "customization_invalid": "樣式檔內容不合法（不是可解析的 JSON 物件）。",
    "preview_failed": "成績板預覽畫不出來：請確認成績資料與模板是否完整。",
}


def _json_error(status_code: int, error: str, message: str) -> JSONResponse:
    """人話錯誤 JSON（`ok=False`）；前端可直接顯示 `message`、用 `error` 分支。"""
    return JSONResponse(
        status_code=status_code,
        content={"ok": False, "error": str(error), "message": str(message)},
        headers={"Cache-Control": "no-store"},
    )


def _session_save_paths(session) -> Optional[dict]:
    """從 session 取存檔 paths；沒有 session／沒載入存檔／取不到都回 None。

    刻意 duck typing（同 `api_preview._session_save_paths`）：`paths()` 還沒接好、
    回非 dict、或直接拋例外，都算「沒有存檔」，由呼叫端轉 409，不讓路由炸掉。
    """
    getter = getattr(session, "paths", None)
    if not callable(getter):
        return None
    try:
        save_paths = getter()
    except Exception:  # noqa: BLE001 - 沒存檔是正常狀態，不是伺服器錯誤
        return None
    return save_paths if isinstance(save_paths, dict) else None


def build_theme_router(session) -> APIRouter:
    """建立 `/api/theme/*` 路由（目前只有預覽圖）。"""
    router = APIRouter()

    @router.get("/api/theme/preview", include_in_schema=False)
    def theme_preview() -> Response:
        save_paths = _session_save_paths(session)
        if save_paths is None:
            return _json_error(
                409, "no_save", "目前沒有載入存檔：請先到「① 存檔」選一份存檔。"
            )
        try:
            png = style_ops.render_style_preview_png(dict(save_paths))
        except NotReady as exc:
            hint = f"（{exc.hint}）" if exc.hint else ""
            return _json_error(409, "not_ready", f"{exc.reason}{hint}")
        except CoreError as exc:
            status_code = _CORE_STATUS.get(exc.code, 500)
            return _json_error(status_code, exc.code, _HUMAN.get(exc.code, exc.message))
        except Exception as exc:  # noqa: BLE001 - 渲染例外收成同一個錯誤碼，不裸 500
            return _json_error(500, "preview_failed", f"成績板預覽生成失敗：{exc}")

        return Response(
            content=png,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    return router


def register_theme_routes(app, session) -> None:
    """薄包裝：把 `/api/theme/*` 掛到入口的 FastAPI 應用（照 `app.py` 的 include_router 慣例）。"""
    app.include_router(build_theme_router(session))


__all__ = ["build_theme_router", "register_theme_routes"]
