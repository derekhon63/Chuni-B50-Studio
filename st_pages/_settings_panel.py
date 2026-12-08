"""設定面板：左側分類導覽 ＋ 右側內容（DSH 設定那種兩欄樣子）。

使用者最終定案（2026-12-08 晚）：
- 「設定」＝**詳細版的步驟**：左側就照流程 ① 存檔 → ② 準備 → ③ 剪輯 → ④ 匯出 分組，
  每一步的設定與相關進階工具都放在那一步底下；不再有「存檔」「外觀與模板」這種獨立分類。
- 進階工具不獨立成頁，也不獨立成「進階工具」一組：內嵌到它所屬的步驟底下（收在 expander）。
- 目前存檔資訊（玩家／存檔／階段）放在彈窗最頂一行，不佔分類（A：確實沒必要留）。
- 生成成績圖保留自己的「定數版本選擇」（B：留）。
- 模板／樣式合併到 ③ 剪輯（C：合并）。

內嵌做法（`_render_embedded_page`）：把舊頁原始碼在設定頁容器裡重新執行，並在執行期間
中和會「跑出去」的 API（set_page_config／switch_page／dialog／stop）＋吞掉頁面第一個大標題；
另設 `_embedded_tool` 旗標讓舊頁知道自己身在設定頁（用來跳過重複區塊）。

本模組位於頁面腳本層（st_pages/），由 utils.hotload.load_fresh 每次重新執行：改完存檔、
刷新頁面就生效，不必重啟程式。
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

# 左側導覽＝流程的四步（詳細版）＋關於
# ③ 在設定裡叫「模版」：分組重點是成績板模板與樣式（流程頁本身仍叫 ③ 剪輯）
STEPS = [
    ("step:setup", "① 存檔"),
    ("step:prepare", "② 準備"),
    ("step:edit", "③ 模版"),
    ("step:export", "④ 匯出"),
]
ABOUT_VIEW = "cat:about"
DEFAULT_VIEW = "step:setup"

# 每個步驟底下的進階工具（內嵌，不另開頁）
STEP_TOOLS = {
    "step:setup": [
        ("tool:b50", "編輯 B50 數據", "st_pages/Make_Custom_Save.py",
         "手動修正 Best 50 分數、補加 PickUp 曲目後重建卡片。"),
    ],
    "step:prepare": [
        ("tool:gen_pic", "生成成績圖", "st_pages/Generate_Pic_Resources.py",
         "單獨重畫某一版成績板、看逐首原始資料表、設定定數版本對比。"),
        ("tool:confirm", "逐首搜片與校對", "st_pages/3_Confirm_Videos.py",
         "自動搜片沒對上時，逐首手動換來源、貼影片連結、指定分 P。"),
    ],
    "step:edit": [
        ("tool:style", "樣式編輯器", "st_pages/Custom_Video_Style.py",
         "改模板座標、顏色、字級，或把目前樣式套用到全部曲目。"),
    ],
}

# 左側導覽：按鈕統一改成「一整列可點」的選單樣式。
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
/* 內嵌進來的舊頁：區塊標題縮一級，避免和設定彈窗標題打架 */
[data-testid="stDialog"] .embedded-tool h1,
[data-testid="stDialog"] .embedded-tool h2 { font-size: 1.15rem; margin: 0.2rem 0 0.4rem; }
[data-testid="stDialog"] .settings-body h4 { margin-top: 0; font-size: 1.05rem; }
/* 兩邊各一個框（使用者要求）：左邊選單框、右邊內容框，各自固定高度、各自捲動。
   Streamlit 的 st.container(height=..., border=True) 本身就提供固定高度＋框內捲動，
   所以這裡不需要再對 dialog 內部 DOM 下手；只微調框內留白。 */
.st-key-settings_nav_frame { padding-right: 2px; }
.st-key-settings_body_frame { padding-right: 6px; }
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


def _embedded_tool_block(label: str, page_path: str, help_text: str) -> None:
    """把一個進階工具用「正常的框」內嵌渲染（使用者要求：設定裡不要折疊）。

    不再用 expander：一進來就看得到。內容本身不限高，交給右側內容框的捲軸（避免多層捲軸）。
    """
    box = _card(f"進階：{label}", help_text)
    with box:
        st.markdown('<div class="embedded-tool"></div>', unsafe_allow_html=True)
        _render_embedded_page(page_path)


# ---------------------------------------------------------------- 內嵌舊頁

def _render_embedded_page(page_path: str) -> None:
    """把舊頁（原本是獨立 Streamlit 頁面）的內容內嵌渲染在設定頁裡。"""
    try:
        from streamlit.runtime.scriptrunner_utils.exceptions import StopException
    except Exception:  # noqa: BLE001 - 版本差異時退化
        StopException = ()  # type: ignore[assignment]

    real_set_page_config = st.set_page_config
    real_switch_page = st.switch_page
    real_dialog = st.dialog
    real_title = st.title
    real_header = st.header
    real_expander = st.expander
    _heading_state = {"skipped": False}

    def _skip_set_page_config(*args, **kwargs):
        return None

    def _blocked_switch_page(page, *args, **kwargs):
        st.caption("（這個工具本來會跳到另一個流程頁；在設定頁內不跳頁，請從左側流程頁前往。）")

    def _inline_dialog(title=None, *args, **kwargs):
        def decorator(func):
            return func  # 原地渲染：彈窗裡不能再開彈窗
        return decorator

    def _skip_first_heading(renderer):
        def wrapper(*args, **kwargs):
            if not _heading_state["skipped"]:
                _heading_state["skipped"] = True
                return None
            return renderer(*args, **kwargs)
        return wrapper

    def _plain_expander(label=None, *args, **kwargs):
        """把舊頁的 expander 變成「正常框」：標題一行、內容直接展開（使用者要求不要折疊）。"""
        if label:
            st.markdown(f"**{label}**")
        return st.container(border=True)

    st.set_page_config = _skip_set_page_config
    st.switch_page = _blocked_switch_page
    st.dialog = _inline_dialog
    st.title = _skip_first_heading(real_title)
    st.header = _skip_first_heading(real_header)
    st.expander = _plain_expander
    st.session_state["_embedded_tool"] = os.path.basename(page_path)
    try:
        source = Path(page_path).read_text(encoding="utf-8")
        code = compile(source, page_path, "exec")
        module = types.ModuleType("__embedded_tool__")
        module.__file__ = os.path.abspath(page_path)
        try:
            exec(code, module.__dict__)  # noqa: S102 - 只執行本專案自己的頁面檔
        except StopException:  # type: ignore[misc] - 舊頁守衛：只停這段內嵌內容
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
        st.expander = real_expander
        st.session_state.pop("_embedded_tool", None)


# ---------------------------------------------------------------- 各步驟內容

def _step_tools(view: str):
    for key, label, page, help_text in STEP_TOOLS.get(view, []):
        _embedded_tool_block(label, page, help_text)


def render_step_setup(music_state, library):
    """① 存檔（詳細）：曲庫依賴＋改名／資料修正。"""
    st.caption("這一步的細節：建檔依據的曲庫、以及要手動改資料時的工具。")
    _render_library_card(music_state, library)
    _step_tools("step:setup")


def render_step_prepare():
    """② 準備（詳細）：抓片來源＋卡片／素材的進階操作。"""
    st.caption("這一步的細節：抓片來源與搜尋參數、成績板單獨重畫、逐首校對。")
    _render_download_card()
    _step_tools("step:prepare")


def render_step_edit():
    """③ 模版（詳細）：模板狀態＋樣式編輯。"""
    st.caption("這一步的細節：目前模板與能力，以及座標／顏色／素材的樣式編輯。")
    _render_theme_card()
    _step_tools("step:edit")


def render_step_export(entry):
    """④ 匯出（詳細）：輸出參數在那頁，這裡放目前狀態與入口。"""
    st.caption("這一步的細節：匯出參數在「④ 匯出」頁上設定，這裡看目前狀態與入口。")
    box = _card("匯出狀態", "渲染方式（CPU／Quadrants GPU）、逐段時長、過渡都在 ④ 匯出 頁設定。")
    with box:
        state = (entry or {}).get("state") or {}
        if not entry:
            st.info("還沒有選定存檔。先到「① 存檔」建立或載入一份，④ 匯出才有作用對象。", icon="📦")
        else:
            if state.get("stage_label"):
                st.markdown(f"**目前階段**　{state['stage_label']}")
            if state.get("details"):
                st.caption("還缺：" + "；".join(state["details"]))
            st.page_link("st_pages/6_Compostie_Videos.py", label="前往④ 匯出",
                         icon=":material/animated_images:")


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
        # 使用者要求：設定裡不要折疊——資料位置直接列出來
        st.markdown("**資料放在哪裡**")
        st.markdown(
            "- 存檔：`b30_datas/<玩家>/<存檔時間>/`\n"
            "- 譜面影片：`videos/downloads/`（所有存檔共用，同一首只下一次）\n"
            "- 全域設定：`global_config.yaml`（下載器、代理、搜尋參數）\n"
            "- 曲庫：`music_datasets/`"
        )


# ---------------------------------------------------------------- 各設定卡（前身的分類）

def _render_library_card(music_state, library):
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

        # 使用者要求：設定裡不要折疊——曲庫版本表直接展開
        st.markdown("**曲庫版本與更新**")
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
                except Exception as exc:  # noqa: BLE001 - 網路錯誤要給人話
                    st.error(f"从定数表同步失败：{exc}", icon="❌")


def _render_download_card():
    G_config = read_global_config()
    saved_settings = FS.settings_from_config(G_config)

    box = _card("下載與來源",
                "設定「② 準備」頁抓譜面確認影片時用哪個平台、代理與搜尋參數。"
                "保存後立即生效，不需要重啟；實際下載在 ② 準備 頁執行。")
    with box:
        fetch_settings = FS.render_fetch_settings(G_config, bordered=False)
        pending = FS.settings_fingerprint(fetch_settings) != FS.settings_fingerprint(saved_settings)
        if pending:
            st.info("設定已修改但尚未保存，按下面的按鈕才會寫進 `global_config.yaml`。", icon="ℹ️")
        col_save, col_hint = st.columns([0.3, 1.0], vertical_alignment="center")
        with col_save:
            if st.button("保存下載設定", type="primary", width="stretch"):
                try:
                    FS.apply_fetch_settings(G_config, fetch_settings)
                    for key in ("prepare_downloader", "prepare_downloader_fp"):
                        st.session_state.pop(key, None)
                    st.toast("下載設定已保存，② 準備 頁下次抓片會用新設定", icon="✅")
                    st.rerun()
                except Exception as exc:  # noqa: BLE001
                    st.error(f"保存失敗：{exc}", icon="❌")
        with col_hint:
            st.caption("⚠️ 代理地址與 YouTube API Key 屬敏感資料，只寫在本機 `global_config.yaml`，不會上傳。")


def _render_theme_card():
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
        st.caption("這個模板會畫什麼、能改什麼、不支援什麼 → 下面的「進階：樣式編輯器」有完整能力表。")


# ---------------------------------------------------------------- 面板本體

def _render_nav() -> str:
    view = st.session_state.get("settings_view", DEFAULT_VIEW)
    with st.container(key="settings_nav"):
        st.markdown('<div class="nav-group">設定（步驟的詳細版）</div>', unsafe_allow_html=True)
        for key, label in STEPS:
            if st.button(label, key=f"settings_nav_{key.replace(':', '_')}", width="stretch",
                         type="primary" if view == key else "secondary"):
                st.session_state.settings_view = key
                view = key
        st.markdown('<div class="nav-group">其他</div>', unsafe_allow_html=True)
        if st.button("ℹ️　關於", key="settings_nav_about", width="stretch",
                     type="primary" if view == ABOUT_VIEW else "secondary"):
            st.session_state.settings_view = ABOUT_VIEW
            view = ABOUT_VIEW
    return view


def _render_top_info(entry, in_dialog: bool) -> None:
    """最頂一行：目前存檔（玩家／存檔／階段）＋兩個小按鈕。"""
    state = (entry or {}).get("state") or {}
    paths = (entry or {}).get("paths") or {}
    if entry:
        bits = [f"**{entry['username']}**", f"`{entry['save_id']}`"]
        if state.get("stage_label"):
            bits.append(state["stage_label"])
        info = "　｜　".join(bits)
    else:
        info = "尚未選定存檔（到「① 存檔」建立或載入）"

    col_info, col_btn = st.columns([0.62, 0.38], vertical_alignment="center")
    with col_info:
        st.caption(info)
        if entry and state.get("details"):
            st.caption("還缺：" + "；".join(state["details"]))
    with col_btn:
        b1, b2 = st.columns(2)
        with b1:
            save_dir = os.path.dirname(paths.get("data_file", ""))
            if st.button("打開資料夾", width="stretch", disabled=not bool(entry),
                         help=save_dir or "尚未選定存檔"):
                open_file_explorer(os.path.abspath(save_dir))
        with b2:
            if st.button("打開設定檔", width="stretch",
                         help="打開本機 global_config.yaml 所在的資料夾"):
                open_file_explorer(os.path.abspath("."))


def render_settings_panel(*, in_dialog: bool = False):
    """畫出整塊設定面板。頁面與彈窗共用同一份，避免兩邊長歪。"""
    st.markdown(NAV_CSS, unsafe_allow_html=True)

    entry = _entry_state()
    music_state = DU.music_data_state()
    library = DU.music_library_status(music_state["note"])

    if not in_dialog:
        st.title("設定")
        st.caption("設定＝詳細版的步驟。日常出片只需要左側四個流程頁。")
    _render_top_info(entry, in_dialog)

    # 兩邊各一個固定高度的框：左邊選單、右邊內容，各自在框內捲動（左邊不會跟著內容跑掉）
    nav_col, body_col = st.columns([1, 2.9], gap="large")
    with nav_col:
        with st.container(height=620, border=True, key="settings_nav_frame"):
            view = _render_nav()

    with body_col:
        with st.container(height=620, border=True, key="settings_body_frame"):
            st.markdown('<div class="settings-body"></div>', unsafe_allow_html=True)
            if view == "step:setup":
                render_step_setup(music_state, library)
            elif view == "step:prepare":
                render_step_prepare()
            elif view == "step:edit":
                render_step_edit()
            elif view == "step:export":
                render_step_export(entry)
            else:
                render_about()

    if music_state["running"]:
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

