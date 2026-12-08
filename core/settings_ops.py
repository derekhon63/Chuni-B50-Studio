"""⑤ 設定：抓取設定、下載器狀態、模板、版本選擇、逐首影片來源、卡片重生成。

## 來源（凍結倉庫 `D:\\chu-gen\\st_pages\\`，只讀）

| 舊頁 | 搬進來的是 | 刻意留在 UI 的 |
|---|---|---|
| `_settings_panel.py` | 只有「設定值本身」的讀／寫與各分組要看的狀態（`read_settings`／`apply_settings`／`downloader_state`／`list_themes`／`version_state`） | 左側導覽、內嵌工具、曲庫更新按鈕、關於頁、兩框版面：P5 由 app_ui 重寫 |
| `Generate_Pic_Resources.py` | `regen_resources`（成績板底圖生成；舊頁核心是 `run_card_jobs`） | 資料表檢視、版本選擇控件、進度條與失敗紅字：P5 由 app_ui 重寫 |
| `3_Confirm_Videos.py` | `list_videos`／`set_video_source`（逐首配源的讀／改寫） | 快速跳轉下拉、候選電台、手動搜尋表單、分P 對話框、批次搜尋／下載迴圈、遷移／匯出按鈕：P5 由 app_ui 重寫 |
| `Custom_Video_Style.py` | `apply_theme`（複製模板 → 存檔 `customization.json`，可選重畫） | 座標／顏色／字級編輯、背景素材上傳、即時預覽、session 模式鏡像：P5 由 app_ui 重寫 |

## 邊界（硬規則）

- 不 import `streamlit`／`nicegui`／`utils`；不依賴 cwd：路徑一律走 `core.paths.resolve_data_path`
  （存檔、`videos/downloads`）與 `resolve_app_path`（`assets/`、`cache/`）。舊頁靠「啟動時 chdir
  到倉庫根」成立，這裡改成顯式解析。
- **存檔 JSON 格式不變**：只寫既有鍵（`global_config.yaml` 的 16 個設定鍵、存檔
  `customization.json` 的 `themes`、`images/versions_manifest.json`、`b30_config_*` 的
  `video_info_match`／`video_info_list`、`cache/video_cache_index.json`），不新增存檔檔案。
- 不重複實作：抓取設定用 `core.fetch_settings`、模板用 `core.theme_jobs`、版本用
  `core.version_picker`、卡片用 `core.prepare_ops`、配源索引用 `core.prepare_jobs`、
  快取索引用 `core.video_cache`。
- 重活（`prepare_ops`／`prepare_jobs`／`image_utils`）在函式內延遲 import：`settings show`
  這種唯讀 CLI 不該為了看一行設定而背 numpy／PIL／bilibili_api。

## 已知限制（不是本檔能修的，P5 前要決策，見交接報告）

1. `core.theme_jobs.themes_dir()` 內部仍是 `core.variables.root_path` 的相對路徑
   （`./assets/themes`），本檔呼叫它時仍受 cwd 影響；只有「執行時 cwd＝應用根」才保證正確。
   本檔自己讀模板宣告時用 `resolve_app_path(theme_jobs.themes_dir())`，不依賴 cwd。
2. `core.prepare_ops.run_cards()` 沒有 `version_columns` 參數，所以 `regen_resources`
   重畫的成績板不會帶三服對比面板；含面板的重生成目前只有舊「生成成績圖」工具做得到。
   `apply_versions` 寫的是 `versions_manifest.json`（舊頁唯一落盤位置），**不會**自動重畫。
"""
from __future__ import annotations

import os

from core import save_state, theme_jobs, version_picker, video_cache
from core.contracts import CoreError
from core.fetch_settings import (SETTING_KEYS, apply_fetch_settings, credential_state,
                                 settings_from_config)
from core.paths import (DOWNLOADS_DIR, load_config, read_global_config, resolve_app_path,
                        resolve_data_path, save_config)
from core.variables import REVERSE_LEVEL_LABELS

# 下載器名稱（與舊 3_Confirm_Videos.py 的 if/elif 同一口徑）；「下載器 → 抓片索引檔」
# 的對應不在此重抄，統一由 `core.prepare_jobs.ensure_download_config` 決定。
DOWNLOADER_NAMES = ("bilibili", "youtube", "yt-dlp")

