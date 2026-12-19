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
- **存檔 JSON 格式不變**：只寫既有鍵（`global_config.yaml` 的 18 個設定鍵、存檔
  `customization.json` 的 `themes`、`images/versions_manifest.json`、`b30_config_*` 的
  `video_info_match`／`video_info_list`、`cache/video_cache_index.json`），不新增存檔檔案。
- 不重複實作：抓取設定用 `core.fetch_settings`、模板用 `core.theme_jobs`、版本用
  `core.version_picker`、卡片用 `core.prepare_ops`、配源索引用 `core.prepare_jobs`、
  快取索引用 `core.video_cache`。
- 重活（`prepare_ops`／`prepare_jobs`／`image_utils`）在函式內延遲 import：`settings show`
  這種唯讀 CLI 不該為了看一行設定而背 numpy／PIL／bilibili_api。

## 畫面渲染參數（第 7 節；④ 匯出「改畫面參數」的存檔層）

`read_render_settings`／`apply_render_settings` 只碰 `global_config.yaml` 的五個鍵，逐鍵
核對過 `core/export_ops.py::_render_params`：

- `VIDEO_RES`／`VIDEO_BITRATE`／`VIDEO_TRANS_ENABLE`／`VIDEO_TRANS_TIME`：渲染器真的會讀，
  改完下一輪匯出計畫就換指紋。
- `VIDEO_ENCODER`：`_render_params` 現在真的會讀——strip 後非空且落在 `allowed_encoders()`
  之內才算「使用者點名」，寫成 `{"hwaccel": True, "codec": <name>, "brand": …}`；空字串／
  不認識的名字＝自動，仍由 `core.ffmpeg.detect_hw_encoder()` 實探。軟編（libx264／libx265）
  也走同一支，`brand` 為 `None`。
- `VIDEO_BRIGHTNESS` **已刪除**（死鍵：渲染器從來不讀 `global_config` 的亮度）。背景亮度
  的唯一真源是存檔 `customization.json` 的 `darkness`，見第 8 節 `update_customization`；
  `apply_render_settings` 寫回時會順手把舊存檔殘留的這個鍵清掉。

## 樣式／文本渲染參數（第 8 節；③ 剪輯「樣式」tab 的存檔層）

`read_customization`／`update_customization`／`available_fonts`／`text_render_params` 只碰存檔的
`customization.json`（`schema.Customization`），不新增存檔檔案、不改鍵名：

- 位置逐鍵核對過 `core/preview.py::base_render_config`：字體／字號／描邊在
  `styleConfig.<段>`、對齊在 `layoutConfig.<段>.AlignConfig`；段名 main→`content`、
  intro／ending→`intro`。
- 合併／`themes` 的 `custom_` 前綴／`.bak` 備份／原子寫入一律委派
  `core.theme_jobs.update_customization_file`（沿用 `apply_preset_theme` 的寫檔慣例，
  不另創第二種寫法）。
- 字體列舉在此封裝（`available_fonts`），UI 不准掃目錄。
- **背景亮度**（`customization.json` 的 `darkness`，渲染器用它算 `eq=brightness`）也走
  `update_customization`：`darkness` 必須是 `[-1.0, 1.0]` 內的數字，寫入仍由
  `theme_jobs.update_customization_file` 做（`.bak`＋`custom_`＋schema 校驗＋原子寫）。
  ④ 匯出頁的「背景亮度」控件就綁這個鍵；沒有 `customization.json` 的存檔不能調（先套模板）。

## 已知限制（不是本檔能修的，P5 前要決策，見交接報告）

1. `core.theme_jobs.themes_dir()` 內部仍是 `core.variables.root_path` 的相對路徑
   （`./assets/themes`），本檔呼叫它時仍受 cwd 影響；只有「執行時 cwd＝應用根」才保證正確。
   本檔自己讀模板宣告時用 `resolve_app_path(theme_jobs.themes_dir())`，不依賴 cwd。
2. `core.prepare_ops.run_cards()` 沒有 `version_columns` 參數，所以 `regen_resources`
   重畫的成績板不會帶三服對比面板；含面板的重生成目前只有舊「生成成績圖」工具做得到。
   `apply_versions` 寫的是 `versions_manifest.json`（舊頁唯一落盤位置），**不會**自動重畫。
