import os
import sys

import streamlit as st

# 工作目录锚定到应用根（本文件所在目录），必须在导入 utils 之前：曲库/缓存/存档路径都是
# './music_datasets'、'./cache'、'b30_datas' 这类相对写法，cwd 不是应用根时数据会落到别处
# （实测：下载期间进程被 chdir 到 videos/downloads 时，后台曲库线程就在那里建出 music_datasets/）。
# 锚在这里而不是把每个路径改成绝对，是为了让 video_configs.json 里存的相对路径格式不变。
# 每轮 rerun 都会重新执行 st_app.py，所以这条也自愈被别的代码改走的 cwd。
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from utils import DataUtils as DU
from utils import SaveChips
from utils.hotload import load_fresh


# 控制台默认代码页不是 UTF-8 时（手工 `streamlit run st_app.py`，未走 start.bat 的
# chcp 65001），渲染里 print 曲名中的 `・` 等字符会抛 UnicodeEncodeError 打断整条
# 渲染。只放宽错误处理、不改编码，输出内容照常。
for _stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(_stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(errors="replace")
        except Exception:
            pass

st.set_page_config(
    page_title="chu-gen-videob30",
    page_icon="🐧",
    layout="wide"
)

# 全站字型：思源黑體（本機裝的是 Noto Sans TC，同一套設計）優先，
# 沒有就退回微軟正黑 / 系統無襯線
st.markdown(
    """
    <style>
    /* 自架思源黑體（Noto Sans CJK SC，同一套設計，簡繁都齊）。
       走 Streamlit 的靜態目錄 /app/static/fonts/，不裝到系統、不改系統字型。 */
    @font-face {
        font-family: "CNUI";
        src: url("/app/static/fonts/NotoSansCJKsc-Regular.otf") format("opentype");
        font-weight: 400;
        font-style: normal;
        font-display: swap;
    }
    @font-face {
        font-family: "CNUI";
        src: url("/app/static/fonts/NotoSansCJKsc-Bold.otf") format("opentype");
        font-weight: 700;
        font-style: normal;
        font-display: swap;
    }
    html, body, .stApp, .stApp *:not([data-testid="stIconMaterial"]):not(.material-symbols-rounded):not(.material-symbols-outlined):not(code):not(pre):not(kbd) {
        font-family: "CNUI", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif !important;
    }
    [data-testid="stIconMaterial"], .material-symbols-rounded,
    .material-symbols-outlined, [class*="material-symbols"] {
        font-family: "Material Symbols Rounded", "Material Symbols Outlined",
                     "Material Icons" !important;
    }
    code, pre, kbd {
        font-family: "Cascadia Mono", Consolas, monospace !important;
    }
    [data-testid="stMainBlockContainer"] {
        max-width: min(1480px, 100%);
        margin-left: auto;
        margin-right: auto;
    }
    /* 側欄：把「⚙ 設定」入口壓在最左下（使用者要求，像 DSH 設定那樣）。
       st.navigation 的項目只能照流程順序排，壓不到底部；這裡用絕對定位把它固定在
       側欄左下角，並在側欄內容底部留出同等空間，避免蓋住最後一個流程項目。 */
    [data-testid="stSidebar"] {
        position: relative;
    }
    [data-testid="stSidebarUserContent"] {
        padding-bottom: 3.8rem;
    }
    .st-key-settings_entry {
        position: absolute;
        left: 0.9rem;
        right: 0.9rem;
        bottom: 0.9rem;
        z-index: 2;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ========== 初始化会话状态 ==========
# 曲库交给后台补齐：新包体默认不带谱面数据，而"点首页那个按钮才能解锁下一步"等于把
# 程序自己知道的该加载什么推给了人。全量最慢实测 56 秒，所以不挡首次渲染。
if not st.session_state.get("music_data_started"):
    st.session_state.music_data_started = True
    DU.start_music_data_update()

# 每轮重算，不能只算一次：后台线程把曲库拉回来后，各页面自己会重新判断曲库状态
st.session_state.has_data = DU.music_data_state()["core_ready"]
# 这三个键是旧导航用来隐藏页面的；现在导航不再看它们（进度改由存檔目錄的檔案事實決定），
# 但页面内部仍会读写（Step 1 建档成功后置真、页尾据此决定下一步按钮），保留初始化。
if 'config_saved' not in st.session_state:
    st.session_state.config_saved = False
if 'data_updated_step1' not in st.session_state:
    st.session_state.data_updated_step1 = False
if 'save_id' not in st.session_state:
    st.session_state.save_id = None
if 'username' not in st.session_state:
    st.session_state.username = None

# ========== 导航 ==========
# 改造报告 §4：8 页併成 5 页，导航永远可见。
# 旧版按 config_saved／save_id／data_updated_step1 三个 session 变量决定显示哪些页，
# 重新整理或换浏览器就退回只剩首页；现在这层闸门拿掉，页面自己用「存檔事实」
# 决定显示什么（还缺什么写在各页页首的横幅上）。
#
# 使用者回饋（2026-12-08 晚）：侧栏只留五页；「⑤ 設定」要像一般 App 的設定頁，
# 原本挂在外面的「進階（舊頁仍可用）」收进設定頁里当选项，不再占侧栏。
# 做法：四个旧页改成 visibility="hidden"（注册进 st.navigation、不给侧栏入口），
# 設定頁用 st.page_link 连过去 —— st.page_link 只要求目标出现在 st.navigation 里，
# 不要求它 visible，所以隐藏页仍可正常跳转、也不会再自己出现在侧栏。
# 使用者回饋（2026-12-08 晚第二版）：設定不佔流程編號，改放側欄最左下，
# 按了就開彈窗（DSH 設定那種「左邊分類、右邊內容」的面板）。所以「⑤」拿掉，
# 這個 Page 保留成隱藏頁，只為相容直接開 /homepage 的連結；內容在 utils/SettingsPanel.py。
homepage = st.Page("st_pages/0_homepage.py",
                   title="設定",
                   icon=":material/settings:",
                   visibility="hidden")

setup = st.Page("st_pages/1_Setup_Achivments.py",
                title="① 存檔",
                icon=":material/inventory_2:")

# 準備頁是新增的（卡片＋抓片合併成一個佇列）。檔案不存在時退回舊的兩頁，
# 讓「改造做到一半」的檢出也跑得起來，不會一啟動就 FileNotFoundError。
_HAVE_PREPARE = os.path.exists("st_pages/2_Prepare.py")
if _HAVE_PREPARE:
    prepare = st.Page("st_pages/2_Prepare.py",
                      title="② 準備",
                      icon=":material/auto_awesome:")
else:
    prepare = st.Page("st_pages/Generate_Pic_Resources.py",
                      title="② 準備（舊：生成成績圖）",
                      icon=":material/auto_awesome:")

edit_comment = st.Page("st_pages/4_Edit_Video_Content.py",
                       title="③ 剪輯",
                       icon=":material/movie_edit:")

composite = st.Page("st_pages/6_Compostie_Videos.py",
                    title="④ 匯出",
                    icon=":material/animated_images:")

# 舊流程頁面保留可用（報告 §7：只從導航降級，不刪檔案）。人工校對素材、
# 單獨重畫某一版、改樣式都還在這幾頁裡。
# 2026-12-08 晚起改成隱藏頁：側欄不再顯示，改由「⑤ 設定 → 進階工具」進入。
gen_pic = st.Page("st_pages/Generate_Pic_Resources.py",
                  title="生成成績圖 / 查看數據（舊 Step 2）",
                  icon=":material/photo_library:",
                  visibility="hidden")
confirm_videos = st.Page("st_pages/3_Confirm_Videos.py",
                         title="逐首搜片與校對（舊 Step 3）",
                         icon=":material/video_settings:",
                         visibility="hidden")
custom_style = st.Page("st_pages/Custom_Video_Style.py",
                       title="樣式編輯器",
                       icon=":material/palette:",
                       visibility="hidden")
custom_save = st.Page("st_pages/Make_Custom_Save.py",
                      title="編輯 B50 數據",
                      icon=":material/leaderboard:",
                      visibility="hidden")

# 隱藏頁也必須「一併傳給 st.navigation」才會被註冊：visibility="hidden" 只負責不畫在
# 側欄，不負責註冊。漏傳的症狀是 st.page_link 丟 StreamlitPageNotFoundError（實際踩過）。
# 全部塞在「流程」這一個 section 裡，是為了避免出現「只有隱藏頁的空分組標題」。
_flow_pages = [setup, prepare, edit_comment, composite]
_flow_pages += [homepage]
_flow_pages += ([gen_pic] if _HAVE_PREPARE else []) + [confirm_videos, custom_style, custom_save]

nav_dict = {
    "流程": _flow_pages,
}

# 存檔切換只放在「① 存檔」頁（使用者要求）。這裡只做一件事：把「上次用的存檔」
# 放回 session —— 瀏覽器重整或換瀏覽器後，其他頁面立刻知道該作用在哪份存檔上，
# 不必每頁再放一個存檔下拉（那正是上一輪做錯的地方）。
SaveChips.restore_session()

pg = st.navigation(nav_dict, expanded=True)

# 側欄最左下：設定入口。按了開彈窗（st.dialog），不佔流程編號、也不換頁。
# 放在這裡而不是 st.navigation 的清單裡，是因為 st.navigation 的項目會依流程順序排，
# 沒辦法單獨把某一項壓到側欄底部；設定屬於「全域」而非流程，位置也該在最後。
# 設定面板本體在 st_pages/_settings_panel.py（頁面腳本層）：每次用 load_fresh 重新執行，
# 改完存檔、刷新頁面就是新的，不必重啟程式（2026-12-08 使用者要求）。
with st.sidebar:
    with st.container(key="settings_entry"):
        if st.button("⚙　設定", key="open_settings", width="stretch",
                     help="全域設定與進階工具：下載器、曲庫、模板、舊頁入口"):
            load_fresh("st_pages/_settings_panel.py").settings_dialog()

# ========== 运行页面 ==========
pg.run()
