"""播放器 payload 與監視器預覽的 FastAPI 路由（不 import nicegui）。

（自舊包 app_ui 過渡複製：純 HTTP 轉接、零業務邏輯；app_ui 驗收後刪除，屆時此份為唯一份。）


舊版這兩個端點活在 Streamlit 頁面與 `NlePlayerComponent` / `ProgramMonitorComponent`
兩個元件裡：頁面讀 `video_configs.json`、算好 payload／JPEG 再交給元件。v2 改成同一
FastAPI 應用的兩條 GET 路由，前端（NiceGUI 或原生 JS）直接吃：

- `GET /api/preview/frame?section=&index=&at=&max_w=` → `image/jpeg` 單幀合成
  （呼叫 `core.preview.compose_program_frame`，與 Step 5/6 出片同一套圖層座標）。
- `GET /api/player/payload?section=&index=` → 播放器 JSON payload
  （呼叫 `core.nle_payload.build_player_payload`，回傳 key 與舊版一致）。

切分邊界（硬規則）：
1. 這個檔不准 import nicegui：只 import fastapi／starlette／core，
   `tests/test_preview_api.py` 用 TestClient 就能驗，不必啟動 UI。
2. 媒體 URL 不寫死在 core：payload 需要的 `media_url(abs_path) -> str` 由入口注入
   （同 `app_ui/media_route.py` 的 `/media?t=&p=`），core 只交絕對檔案路徑。
3. 錯誤一律回人話 JSON、不用例外炸成 500：沒載入存檔／沒有剪輯配置／索引超界回
   404（請求本身不合法回 400），只有真正的合成錯誤才 500（也帶訊息，不是裸 traceback）。

`session` 是 `ui_nicegui.session.WorkbenchSession` 的實例。這個模組不 import 它（edit_api 由
入口組裝，且可能比本模組晚落地），只用 duck typing 讀 `session.paths()` 與
`session.section` / `session.idx` 當查詢參數省略時的預設值。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, Response

from core import nle_payload, paths, preview

_SECTIONS = ("intro", "main", "ending")
_DEFAULT_MAX_W = 960
# 預覽圖寬度限制：太小看不出圖層、太大只是白燒 CPU（出片解析度是 1920）。
_MIN_MAX_W = 160
_MAX_MAX_W = 1920


def _json_error(status_code: int, message: str, **extra) -> JSONResponse:
    """人話錯誤 JSON（前端可直接顯示 `error`）；不要讓缺檔變成裸 500。"""
    content = {"ok": False, "error": message}
    content.update(extra)
    return JSONResponse(status_code=status_code, content=content)


def _session_save_paths(session) -> Optional[dict]:
    """從 session 取存檔 paths dict；沒有 session／沒載入存檔／取不到都回 None。

    刻意 duck typing：`session.paths()` 可能是 method，也可能還沒接好；
    回 None 或拋例外都算「沒有存檔」，由呼叫端轉 404，而不是讓路由炸掉。
    """
    getter = getattr(session, "paths", None)
    if not callable(getter):
        return None
    try:
        save_paths = getter()
    except Exception:  # noqa: BLE001 - 沒存檔是正常狀態，不是伺服器錯誤
        return None
    return save_paths if isinstance(save_paths, dict) else None


def _save_file(save_paths: dict, key: str) -> str:
    """存檔內檔案路徑：可能是絕對路徑（測試注入）或 `b30_datas/...` 相對路徑。

    存檔裡的相對路徑是錨在 `core.paths.DATA_ROOT`，不能靠 cwd（FastAPI 進程的 cwd
    不保證是資料根），所以一律先 resolve。
    """
    return paths.resolve_data_path(str(save_paths.get(key) or ""))


def _load_video_config(save_paths: dict) -> Optional[dict]:
    """讀 `video_configs.json`；缺檔／壞檔／不是映射都回 None（呼叫端轉 404）。"""
    config_path = _save_file(save_paths, "video_config")
    if not paths.is_artifact_valid(config_path):
        return None
    try:
        config = paths.load_config(config_path)
    except (OSError, ValueError):
        return None
    return config if isinstance(config, dict) else None


def _resolve_section(raw: Optional[str], session) -> Optional[str]:
    """查詢參數優先，省略時用 session 目前選中的段落；認不出回 None（400）。"""
    value = raw if raw not in (None, "") else getattr(session, "section", None)
    value = str(value or "main").strip()
    return value if value in _SECTIONS else None


def _resolve_index(raw: Optional[int], session) -> int:
    """查詢參數優先，省略時用 session 目前選中的索引；壞值退回 0。"""
    value = raw if raw is not None else getattr(session, "idx", None)
    try:
        return int(value) if value is not None else 0
    except (TypeError, ValueError):
        return 0


def _resolve_items(config: dict, section: str) -> list:
    """該段落的片段清單；缺段或型別不對一律當空清單（後續回 404）。"""
    items = config.get(section) or []
    return items if isinstance(items, list) else []


def _resolve_max_w(raw: Optional[int]) -> int:
    """預覽圖最大寬度：預設 960，超出範圍夾住（不因輔助參數壞掉就 500）。"""
    try:
        width = int(raw) if raw is not None else _DEFAULT_MAX_W
    except (TypeError, ValueError):
        width = _DEFAULT_MAX_W
    return max(_MIN_MAX_W, min(_MAX_MAX_W, width))


def _resolve_preview_sec(raw: Optional[float]) -> Optional[int]:
    """`at`（秒，可小數）→ 整數秒；沒給就 None（由 compose 依 item.start 決定）。"""
    if raw is None:
        return None
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return None


def _prepare(session, section: Optional[str], index: Optional[int]):
    """兩個端點共用的前置檢查：回 (save_paths, config, section, index, items, 錯誤回應)。

    有錯時最後一項是 JSONResponse，呼叫端直接回傳；沒錯時為 None。
    """
    save_paths = _session_save_paths(session)
    if save_paths is None:
        return None, None, None, None, None, _json_error(
            404, "目前沒有載入存檔：請先到「存檔」頁選一份存檔。"
        )
    config = _load_video_config(save_paths)
    if config is None:
        return None, None, None, None, None, _json_error(
            404, "這份存檔還沒有可用的剪輯配置（video_configs.json）。"
        )
    resolved_section = _resolve_section(section, session)
    if resolved_section is None:
        return None, None, None, None, None, _json_error(
            400, f"未知的段落 {section!r}：只接受 intro／main／ending。"
        )
    items = _resolve_items(config, resolved_section)
    resolved_index = _resolve_index(index, session)
    if resolved_index < 0 or resolved_index >= len(items):
        return None, None, None, None, None, _json_error(
            404,
            f"{resolved_section} 段沒有第 {resolved_index} 個片段"
            f"（共 {len(items)} 個片段）。",
            section=resolved_section,
            index=resolved_index,
            count=len(items),
        )
    return save_paths, config, resolved_section, resolved_index, items, None


def build_preview_router(
    session,
    media_url,
    *,
    cache_dir: Optional[str] = None,
) -> APIRouter:
    """建立 `/api/preview/*` 與 `/api/player/*` 路由。

    `media_url(abs_path) -> str` 由入口注入（NiceGUI 入口會傳 `core.media` 的
    token 化 `/media` URL 產生器；測試傳假函式即可）。`cache_dir` 是生成物目錄的
    注入點，省略時用 `core.media.media_cache_dir()`；測試傳 tempfile 以免污染工作區。
    """
    router = APIRouter()

    @router.get("/api/preview/frame", include_in_schema=False)
    def preview_frame(
        section: Optional[str] = Query(default=None),
        index: Optional[int] = Query(default=None),
        at: Optional[float] = Query(default=None),
        max_w: Optional[int] = Query(default=None),
    ) -> Response:
        save_paths, _config, resolved_section, resolved_index, items, error = _prepare(
            session, section, index
        )
        if error is not None:
            return error
        item = items[resolved_index]
        if not isinstance(item, dict):
            return _json_error(404, f"{resolved_section} 段的片段資料不是物件，無法合成預覽。")

        style_cfg = preview.load_style_config(str(save_paths.get("custom_style") or ""))
        try:
            jpeg, _width, _height = preview.compose_program_frame(
                item,
                resolved_section,
                style_cfg,
                str(item.get("text") or ""),
                preview_sec=_resolve_preview_sec(at),
                max_w=_resolve_max_w(max_w),
            )
        except Exception as exc:  # noqa: BLE001 - 合成失敗要帶訊息回去，不是裸 500
            return _json_error(500, f"預覽合成失敗：{exc}")

        return Response(
            content=jpeg,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/api/player/payload", include_in_schema=False)
    def player_payload(
        section: Optional[str] = Query(default=None),
        index: Optional[int] = Query(default=None),
    ) -> Response:
        save_paths, config, resolved_section, resolved_index, _items, error = _prepare(
            session, section, index
        )
        if error is not None:
            return error

        style_cfg = preview.load_style_config(str(save_paths.get("custom_style") or ""))
        try:
            payload = nle_payload.build_player_payload(
                config,
                resolved_section,
                resolved_index,
                style_cfg,
                media_url,
                cache_dir=cache_dir,
            )
        except Exception as exc:  # noqa: BLE001 - 同上：回帶訊息的 500
            return _json_error(500, f"播放器資料建構失敗：{exc}")

        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    return router


__all__ = ["build_preview_router"]
