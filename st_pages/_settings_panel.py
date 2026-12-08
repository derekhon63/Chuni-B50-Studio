"""設定面板：左側分類導覽 ＋ 右側內容（DSH 設定那種兩欄樣子）。

使用者回饋（2026-12-08 晚，最終版）：
- 「設定」放側欄最左下，按了開彈窗；不要佔流程編號。
- 彈窗左邊一列分類、右邊是選中那類的內容。
- **四個進階工具不要獨立頁面**：內容直接內嵌在設定頁裡，選了就顯示在右側。

所以左側導覽分兩組：
  「設定」＝存檔／曲庫與資料／下載與來源／外觀與模板／關於（右側換內容）；
  「進階工具」＝生成成績圖／逐首搜片與校對／樣式編輯器／編輯 B50（右側內嵌該頁內容，不另開頁）。

內嵌做法（`_render_embedded_page`）：把舊頁原始碼重新執行在設定頁的容器裡，並在執行期間
暫時換掉幾個會「跳出去」的 API：
- `st.set_page_config` → 略過（一頁只能呼叫一次，舊頁當年是頁面腳本）；
- `st.switch_page` → 改成一句提示（不再跳頁，避免彈窗內容跑到別的頁面）；
- `st.dialog` → 改成「原地渲染」（彈窗裡不能再開彈窗）；
- `st.stop` → 只停止這段內嵌內容（不讓舊頁的守衛把整個設定彈窗打斷）。
舊頁檔案本身不動，所以其他入口（如果還有）行為不變。

這個模組位於頁面腳本層（st_pages/），由 utils.hotload.load_fresh 每次重新執行：
改完存檔、刷新頁面就生效，不必重啟程式。
"""
import os
import types
from pathlib import Path

import streamlit as st

from utils import DataUtils as DU
from utils import SaveChips
from utils import fetch_settings as FS
from utils.PathUtils import load_config, open_file_explorer, read_global_config
from utils.SheetConstantSync import read_sheet_sync_meta, sync_constants_from_sheet

APP_VERSION = "v1.2.6b"

# 設定組：選了 → 右側換內容
CATEGORIES = [
    ("cat:save", "📦　存檔"),
    ("cat:library", "🗂️　曲庫與資料"),
    ("cat:download", "⬇️　下載與來源"),
    ("cat:theme", "🎨　外觀與模板"),
    ("cat:about", "ℹ️　關於"),
]

# 進階工具組：選了 → 右側內嵌該頁內容（不再是獨立頁面）
TOOLS = [
    ("tool:gen_pic", "🧰　生成成績圖", "st_pages/Generate_Pic_Resources.py"),
    ("tool:confirm", "🎞️　逐首搜片與校對", "st_pages/3_Confirm_Videos.py"),
    ("tool:style", "🎨　樣式編輯器", "st_pages/Custom_Video_Style.py"),
    ("tool:b50", "📊　編輯 B50 數據", "st_pages/Make_Custom_Save.py"),
]
TOOL_BY_KEY = {key: (label, page) for key, label, page in TOOLS}

DEFAULT_VIEW = "cat:save"

# 左側導覽：按鈕統一改成「一整列可點」的選單樣式。
# 只作用在 key="settings_nav" 這個容器內（Streamlit 會給容器加 .st-key-settings_nav）。
NAV_CSS = """
<style>
.st-key-settings_nav .nav-group {
    font-size: 0.76rem;
    color: #6b7280;
    letter-spacing: 0.06em;
    margin: 10px 0 4px 10px;
}
.st-key-settings_nav .nav-group:first-child { margin-top: 0; }
.st-key-settings_nav div[data-testid="stButton"] { margin: 0 0 2px 0; }
.st-key-settings_nav button {
    justify-content: flex-start !important;
    text-align: left;
    background: transparent;
    border: none;
    box-shadow: none;
    padding: 9px 12px;
    border-radius: 8px;
    color: inherit;
    font-weight: 400;
    min-height: 0;
}
.st-key-settings_nav button > div,
.st-key-settings_nav button div[data-testid="stMarkdownContainer"] {
    justify-content: flex-start !important;
    text-align: left;
}
.st-key-settings_nav button:hover {
    background: rgba(49, 51, 63, 0.06);
    border: none;
    color: inherit;
}
.st-key-settings_nav button[kind="primary"] {
    background: rgba(49, 51, 63, 0.09);
    color: inherit;
    font-weight: 600;
}
.st-key-settings_nav button p { font-size: 0.95rem; line-height: 1.35; }
/* 內嵌進來的舊頁：標題縮一級，避免和設定彈窗的標題打架 */
[data-testid="stDialog"] .embedded-tool h1,
[data-testid="stDialog"] .embedded-tool h2 { font-size: 1.15rem; margin: 0.2rem 0 0.4rem; }
[data-testid="stDialog"] .settings-body h4 { margin-top: 0; font-size: 1.05rem; }
</style>
"""


