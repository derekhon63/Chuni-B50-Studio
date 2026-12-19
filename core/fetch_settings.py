"""抓取設定：純邏輯（C2 由凍結舊倉庫 `utils/fetch_settings.py` 搬入，拔掉 UI）。

只留與 UI 無關的部分：設定讀寫、比較指紋、下載器工廠、憑證狀態。
舊 UI 的三個函式不搬——`bilibili_login_dialog`（掃碼登入對話框）、
`render_fetch_settings`（設定區控件）、`bilibili_logout`（按鈕回呼）；
P5 用 NiceGUI 重寫，放 app_ui/。

簽名與資料格式：
- `settings_from_config(G_config) -> dict`、`settings_fingerprint(settings) -> tuple`、
  `apply_fetch_settings(G_config, settings) -> dict`、`init_downloader(settings) -> Downloader|None`
  簽名與回傳形狀不變（`SETTING_KEYS` 是同一組 18 個鍵；2026-12-12 新增
  `search_concurrency`／`download_concurrency` 兩個並行度設定）。
- `credential_state() -> (bool, float)` 簽名不變；憑證路徑改由 `core.crawler.CREDENTIAL_PATH`
  解析（錨在應用根、不依賴 cwd），不再用 `./cred_datas/...` 這種相對 cwd 的字面量。
- 原本靠 `st.session_state` 傳遞的登入狀態（`bilibili_logged_in` 等）只存在於被移出的
  `render_fetch_settings`；本檔不留隱含狀態，呼叫端要自己保存並在呼叫 `init_downloader`
  前決定是否重建下載器。
- 原本印在 UI 的提示（`st.toast`／`st.error`）改由呼叫端負責：`init_downloader` 對未知
  下載器仍回 `None`（呼叫端據此顯示錯誤），成功時回下載器實例。
"""
import os

from core.crawler import (CREDENTIAL_PATH, create_downloader)
from core.paths import write_global_config

# 同一組設定鍵：讀配置、算指紋、寫回配置都靠它，不要各寫一份
SETTING_KEYS = ('downloader', 'use_proxy', 'proxy_address', 'no_credential', 'download_high_res',
                'use_oauth', 'use_custom_po_token', 'use_auto_po_token', 'po_token', 'visitor_data',
                'use_youtube_api', 'youtube_api_key', 'search_max_results', 'search_scan_pages',
                'search_wait_time', 'youtube_channel',
                'cookies_from_browser', 'cookies_file',
                'search_concurrency', 'download_concurrency')

# 搜尋並行度沒有單一預設：YouTube（yt-dlp）容忍 3 路，B 站風控較嚴只建議 1。
SEARCH_CONCURRENCY_DEFAULTS = {'yt-dlp': 3, 'youtube': 3, 'bilibili': 1}
DEFAULT_DOWNLOAD_CONCURRENCY = 1


def credential_state():
    """B 站凭证文件的 (存在, 修改时间)：登录/登出后据此重建下载器，避免实例仍持有旧凭证"""
    if not os.path.exists(CREDENTIAL_PATH):
        return (False, 0)
    return (True, os.path.getmtime(CREDENTIAL_PATH))


