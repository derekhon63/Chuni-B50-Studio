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
homepage = st.Page("st_pages/0_homepage.py",
                   title="⑤ 設定・說明",
                   icon=":material/settings:")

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
gen_pic = st.Page("st_pages/Generate_Pic_Resources.py",
                  title="生成成績圖 / 查看數據（舊 Step 2）",
                  icon=":material/photo_library:")
confirm_videos = st.Page("st_pages/3_Confirm_Videos.py",
                         title="逐首搜片與校對（舊 Step 3）",
                         icon=":material/video_settings:")
custom_style = st.Page("st_pages/Custom_Video_Style.py",
                       title="樣式編輯器",
                       icon=":material/palette:")
custom_save = st.Page("st_pages/Make_Custom_Save.py",
                      title="編輯 B50 數據",
                      icon=":material/leaderboard:")

nav_dict = {
    "流程": [setup, prepare, edit_comment, composite, homepage],
    # 準備頁還沒落地時，舊的生成成績圖頁已經在「流程」裡，不能再列一次
    # （Streamlit 會以 URL pathname 重複為由直接報錯）
    "進階（舊頁仍可用）": ([gen_pic] if _HAVE_PREPARE else []) + [confirm_videos, custom_style, custom_save],
}

# 側欄一行「上次用的存檔」：純文字，不佔用 chips 的 widget 鍵
_last_save = SaveChips.load_last_save()
if _last_save.get("save_id"):
    st.sidebar.caption(f"上次存檔：{_last_save.get('username', '')} / {_last_save['save_id']}")

pg = st.navigation(nav_dict, expanded=True)

# ========== 运行页面 ==========
pg.run()