# ---------------------------------------------------------------- 共用小工具

def _card(title: str, desc: str = ""):
    """右側內容的一張卡：標題＋一句說明，回傳 container 讓呼叫端往裡放控件。"""
    box = st.container(border=True)
    with box:
        st.markdown(f"#### {title}")
        if desc:
            st.caption(desc)
    return box


def _entry_state():
    return SaveChips.current_save(require=False, with_state=True)


# ---------------------------------------------------------------- 內嵌舊頁

def _render_embedded_page(page_path: str) -> None:
    """把舊頁（原本是獨立 Streamlit 頁面）的內容內嵌渲染在設定頁裡。

    舊頁是「頁面腳本」：頂層直接呼叫 st.*，還會 st.stop() 當守衛、偶爾 st.switch_page() 跳頁、
    甚至 st.set_page_config()。直接 exec 進目前的容器就能顯示，但上面幾個 API 一定要換掉：

    - set_page_config：整份 app 只能呼叫一次，內嵌時略過；
    - switch_page：不讓內嵌內容把人帶離設定頁，改成一句提示；
    - dialog：彈窗裡不能再開彈窗，改成原地渲染（把裝飾器換成 identity）；
    - stop：舊頁的「不滿足前置就停住」改成只停這段內嵌內容，不要整個彈窗消失。
    """
    try:
        from streamlit.runtime.scriptrunner_utils.exceptions import StopException
    except Exception:  # noqa: BLE001 - 版本差異時退化：沒有 StopException 就不特別處理
        StopException = ()  # type: ignore[assignment]

    real_set_page_config = st.set_page_config
    real_switch_page = st.switch_page
    real_dialog = st.dialog
    real_title = st.title
    real_header = st.header
    # 舊頁自己的大標題（例如「Step 1: 生成 Best50 成績底圖」）在設定頁裡是多餘的：
    # 左邊選單已經寫了工具名稱。只吞掉「第一個」標題呼叫，後面的區塊標題照常。
    _heading_state = {"skipped": False}

    def _skip_set_page_config(*args, **kwargs):
        return None

    def _blocked_switch_page(page, *args, **kwargs):
        st.caption("（這個工具本來會跳到另一個流程頁；在設定頁內不跳頁，請從左側流程頁前往。）")

    def _inline_dialog(title=None, *args, **kwargs):
        def decorator(func):
            return func  # 直接把函式原樣還回去：之後被呼叫就是原地渲染
        return decorator

    def _skip_first_heading(renderer):
        def wrapper(*args, **kwargs):
            if not _heading_state["skipped"]:
                _heading_state["skipped"] = True
                return None
            return renderer(*args, **kwargs)
        return wrapper

    st.set_page_config = _skip_set_page_config
    st.switch_page = _blocked_switch_page
    st.dialog = _inline_dialog
    st.title = _skip_first_heading(real_title)
    st.header = _skip_first_heading(real_header)
    # 讓內嵌的舊頁知道自己正在設定頁裡（例如 3_Confirm 用這個旗標不重畫抓取設定）
    st.session_state["_embedded_tool"] = os.path.basename(page_path)
    try:
        source = Path(page_path).read_text(encoding="utf-8")
        code = compile(source, page_path, "exec")
        module = types.ModuleType("__embedded_tool__")
        module.__file__ = os.path.abspath(page_path)
        try:
            exec(code, module.__dict__)  # noqa: S102 - 只執行本專案自己的頁面檔
        except StopException:  # type: ignore[misc] - 舊頁的前置守衛：只停這段內嵌內容
            st.caption("（這個工具目前的前置條件未滿足，內容已暫停。）")
        except Exception as exc:  # noqa: BLE001 - 內嵌失敗要給人話，不要整頁紅字
            st.error(f"這個工具在設定頁內載入失敗：{type(exc).__name__}: {exc}", icon="❌")
    except FileNotFoundError:
        st.error(f"找不到工具頁面：{page_path}", icon="❌")
    finally:
        st.set_page_config = real_set_page_config
        st.switch_page = real_switch_page
        st.dialog = real_dialog
        st.title = real_title
        st.header = real_header
        st.session_state.pop("_embedded_tool", None)