# 設定鍵 → global_config.yaml 的鍵（apply_fetch_settings 會寫的那些）。
# 不在此集合的 global_config 欄位一律視為「唯讀」，read_settings 原樣帶出、apply_settings 不碰。
_SETTINGS_CONFIG_KEYS = frozenset({
    "DOWNLOADER", "USE_PROXY", "PROXY_ADDRESS", "NO_BILIBILI_CREDENTIAL",
    "DOWNLOAD_HIGH_RES", "YOUTUBE_CHANNEL", "USE_YOUTUBE_API", "YOUTUBE_API_KEY",
    "USE_OAUTH", "USE_CUSTOM_PO_TOKEN", "USE_AUTO_PO_TOKEN", "CUSTOMER_PO_TOKEN",
    "SEARCH_MAX_RESULTS", "SEARCH_SCAN_PAGES", "SEARCH_WAIT_TIME",
})

_BOOL_KEYS = ("use_proxy", "no_credential", "download_high_res", "use_oauth",
              "use_custom_po_token", "use_auto_po_token", "use_youtube_api")
_STR_KEYS = ("proxy_address", "po_token", "visitor_data", "youtube_api_key", "youtube_channel")

# 與舊設定控件一致的可輸入範圍（st.number_input 的 min/max）。
SEARCH_MAX_RESULTS_RANGE = (1, 20)
SEARCH_SCAN_PAGES_RANGE = (1, 3)

_THEME_FILE = "{name}.json"


# --------------------------------------------------------------------- 小工具

def _plain(value):
    """把 yaml 可能帶進來的 tuple 等型別收成 JSON 友善的純 dict/list（回傳語義不變）。"""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _read_config_guarded() -> dict:
    """讀 global_config.yaml；缺檔／壞檔轉成 CoreError（不讓 CLI 只看到 traceback）。"""
    try:
        config = read_global_config()
    except (OSError, ValueError) as exc:
        raise CoreError("settings_unreadable", f"讀不到 global_config.yaml：{exc}") from exc
    if not isinstance(config, dict):
        raise CoreError("settings_unreadable", "global_config.yaml 的內容不是一個映射")
    return config


def _split_settings(config: dict) -> dict:
    """把 global_config 拆成「可寫的 16 個設定鍵」＋「其餘唯讀欄位」。"""
    config = config if isinstance(config, dict) else {}
    settings = settings_from_config(config)
    readonly = {key: _plain(value) for key, value in config.items()
                if key not in _SETTINGS_CONFIG_KEYS}
    return {
        "settings": {key: _plain(settings.get(key)) for key in SETTING_KEYS},
        "global_config": readonly,
    }


def _fail(message: str) -> CoreError:
    return CoreError("settings_invalid", message)


def _validate_settings(settings) -> dict:
    """驗證並正規化一份設定（回傳只有 SETTING_KEYS 的副本）。

    不合法值一律 `CoreError("settings_invalid", 人話)`：讓 CLI 直接印得出原因，
    也讓 UI 能把它貼在設定卡上，而不是等 `apply_fetch_settings` 在字典取值時 KeyError。
    """
    if not isinstance(settings, dict):
        raise _fail(f"設定必須是一個映射（dict），讀到 {type(settings).__name__}")
    missing = [key for key in SETTING_KEYS if key not in settings]
    if missing:
        raise _fail("缺少設定欄位：" + "、".join(missing))

    normalized = dict(settings)

    downloader = str(normalized.get("downloader") or "").strip()
    if downloader not in DOWNLOADER_NAMES:
        raise _fail(f"不支援的下載器【{downloader or '未設定'}】；"
                    f"可選：{'／'.join(DOWNLOADER_NAMES)}")
    normalized["downloader"] = downloader

    for key in _BOOL_KEYS:
        if not isinstance(normalized[key], bool):
            raise _fail(f"設定【{key}】必須是布林值（true／false），"
                        f"讀到 {type(normalized[key]).__name__}")

    for key in _STR_KEYS:
        value = normalized[key]
        if value is None:
            normalized[key] = ""
        elif not isinstance(value, str):
            raise _fail(f"設定【{key}】必須是字串，讀到 {type(value).__name__}")

    for key, (low, high) in (("search_max_results", SEARCH_MAX_RESULTS_RANGE),
                             ("search_scan_pages", SEARCH_SCAN_PAGES_RANGE)):
        value = normalized[key]
        # bool 是 int 的子類，不擋的話 True 會被當成 1 寫進設定檔
        if isinstance(value, bool) or not isinstance(value, int):
            raise _fail(f"設定【{key}】必須是整數，讀到 {type(value).__name__}")
        if not low <= value <= high:
            raise _fail(f"設定【{key}】必須介於 {low}～{high}（讀到 {value}）")

    wait = normalized["search_wait_time"]
    if not isinstance(wait, (list, tuple)) or len(wait) != 2:
        raise _fail("設定【search_wait_time】必須是兩個數字（搜尋間隔下限、上限）")
    for label, value in zip(("下限", "上限"), wait):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _fail(f"設定【search_wait_time】的{label}不是數字：{value!r}")
        if value < 0:
            raise _fail(f"設定【search_wait_time】的{label}不可為負：{value}")
    if wait[1] < wait[0]:
        raise _fail(f"設定【search_wait_time】上限（{wait[1]}）不可小於下限（{wait[0]}）")
    normalized["search_wait_time"] = [wait[0], wait[1]]

    # 舊頁在 API 分支只給黃字提醒「请配置 YouTube API Key」；存進去之後抓片必失敗，
    # 這裡提前擋掉（設定值本身不合法，不是執行期錯誤）。
    if (normalized["downloader"] == "youtube" and normalized["use_youtube_api"]
            and not str(normalized["youtube_api_key"]).strip()):
        raise _fail("使用 YouTube Data API v3 時必須填寫 API Key")

    return {key: normalized[key] for key in SETTING_KEYS}