"""
from __future__ import annotations

import base64
import io
import math
import os
import re
import tempfile
import time

from core import paths, save_state, schema, theme_jobs, version_picker, video_cache
from core.contracts import CoreError
from core.fetch_settings import (SETTING_KEYS, apply_fetch_settings, credential_state,
                                 settings_from_config)
from core.paths import (DOWNLOADS_DIR, is_artifact_valid, load_config, read_global_config,
                        resolve_app_path, resolve_data_path, save_config, write_global_config)
from core.variables import (ENCODER_BY_CODEC, HW_ENCODERS, REVERSE_LEVEL_LABELS,
                            SOFTWARE_ENCODERS, font_path, ui_font_path)

# 下載器名稱（與舊 3_Confirm_Videos.py 的 if/elif 同一口徑）；「下載器 → 抓片索引檔」
# 的對應不在此重抄，統一由 `core.prepare_jobs.ensure_download_config` 決定。
DOWNLOADER_NAMES = ("bilibili", "youtube", "yt-dlp")

# 設定鍵 → global_config.yaml 的鍵（apply_fetch_settings 會寫的那些）。
# 不在此集合的 global_config 欄位一律視為「唯讀」，read_settings 原樣帶出、apply_settings 不碰。
_SETTINGS_CONFIG_KEYS = frozenset({
    "DOWNLOADER", "USE_PROXY", "PROXY_ADDRESS", "NO_BILIBILI_CREDENTIAL",
    "DOWNLOAD_HIGH_RES", "YOUTUBE_CHANNEL", "COOKIES_FROM_BROWSER", "COOKIES_FILE",
    "USE_YOUTUBE_API", "YOUTUBE_API_KEY",
    "USE_OAUTH", "USE_CUSTOM_PO_TOKEN", "USE_AUTO_PO_TOKEN", "CUSTOMER_PO_TOKEN",
    "SEARCH_MAX_RESULTS", "SEARCH_SCAN_PAGES", "SEARCH_WAIT_TIME",
    "SEARCH_CONCURRENCY", "DOWNLOAD_CONCURRENCY",
})

_BOOL_KEYS = ("use_proxy", "no_credential", "download_high_res", "use_oauth",
              "use_custom_po_token", "use_auto_po_token", "use_youtube_api")
_STR_KEYS = ("proxy_address", "po_token", "visitor_data", "youtube_api_key",
             "youtube_channel", "cookies_from_browser", "cookies_file")
COOKIES_BROWSER_OPTIONS = ("", "chrome", "edge", "firefox", "brave", "opera", "vivaldi", "chromium")

# 與舊設定控件一致的可輸入範圍（st.number_input 的 min/max）。
SEARCH_MAX_RESULTS_RANGE = (1, 20)
SEARCH_SCAN_PAGES_RANGE = (1, 3)
# 並行度：搜尋是向平台發請求（B 站風控嚴，上限 5），下載是分片抓檔（上限 8）。
SEARCH_CONCURRENCY_RANGE = (1, 5)
DOWNLOAD_CONCURRENCY_RANGE = (1, 8)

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


# --------------------------------------------------------------------- UI 偏好
#
# `global_config.yaml` 的 `ui` 區段只放兩件事：介面語言與外觀主題。這裡刻意不走
# `write_global_config`（yaml.dump 會把全檔註解洗掉），而是只改 `ui` 區塊的文字，
# 其餘欄位、順序與註解原樣保留。壞檔不硬寫，寧可報錯也不吞掉使用者設定。

_UI_DEFAULTS = {"language": "zh-CN", "theme_mode": "auto"}
_UI_THEME_MODES = ("auto", "light", "dark")
_UI_BLOCK_KEY = re.compile(r"^ui\s*:\s*(.*)$")
_UI_FIELD = re.compile(r"^(\s+)(language|theme_mode)\s*:\s*([^#\r\n]*?)(\s+#.*)?$")


def _ui_language(value) -> str:
    """語言代碼正規化；不認識的值（含空的）一律回預設簡體中文。"""
    text = str(value or "").strip().lower().replace("_", "-")
    if text in {"zh-tw", "zh-hant", "zh-hk", "tw"}:
        return "zh-TW"
    return "zh-CN"


def _ui_theme(value) -> str:
    """外觀主題正規化；不認識的值一律回 auto。"""
    text = str(value or "").strip().lower()
    return text if text in _UI_THEME_MODES else "auto"


def _ui_path(config_path=None) -> str:
    """呼叫當下才解析路徑，測試可 patch `core.paths.GLOBAL_CONFIG_PATH`。"""
    return str(config_path or paths.GLOBAL_CONFIG_PATH)


def _load_ui_yaml(path: str):
    """回 `(mapping, raw_text)`；缺檔回 `({}, "")`，壞檔／非映射丟 CoreError。

    讀偏好時容錯、寫偏好時不容錯：寫入前一定要能完整解析舊檔，否則重建整份
    YAML 等於把使用者其他設定洗掉。
    """
    if not os.path.exists(path):
        return {}, ""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
    except OSError as exc:
        raise CoreError("ui_prefs_unreadable", f"讀不到 global_config.yaml：{exc}") from exc
    try:
        import yaml

        data = yaml.load(raw, Loader=yaml.FullLoader) if raw.strip() else {}
    except Exception as exc:  # noqa: BLE001 - yaml 的例外型別跨版本不一致
        raise CoreError("ui_prefs_invalid", f"global_config.yaml 解析失敗：{exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise CoreError("ui_prefs_invalid", "global_config.yaml 的內容不是一個映射")
    return data, raw


def _ui_prefs_from(config: dict) -> dict:
    section = config.get("ui") if isinstance(config, dict) else None
    section = section if isinstance(section, dict) else {}
    return {
        "language": _ui_language(section.get("language")),
        "theme_mode": _ui_theme(section.get("theme_mode")),
    }


def read_ui_prefs(config_path=None) -> dict:
    """讀 `global_config.yaml` 的 `ui` 區段，缺檔／壞檔／非法值一律回預設。"""
    path = _ui_path(config_path)
    try:
        config, _raw = _load_ui_yaml(path)
    except CoreError:
        return dict(_UI_DEFAULTS)
    return _ui_prefs_from(config)


def _replace_ui_block(raw: str, prefs: dict) -> str:
    """只替換／插入 `ui` 區塊，其他行（含註解）逐字保留。"""
    newline = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()
    start = next((i for i, line in enumerate(lines) if _UI_BLOCK_KEY.match(line)), None)
    block = [f"ui:", f"  language: {prefs['language']}",
             f"  theme_mode: {prefs['theme_mode']}"]

    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(block)
        return newline.join(lines) + newline

    match = _UI_BLOCK_KEY.match(lines[start])
    inline = (match.group(1) if match else "").strip()
    if inline and not inline.startswith("#"):
        end = start + 1
        while end < len(lines) and (not lines[end].strip() or lines[end][:1].isspace()):
            end += 1
        lines[start:end] = block
        return newline.join(lines) + newline

    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][:1].isspace()):
        end += 1
    body = lines[start + 1:end]
    indent = "  "
    for line in body:
        field = _UI_FIELD.match(line)
        if field:
            indent = field.group(1)
            break

    found = set()
    for index, line in enumerate(body):
        field = _UI_FIELD.match(line)
        if not field:
            continue
        key = field.group(2)
        comment = field.group(4) or ""
        body[index] = f"{field.group(1)}{key}: {prefs[key]}{comment}"
        found.add(key)
    missing = [key for key in ("language", "theme_mode") if key not in found]
    if missing:
        insert_at = 0
        while insert_at < len(body) and not body[insert_at].strip():
            insert_at += 1
        body[insert_at:insert_at] = [f"{indent}{key}: {prefs[key]}" for key in missing]
    lines[start + 1:end] = body
    return newline.join(lines) + newline


def save_ui_prefs(language=None, theme_mode=None, config_path=None) -> dict:
    """把介面語言／外觀主題寫回 `global_config.yaml` 的 `ui` 區段。

    - 只改傳入的欄位；`None` 表示沿用目前值（含缺檔時的預設值）。
    - 不認識的語言／主題收斂成 `zh-CN`／`auto`，不寫入壞值。
    - 保留 `ui` 以外的所有欄位與註解，也保留 `ui` 區塊內的附註。
    - 解析失敗／寫檔失敗丟 `CoreError`，不留下半份檔案。
    """
    path = _ui_path(config_path)
    config, raw = _load_ui_yaml(path)
    current = _ui_prefs_from(config)
    prefs = {
        "language": current["language"] if language is None else _ui_language(language),
        "theme_mode": current["theme_mode"] if theme_mode is None else _ui_theme(theme_mode),
    }
    text = _replace_ui_block(raw, prefs)
    directory = os.path.dirname(path) or "."
    try:
        os.makedirs(directory, exist_ok=True)
        handle, tmp_path = tempfile.mkstemp(prefix=".global_config.", suffix=".tmp",
                                            dir=directory, text=True)
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
                stream.write(text)
            for _ in range(20):
                try:
                    os.replace(tmp_path, path)
                    break
                except PermissionError:
                    time.sleep(0.03)
            else:
                raise PermissionError(f"{path} 一直被占用，本次未更新")
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
    except OSError as exc:
        raise CoreError("ui_prefs_write_failed", f"UI 偏好寫回失敗：{exc}") from exc
    return dict(prefs)


def _split_settings(config: dict) -> dict:
    """把 global_config 拆成「可寫的 18 個設定鍵」＋「其餘唯讀欄位」。"""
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

    browser = normalized["cookies_from_browser"].strip().lower()
    if browser not in COOKIES_BROWSER_OPTIONS:
        allowed = "／".join(b for b in COOKIES_BROWSER_OPTIONS if b)
        raise _fail(f"不支援的瀏覽器 Cookie 來源【{browser}】；可選：{allowed}，或留空")
    normalized["cookies_from_browser"] = browser
    normalized["cookies_file"] = normalized["cookies_file"].strip()

    for key, (low, high) in (("search_max_results", SEARCH_MAX_RESULTS_RANGE),
                             ("search_scan_pages", SEARCH_SCAN_PAGES_RANGE),
                             ("search_concurrency", SEARCH_CONCURRENCY_RANGE),
                             ("download_concurrency", DOWNLOAD_CONCURRENCY_RANGE)):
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
          "settings": {SETTING_KEYS 的 18 個鍵},
          "global_config": {global_config.yaml 其餘唯讀欄位（DATA_ROOT、CLIP_PLAY_TIME…）},
        }

    唯讀欄位刻意跟可寫設定分開：`apply_settings(read_settings())` 只會碰 18 個設定鍵，
    不會把 DATA_ROOT 這類由首跑鏈管理的欄位寫回去。
    """
    return _split_settings(_read_config_guarded())