# ---------------------------------------------------------------- 各分類內容

def render_save():
    entry = _entry_state()
    box = _card("存檔", "存檔的切換只在「① 存檔」頁；其他頁面都只作用在這一份上。")
    with box:
        if not entry:
            st.info("還沒有選定存檔。先到「① 存檔」頁建立或載入一份，其餘頁面才有作用對象。", icon="📦")
            st.page_link("st_pages/1_Setup_Achivments.py", label="前往① 存檔",
                         icon=":material/inventory_2:")
            return
        state = entry.get("state") or {}
        paths = entry.get("paths") or {}
        col_a, col_b, col_c = st.columns([0.35, 0.45, 0.2], vertical_alignment="center")
        with col_a:
            st.markdown(f"**玩家**\n\n{entry['username']}")
        with col_b:
            st.markdown(f"**存檔**\n\n`{entry['save_id']}`")
        with col_c:
            save_dir = os.path.dirname(paths.get("data_file", ""))
            if st.button("打開資料夾", width="stretch", help=save_dir):
                open_file_explorer(os.path.abspath(save_dir))
        if state.get("stage_label"):
            st.markdown(f"**目前階段**　{state['stage_label']}")
        if state.get("details"):
            st.caption("還缺：" + "；".join(state["details"]))
        if state.get("running"):
            st.warning("準備頁正在生成卡片／抓素材，期間剪輯頁的預覽會被鎖住。", icon="⏳")


def render_library(music_state, library):
    box = _card("曲庫與資料",
                "曲庫（曲名、曲師、三服定數）是建檔與畫成績板的依據。程式每次啟動都會自動比對，"
                "這裡只是萬一要手動更新時的入口。")
    with box:
        if music_state["running"]:
            st.info("正在後台更新譜面資料（首次約 30s～1min），完成後這一區會自動刷新。", icon="⏳")
        elif not music_state["core_ready"]:
            st.error(f"谱面数据未就绪：{music_state['note'] or '本地无曲目数据且后台拉取失败'}。"
                     "请确认网络可用后重启程序。", icon="⚠️")
        else:
            st.success(library["brief"], icon="✅")
        if library["problems"]:
            st.warning("\n".join(f"- {p}" for p in library["problems"]), icon="⚠️")

        with st.expander("查看曲庫版本與更新", expanded=False):
            st.markdown(library["table"])
            sheet_meta = read_sheet_sync_meta()
            if sheet_meta:
                same_text = "同版本" if sheet_meta.get("same_version") else "不同版本"
                st.caption(
                    f"日服版本：{sheet_meta.get('jp_version') or '未知'} ｜ "
                    f"国际服版本：{sheet_meta.get('int_version') or '未知'}（{same_text}）｜ "
                    f"新增曲目：日服 +{sheet_meta.get('jp_new_songs_added', 0)} / "
                    f"国际服 +{sheet_meta.get('intl_new_songs_added', 0)} ｜ "
                    f"同步时间：{sheet_meta.get('updated_at')}"
                )
            else:
                st.caption(f"程序每次启动都會自動比對，超過 {DU.MUSIC_DATA_STALENESS_HOURS // 24} 天嘗試重新拉取。")

            col1, col2 = st.columns(2, vertical_alignment="center")
            with col1:
                if st.button("強制更新全部譜面資料", width="stretch",
                             help="同時更新國服（落雪／水魚）與日／國際服（chunirec + 定數表）"):
                    DU.start_music_data_update(force=True)
                    st.rerun()
            with col2:
                if st.button("僅更新日／國際服", width="stretch",
                             help="只拉 chunirec 日服曲庫與 Google 定數表，不動國服"):
                    try:
                        with st.spinner("正在拉取 chunirec 日服曲庫並同步定數表..."):
                            meta = sync_constants_from_sheet(refresh_jp_from_chunirec=True)
                        st.cache_data.clear()
                        same_label = "同版本" if meta.get("same_version") else "不同版本"
                        st.toast(
                            f"同步完成：JP={meta.get('jp_version')} / INT={meta.get('int_version')}"
                            f"（{same_label}），国际服 +{meta.get('intl_new_songs_added', 0)} 曲 / "
                            f"{meta.get('intl_charts_updated', 0)} 谱面，日服 "
                            f"+{meta.get('jp_new_songs_added', 0)} 曲 / {meta.get('jp_charts_updated', 0)} 谱面",
                            icon="✅",
                        )
                        st.rerun()
                    except Exception as exc:  # noqa: BLE001 - 網路錯誤要給人話，不是 traceback
                        st.error(f"从定数表同步失败：{exc}", icon="❌")