# --------------------------------------------------------------------- 1. 設定讀寫

def read_settings() -> dict:
    """讀目前的抓取設定（純讀，不寫檔）。

    回傳：
        {
          "settings": {SETTING_KEYS 的 16 個鍵},
          "global_config": {global_config.yaml 其餘唯讀欄位（DATA_ROOT、CLIP_PLAY_TIME…）},
        }

    唯讀欄位刻意跟可寫設定分開：`apply_settings(read_settings())` 只會碰 16 個設定鍵，
    不會把 DATA_ROOT 這類由首跑鏈管理的欄位寫回去。
    """
    return _split_settings(_read_config_guarded())


def apply_settings(settings) -> dict:
    """驗證後把設定寫回 global_config.yaml；回傳套用後的 `read_settings()` 形狀。

    `settings` 可以是 `read_settings()` 的完整回傳（會自動取 `["settings"]`），
    也可以直接是 16 鍵的設定映射。寫回走 `fetch_settings.apply_fetch_settings`，
    與舊頁面「保存下載設定」是同一個函式、同一組分支（yt-dlp／youtube API／OAuth／PO Token）。

    不合法值 → `CoreError("settings_invalid", 人話)`；寫檔失敗 → `CoreError("settings_write_failed")`。
    """
    payload = settings
    if isinstance(payload, dict) and isinstance(payload.get("settings"), dict):
        payload = payload["settings"]
    normalized = _validate_settings(payload)

    config = _read_config_guarded()
    try:
        updated = apply_fetch_settings(config, normalized)
    except (OSError, ValueError) as exc:
        raise CoreError("settings_write_failed", f"設定寫回失敗：{exc}") from exc
    return _split_settings(updated if isinstance(updated, dict) else config)


# --------------------------------------------------------------------- 2. 下載器狀態

def _login_hint(settings: dict, credential) -> str:
    """給設定卡的一句話登入提示（純文字；真正的登入在 P5 由 app_ui 做，本檔不連網）。"""
    name = settings.get("downloader")
    has_credential = bool(credential[0]) if isinstance(credential, (list, tuple)) and credential else False
    if name == "bilibili":
        if settings.get("no_credential"):
            return "已選擇不登錄 B 站帳號（遊客模式；無法下載 480P 以上畫質）"
        if has_credential:
            return "已檢測到本機 B 站憑證；實際登入狀態以下載器回報為準（本函式不連網）"
        return "未檢測到本機 B 站憑證；高畫質下載前需在 app_ui 完成掃碼登入（P5）"
    if name == "youtube":
        if settings.get("use_youtube_api"):
            return "使用 YouTube Data API v3 搜尋"
        if settings.get("use_oauth"):
            return "使用 YouTube OAuth 登入"
        if settings.get("use_custom_po_token"):
            return "使用自訂 PO Token／Visitor Data"
        if settings.get("use_auto_po_token"):
            return "自動取得 PO Token"
        return "YouTube（pytubefix）未設定 OAuth／PO Token"
    if name == "yt-dlp":
        return "yt-dlp 方案免登入（無需 OAuth／PO Token／API Key）"
    return "下載器名稱無法辨識，請在設定頁重新選擇"