def apply_settings(settings) -> dict:
    """驗證後把設定寫回 global_config.yaml；回傳套用後的 `read_settings()` 形狀。

    `settings` 可以是 `read_settings()` 的完整回傳（會自動取 `["settings"]`），
    也可以直接是 18 鍵的設定映射。寫回走 `fetch_settings.apply_fetch_settings`，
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
        return "YouTube（舊設定 youtube）未設定 OAuth／PO Token"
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


# --------------------------------------------------------------------- 2b. B 站登入
#
# 憑證檢查／掃碼登入／登出全部封裝在這裡：UI 只拿 dict、只畫 QR，不碰 pickle、
# 不 import bilibili_api，也不自己判斷憑證好壞。實作一律委派 `core.crawler`
# （`load_credential`／`save_credential`／`BilibiliQrCodeLoginSession`），
# 不在本檔另寫一套登入流程。

def _login_result(logged_in: bool, message: str, username: str = "",
                  state: str = "") -> dict:
    """B 站登入相關函式的共同回傳形狀（UI 只讀這四個鍵）。"""
    return {
        "logged_in": bool(logged_in),
        "username": str(username or ""),
        "message": str(message or ""),
        "state": str(state or ("success" if logged_in else "error")),
    }


def bilibili_check_login() -> dict:
    """檢查本機 B 站憑證是否真的可用（會連網驗證，UI 要丟執行緒池）。

    回傳 `{"logged_in", "username", "message", "state"}`。沒有憑證、憑證損壞、
    已失效或驗證請求失敗一律 `logged_in=False`（不是例外：這是設定頁的狀態顯示，
    不是寫入前的校驗）。`load_credential` 會順便刷新並寫回 cookie。
    """
    from core import crawler  # 延遲 import：crawler 會背 bilibili_api／httpx

    try:
        credential, username = crawler.load_credential(crawler.CREDENTIAL_PATH)
    except Exception as exc:  # noqa: BLE001 - 狀態查詢失敗要回人話，不讓面板整塊炸掉
        return _login_result(False, f"檢查 B 站登入狀態失敗：{exc}", state="error")
    if credential is None:
        return _login_result(False, "未登入，或本機憑證已失效", state="error")
    return _login_result(True, "已登入", username=username or "")


def bilibili_logout() -> dict:
    """刪除本機 B 站憑證（登出）；檔案不存在也算成功。

    回傳形狀同 `bilibili_check_login`，另帶 `"removed"` 表示這次是否真的刪了檔。
    刪不到（被其他行程佔用等）→ `CoreError("bilibili_logout_failed")`。
    """
    from core import crawler  # 延遲 import：路徑常數在 crawler

    path = crawler.CREDENTIAL_PATH
    try:
        existed = os.path.isfile(path)
        if existed:
            os.remove(path)
    except OSError as exc:
        raise CoreError("bilibili_logout_failed", f"刪除 B 站憑證失敗：{exc}") from exc
    result = _login_result(False, "已登出 B 站" if existed else "本來就沒有 B 站憑證",
                           state="success")
    result["removed"] = bool(existed)
    return result


def bilibili_start_qr_login(proxy=None) -> dict:
    """產生 B 站掃碼登入會話與 QR 圖，回 `{"session", "qr_data_url"}`。

    - `proxy`：`None`／空字串＝直連；其餘交給 `crawler.normalize_proxy` 補 scheme。
    - `qr_data_url` 是 `data:image/png;base64,...`，UI 直接丟給圖片元件即可，
      不需要落地任何檔案。
    - 取 QR 失敗 → `CoreError("bilibili_qr_failed", 人話)`。
    """
    from core import crawler  # 延遲 import：crawler 會背 bilibili_api／PIL／qrcode

    session = crawler.BilibiliQrCodeLoginSession(proxy=proxy)
    try:
        image = session.generate_qrcode()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
    except Exception as exc:  # noqa: BLE001 - 連不上／風控／QR 服務改版都會走這裡
        raise CoreError("bilibili_qr_failed", f"取得 B 站登入二維碼失敗：{exc}") from exc
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return {"session": session, "qr_data_url": f"data:image/png;base64,{encoded}"}


def bilibili_poll_qr_login(qr_session) -> dict:
    """輪詢掃碼狀態；成功時把憑證落盤並讀出帳號名。

    回傳 `{"state", "logged_in", "username", "message"}`：
    - `state`：`waiting`／`confirmed`／`success`／`timeout`／`error`（原樣轉出
      `BilibiliQrCodeLoginSession.check_state()` 的值）。
    - 只有 `state == "success"` 時 `logged_in=True`，並已 `save_credential` 寫回
      `cred_datas/bilibili_cred.pkl`；帳號名讀不到不算登入失敗（`username=""`）。

    `qr_session` 不是有效會話 → `CoreError("bilibili_qr_invalid")`；
    憑證落盤失敗 → `CoreError("bilibili_credential_write_failed")`。
    """
    if qr_session is None or not hasattr(qr_session, "check_state"):
        raise CoreError("bilibili_qr_invalid", "掃碼會話已失效，請重新產生二維碼")
    state, message = qr_session.check_state()
    state = str(state or "error")
    if state != "success":
        return _login_result(False, str(message or ""), state=state)

    from core import crawler  # 延遲 import：crawler 會背 bilibili_api

    credential = qr_session.get_credential()
    if credential is None:
        return _login_result(False, "登入成功但沒有取得憑證，請重新掃碼", state="error")
    try:
        crawler.save_credential(credential, crawler.CREDENTIAL_PATH)
    except Exception as exc:  # noqa: BLE001 - 寫檔失敗要回人話，不能吞成「登入成功」
        raise CoreError("bilibili_credential_write_failed",
                        f"B 站憑證寫入失敗：{exc}") from exc
    username = ""
    try:
        username = str(crawler.sync(crawler.user.get_self_info(credential)).get("name") or "")
    except Exception as exc:  # noqa: BLE001 - 憑證已存好，帳號名只是顯示用
        print(f"[settings_ops] 讀取 B 站帳號名失敗：{exc}")
    return _login_result(True, "登入成功", username=username, state="success")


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
        "origin": "b30",
        "from_timeline": False,
        "is_extra": False,
        "timeline": False,
    }


def _timeline_main_clips(save_paths) -> list:
    config_path = str((save_paths or {}).get("video_config") or "").strip()
    if not config_path or not os.path.isfile(config_path):
        return []
    try:
        from core import timeline_ops
        config = timeline_ops.load_video_config(config_path)
    except Exception:  # noqa: BLE001 - 時間軸壞掉不該讓準備頁清單整個打不開
        return []
    return [clip for clip in (config.get("main") or []) if isinstance(clip, dict)]


def _timeline_song(clip: dict) -> dict:
    """時間軸片段 → `video_cache.describe_video_source` 可吃的曲目形狀。"""
    cid = str(clip.get("clip_id") or clip.get("id") or "").strip()
    song_id = clip.get("id")
    if song_id in (None, ""):
        song_id = cid
    try:
        level_index = int(clip.get("level_index", 3))
    except (TypeError, ValueError):
        level_index = 3
    if level_index not in REVERSE_LEVEL_LABELS:
        level_index = 3
    info = clip.get("video_info_match")
    candidates = clip.get("video_info_list")
    return {
        "id": song_id,
        "level_index": level_index,
        "clip_id": cid,
        "video_info_match": _plain(info) if isinstance(info, dict) else {},
        "video_info_list": _plain(candidates) if isinstance(candidates, list) else [],
    }


def _timeline_card_path(clip: dict, save_paths) -> str:
    raw = str(clip.get("main_image") or "").strip()
    candidates = [resolve_data_path(raw)] if raw else []
    cid = str(clip.get("clip_id") or clip.get("id") or "").strip()
    image_dir = str((save_paths or {}).get("image_dir") or "").strip()
    if cid and image_dir:
        candidates.append(resolve_data_path(os.path.join(image_dir, "background", f"{cid}.png")))
    for path in candidates:
        if path and is_artifact_valid(path):
            return path
    return ""


def _timeline_extra_item(clip: dict, index: int, downloads_dir: str, cache_index,
                         save_paths) -> dict:
    from core import timeline_ops

    cid = str(clip.get("clip_id") or clip.get("id") or "").strip()
    song = _timeline_song(clip)
    source = video_cache.describe_video_source(song, downloads_dir, cache_index)
    item = _video_item(song, cid, source)
    item["clip_id"] = cid
    item["song_name"] = str(clip.get("song_name") or clip.get("title") or cid)
    item["level_index"] = song["level_index"]
    item["level_label"] = REVERSE_LEVEL_LABELS.get(song["level_index"], "")
    video = str(clip.get("video") or "")
    exists = bool(video) and is_artifact_valid(resolve_data_path(video))
    if exists:
        # 時間軸片段可直接帶本機影片（換源／指定本機檔／背景下載回寫），
        # 不以「有沒有 video_info_match」誤判成未指定來源。
        item["cache_status"] = "cached"
        item["cache_status_label"] = "✅ 本機影片已就緒"
    card_path = _timeline_card_path(clip, save_paths)
    kind = timeline_ops.timeline_clip_kind(clip)
    item.update({
        "origin": "timeline",
        "from_timeline": True,
        "is_extra": True,
        "timeline": True,
        "timeline_index": index,
        "timeline_kind": kind,
        "is_transition": kind == "transition",
        "is_other_card": bool(clip.get("is_other_card")),
        "video": video,
        "video_exists": exists,
        "card_ok": bool(card_path),
        "card_path": card_path,
    })
    return item


def _is_extra_for_prepare(clip: dict, record_ids: set) -> bool:
    if not isinstance(clip, dict):
        return False
    cid = str(clip.get("clip_id") or clip.get("id") or "").strip()
    if not cid:
        return False
    if clip.get("is_transition") or cid.startswith("Trans_"):
        return False
    base = re.sub(r"_p\d+$", "", cid)
    return cid not in record_ids and base not in record_ids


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
    record_ids = {str(song.get("clip_id") or "").strip()
                  for song in records if isinstance(song, dict)
                  and str(song.get("clip_id") or "").strip()}
    for index, clip in enumerate(_timeline_main_clips(save_paths)):
        if not _is_extra_for_prepare(clip, record_ids):
            continue
        items.append(_timeline_extra_item(
            clip, index, downloads_dir, cache_index, save_paths))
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
        extra = _set_extra_video_source(save_paths, clip, video_info)
        if extra is not None:
            return extra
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


def _set_extra_video_source(save_paths, clip_id: str, video_info: dict):
    """時間軸額外插入片段的換源：寫回 video_config.json 該片段（不污染抓片索引）。"""
    from core import timeline_ops

    config_path = str((save_paths or {}).get("video_config") or "").strip()
    if not config_path or not os.path.isfile(config_path):
        return None
    try:
        video_config = timeline_ops.load_video_config(config_path)
    except Exception:  # noqa: BLE001 - 當作不是可換源的時間軸片段，回原本的 clip_not_found
        return None
    clips = video_config.get("main") or []
    target_index = next(
        (i for i, item in enumerate(clips) if isinstance(item, dict)
         and str(item.get("clip_id") or "") == clip_id), None)
    if target_index is None:
        return None
    clip = clips[target_index]
    info = _plain(dict(video_info))
    clip["video_info_match"] = info
    clip["video_info_list"] = [info]
    song = _timeline_song(dict(clip, video_info_match=info, video_info_list=[info]))
    downloads_dir = resolve_data_path(DOWNLOADS_DIR)
    cache_index = video_cache.load_video_cache_index(_video_cache_index_file())
    source = video_cache.describe_video_source(song, downloads_dir, cache_index)
    candidate = ""
    for key in ("path", "local_path", "video_path", "file_path"):
        raw = str(info.get(key) or "").strip()
        if raw and is_artifact_valid(resolve_data_path(raw)):
            candidate = raw
            break
    if not candidate:
        expected = os.path.join(downloads_dir, source.get("clip_file") or "")
        if source.get("clip_file") and is_artifact_valid(expected):
            candidate = expected
    if candidate:
        clip["video"] = candidate
    timeline_ops.save_video_config(config_path, video_config)

    warnings = []
    cleared = False
    try:
        cleared = _clear_video_cache(song)
    except Exception as exc:  # noqa: BLE001 - 清快取標記失敗不該讓「已換源」回滾
        warnings.append(f"清除影片快取標記失敗（下次下載仍會重下，不影響配源）：{exc}")
    item = _timeline_extra_item(
        clip, target_index, downloads_dir, cache_index, save_paths)
    item["cache_cleared"] = cleared
    if warnings:
        item["warnings"] = warnings
    return item


def set_local_video(save_paths, clip_id, path, *, section="main") -> dict:
    """把某一首的影片換成本機檔案（手動指定來源；不改下載器配源）。

    實作已收斂到 `core.clip_edit_ops.set_video_file`（讀檔→改→原子寫回），這裡只保留
    `settings` 這一側的舊入口，避免兩個地方各寫一套存檔讀寫。
    """
    from core import clip_edit_ops

    return clip_edit_ops.set_video_file(save_paths, section, clip_id, path)


# --------------------------------------------------------------------- 7. 畫面渲染參數
#
# 鍵的來源（2026-12-10 逐行核對 `core/export_ops.py`，不是猜的）：
# - `VIDEO_RES`／`VIDEO_BITRATE`／`VIDEO_TRANS_ENABLE`／`VIDEO_TRANS_TIME` 是
#   `_render_params()` 真的會讀的四個鍵，讀完交給 `render_cpu.global_render_signature`
#   當「換了就要整批重渲」的判據。
# - 編碼器：`_render_params()` 現在會讀 `VIDEO_ENCODER`——strip 後非空、且落在
#   `allowed_encoders()` 內才算「使用者點名」，此時它產的 `encoder_param` 是
#   `{"hwaccel": True, "codec": <名>, "brand": …}`；空字串／不認識的名字＝自動，
#   `encoder_param` 只有 `hwaccel=False`、沒有 codec，交給 `detect_hw_encoder()` 實探。
#   判據在 `core.ffmpeg.resolve_encoder`（`hwaccel and codec` 兩個都給才生效）。
# - 亮度：**`global_config.yaml` 沒有亮度鍵**（`VIDEO_BRIGHTNESS` 是死鍵，已刪）。
#   真正進成片的是存檔 `customization.json` 的 `darkness`（`export_ops._inspect` 讀
#   `preview.load_style_config`，`render_cpu.global_render_signature` 與各段
#   `eq=brightness=` 都用它），所以它歸第 8 節的 `update_customization`，不在這裡。
# 結論：本節只負責「嚴格驗證＋落盤＋不丟別的鍵」，一個鍵都不多抄。

# 碼率上限的理由：舊 `st_pages/6_Compostie_Videos.py` 的自訂碼率輸入框就是 1000～20000
# （`st.number_input("输入自定义码率 (kbps)", 1000, 20000, None, 100)`）；1080p60 的來源
# 再往上加只會讓成片暴肥，畫質差異已經看不出來，而過低的碼率一定糊掉。
RENDER_BITRATE_RANGE = (1000, 20000)
# 空字串＝「自動」：交給渲染器自己實探（`detect_hw_encoder` 依 `HW_ENCODERS` 的優先序）。
AUTO_ENCODER = ""

DEFAULT_RENDER = {
    "resolution": (1920, 1080),
    "bitrate": 5000,
    "trans_enabled": True,
    "trans_duration": 0.0,
    "encoder": AUTO_ENCODER,
}

# 對外鍵 → global_config.yaml 的鍵（一對一；寫回只覆蓋這五個）。
# `brightness`／`VIDEO_BRIGHTNESS` 刻意不在這裡：背景亮度是存檔 `customization.json`
# 的 `darkness`（第 8 節），寫進 global_config 只會被渲染器忽略，等於騙人。
_RENDER_CONFIG_KEYS = {
    "resolution": "VIDEO_RES",
    "bitrate": "VIDEO_BITRATE",
    "trans_enabled": "VIDEO_TRANS_ENABLE",
    "trans_duration": "VIDEO_TRANS_TIME",
    "encoder": "VIDEO_ENCODER",
}


def _render_fail(message: str) -> CoreError:
    return CoreError("render_settings_invalid", message)


def allowed_encoders() -> list[str]:
    """可以寫進 `VIDEO_ENCODER` 的編碼器名（唯一真源：`core.variables` 的總表）。

    這裡不另抄一份名單：`ENCODER_BY_CODEC`（＝`HW_ENCODERS` 的字典視圖，含兩個軟編檔）
    為主，`SOFTWARE_ENCODERS` 補上表裡沒有的軟編碼器。換 ffmpeg 構建或加一個編碼器時
    只需要改 `core/variables.py`，本檔與頁面都不用動。

    注意這是「**認得**的名字」，不是「本機現在跑得動的名字」：後者要實探（見
    `render_encoder_choices`）。校驗用前者，避免使用者在沒有該顯卡的機器上存了一個
    名字就被擋下來（存檔可以帶著走，渲染時 `ffmpeg` 會自己報錯到失敗清單）。
    """
    codecs = list(ENCODER_BY_CODEC)
    codecs += [codec for codec in SOFTWARE_ENCODERS if codec not in codecs]
    return codecs


def _encoder_label(codec: str, name: str, *, kind: str) -> str:
    """編碼器選項的顯示文字（硬件帶品牌；軟件不帶）。"""
    brand = (ENCODER_BY_CODEC.get(codec) or {}).get("brand")
    suffix = f"，{brand}" if brand else ""
    return f"【{kind}】{name}（{codec}{suffix}）"


def render_encoder_choices(saved: str = "") -> list[dict]:
    """④ 匯出頁「編碼器」下拉的選項：`[{"codec", "label"}]`，第一項恆為「自動」。

    **呼叫契約（重要）**：本函式會叫 `core.ffmpeg.probe_hw_encoders()`——它對每個候選
    真的編一幀（進程級快取，但第一次仍會 spawn ffmpeg）。所以 UI 只能在
    `await widgets.run_task(...)` 裡呼叫，**嚴禁**在頁面構建期同步跑。

    選項只有三類：
    1. `""`＝「自動（按本機實探最優）」；
    2. `probe_hw_encoders()` 實探通過的硬體編碼器（沒裝的顯卡、macOS 專屬的
       VideoToolbox 在 Windows 上都不會出現）；
    3. `HW_ENCODERS` 裡 `software=True` 的軟體編碼器（libx264／libx265，永遠在列）。

    `saved` 是「目前存檔裡已保存的編碼器名」（呼叫端傳 `read_render_settings()["encoder"]`）：
    它若不在本機可用清單裡（換了機器、拔了顯卡、存檔來自別台），仍會保留一項並標註
    「（本機目前不可用）」，避免下拉因為值沒有對應選項而整條變空、也讓使用者看得出
    自己存了什麼。`saved` 留空＝不需要這個補位項。
    """
    from core.ffmpeg import probe_hw_encoders  # 延遲 import：這裡會 spawn ffmpeg

    choices = [{"codec": AUTO_ENCODER, "label": "自動（按本機實探最優）"}]
    listed = {AUTO_ENCODER}
    for codec, name in list(probe_hw_encoders() or []):
        codec = str(codec or "").strip()
        if not codec or codec in listed:
            continue
        listed.add(codec)
        choices.append({"codec": codec, "label": _encoder_label(codec, name, kind="硬件")})
    for row in HW_ENCODERS:
        if not row.get("software") or row["codec"] in listed:
            continue
        listed.add(row["codec"])
        choices.append({"codec": row["codec"],
                        "label": _encoder_label(row["codec"], row["name"], kind="軟件")})
    leftover = str(saved or "").strip()
    if leftover and leftover not in listed:
        name = (ENCODER_BY_CODEC.get(leftover) or {}).get("name") or leftover
        choices.append({"codec": leftover,
                        "label": f"【已保存】{name}（{leftover}）——（本機目前不可用）"})
    return choices


def _read_resolution(value) -> list[int]:
    """`VIDEO_RES` 的讀取退讓與 `export_ops._render_params` 同一個（壞了就是 1920×1080）。

    唯一刻意不一樣的地方：字串形式的 `VIDEO_RES`（例如手改成 `"1280x720"`）直接當壞值。
    `export_ops` 的 `list(resolution)` 會把字串拆成字元，算出 (1, 2) 這種假分辨率；
    這裡回退讓值，讓表單顯示一個能用的數字，而不是把 1×2 當成生效值。
    """
    if isinstance(value, (str, bytes)):
        return list(DEFAULT_RENDER["resolution"])
    try:
        values = list(value)
        return [int(values[0]), int(values[1])]
    except (TypeError, ValueError, IndexError):
        return list(DEFAULT_RENDER["resolution"])


def _read_number(value, caster, fallback):
    """讀數字欄位；`0`／空值／壞字串的退讓與 `export_ops` 的 `or 預設值` 同一個語義。"""
    try:
        return caster(value or fallback)
    except (TypeError, ValueError):
        return caster(fallback)


def read_render_settings() -> dict:
    """讀目前生效的畫面渲染參數（純讀，不寫檔）。

    回傳（鍵名與型別可以直接餵回 `apply_render_settings`）：
        {
          "resolution": [1920, 1080],   # VIDEO_RES，兩個正整數
          "bitrate": 5000,              # VIDEO_BITRATE（kbps）
          "trans_enabled": True,        # VIDEO_TRANS_ENABLE
          "trans_duration": 1.5,        # VIDEO_TRANS_TIME（秒，≥ 0）
          "encoder": "",                # VIDEO_ENCODER；""＝自動（渲染器實探）
        }

    缺鍵／壞值的退讓值與 `export_ops._render_params()` 完全相同（1920×1080、5000 kbps、
    過渡開、0 秒），因為本函式要回報的是「渲染器實際會用的值」，不是「檔案寫得多漂亮」。
    擋壞值是 `apply_render_settings` 的事，讀不擋。

    這裡**沒有亮度**：背景亮度的唯一真源是存檔 `customization.json` 的 `darkness`
    （`read_customization`／`update_customization`）。`VIDEO_BRIGHTNESS` 是已刪除的死鍵。
    """
    config = _read_config_guarded()
    return {
        "resolution": _read_resolution(config.get("VIDEO_RES")),
        "bitrate": _read_number(config.get("VIDEO_BITRATE"), int, DEFAULT_RENDER["bitrate"]),
        "trans_enabled": bool(config.get("VIDEO_TRANS_ENABLE", True)),
        "trans_duration": _read_number(config.get("VIDEO_TRANS_TIME"), float,
                                       DEFAULT_RENDER["trans_duration"]),
        "encoder": str(config.get("VIDEO_ENCODER") or "").strip(),
    }


def _require_int(value, label: str) -> int:
    """整數欄位（bool 不算整數；1920.0 這種等值浮點收成 1920，1920.5 直接擋）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _render_fail(f"{label}必須是整數，讀到 {value!r}")
    if float(value) != int(value):
        raise _render_fail(f"{label}必須是整數，讀到 {value!r}")
    return int(value)