def render_download():
    G_config = read_global_config()
    saved_settings = FS.settings_from_config(G_config)

    box = _card("下載與來源",
                "設定「② 準備」頁抓譜面確認影片時用哪個平台、代理與搜尋參數。"
                "保存後立即生效，不需要重啟；實際下載在 ② 準備 頁執行。")
    with box:
        # bordered=False：外層已經是卡片，內層再畫一圈邊框會變成「卡中卡」
        fetch_settings = FS.render_fetch_settings(G_config, bordered=False)
        pending = FS.settings_fingerprint(fetch_settings) != FS.settings_fingerprint(saved_settings)
        if pending:
            st.info("設定已修改但尚未保存，按下面的按鈕才會寫進 `global_config.yaml`。", icon="ℹ️")
        col_save, col_hint = st.columns([0.3, 1.0], vertical_alignment="center")
        with col_save:
            if st.button("保存下載設定", type="primary", width="stretch"):
                try:
                    FS.apply_fetch_settings(G_config, fetch_settings)
                    # ② 準備 頁會快取下載器實例；設定一換就作廢，下次抓片用新設定重建
                    for key in ("prepare_downloader", "prepare_downloader_fp"):
                        st.session_state.pop(key, None)
                    st.toast("下載設定已保存，② 準備 頁下次抓片會用新設定", icon="✅")
                    st.rerun()
                except Exception as exc:  # noqa: BLE001
                    st.error(f"保存失敗：{exc}", icon="❌")
        with col_hint:
            st.caption("⚠️ 代理地址與 YouTube API Key 屬敏感資料，只寫在本機 `global_config.yaml`，不會上傳。")


def render_theme():
    entry = _entry_state()
    theme_name = None
    style_path = (entry.get("paths") or {}).get("custom_style", "") if entry else ""
    if style_path and os.path.exists(style_path):
        try:
            theme_name = str((load_config(style_path, use_cache=False) or {}).get("themes") or "")
        except Exception:  # noqa: BLE001 - 壞檔不該讓設定頁整頁炸
            theme_name = None

    box = _card("外觀與模板",
                "成績板模板（mmj／ra16／default／init／自訂）決定畫面配色與版位。"
                "換模板在「② 準備」頁做。")
    with box:
        if not entry:
            st.caption("先選一份存檔，這裡才會顯示目前的模板。")
        elif not theme_name:
            st.caption("這份存檔還沒有樣式檔（尚未套用模板）。到「② 準備」頁套用一個模板後再回來看。")
        else:
            st.markdown(f"**目前模板**　`{theme_name}`")
        # 模板能力表只在「進階工具 → 樣式編輯器」顯示一份，這裡不重複列（使用者要求合併重複功能）
        st.caption("這個模板會畫什麼、能改什麼、不支援什麼 →「進階工具 → 樣式編輯器」裡有完整能力表。")


def render_about():
    box = _card("關於", f"chu-gen-videob30 {APP_VERSION}（CHUNITHM Best 30 生成器）")
    with box:
        st.markdown(
            "- 使用過程遇到任何問題，前往 [GitHub 發起 issue]"
            "(https://github.com/MetallicAllex/chu-gen-videob30/issues) 或 "
            "[加入 QQ 群](https://qm.qq.com/q/nFriOm4ZlS) 回饋\n"
            "- 快取與存檔都保存在本機；編輯中意外退出，可回「① 存檔」載入既有存檔繼續\n"
            "- 使用時請不要隨意刷新頁面，可能導致索引遺失；發生時重新載入存檔並檢查資料完整性\n"
            "- 1080p 以上螢幕建議縮放 125% 使用"
        )
        with st.expander("資料放在哪裡", expanded=False):
            st.markdown(
                "- 存檔：`b30_datas/<玩家>/<存檔時間>/`\n"
                "- 譜面影片：`videos/downloads/`（所有存檔共用，同一首只下一次）\n"
                "- 全域設定：`global_config.yaml`（下載器、代理、搜尋參數）\n"
                "- 曲庫：`music_datasets/`"
            )