def downloader_state() -> dict:
    """目前下載器名稱、B 站憑證狀態與一句登入提示（純讀、不嘗試登入）。

    回傳：
        {
          "name": settings["downloader"],
          "credential": (bool, mtime),   # 舊 credential_state() 原樣，缺憑證是 (False, 0)
          "login_hint": str,
        }
    """
    settings = settings_from_config(_read_config_guarded())
    credential = credential_state()
    return {
        "name": str(settings.get("downloader") or ""),
        "credential": credential,
        "login_hint": _login_hint(settings, credential),
    }


# --------------------------------------------------------------------- 3. 模板

def _theme_kind(directory: str, name: str) -> str:
    """模板的「渲染器分支」（`themes` 欄位）；讀不到就退回檔名。

    `list_available_themes()` 回的是檔名（顯示名）；渲染器只認 default／init／ra16／mmj
    四個 `themes` 值。兩者平常相同，但使用者自放 `my_theme.json`（themes=mmj）時就會分岔，
    UI 要能顯示「這個檔名實際走哪個渲染分支」。
    """
    path = os.path.join(directory, _THEME_FILE.format(name=name))
    try:
        data = load_config(path, use_cache=False)
    except Exception:  # noqa: BLE001 - 壞檔不該讓整份清單消失
        return name
    if isinstance(data, dict):
        return str(data.get("themes") or "").strip() or name
    return name


def list_themes() -> list[dict]:
    """可用模板清單：[{"name", "kind", "capabilities"}]。

    `theme_capabilities` 回模板自己宣告的能力（draw／edit／no），沒宣告是 None；
    UI 不要在這份清單之外自己再拼一份（能力表以前抄在頁面裡，換皮膚就漂）。
    """
    names = list(theme_jobs.list_available_themes() or [])
    directory = resolve_app_path(theme_jobs.themes_dir())
    return [
        {
            "name": name,
            "kind": _theme_kind(directory, name),
            "capabilities": theme_jobs.theme_capabilities(name),
        }
        for name in names
    ]


def apply_theme(save_paths, theme, *, regen: bool = False, on_progress=None) -> dict:
    """把模板套到存檔的 `customization.json`，需要時用新模板重畫已生成的卡片。

    - 模板來源：`assets/themes/<theme>.json`（與舊樣式編輯器「套用此模板」同一份）。
      已有樣式檔會先被 `theme_jobs.apply_preset_theme` 備份成 `customization.json.bak`
      （舊頁：以前要先「刪除模板」才能換，等於強迫丟掉全部自訂參數）。
    - `theme` 可帶 `custom_` 前綴：等於同時要求「解鎖座標／顏色編輯」（存檔 themes 會寫成
      `custom_<name>`）；不帶前綴就是唯讀預覽模式。
    - `regen=True` 時走 `theme_jobs.apply_and_regen`：已生成過成績板／評論文字圖就用新模板
      重畫；沒生成過就只換模板。進度寫 `save_manifest.json` 的 `run` 欄位（kind="theme"），
      `on_progress(done, total)` 只是給 CLI 印日誌的可選回呼（UI 請讀 manifest）。
    - 回傳 `{"theme": 套用後的 themes 值, "regen": {"regen", "failed", "error"}}`。
      找不到模板檔／套用失敗 → `CoreError("theme_invalid", 人話)`。

    UI 專屬（模板下拉、模式鏡像、能力表排版、背景素材上傳、進度條）不搬，P5 由 app_ui 重寫。
    """
    if not isinstance(save_paths, dict) or not save_paths.get("custom_style"):
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 customization.json 路徑）")
    if regen and not save_paths.get("meta_file"):
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 save_meta.json 路徑）")

    raw = str(theme or "").strip()
    if not raw:
        raise CoreError("theme_invalid", "沒有指定模板名稱")
    customize = raw.startswith("custom_")
    template = raw[7:] if customize else raw
    applied_name = f"custom_{template}" if customize else template
    empty_regen = {"regen": 0, "failed": 0, "error": ""}

    if not regen:
        applied = theme_jobs.apply_preset_theme(save_paths, template, customize=customize)
        if not applied.get("ok"):
            raise CoreError("theme_invalid",
                            f"套用模板失敗：{applied.get('message') or '原因不明'}")
        return {"theme": applied_name, "regen": dict(empty_regen)}

    def progress(done, total):
        # 先寫 manifest（UI 只讀檔），再轉給 CLI 的可選日誌回呼
        save_state.update_run(save_paths, done=int(done), total=int(total),
                              message=f"theme: {done}/{total}")
        if on_progress is not None:
            try:
                on_progress(done, total)
            except Exception as exc:  # noqa: BLE001 - 回呼壞掉不該讓重畫中斷
                print(f"[settings_ops] on_progress 失敗：{exc}")

    save_state.begin_run(save_paths, "theme", total=0)
    try:
        result = theme_jobs.apply_and_regen(
            save_paths, template, customize=customize, progress_cb=progress)
    except Exception as exc:  # noqa: BLE001 - 先把 run 收尾，再把原因交給呼叫端
        save_state.end_run(save_paths, summary={"kind": "theme", "theme": applied_name,
                                                "error": str(exc)})
        raise CoreError("theme_invalid", f"套用模板失敗：{exc}") from exc

    regen_info = {
        "regen": int(result.get("regen") or 0),
        "failed": int(result.get("failed") or 0),
        "error": str(result.get("error") or ""),
    }
    ok = bool(result.get("ok"))
    save_state.end_run(save_paths, summary={"kind": "theme", "theme": applied_name,
                                            "ok": ok, **regen_info})
    if not ok:
        raise CoreError("theme_invalid",
                        f"套用模板失敗：{result.get('message') or result.get('error') or '原因不明'}")
    return {"theme": applied_name, "regen": regen_info}