def _require_number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _render_fail(f"{label}必須是數字，讀到 {value!r}")
    return float(value)


def _validate_render(params: dict) -> dict:
    """驗證並正規化一份（可只含部分鍵的）畫面參數；不合法一律 CoreError，不靜默修正。"""
    unknown = sorted(key for key in params if key not in _RENDER_CONFIG_KEYS)
    if unknown:
        raise _render_fail("不認識的畫面參數：" + "、".join(unknown)
                           + "；可用的鍵是 " + "、".join(_RENDER_CONFIG_KEYS))
    if not params:
        raise _render_fail("沒有任何畫面參數要寫入")

    normalized = {}
    if "resolution" in params:
        value = params["resolution"]
        if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
            raise _render_fail(f"分辨率必須是（寬, 高）兩個正整數，讀到 {value!r}")
        if len(value) != 2:
            raise _render_fail(f"分辨率必須剛好兩個數字（寬、高），讀到 {len(value)} 個")
        pair = [_require_int(item, "分辨率的寬高") for item in value]
        for item in pair:
            if item <= 0:
                raise _render_fail(f"分辨率必須是正整數，讀到 {item}")
        normalized["resolution"] = pair

    if "bitrate" in params:
        bitrate = _require_int(params["bitrate"], "碼率")
        low, high = RENDER_BITRATE_RANGE
        if not low <= bitrate <= high:
            raise _render_fail(f"碼率必須介於 {low}～{high} kbps（讀到 {bitrate}）")
        normalized["bitrate"] = bitrate

    if "trans_enabled" in params:
        if not isinstance(params["trans_enabled"], bool):
            raise _render_fail("過渡開關必須是布林值（true／false），讀到 "
                               f"{params['trans_enabled']!r}")
        normalized["trans_enabled"] = params["trans_enabled"]

    if "trans_duration" in params:
        duration = _require_number(params["trans_duration"], "過渡時長")
        if duration < 0:
            raise _render_fail(f"過渡時長不可為負（讀到 {duration} 秒）")
        normalized["trans_duration"] = duration

    if "encoder" in params:
        encoder = params["encoder"]
        if not isinstance(encoder, str):
            raise _render_fail(f"編碼器要寫編碼器名（字串），讀到 {type(encoder).__name__}")
        encoder = encoder.strip()
        allowed = allowed_encoders()
        if encoder and encoder not in allowed:
            raise _render_fail(f"不支援的編碼器【{encoder}】；可選：自動、"
                               + "、".join(allowed))
        normalized["encoder"] = encoder

    return normalized