def settings_from_config(G_config) -> dict:
    """从 global_config 读出一份默认设置"""
    downloader = G_config.get('DOWNLOADER', 'bilibili')
    return {
        'downloader': downloader,
        'use_proxy': G_config.get('USE_PROXY', False),
        'proxy_address': G_config.get('PROXY_ADDRESS', '127.0.0.1:7890'),
        'no_credential': G_config.get('NO_BILIBILI_CREDENTIAL', False),
        'download_high_res': G_config.get('DOWNLOAD_HIGH_RES', True),
        'use_oauth': G_config.get('USE_OAUTH', False),
        'use_custom_po_token': G_config.get('USE_CUSTOM_PO_TOKEN', False),
        'use_auto_po_token': G_config.get('USE_AUTO_PO_TOKEN', False),
        'po_token': G_config.get('CUSTOMER_PO_TOKEN', {}).get('po_token', ''),
        'visitor_data': G_config.get('CUSTOMER_PO_TOKEN', {}).get('visitor_data', ''),
        'youtube_channel': G_config.get('YOUTUBE_CHANNEL', '@chunithm_humen'),
        'cookies_from_browser': G_config.get('COOKIES_FROM_BROWSER', ''),
        'cookies_file': G_config.get('COOKIES_FILE', ''),
        'use_youtube_api': G_config.get('USE_YOUTUBE_API', False),
        'youtube_api_key': G_config.get('YOUTUBE_API_KEY', ''),
        'search_max_results': G_config.get('SEARCH_MAX_RESULTS', 5),
        'search_scan_pages': G_config.get('SEARCH_SCAN_PAGES', 2),
        'search_wait_time': G_config.get('SEARCH_WAIT_TIME', [5, 10]),
        'search_concurrency': G_config.get(
            'SEARCH_CONCURRENCY', SEARCH_CONCURRENCY_DEFAULTS.get(downloader, 1)),
        'download_concurrency': G_config.get(
            'DOWNLOAD_CONCURRENCY', DEFAULT_DOWNLOAD_CONCURRENCY),
    }


def settings_fingerprint(settings) -> tuple:
    """控件值与已生效配置的比较指纹：列表统一成元组，避免 [5, 10] 与 (5, 10) 判为不等"""
    fingerprint = []
    for key in SETTING_KEYS:
        value = settings.get(key)
        fingerprint.append(tuple(value) if isinstance(value, list) else value)
    return tuple(fingerprint)


def apply_fetch_settings(G_config, settings) -> dict:
    """把设置字典写回 global_config 并返回更新后的配置"""
    G_config['DOWNLOADER'] = settings['downloader']
    G_config['USE_PROXY'] = settings['use_proxy']
    G_config['PROXY_ADDRESS'] = settings['proxy_address']
    G_config['NO_BILIBILI_CREDENTIAL'] = settings['no_credential']
    G_config['DOWNLOAD_HIGH_RES'] = settings['download_high_res']

    if settings['downloader'] == "yt-dlp":
        G_config['YOUTUBE_CHANNEL'] = settings.get('youtube_channel', '')
        G_config['COOKIES_FROM_BROWSER'] = settings.get('cookies_from_browser', '')
        G_config['COOKIES_FILE'] = settings.get('cookies_file', '')
    elif settings['downloader'] == "youtube":
        G_config['USE_YOUTUBE_API'] = settings['use_youtube_api']
        G_config['YOUTUBE_API_KEY'] = settings['youtube_api_key']
        if not settings['use_youtube_api']:
            G_config['USE_OAUTH'] = settings['use_oauth']
            if not settings['use_oauth']:
                G_config['USE_CUSTOM_PO_TOKEN'] = settings['use_custom_po_token']
                G_config['USE_AUTO_PO_TOKEN'] = settings['use_auto_po_token']
                G_config['CUSTOMER_PO_TOKEN'] = {'po_token': settings['po_token'],
                                                 'visitor_data': settings['visitor_data']}

    G_config['SEARCH_MAX_RESULTS'] = settings['search_max_results']
    G_config['SEARCH_SCAN_PAGES'] = settings['search_scan_pages']
    G_config['SEARCH_WAIT_TIME'] = list(settings['search_wait_time'])
    G_config['SEARCH_CONCURRENCY'] = settings['search_concurrency']
    G_config['DOWNLOAD_CONCURRENCY'] = settings['download_concurrency']
    write_global_config(G_config)
    return G_config


def init_downloader(settings):
    """构造下载器并返回实例；未配置正确的下载器时回 None（由呼叫端负责提示）。

    与原版的差别只在提示：原本的 st.toast／st.error 是 UI 文案，已移出 core。
    呼叫端若要知道 B 站登录账号，直接对回傳实例呼叫 `get_credential_username()`。
    回 None 的语义沿用原版（未知 downloader → 提示后回 None），不改成抛例外，
    以免與 `create_downloader` 自己丟的 ValueError 混在一起。
    """
    if settings.get('downloader') not in ("yt-dlp", "youtube", "bilibili"):
        return None
    return create_downloader(settings)