# --------------------------------------------------------------------- 4. 版本選擇

def _version_context(save_paths: dict) -> dict:
    """版本選擇的共用上下文：區服、可選版本、覆蓋率、同步記號。"""
    save_paths = save_paths or {}
    region = version_picker.read_region(save_paths)
    token = version_picker.selection_token(save_paths)
    songs = save_state.load_songs(save_paths)
    indexes = version_picker.load_song_indexes()
    coverage = {}
    available: list[str] = []
    if songs and indexes is not None:
        coverage = version_picker.version_coverage(songs, indexes)
        # 舊版（utils/VersionPicker.render_version_picker）的排序：本區服優先，其餘 CN/INT/JP；
        # 只有「真的查得到定數」的服才會出現在選項裡（選了也沒欄位可畫）。
        order = ["CN", "INT", "JP"]
        if region in order:
            order = [region] + [name for name in order if name != region]
        available = [name for name in order if coverage.get(name, 0) > 0]
    return {
        "region": region,
        "available": available,
        "token": token,
        "coverage": coverage,
        "ready": bool(available),
    }


def _seed_versions(save_paths: dict, region: str, available: list[str]) -> list[str]:
    """目前版本選擇：優先沿用「上次生成記下的組合」，否則本區服（或第一個可選的服）。

    與舊版還原規則相同：session 一沒，只選基準版會讓 CardJobs 判定「版本版面變了」，
    把一份已經畫好的存檔全部重畫；所以一定要先讀 `images/versions_manifest.json`。
    """
    if not available:
        return []
    stored = [version for version in save_state.current_versions(save_paths)
              if version in available]
    if stored:
        return stored[:3]
    seed = region if region in available else available[0]
    return [seed]


def version_state(save_paths) -> dict:
    """這份存檔的版本選擇狀態（純讀）。

    回傳：
        {
          "region": "CN"／"INT"／"JP"／"",
          "available": [可選版本，本區服優先],
          "selected": [目前選擇（基準在前）],
          "token": (username, save_id, region),          # 選擇「屬於哪份存檔」的識別
          "coverage": {CN/JP/INT: 有定數的曲目數},
          "ready": bool,                                  # 曲庫／曲目都到位才 True
        }

    曲庫還沒載好（`load_song_indexes()` 回 None）或存檔沒有曲目時 `ready=False`、
    `available=[]`、`selected=[]`：這是正常狀態，不是錯誤（舊頁顯示一句提示就停）。
    """
    context = _version_context(save_paths or {})
    context["selected"] = _seed_versions(save_paths or {}, context["region"],
                                         context["available"])
    return context