def apply_render_settings(params: dict) -> dict:
    """驗證後把畫面渲染參數寫回 `global_config.yaml`，回傳寫入後的 `read_render_settings()`。

    寫回方式（刻意不用「只寫自己的片段」）：先用 `core.paths.read_global_config` 讀整份，
    只覆蓋 `_RENDER_CONFIG_KEYS` 這五個鍵，再整份交給 `core.paths.write_global_config`。
    `DATA_ROOT`／`DOWNLOADER`／`SEARCH_*` 這些無關鍵因此一個都不會掉。
    注意 `write_global_config` 是 yaml.dump 整份重寫，**既有註解不會保留**——那是
    `core/paths.py` 的既有行為（本任務不可改 paths.py），不是本函式新引入的。

    寫回前順手 `updated.pop("VIDEO_BRIGHTNESS", None)`：這個鍵是已刪除的死鍵（渲染器從
    來不讀它），舊存檔／舊版本殘留下來只會讓人以為亮度在這裡調，所以一次寫回就清乾淨。

    接受部分鍵：只給 `{"bitrate": 8000}` 就只改碼率。不合法（分辨率不是兩個正整數、
    碼率超出 `RENDER_BITRATE_RANGE`、過渡時長 < 0、編碼器不在 `allowed_encoders()`、
    `params` 不是映射、有不認識的鍵——含已刪除的 `brightness`）一律
    `CoreError("render_settings_invalid", 人話)`，且**一個字都不寫進檔案**。
    寫檔失敗 → `CoreError("render_settings_write_failed", 人話)`。

    背景亮度不在這裡：它住在存檔 `customization.json` 的 `darkness`，入口是
    `update_customization(save_paths, {"darkness": …})`（第 8 節）。
    """
    if not isinstance(params, dict):
        raise _render_fail(f"畫面參數必須是一個映射（dict），讀到 {type(params).__name__}")
    normalized = _validate_render(params)

    config = _read_config_guarded()
    updated = dict(config)
    for key, value in normalized.items():
        updated[_RENDER_CONFIG_KEYS[key]] = value
    # 死鍵清理：舊存檔殘留的 VIDEO_BRIGHTNESS 不再有任何消費者，寫回時一併移除。
    updated.pop("VIDEO_BRIGHTNESS", None)
    try:
        write_global_config(updated)
    except (OSError, ValueError) as exc:
        raise CoreError("render_settings_write_failed", f"畫面參數寫回失敗：{exc}") from exc
    # 回傳重新從檔案讀回來的值：寫入是否真的落盤，這裡再看一次（不是回傳入參）。
    return read_render_settings()


