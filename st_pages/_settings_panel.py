"""設定面板：左側分類導覽 ＋ 右側內容（DSH 設定那種兩欄樣子）。

使用者回饋（2026-12-08 晚，第三版）：
- 「設定」不佔流程編號；放側欄最左下，按了開彈窗。
- 彈窗左邊一列分類、右邊是選中那類的內容。
- **進階工具要「一個工具一個頁面」**：不要在一頁裡列四個工具的清單；
  左邊導覽直接列四個工具，各自一項、按了就進那一頁。

所以左側導覽分兩組：
  設定組（存檔／曲庫與資料／下載與來源／外觀與模板／關於）＝右側換內容；
  進階工具組（生成成績圖／逐首搜片與校對／樣式編輯器／編輯 B50）＝各自一頁，按了直接跳。

這個模組同時被兩處呼叫：
- `st_app.py` 側欄左下「⚙ 設定」按鈕 → `settings_dialog()`（彈窗）
- `st_pages/0_homepage.py` → `render_settings_panel()`（直接開頁面的備援／深連結）

**放在 st_pages/（頁面腳本層）而不是 utils/**：兩邊都用 utils.hotload.load_fresh 每次
重新執行本檔，所以改完存檔、刷新頁面就生效，不必重啟程式（Streamlit 只熱載入頁面腳本，
import 過的 utils 模組會卡在模組快取裡——2026-12-08 就因此讓使用者看到舊的設定頁）。
這裡只 import 穩定的 utils 函式庫；本檔自身的內容屬於可熱改的 UI。
"""
import os

import streamlit as st

from utils import DataUtils as DU
from utils import SaveChips, ThemeJobs
from utils import fetch_settings as FS
from utils.PathUtils import load_config, open_file_explorer, read_global_config
from utils.SheetConstantSync import read_sheet_sync_meta, sync_constants_from_sheet

APP_VERSION = "v1.2.6b"

# 設定組：選了 → 右側換內容（不換頁）
CATEGORIES = [
    ("save", "📦　存檔"),
    ("library", "🗂️　曲庫與資料"),
    ("download", "⬇️　下載與來源"),
    ("theme", "🎨　外觀與模板"),
    ("about", "ℹ️　關於"),
]

# 進階工具組：一個工具一個頁面，選了 → 直接進那一頁（不在設定頁裡展開）
TOOLS = [
    ("🧰　生成成績圖",
     "st_pages/Generate_Pic_Resources.py",
     "單獨重畫某一版成績板、看逐首原始資料表、改定數版本對比"),
    ("🎞️　逐首搜片與校對",
     "st_pages/3_Confirm_Videos.py",
     "自動搜片沒對上時，逐首手動換來源、貼影片連結、指定分 P"),
    ("🎨　樣式編輯器",
     "st_pages/Custom_Video_Style.py",
     "改模板座標、顏色、字級，或把目前樣式套用到全部曲目"),
    ("📊　編輯 B50 數據",
     "st_pages/Make_Custom_Save.py",
     "手動修正 Best 50 分數、補加 PickUp 曲目後重建卡片"),
]

# 左側導覽：把 Streamlit 的按鈕與 page_link 都改成「一整列可點」的選單樣式。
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
/* 分類按鈕：看起來像清單的一列，不像按鈕 */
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
/* 按鈕內層（圖示＋文字）也要靠左，否則 Streamlit 會把整組置中 */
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
/* 進階工具：page_link 也長成同一種列，按了直接進那一頁 */
.st-key-settings_nav div[data-testid="stPageLink"] { margin: 0 0 2px 0; }
.st-key-settings_nav div[data-testid="stPageLink"] a {
    display: flex;
    justify-content: flex-start;
    padding: 9px 12px;
    border-radius: 8px;
    width: 100%;
    color: inherit;
    text-decoration: none;
}
.st-key-settings_nav div[data-testid="stPageLink"] a:hover {
    background: rgba(49, 51, 63, 0.06);
}
.st-key-settings_nav div[data-testid="stPageLink"] a p { font-size: 0.95rem; }
/* 彈窗裡空間有限：卡片標題縮一級 */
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
    caps_lines = None
    style_path = (entry.get("paths") or {}).get("custom_style", "") if entry else ""
    if style_path and os.path.exists(style_path):
        try:
            theme_name = str((load_config(style_path, use_cache=False) or {}).get("themes") or "")
        except Exception:  # noqa: BLE001 - 壞檔不該讓設定頁整頁炸
            theme_name = None
    if theme_name:
        caps_lines = ThemeJobs.capabilities_lines(theme_name)

    box = _card("外觀與模板",
                "成績板模板（mmj／ra16／default／init／自訂）決定畫面配色與版位。"
                "換模板在「② 準備」頁做；要調座標、顏色、字級用左側「進階工具 → 樣式編輯器」。")
    with box:
        if not entry:
            st.caption("先選一份存檔，這裡才會顯示目前的模板與可改範圍。")
        elif not theme_name:
            st.caption("這份存檔還沒有樣式檔（尚未套用模板）。到「② 準備」頁套用一個模板後再回來看。")
        else:
            st.markdown(f"**目前模板**　`{theme_name}`")
            if caps_lines:
                for line in caps_lines:
                    st.markdown("- " + line)
            else:
                st.caption("這個模板沒有宣告能力表（舊模板或自訂模板），能力以樣式編輯器實際畫面為準。")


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

def _render_nav():
    """左側導覽：設定組（換右側內容）＋進階工具組（各自一頁）。回傳選中的分類 key。"""
    with st.container(key="settings_nav"):
        st.markdown('<div class="nav-group">設定</div>', unsafe_allow_html=True)
        for key, label in CATEGORIES:
            active = st.session_state.get("settings_section", "save") == key
            if st.button(label, key=f"settings_nav_{key}", width="stretch",
                         type="primary" if active else "secondary"):
                st.session_state.settings_section = key

        st.markdown('<div class="nav-group">進階工具</div>', unsafe_allow_html=True)
        for label, page, help_text in TOOLS:
            # page_link 在彈窗（fragment）裡可直接導航；switch_page 在 fragment 內有限制，不用它
            st.page_link(page, label=label, help=help_text, width="stretch")

    return st.session_state.get("settings_section", "save")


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
        section = _render_nav()

    with body_col:
        st.markdown('<div class="settings-body"></div>', unsafe_allow_html=True)
        if section == "library":
            render_library(music_state, library)
        elif section == "download":
            render_download()
        elif section == "theme":
            render_theme()
        elif section == "about":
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