def apply_versions(save_paths, state) -> dict:
    """把 `version_ref`／`version_cmp1`／`version_cmp2` 寫進存檔，回傳套用後的狀態。

    **寫在哪裡**（先核對過舊頁）：舊 `Generate_Pic_Resources.py`／`utils/VersionPicker.py`
    只把三個選擇放在 session_state；真正落到存檔的只有生成後呼叫
    `ImageUtils.save_version_selection()` 寫的 `images/versions_manifest.json`
    （`{"versions": [...], "layout": 1}`，下一次進來就是靠它還原版本組合）。
    所以本函式寫同一個位置、同一個格式，不新增存檔檔案。

    這**不會**重畫卡片：卡片是否過期要由 `core.save_state.derive(selected_versions=...)`
    比對 manifest 的 `artifacts.versions` 判斷；要連圖一起更新請另外呼叫
    `regen_resources`（注意 prepare_ops 目前不帶三服面板，見模組 docstring 的限制 2）。

    `state` 收 `{"version_ref", "version_cmp1", "version_cmp2"}`（舊 session 的三個鍵），
    也接受 `version_state()` 回傳的 `{"selected": [...]}`（基準＝第一個），方便整包丟回來。

    不合法（沒有基準、選了不存在的版本、該服在這份存檔沒有定數）→
    `CoreError("version_invalid", 人話)`；同一服重複選會收斂成一次（保持基準在前），不是錯誤。
    """
    save_paths = save_paths or {}
    if not isinstance(state, dict):
        raise CoreError("version_invalid", "版本選擇必須是一個映射（dict）")
    if not save_paths.get("image_dir"):
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 images 目錄）")

    values: list[str] = []
    raw_values = [state.get("version_ref"), state.get("version_cmp1"),
                  state.get("version_cmp2")]
    if not str(raw_values[0] or "").strip():
        # 也接受直接把 version_state() 的 "selected" 丟回來（基準＝第一個）
        fallback = state.get("selected")
        if isinstance(fallback, list) and fallback:
            raw_values = list(fallback)[:3] + [None, None]
    if not str(raw_values[0] or "").strip():
        raise CoreError("version_invalid", "至少要選一個基準版本（version_ref）")
    for value in raw_values:
        if not value:
            continue
        text = str(value).strip().upper()
        if text not in version_picker.VERSION_LABELS:
            raise CoreError("version_invalid",
                            f"不認識的版本【{value}】；只接受 {'、'.join(version_picker.VERSION_LABELS)}")
        if text not in values:  # 同一服重複選沒有意義，收斂成一次（保持基準在前）
            values.append(text)

    context = _version_context(save_paths)
    if context["available"]:
        invalid = [value for value in values if value not in context["available"]]
        if invalid:
            raise CoreError("version_invalid",
                            f"版本 {'、'.join(invalid)} 在這份存檔查不到定數，不能選")

    from core.image_utils import save_version_selection  # 延遲 import：吃 PIL／numpy

    os.makedirs(save_paths["image_dir"], exist_ok=True)
    save_version_selection(save_paths["image_dir"], values)

    context["selected"] = list(values)
    return context


# --------------------------------------------------------------------- 5. 卡片重生成

def regen_resources(save_paths, *, force: bool = True, on_progress=None) -> dict:
    """重生成成績板卡片（舊「生成成績圖底圖」那顆按鈕的業務部分）。

    舊頁核心是 `CardJobs.run_card_jobs`（只畫成績板，不重烘評論文字圖／fullbg；
    文字圖是換模板時 `theme_jobs.regen_generated_images` 的職責）。本檔走
    `prepare_ops.run_cards(force=force)`：同一份 `card_jobs`、同樣的存檔與 manifest run
    進度，不重寫編排。

    回傳：
        {"ok": 成功張數, "failed": [{"key","status","reason"}...],
         "warnings": [人話...], "total": 目標張數, "skipped": 沿用張數}

    前置不足（沒有曲目資料）由 `prepare_ops.run_cards` 丟 `NotReady`；真的跑不起來丟
    `CoreError`。`on_progress` 直接轉給 `prepare_ops` 的
    `ProgressCb(kind, done, total, key, status, reason)`；UI 的進度一律讀 manifest。
    """
    from core import prepare_ops  # 延遲 import：卡片層會背 image_utils／data_utils

    result = prepare_ops.run_cards(save_paths, force=bool(force), on_progress=on_progress)
    counts = dict(result.get("counts") or {})
    failed = list(result.get("failed") or [])
    skipped = int(counts.get("skipped") or 0)
    warnings = []
    if skipped:
        warnings.append(f"已存在且非空，跳過 {skipped} 張"
                        + ("" if force else "（force=True 才會重畫）"))
    if failed:
        warnings.append(f"{len(failed)} 張生成失敗（清單見 failed，原因多半是資料欄位缺失）")
    return {
        "ok": int(counts.get("ok") or 0),
        "failed": failed,
        "warnings": warnings,
        "total": int(result.get("total") or 0),
        "skipped": skipped,
    }