# ---------------------------------------------------------------- 面板本體

def _render_nav() -> str:
    """左側導覽：設定組＋進階工具組（工具是內嵌，不換頁）。回傳目前選擇。"""
    view = st.session_state.get("settings_view", DEFAULT_VIEW)
    with st.container(key="settings_nav"):
        st.markdown('<div class="nav-group">設定</div>', unsafe_allow_html=True)
        for key, label in CATEGORIES:
            if st.button(label, key=f"settings_nav_{key.replace(':', '_')}", width="stretch",
                         type="primary" if view == key else "secondary"):
                st.session_state.settings_view = key
                view = key

        st.markdown('<div class="nav-group">進階工具</div>', unsafe_allow_html=True)
        for key, label, _page in TOOLS:
            if st.button(label, key=f"settings_nav_{key.replace(':', '_')}", width="stretch",
                         type="primary" if view == key else "secondary"):
                st.session_state.settings_view = key
                view = key
    return view


def render_settings_panel(*, in_dialog: bool = False):
    """畫出整塊設定面板。頁面與彈窗共用同一份，避免兩邊長歪。"""
    st.markdown(NAV_CSS, unsafe_allow_html=True)

    if in_dialog:
        # 彈窗標題列由 Streamlit 畫，塞不進按鈕；所以放內容最頂、靠右（對齊 DSH 的「打開配置文件」）
        _, col_action = st.columns([0.62, 0.38], vertical_alignment="center")
        with col_action:
            if st.button("打開設定檔", width="stretch",
                         help="打開本機 global_config.yaml 所在的資料夾"):
                open_file_explorer(os.path.abspath("."))
    else:
        head_left, head_right = st.columns([3, 1], vertical_alignment="center")
        with head_left:
            st.title("設定")
            st.caption("全域設定與進階工具都在這裡。日常出片只需要左側四個流程頁。")
        with head_right:
            if st.button("打開設定檔", width="stretch",
                         help="打開本機 global_config.yaml 所在的資料夾"):
                open_file_explorer(os.path.abspath("."))

    music_state = DU.music_data_state()
    library = DU.music_library_status(music_state["note"])

    nav_col, body_col = st.columns([1, 2.9], gap="large")
    with nav_col:
        view = _render_nav()

    with body_col:
        st.markdown('<div class="settings-body"></div>', unsafe_allow_html=True)
        if view in TOOL_BY_KEY:
            tool_label, tool_page = TOOL_BY_KEY[view]
            st.caption(f"進階工具 · {tool_label.split('　')[-1]}　（內嵌在設定頁內，不是另一個頁面）")
            st.markdown('<div class="embedded-tool"></div>', unsafe_allow_html=True)
            # 固定高度＋內部捲動：舊頁有些很長（逐首搜片 1000 行），不設高度的話彈窗會被撐到
            # 比螢幕還高、按鈕跑到畫面外。這裡讓它自己在框內滾。
            with st.container(height=520, border=False):
                _render_embedded_page(tool_page)
        elif view == "cat:library":
            render_library(music_state, library)
        elif view == "cat:download":
            render_download()
        elif view == "cat:theme":
            render_theme()
        elif view == "cat:about":
            render_about()
        else:
            render_save()

    if music_state["running"]:
        # 曲庫更新是背景執行緒：用 fragment 定期重跑一次，完成後換成正常狀態
        @st.fragment(run_every=1.5)
        def _watch_music_data():
            if DU.music_data_state()["running"]:
                st.info("正在下載譜面資料（首次約 30s ~ 1min）", icon="⏳")
                return
            st.rerun()

        _watch_music_data()


@st.dialog("設定", width="large")
def settings_dialog():
    """側欄左下「⚙ 設定」按鈕開的彈窗。"""
    render_settings_panel(in_dialog=True)