# --------------------------------------------------------------------- 7b. 音訊響度均衡（2-pass EBU R128）
#
# 這一節只碰 `global_config.yaml` 的四個鍵，其餘（含 `VIDEO_*`、下載器、`ui`）原樣保留：
# - `AUDIO_LOUDNORM_ENABLE`：總開關。關閉時 `render_all_video_clips` 不量測、不套濾鏡。
# - `AUDIO_LOUDNORM_I`／`AUDIO_LOUDNORM_TP`／`AUDIO_LOUDNORM_LRA`：Pass 1 量測與 Pass 2
#   濾鏡共用的目標值（LUFS／dBTP／LU）。範圍與 `core.ffmpeg` 的預設值對齊；超出範圍的
#   值寫進去只會被 ffmpeg 拒掉或產生不像話的增益，所以寫入前就擋。
#
# 讀不擋、寫才擋（與第 7 節同一個口徑）：`read_audio_settings` 缺鍵／壞值回預設，
# 讓渲染器永遠拿得到一組可用的數字；`apply_audio_settings` 嚴格校驗，越界／非數字
# 一律 `CoreError("audio_settings_invalid")`，且一個字都不寫進檔案。

DEFAULT_AUDIO = {
    "enabled": True,
    "target_i": -14.0,
    "target_tp": -1.5,
    "target_lra": 11.0,
}
AUDIO_LOUDNORM_I_RANGE = (-24.0, -5.0)
AUDIO_LOUDNORM_TP_RANGE = (-9.0, 0.0)
AUDIO_LOUDNORM_LRA_RANGE = (1.0, 20.0)
# 對外鍵 → global_config.yaml 的鍵（一對一；寫回只覆蓋這四個）。
_AUDIO_CONFIG_KEYS = {
    "enabled": "AUDIO_LOUDNORM_ENABLE",
    "target_i": "AUDIO_LOUDNORM_I",
    "target_tp": "AUDIO_LOUDNORM_TP",
    "target_lra": "AUDIO_LOUDNORM_LRA",
}
_AUDIO_RANGES = {
    "target_i": AUDIO_LOUDNORM_I_RANGE,
    "target_tp": AUDIO_LOUDNORM_TP_RANGE,
    "target_lra": AUDIO_LOUDNORM_LRA_RANGE,
}


def _audio_fail(message: str) -> CoreError:
    return CoreError("audio_settings_invalid", message)


def _read_audio_number(value, key: str) -> float:
    """讀單一數值鍵：缺鍵／bool／非數字／非有限值／越界都回預設（讀不擋）。"""
    default = DEFAULT_AUDIO[key]
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    low, high = _AUDIO_RANGES[key]
    return number if low <= number <= high else default


def read_audio_settings() -> dict:
    """讀目前生效的音訊響度設定（純讀，不寫檔）。

    回傳：
        {
          "enabled": True,        # AUDIO_LOUDNORM_ENABLE
          "target_i": -14.0,      # AUDIO_LOUDNORM_I（LUFS，[-24, -5]）
          "target_tp": -1.5,      # AUDIO_LOUDNORM_TP（dBTP，[-9, 0]）
          "target_lra": 11.0,     # AUDIO_LOUDNORM_LRA（LU，[1, 20]）
        }

    缺鍵或非法值（型別不對、非有限數、超出上面範圍）逐鍵回預設；`global_config.yaml`
    缺檔／壞檔也回整組預設——這是渲染路徑的讀取，不能因為設定檔壞掉就讓整批匯出停擺。
    """
    try:
        config = _read_config_guarded()
    except CoreError:
        return dict(DEFAULT_AUDIO)
    enabled = config.get(_AUDIO_CONFIG_KEYS["enabled"])
    return {
        "enabled": enabled if isinstance(enabled, bool) else DEFAULT_AUDIO["enabled"],
        "target_i": _read_audio_number(config.get(_AUDIO_CONFIG_KEYS["target_i"]),
                                       "target_i"),
        "target_tp": _read_audio_number(config.get(_AUDIO_CONFIG_KEYS["target_tp"]),
                                        "target_tp"),
        "target_lra": _read_audio_number(config.get(_AUDIO_CONFIG_KEYS["target_lra"]),
                                         "target_lra"),
    }