# --------------------------------------------------------------------- 6. 逐首影片來源

def _ensure_video_config(save_paths: dict) -> str:
    """確保存檔有目前下載器對應的抓片索引，回傳索引檔路徑。

    直接重用 `prepare_jobs.ensure_download_config`：不存在就從 `b30_config.json` 複製，
    再用 `merge_b50_data` 併入（保留已配好的 `video_info_match`）。舊頁在頁面頂層每輪
    都做同一件事，所以這裡不是額外副作用，而是本來就該有的索引同步。
    """
    from core import prepare_jobs  # 延遲 import：抓片層會背 crawler／bilibili_api

    try:
        return prepare_jobs.ensure_download_config(save_paths)
    except ValueError as exc:  # 不支持的 downloader
        raise CoreError("downloader_invalid", str(exc)) from exc
    except (OSError, KeyError) as exc:
        raise CoreError("video_index_unavailable", f"讀不到抓片索引：{exc}") from exc


def _load_video_records(config_file: str) -> list:
    try:
        records = load_config(config_file)
    except (OSError, ValueError) as exc:
        raise CoreError("video_index_invalid", f"抓片索引讀不出來：{exc}") from exc
    if not isinstance(records, list):
        raise CoreError("video_index_invalid",
                        f"抓片索引不是陣列（讀到 {type(records).__name__}）：{config_file}")
    return records


def _video_cache_index_file() -> str:
    """下載快取索引的絕對路徑。

    `core.video_cache` 的預設值是舊版的相對路徑 `./cache/video_cache_index.json`；
    core 不准依賴 cwd，所以這裡錨在 `APP_ROOT`（舊版執行時 cwd 就是應用根，位置相同）。
    """
    return resolve_app_path(video_cache.VIDEO_CACHE_INDEX_FILE)


def _video_item(song: dict, key: str, source: dict) -> dict:
    """逐首影片來源的對外資料（`list_videos` 與 `set_video_source` 共用同一份形狀）。"""
    info = song.get("video_info_match")
    candidates = song.get("video_info_list")
    return {
        "clip_id": str(song.get("clip_id") or key),
        "key": key,
        "id": song.get("id"),
        "song_name": str(song.get("song_name") or ""),
        "level_index": song.get("level_index"),
        "level_label": REVERSE_LEVEL_LABELS.get(song.get("level_index"), ""),
        "video_info_match": _plain(info) if isinstance(info, dict) else {},
        "video_info_list": _plain(candidates) if isinstance(candidates, list) else [],
        "source": source.get("source_type", ""),
        "source_label": source.get("source_label", ""),
        "clip_file": source.get("clip_file", ""),
        "cache_status": source.get("cache_status", ""),
        "cache_status_label": source.get("cache_status_label", ""),
    }


def list_videos(save_paths) -> list[dict]:
    """逐首影片來源清單（讀取；格式以舊 `3_Confirm_Videos.py` 的抓片索引為準）。

    讀的是**目前下載器**對應的索引檔（`config_yt` 或 `config_bi`，不是已定稿的
    `b30_config.json`——後者沒有 `video_info_match`）。每筆回傳
    `{"clip_id", "key", "id", "song_name", "level_index", "level_label",
      "video_info_match", "video_info_list", "source", "source_label",
      "clip_file", "cache_status", "cache_status_label"}`。

    小提醒：與舊頁一樣，索引不存在或成績有變時會先補建／併入（只有真的變了才寫盤），
    所以這支不是嚴格唯讀；要純唯讀的版本要先去 ② 準備頁跑過一次索引。
    """
    config_file = _ensure_video_config(save_paths or {})
    records = _load_video_records(config_file)
    downloads_dir = resolve_data_path(DOWNLOADS_DIR)
    cache_index = video_cache.load_video_cache_index(_video_cache_index_file())
    items = []
    for index, song in enumerate(records):
        if not isinstance(song, dict):
            continue
        key = save_state.song_key(song, index)
        source = video_cache.describe_video_source(song, downloads_dir, cache_index)
        items.append(_video_item(song, key, source))
    return items


