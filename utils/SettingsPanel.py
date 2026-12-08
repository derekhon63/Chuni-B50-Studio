"""設定面板：左側分類導覽 ＋ 右側內容（DSH 設定那種兩欄樣子）。

使用者回饋（2026-12-08 晚，第二版）：
- 「設定」不要佔流程編號；放在側欄最左下，按了就彈窗（modal）。
- 彈窗裡像 DSH 設定：左邊一列分類、右邊是選中那類的內容。
- 進階工具維持「一項一頁」：清單每個入口各自開一頁，不把舊頁內容塞進設定頁。

這個模組同時被兩處呼叫：
- `st_app.py` 側欄底部的「⚙ 設定」按鈕 → `settings_dialog()`（彈窗）
- `st_pages/0_homepage.py` → `render_settings_panel()`（直接開頁面的備援／深連結）

只組裝現成模組，不重寫業務邏輯：抓取設定用 utils/fetch_settings.py、模板能力用
utils/ThemeJobs.py、曲庫用 utils/DataUtils.py／SheetConstantSync.py、存檔資訊用
utils/SaveChips.py（只讀）。
"""
import os

import streamlit as st

from utils import DataUtils as DU
from utils import SaveChips, ThemeJobs
from utils import fetch_settings as FS
from utils.PathUtils import load_config, open_file_explorer, read_global_config
from utils.SheetConstantSync import read_sheet_sync_meta, sync_constants_from_sheet

APP_VERSION = "v1.2.6b"

# 左側分類清單。順序＝顯示順序；每一項對應下面一個 render_*。
SECTIONS = [
    "📦　存檔",
    "🗂️　曲庫與資料",
    "⬇️　下載與來源",
    "🎨　外觀與模板",
    "🧰　進階工具",
    "ℹ️　關於",
]

# 把 Streamlit 的 radio 改造成左側導覽列：整列可點、選中那列淡底＋粗體、不顯示圓圈。
# 只作用在 key="settings_nav" 這個容器內（Streamlit 會給容器加 .st-key-settings_nav），
# 不會影響頁面其他地方的 radio。
NAV_CSS = """
<style>
.st-key-settings_nav div[data-testid="stRadioGroup"] { gap: 2px; }
.st-key-settings_nav label[data-testid="stRadioOption"] {
    width: 100%;
    padding: 9px 12px;
    border-radius: 8px;
    transition: background 120ms ease-in-out;
}
.st-key-settings_nav label[data-testid="stRadioOption"] p {
    font-size: 0.95rem;
    line-height: 1.35;
}
/* 隱藏原本的圓圈（只留文字，像 App 的設定選單） */
.st-key-settings_nav label[data-testid="stRadioOption"] > div > div:first-child {
    display: none;
}
.st-key-settings_nav label[data-testid="stRadioOption"]:hover {
    background: rgba(49, 51, 63, 0.06);
}
.st-key-settings_nav label[data-testid="stRadioOption"][data-selected="true"] {
    background: rgba(49, 51, 63, 0.09);
}
.st-key-settings_nav label[data-testid="stRadioOption"][data-selected="true"] p {
    font-weight: 600;
}
.st-key-settings_nav div[data-testid="stWidgetLabel"] { display: none; }
/* 彈窗裡空間有限：卡片標題縮一级、減少垂直留白 */
[data-testid="stDialog"] .settings-body h4 { margin-top: 0; font-size: 1.05rem; }
[data-testid="stDialog"] .settings-body div[data-testid="stVerticalBlockBorderWrapper"] {
    padding: 0.35rem 0.15rem;
}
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


def _tool_row(title: str, desc: str, page: str, label: str):
    """進階工具的一列：左邊標題＋說明，右邊一個入口（各自一頁）。

    label 一列一個：四個入口若都叫「打開」，螢幕閱讀器與自動化都分不出誰是誰。
    """
    col_text, col_open = st.columns([1, 0.26], vertical_alignment="center")
    with col_text:
        st.markdown(f"**{title}**")
        st.caption(desc)
    with col_open:
        st.page_link(page, label=label, icon=":material/arrow_forward:", help=desc)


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
                "換模板在「② 準備」頁做；要調座標、顏色、字級才進樣式編輯器。")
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
        if entry:
            st.page_link("st_pages/Custom_Video_Style.py", label="打開樣式編輯器",
                         icon=":material/palette:")


def render_tools():
    box = _card("進階工具",
                "從前掛在側欄「進階（舊頁仍可用）」的四個舊頁，現在收在這裡；"
                "每一項各自一頁，按右邊進去。日常出片不需要它們，只在要人工介入時用。")
    with box:
        _tool_row("生成成績圖 / 查看數據（舊 Step 2）",
                  "單獨重畫某一版成績板、看逐首原始資料表、改定數版本對比。",
                  "st_pages/Generate_Pic_Resources.py", label="生成成績圖")
        st.divider()
        _tool_row("逐首搜片與校對（舊 Step 3）",
                  "自動搜片沒對上時，逐首手動換來源、貼影片連結、指定分 P。",
                  "st_pages/3_Confirm_Videos.py", label="逐首校對")
        st.divider()
        _tool_row("樣式編輯器",
                  "改模板座標、顏色、字級，或把目前樣式套用到全部曲目。",
                  "st_pages/Custom_Video_Style.py", label="樣式編輯器")
        st.divider()
        _tool_row("編輯 B50 數據",
                  "手動修正 Best 50 分數、補加 PickUp 曲目後重建卡片。",
                  "st_pages/Make_Custom_Save.py", label="編輯 B50")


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
        with st.container(key="settings_nav"):
            section = st.radio("分類", SECTIONS, label_visibility="collapsed",
                               key="settings_section")

    with body_col:
        st.markdown('<div class="settings-body"></div>', unsafe_allow_html=True)
        if section == SECTIONS[0]:
            render_save()
        elif section == SECTIONS[1]:
            render_library(music_state, library)
        elif section == SECTIONS[2]:
            render_download()
        elif section == SECTIONS[3]:
            render_theme()
        elif section == SECTIONS[4]:
            render_tools()
        else:
            render_about()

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