def _require_audio_number(value, label: str, low: float, high: float) -> float:
    """嚴格校驗單一目標值：bool／非數字／非有限值／越界都丟 CoreError（寫入前擋）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _audio_fail(f"{label}必須是數字，讀到 {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise _audio_fail(f"{label}必須是有限數字，讀到 {value!r}")
    if not low <= number <= high:
        raise _audio_fail(f"{label}必須介於 {low:g}～{high:g}（讀到 {number:g}）")
    return number


def apply_audio_settings(enabled=None, target_i=None, target_tp=None,
                         target_lra=None) -> dict:
    """驗證後把音訊響度設定寫回 `global_config.yaml`，回傳更新後的 `read_audio_settings()`。

    - `None` 表示沿用目前值（只改有傳的欄位）。
    - 寫回方式與第 7 節相同：先用 `core.paths.read_global_config` 讀整份，只覆蓋
      `_AUDIO_CONFIG_KEYS` 的四個鍵，再整份交給 `core.paths.write_global_config`；
      `DATA_ROOT`／`DOWNLOADER`／`VIDEO_*`／`ui` 等無關鍵一個都不會掉。
      （`write_global_config` 是 yaml.dump 整份重寫，既有註解不保留——`core/paths.py`
      的既有行為，不是本函式新引入的。）
    - 嚴格校驗：`enabled` 非 bool、目標值非數字或超出 `AUDIO_*_RANGE` →
      `CoreError("audio_settings_invalid", 人話)`，且一個字都不寫進檔案。
    - 寫檔失敗 → `CoreError("audio_settings_write_failed", 人話)`。
    - 四個參數都沒給＝不寫檔，直接回目前值。
    """
    changes: dict = {}
    if enabled is not None:
        if not isinstance(enabled, bool):
            raise _audio_fail(f"響度均衡開關必須是布林值（true／false），讀到 {enabled!r}")
        changes["enabled"] = enabled
    for key, value, label in (
            ("target_i", target_i, "目標響度 I"),
            ("target_tp", target_tp, "真峰值上限 TP"),
            ("target_lra", target_lra, "動態範圍 LRA")):
        if value is None:
            continue
        low, high = _AUDIO_RANGES[key]
        changes[key] = _require_audio_number(value, label, low, high)

    if not changes:
        return read_audio_settings()

    config = _read_config_guarded()
    updated = dict(config)
    for key, value in changes.items():
        updated[_AUDIO_CONFIG_KEYS[key]] = value
    try:
        write_global_config(updated)
    except (OSError, ValueError) as exc:
        raise CoreError("audio_settings_write_failed",
                        f"音訊響度設定寫回失敗：{exc}") from exc
    # 回傳重新從檔案讀回來的值：寫入是否真的落盤，這裡再看一次（不是回傳入參）。
    return read_audio_settings()


# --------------------------------------------------------------------- 8. 樣式／文本渲染參數
#
# 這一節是 ③ 剪輯「樣式」tab 的存檔層：存檔的 `customization.json`（schema.Customization）。
# 真正會被渲染器讀到的位置（逐行核對 `core/preview.py::base_render_config` 第 156～187 行）：
# - 字體／字號／描邊 → `styleConfig.<段>.font`／`.size`／`.stroke.enable`／`.stroke.width`
# - 水平／垂直對齊 → `layoutConfig.<段>.AlignConfig.horizontal`／`.vertical`
# 段名：main 用 `content`、片頭／片尾（intro／ending）共用 `intro`。
#
# 校驗區間刻意與 `core/text_render.resolve_text_style_params` 的夾取範圍對齊
# （font_size 夾在 10～140、stroke_width 夾在 0～12）：超出範圍的值就算寫進存檔也不會生效，
# 不如在寫入前擋下來，讓使用者知道真正會被畫出來的是什麼。
#
# 背景亮度（`darkness`）同一個入口：渲染器在 `preview`／`render_cpu` 用
# `shift = int(round(darkness * 255))` 把它換成 `eq=brightness` 的加值，ffmpeg 的
# `eq=brightness` 只吃 -1..1，所以區間就取 [-1.0, 1.0]，0 代表「不修改」。

TEXT_FONT_SIZE_RANGE = (10, 140)
TEXT_STROKE_WIDTH_RANGE = (0, 12)
DARKNESS_RANGE = (-1.0, 1.0)
TEXT_H_ALIGNS = ("left", "center", "right")
TEXT_V_ALIGNS = ("top", "center", "bottom")
# `section` 收存檔的軌道名（main／intro／ending），也接受已正規化過的段名（content／intro）。
TEXT_SECTION_KEYS = {"main": "content", "content": "content", "intro": "intro", "ending": "intro"}
# 可寫的 flat 鍵；`darkness` 是存檔根節點上的鍵（不屬於 styleConfig／layoutConfig）。
TEXT_PATCH_KEYS = ("section", "font", "size", "stroke_enable", "stroke_width",
                   "horizontal", "vertical", "darkness")


def _text_fail(message: str) -> CoreError:
    return CoreError("customization_invalid", message)


def fonts_dir() -> str:
    """字體目錄（`assets/fonts`）：與 `core.clip_edit_ops` 畫評論圖時解析的是同一個路徑。"""
    return resolve_app_path(font_path)


def available_fonts() -> list[str]:
    """可用字體檔名清單（`.otf`／`.ttf`／`.ttc`，排序）。

    **UI 不准自己掃目錄**（`ui_nicegui/` 禁檔案 I/O）：字體下拉的選項一律問這支。
    路徑錨在 `APP_ROOT`，不依賴 cwd；延遲 import `core.text_render` 是因為它會背 PIL，
    `settings show` 這種唯讀 CLI 不該為了一份清單拉起影像庫。
    """
    from core import text_render  # 延遲 import：text_render 會背 PIL

    return text_render.list_available_fonts(fonts_dir())


def text_section_key(section) -> str:
    """`main`／`intro`／`ending` → `customization.json` 的樣式段（`content`／`intro`）。"""
    key = str(section or "").strip().lower()
    if key in TEXT_SECTION_KEYS:
        return TEXT_SECTION_KEYS[key]
    raise _text_fail(f"不認識的片段段別【{section}】；只接受 main／intro／ending")


def read_customization(save_paths) -> dict:
    """讀存檔的 `customization.json`（純讀；缺檔／壞檔一律 CoreError，不靜默回空 dict）。

    回傳整份樣式 dict（`themes`、`darkness`、`position`、`styleConfig`、`layoutConfig`…），
    鍵名與 `core.schema.Customization` 一致，原檔有哪些鍵就回哪些鍵（不做補鍵、不改寫）。

    錯誤碼：
    - `save_paths` 缺 `custom_style` → `CoreError("save_paths_invalid")`
    - 檔案不存在 → `CoreError("customization_missing")`：這份存檔還沒套模板，要先在
      ② 準備頁「套用模板」建立；本函式**不**代寫一份預設檔。
    - 壞 JSON／讀不到 → `CoreError("customization_unreadable")`
    - 根節點不是映射或已知鍵型別不對 → `CoreError("customization_invalid")`

    為什麼不跟 `core.preview.load_style_config` 一樣回 `{}`：那是監視器預覽的退讓
    （讀不到就照預設畫），本函式是「寫入前的前置讀取」，靜默回空會讓一次保存把整份
    樣式洗成空殼，所以寧可丟錯讓 UI 顯示人話。
    """
    path = (save_paths or {}).get("custom_style") if isinstance(save_paths, dict) else ""
    if not path:
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 customization.json 路徑）")
    try:
        data = load_config(str(path), use_cache=False)
    except FileNotFoundError as exc:
        raise CoreError("customization_missing",
                        f"這份存檔還沒有樣式檔：{path}（請先在 ② 準備套用模板）") from exc
    except (OSError, ValueError) as exc:
        raise CoreError("customization_unreadable", f"樣式檔讀不出來：{exc}") from exc
    if not isinstance(data, dict):
        raise CoreError("customization_invalid",
                        f"樣式檔根節點不是物件（讀到 {type(data).__name__}）")
    errors = schema.validate_customization(data)
    if errors:
        raise CoreError("customization_invalid", "樣式檔格式不對：" + "；".join(errors[:6]))
    return data


def text_render_params(customization, *, section: str = "main") -> dict:
    """從樣式 dict 抽出「目前這一版」的文本渲染參數，補上渲染器實際會用的預設值。

    回傳可直接餵回 `update_customization()` 的 flat dict：
        {"section": "content", "font": "SOURCEHANSANSSC-BOLD.OTF", "size": 29,
         "stroke_enable": False, "stroke_width": 0,
         "horizontal": "left", "vertical": "top"}

    預設值與 `core/preview.base_render_config` 逐鍵相同（字號 main 29／片頭片尾 44、
    沒指定字體用 `variables.ui_font_path` 的檔名、描邊關、左對齊、上對齊），所以 UI 顯示
    的就是渲染器真正在用的值，畫面不必再寫死一份預設。壞值一律退讓成預設（讀不擋）。
    """
    key = text_section_key(section)
    cfg = customization if isinstance(customization, dict) else {}
    styles = cfg.get("styleConfig")
    layouts = cfg.get("layoutConfig")
    st = (styles or {}).get(key) if isinstance(styles, dict) else {}
    ly = (layouts or {}).get(key) if isinstance(layouts, dict) else {}
    st = st if isinstance(st, dict) else {}
    ly = ly if isinstance(ly, dict) else {}
    stroke = st.get("stroke")
    align = ly.get("AlignConfig")
    stroke = stroke if isinstance(stroke, dict) else {}
    align = align if isinstance(align, dict) else {}
    return {
        "section": key,
        "font": str(st.get("font") or "").strip() or os.path.basename(ui_font_path),
        "size": _read_number(st.get("size"), int, 29 if key == "content" else 44),
        "stroke_enable": bool(stroke.get("enable")),
        "stroke_width": _read_number(stroke.get("width"), int, 0),
        "horizontal": str(align.get("horizontal") or "left"),
        "vertical": str(align.get("vertical") or "top"),
    }


def _text_int(value, label: str, low: int, high: int) -> int:
    """整數字（bool 不算；`32.0` 收成 32，`32.5` 直接擋），並檢查閉區間。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) != int(value):
        raise _text_fail(f"{label}必須是整數，讀到 {value!r}")
    number = int(value)
    if not low <= number <= high:
        raise _text_fail(f"{label}必須介於 {low}～{high}（讀到 {number}）")
    return number