def _clear_video_cache(song: dict) -> bool:
    """改配源後清掉該首的下載快取標記（EXISTS 就移除，回傳是否真的清了）。

    不清的話 `is_video_cached()` 會拿舊的 (video_id, p_index) 去比對新來源，
    介面顯示「已快取」但實際檔案是舊來源的——換源後必須重下。
    `video_cache` 的索引檔位置見 `_video_cache_index_file()`。
    """
    index_file = _video_cache_index_file()
    clip_name = video_cache.video_clip_name(song)
    cache_index = video_cache.load_video_cache_index(index_file)
    if not isinstance(cache_index, dict) or clip_name not in cache_index:
        return False
    cache_index = dict(cache_index)
    cache_index.pop(clip_name, None)
    os.makedirs(os.path.dirname(index_file) or ".", exist_ok=True)
    save_config(index_file, cache_index)
    return True


def set_video_source(save_paths, clip_id, video_info: dict) -> dict:
    """改寫某一首的影片來源，回傳改完後的逐首資料（`list_videos` 的單筆形狀）。

    寫回位置與舊頁手動換源完全一致：抓片索引裡該首的
    `video_info_match = video_info`、`video_info_list = [video_info]`
    （舊頁「使用视频 X 替换匹配信息」同時更新備選列表，格式不能只改一半）。
    另清掉這首的下載快取標記（見 `_clear_video_cache`），避免舊檔被當成新配源的快取。

    不合法：
    - `video_info` 不是非空 dict → `CoreError("video_invalid")`
    - `clip_id` 不存在 → `CoreError("clip_not_found")`
    """
    save_paths = save_paths or {}
    clip = str(clip_id or "").strip()
    if not clip:
        raise CoreError("video_invalid", "缺少 clip_id（要改哪一首？）")
    if not isinstance(video_info, dict) or not video_info:
        raise CoreError("video_invalid",
                        "video_info 必須是非空物件（至少要有 id／title／source 這類欄位）")

    config_file = _ensure_video_config(save_paths)
    records = _load_video_records(config_file)
    target_index = None
    for index, song in enumerate(records):
        if isinstance(song, dict) and str(song.get("clip_id") or "") == clip:
            target_index = index
            break
    if target_index is None:
        raise CoreError("clip_not_found", f"這份存檔的抓片索引找不到 clip_id【{clip}】")

    song = records[target_index]
    info = _plain(dict(video_info))
    song["video_info_match"] = info
    song["video_info_list"] = [info]  # 舊頁手動換源同時更新備選列表
    save_config(config_file, records)

    warnings = []
    cleared = False
    try:
        cleared = _clear_video_cache(song)
    except Exception as exc:  # noqa: BLE001 - 清快取標記失敗不該讓「已換源」這件事回滾
        warnings.append(f"清除影片快取標記失敗（下次下載仍會重下，不影響配源）：{exc}")

    downloads_dir = resolve_data_path(DOWNLOADS_DIR)
    cache_index = video_cache.load_video_cache_index(_video_cache_index_file())
    item = _video_item(song, save_state.song_key(song, target_index),
                       video_cache.describe_video_source(song, downloads_dir, cache_index))
    item["cache_cleared"] = cleared
    if warnings:
        item["warnings"] = warnings
    return item


def set_local_video(save_paths, clip_id, path, *, section="main") -> dict:
    """把某一首的影片換成本機檔案（手動指定來源；不改下載器配源）。

    UI 只傳 clip_id 與路徑；讀寫 `video_configs.json` 的 `video` 欄位（預覽／渲染實際讀的
    檔案）在 core 完成。路徑必須是本機既有檔案，不存在由 `timeline_ops.set_clip_video` 擋。
    回 `{"clip_id", "section", "video"}`。
    """
    from core import timeline_ops  # 延遲 import：只在真的要換源時背時間軸模組

    paths = save_paths or {}
    config_path = str(paths.get("video_config") or "")
    if not config_path:
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 video_configs.json）")
    video_config = timeline_ops.load_video_config(config_path)
    item = timeline_ops.set_clip_video(video_config, section, clip_id, path)
    timeline_ops.save_video_config(config_path, video_config)
    return {"clip_id": str(item.get("clip_id") or clip_id), "section": section,
            "video": str(item.get("video") or "")}


__all__ = [
    "DOWNLOADER_NAMES",
    "SEARCH_MAX_RESULTS_RANGE",
    "SEARCH_SCAN_PAGES_RANGE",
    "read_settings",
    "apply_settings",
    "downloader_state",
    "list_themes",
    "apply_theme",
    "version_state",
    "apply_versions",
    "regen_resources",
    "list_videos",
    "set_video_source",
    "set_local_video",
]