def _validate_customization_patch(patch) -> dict:
    """驗證並正規化 flat 的樣式 patch；不合法一律 `CoreError("customization_invalid")`。"""
    if not isinstance(patch, dict):
        raise _text_fail(f"樣式參數必須是一個映射（dict），讀到 {type(patch).__name__}")
    unknown = sorted(key for key in patch if key not in TEXT_PATCH_KEYS)
    if unknown:
        raise _text_fail("不認識的樣式參數：" + "、".join(unknown)
                         + "；可用的鍵是 " + "、".join(TEXT_PATCH_KEYS))
    if not any(key in patch for key in TEXT_PATCH_KEYS if key != "section"):
        raise _text_fail("沒有任何樣式參數要寫入")

    normalized = {"section": text_section_key(patch.get("section", "main"))}
    if "font" in patch:
        raw = patch["font"]
        if not isinstance(raw, str) or not raw.strip():
            raise _text_fail(f"字體要填字體檔名，讀到 {raw!r}")
        fonts = available_fonts()
        # Windows 檔名不分大小寫：比對用小寫，寫回用清單裡的原始檔名（渲染器才找得到）
        canonical = {name.lower(): name for name in fonts}
        match = canonical.get(raw.strip().lower())
        if match is None:
            raise _text_fail(f"不支援的字體【{raw.strip()}】；可用字體："
                             + ("、".join(fonts) if fonts else "（assets/fonts 下沒有字體檔）"))
        normalized["font"] = match
    if "size" in patch:
        low, high = TEXT_FONT_SIZE_RANGE
        normalized["size"] = _text_int(patch["size"], "字號", low, high)
    if "stroke_enable" in patch:
        if not isinstance(patch["stroke_enable"], bool):
            raise _text_fail("描邊開關必須是布林值（true／false），讀到 "
                             f"{patch['stroke_enable']!r}")
        normalized["stroke_enable"] = patch["stroke_enable"]
    if "stroke_width" in patch:
        low, high = TEXT_STROKE_WIDTH_RANGE
        normalized["stroke_width"] = _text_int(patch["stroke_width"], "描邊線寬", low, high)
    if "horizontal" in patch:
        value = str(patch["horizontal"] or "").strip().lower()
        if value not in TEXT_H_ALIGNS:
            raise _text_fail(f"水平對齊只能是 {'／'.join(TEXT_H_ALIGNS)}"
                             f"（讀到 {patch['horizontal']!r}）")
        normalized["horizontal"] = value
    if "vertical" in patch:
        value = str(patch["vertical"] or "").strip().lower()
        if value not in TEXT_V_ALIGNS:
            raise _text_fail(f"垂直對齊只能是 {'／'.join(TEXT_V_ALIGNS)}"
                             f"（讀到 {patch['vertical']!r}）")
        normalized["vertical"] = value
    if "darkness" in patch:
        raw = patch["darkness"]
        # bool 是 int 的子類：不擋的話 True 會被寫成 1.0，亮度直接跳到上限
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise _text_fail(f"背景亮度必須是數字（-1.0～1.0），讀到 {raw!r}")
        low, high = DARKNESS_RANGE
        if not low <= float(raw) <= high:
            raise _text_fail(f"背景亮度必須介於 {low}～{high}（讀到 {raw}）")
        normalized["darkness"] = float(raw)
    return normalized


def _customization_patch(normalized: dict) -> dict:
    """flat 參數 → `customization.json` 的 `styleConfig`／`layoutConfig` 片段（＋`darkness`）。

    只帶「有給的鍵」：`stroke` 只在使用者有改開關／線寬時才出現，讓深度合併保留原來的
    `stroke.color`；沒改的字體／字號也一樣不會被覆寫。`darkness` 是存檔根節點上的鍵，
    直接放在 patch 頂層（`preview`／`render_cpu` 就是從根節點讀它）。
    """
    section = normalized["section"]
    style, align = {}, {}
    if "font" in normalized:
        style["font"] = normalized["font"]
    if "size" in normalized:
        style["size"] = normalized["size"]
    stroke = {}
    if "stroke_enable" in normalized:
        stroke["enable"] = normalized["stroke_enable"]
    if "stroke_width" in normalized:
        stroke["width"] = normalized["stroke_width"]
    if stroke:
        style["stroke"] = stroke
    if "horizontal" in normalized:
        align["horizontal"] = normalized["horizontal"]
    if "vertical" in normalized:
        align["vertical"] = normalized["vertical"]
    patch = {}
    if style:
        patch["styleConfig"] = {section: style}
    if align:
        patch["layoutConfig"] = {section: {"AlignConfig": align}}
    if "darkness" in normalized:
        patch["darkness"] = normalized["darkness"]
    return patch


def update_customization(save_paths, patch) -> dict:
    """把文本渲染參數寫進存檔的 `customization.json`，回傳寫入後的完整樣式 dict。

    `patch` 是 flat 映射，可用的鍵：`section`（main／intro／ending，省略＝main）、
    `font`、`size`、`stroke_enable`、`stroke_width`、`horizontal`、`vertical`、`darkness`。
    只給 `{"size": 32}` 就只改主片字號；只給 `{"darkness": -0.2}` 就只改背景亮度。
    `position` 與沒 patch 到的 `styleConfig`／`layoutConfig` 欄位（含深層的
    `stroke.color`、`AlignConfig` 其他鍵）一個都不動。`section` 會映射到
    `styleConfig.content`（main）或 `styleConfig.intro`（片頭片尾），與
    `core/preview.base_render_config` 同一個映射；`darkness` 是存檔根節點上的鍵。

    合併／`themes` 的 `custom_` 前綴／`.bak` 備份／原子寫入全部委派
    `theme_jobs.update_customization_file`（本函式不重寫合併邏輯，也不自己開檔）。
    `themes` 原本是 `mmj` 會變 `custom_mmj`；已是 `custom_xxx` 不重複疊加。

    驗證（不通過一律 `CoreError("customization_invalid")`，**原檔與 `.bak` 都不會被動到**）：
    - `patch` 不是映射、有不認識的鍵、除了 `section` 外一個樣式鍵都沒有
    - 字體不在 `available_fonts()` 內（比對不分大小寫，寫回清單裡的原始檔名）
    - 字號不是 `TEXT_FONT_SIZE_RANGE`（10～140）內的整數
    - 描邊線寬不是 `TEXT_STROKE_WIDTH_RANGE`（0～12）內的整數
    - 水平對齊不在 left／center／right、垂直對齊不在 top／center／bottom
    - 描邊開關不是布林值
    - `darkness` 不是數字或超出 `DARKNESS_RANGE`（-1.0～1.0）

    檔案層錯誤碼與 `read_customization`／`theme_jobs.update_customization_file` 相同
    （`save_paths_invalid`／`customization_missing`／`customization_unreadable`／
    `customization_write_failed`）。
    """
    if not isinstance(save_paths, dict) or not save_paths.get("custom_style"):
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 customization.json 路徑）")
    normalized = _validate_customization_patch(patch)
    return theme_jobs.update_customization_file(
        str(save_paths["custom_style"]), _customization_patch(normalized))


def save_youtube_cookies(raw: bytes) -> str:
    """把使用者上傳的 YouTube cookies.txt 存到本機 cred_datas/youtube_cookies.txt，回傳絕對路徑。"""
    if not isinstance(raw, (bytes, bytearray)) or not raw.strip():
        raise _fail("cookies.txt 內容為空，請確認匯出檔案後重試")
    if len(raw) > 2 * 1024 * 1024:
        raise _fail("cookies.txt 超過 2 MB 上限")
    target = resolve_data_path(os.path.join("cred_datas", "youtube_cookies.txt"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as handle:
        handle.write(bytes(raw))
    return target


__all__ = [
    "DOWNLOADER_NAMES",
    "SEARCH_MAX_RESULTS_RANGE",
    "SEARCH_SCAN_PAGES_RANGE",
    "SEARCH_CONCURRENCY_RANGE",
    "DOWNLOAD_CONCURRENCY_RANGE",
    "RENDER_BITRATE_RANGE",
    "AUTO_ENCODER",
    "allowed_encoders",
    "render_encoder_choices",
    "read_render_settings",
    "apply_render_settings",
    "TEXT_FONT_SIZE_RANGE",
    "TEXT_STROKE_WIDTH_RANGE",
    "DARKNESS_RANGE",
    "TEXT_H_ALIGNS",
    "TEXT_V_ALIGNS",
    "TEXT_SECTION_KEYS",
    "TEXT_PATCH_KEYS",
    "fonts_dir",
    "available_fonts",
    "text_section_key",
    "read_customization",
    "text_render_params",
    "update_customization",
    "read_settings",
    "apply_settings",
    "save_youtube_cookies",
    "downloader_state",
    "bilibili_check_login",
    "bilibili_logout",
    "bilibili_start_qr_login",
    "bilibili_poll_qr_login",
    "list_themes",
    "apply_theme",
    "version_state",
    "apply_versions",
    "regen_resources",
    "list_videos",
    "set_video_source",
    "set_local_video",
]
