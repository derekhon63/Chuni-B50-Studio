import streamlit as st
import os, shutil, time
from utils.PathUtils import *
from utils.ImageUtils import generate_single_image
from utils.Variables import root_path, bgclips_path, audios_path, image_root_path, thumbnails_dir

# 页面标题
st.set_page_config(
    page_title="自定义视频样式",
    page_icon="🎨"
)

G_config = read_global_config()  # 读取全局配置

st.title("自定义视频样式")

### Savefile Management - Start ###
if "username" in st.session_state:
    st.session_state.username = st.session_state.username

if "save_id" in st.session_state:
    st.session_state.save_id = st.session_state.save_id

username = st.session_state.get("username", None)
save_id = st.session_state.get("save_id", None)
# 声明成 dict 而不是 None：这是模块级变量，函数与 @st.fragment 里读到的是它的
# **声明类型**，判空守卫的窄化带不进那些作用域——保持 None 的话每处
# current_paths['x'] 都要再摊一条"None 不可下标"（实测 7 页 37 条）。
# get_data_paths 永远返回非空 dict，所以拿不到存档时它就是下面的空 dict，
# 各页的 `not current_paths` 守卫照样拦得住。
current_paths: dict = {}
data_loaded = False

if not username:
    st.error("请先获取 Best50 存档！", icon="❌")
    st.stop()
    
with st.container(border=True):
    if save_id:
        # load save data
        current_paths = get_data_paths(username, save_id)
        data_loaded = True
        # st.write(f"当前存档【用户名：{username}，存档时间：{save_id}】")
        # 方案2：指标卡片式显示
        info_col1, info_col2 = st.columns([1.15, .85])
        with info_col1:
            st.metric(
                label="当前用户",
                value=username
            )
        with info_col2:
            st.metric(
                label="存档时间",
                value=save_id
            )
            
    else:
        st.warning("未索引到存档，请先加载存档数据！", icon="⚠️")

    with st.expander("更换 Best50 存档"):
        st.info("如果要更换不同用户的存档，请回到存档管理页指定其他用户名。", icon="ℹ️")
        versions = get_user_versions(username)
        if versions:
            save_col1, save_col2 = st.columns([1.25, .75])
            with save_col1:
                selected_save_id = st.selectbox(
                    "选择存档", versions, label_visibility="collapsed",
                    # format_func=lambda x: f"{x} ({datetime.strptime(x.split('_')[0], '%Y%m%d').strftime('%Y 年 %m 月 %d 日')})"
                    format_func=lambda x: f"{x} ({datetime.strptime(x.split('_')[0], '%Y%m%d').strftime('%Y 年 %m 月 %d 日')})"
                )
            with save_col2:
                if st.button("使用此存档", help="（只需要点击一次！）", width='stretch'):
                    if selected_save_id:
                        st.session_state.save_id = selected_save_id
                        st.rerun()
                    else:
                        st.error("存档路径无效！", icon="❌")
        else:
            st.warning("未找到任何存档，请先在存档管理页获取！", icon="⚠️")
            st.stop()
    if not save_id or not current_paths:
        # 同页 6 / 页 4：current_paths 只在 `if save_id:` 分支里赋值，约定写进代码。
        st.stop()
### Savefile Management - End ###

# 添加悬停效果CSS（从5_Edit_OpEd_Content.py复制）
st.markdown("""
<style>
/* 基础tabs样式 */
.stTabs {
    width: 100%;
}

.stTabs [data-baseweb="tab-list"] {
    gap: 2px;
    padding: 2px;
    border-radius: 8px;
}

.stTabs [data-baseweb="tab"] {
    flex: 1;
    text-align: center;
    padding: 10px 0;
    font-weight: 600;
    background-color: transparent;
    color: #666;
    position: relative;
    border: none;
    overflow: hidden;
    z-index: 1;
    transition: color 0.3s ease;
}

/* 当前选中状态 */
.stTabs [aria-selected="true"] {
    color: #ff4b4b;
}

/* 悬停效果 - 从底部填充 */
.stTabs [data-baseweb="tab"]::before {
    content: '';
    position: absolute;
    bottom: 0;
    left: 0;
    width: 100%;
    height: 0;
    background-color: #ff4b4b;
    z-index: -1;
    transition: height 0.3s cubic-bezier(0.4, 0, 0.2, 1);
    border-radius: 4px 4px 0 0;
}

.stTabs [data-baseweb="tab"]:hover::before {
    height: 100%;
}

.stTabs [data-baseweb="tab"]:hover {
    color: white;
}

/* 帮助图标（?）默认被 Streamlit 推到标签行最右端：控件一宽，它就跟标签文字隔着半屏，
   看着像一个漂浮的孤立按钮。收回到文字右侧。 */
[data-testid="stWidgetLabel"] > span + div {
    flex: 0 0 auto !important;
    margin-left: .35rem;
}
</style>
""", unsafe_allow_html=True)

custom_dir = current_paths['custom_style']
# if not os.path.exists(custom_dir):
#     st.toast("无法找到存档内的样式文件，已复制默认样式文件至存档。", icon="✅️")
#     shutil.copy2(f"{root_path}/themes/default.json", custom_dir)

# 初始化 session state
# if 'preset_style' not in st.session_state:
#     st.session_state.preset_style = "default"  # 设置默认值

# sel_preset_style = st.radio("选择预设模版", options=["default", "init"], key="preset_style",
#             horizontal=True, help="仅更改画面图像，不会修改字体等参数", captions=["由 mai-gen 官方制作的默认模版", "由哔哩哔哩 @init_ 制作的 PPT 模版"])

# ========== 预设模板 / 自定义模式 ==========
# preset_style 标记当前模式：模板名（只读预览）或 "自定义"（开放编辑）
if 'preset_style' not in st.session_state:
    st.session_state.preset_style = "default"
sel_preset_style = st.session_state.preset_style

def _list_available_themes():
    """检测可用样式模板：内置 default/init + 内部 themes 仍为 default/init 的分享样式。

    文件名只是显示名；真正决定渲染分支的是 JSON 里的 themes。渲染器只认
    default/custom_default/init/custom_init，列表里混入其他名字等于让人选一个必炸的模板。
    """
    theme_dir = f"{root_path}/themes"
    if not os.path.isdir(theme_dir):
        return ["default", "init"]
    themes = []
    for file_name in sorted(os.listdir(theme_dir)):
        if not file_name.endswith(".json"):
            continue
        name = os.path.splitext(file_name)[0]
        try:
            data = load_config(os.path.join(theme_dir, file_name))
        except Exception:
            continue
        if isinstance(data, dict) and data.get('themes') in ("default", "init", "ra16", "mmj"):
            themes.append(name)
    return themes or ["default", "init"]

def _apply_preset_theme(template_name: str, customize: bool):
    """复制所选模板到存档；customize=True 时改 themes 为 custom_* 并进入自定义模式

    已有样式文件时直接覆盖（旧文件留 .bak）——以前要先「删除模板」才能换，等于强迫用户
    丢掉现有参数，改成选中即切换。
    """
    if os.path.exists(custom_dir):
        shutil.copy2(custom_dir, custom_dir + ".bak")
    shutil.copy2(f"{root_path}/themes/{template_name}.json", custom_dir)
    if customize:
        data = load_config(custom_dir)
        # 基于存档内实际模板添加 custom_ 前缀（模板已存在时 selectbox 不可选，不能依赖 template_name）
        current = str(data.get('themes', '') or template_name)
        if not current.startswith('custom_'):
            data['themes'] = f"custom_{current}"
            save_config(custom_dir, data)
    st.session_state.preset_style = "自定义" if customize else template_name
    st.rerun()

def _delete_style_file():
    """删除存档样式文件，回到未应用模板状态"""
    if os.path.exists(custom_dir):
        os.remove(custom_dir)
    st.session_state.preset_style = "default"
    st.rerun()

available_themes = _list_available_themes()
has_style = os.path.exists(custom_dir)

# 模式以文件为准：themes 字段是唯一持久化的模式记录（custom_ 前缀 = 编辑解锁），
# session_state.preset_style 只是易失镜像，有两类失真场景：
# ① 重启/新会话后镜像丢失 → 自定义存档被误显示成「default 模板（只读预览）」，
#    且没有回到编辑模式的入口（只能删除模板，丢掉全部自定义参数）；
# ② 会话内更换存档 → 镜像还是上一个存档的模式。
# 这里每趟都从文件把模式恢复回来；读取失败维持原值，不做反向降级。
if has_style:
    try:
        _file_themes = str(load_config(custom_dir).get('themes', '') or '')
        if _file_themes.startswith('custom_'):
            _file_mode = "自定义"
        elif _file_themes in available_themes:
            _file_mode = _file_themes
        else:
            _file_mode = None
        if _file_mode and sel_preset_style != _file_mode:
            st.session_state.preset_style = _file_mode
            sel_preset_style = _file_mode
    except Exception:
        pass

if not has_style and sel_preset_style != "default":
    # 无样式文件时模式无意义，归位 default（与删除模板/清除配置的收尾一致，
    # 也修掉「上一个存档的自定义模式」残留到新存档的串档显示）
    st.session_state.preset_style = "default"
    sel_preset_style = "default"

is_custom = sel_preset_style == "自定义"

preset_col1, preset_col2, preset_col3, preset_col4 = st.columns(
    [2.9, 1.5, 1.5, 1.2], gap="small", vertical_alignment="bottom"
)

# 当前存档用的模板（custom_ 前缀取后半段对照）
_current = ""
if has_style:
    try:
        _current = str(load_config(custom_dir).get("themes", "") or "")
    except Exception:
        _current = ""
_base_theme = _current[7:] if _current.startswith("custom_") else _current
if "preset_style_selector" not in st.session_state or st.session_state.preset_style_selector not in available_themes:
    st.session_state.preset_style_selector = _base_theme if _base_theme in available_themes else available_themes[0]

with preset_col1:
    template_choice = st.selectbox(
        "选择预设模板",
        options=available_themes,
        key="preset_style_selector",
        help="""
default: 官方默认模板\n
init: @init_ 的 PPT 模板\n
ra16: 复刻 PSD 的分表格式（左视频框 / 右评论 / 品红曲目条 / 薄荷分数条）\n
mmj: 平面分表主题（底图带透明视频窗，曲绘自动抓取）
        """,
    )

with preset_col2:
    _same = has_style and template_choice == _base_theme and not is_custom
    if is_custom:
        _apply_label = "重设为该模板"
        _apply_help = "当前是自定义模式；点这里会用所选模板覆盖存档样式（旧文件会先备份成 customization.json.bak）"
    elif has_style:
        _apply_label = "切换到此模板"
        _apply_help = "把所选模板套到当前存档（已有样式会先备份成 customization.json.bak）"
    else:
        _apply_label = "套用此模板"
        _apply_help = "将所选模板复制到存档，只读预览效果"
    if st.button(_apply_label, width="stretch", type="primary",
                 disabled=_same, help=_apply_help):
        _apply_preset_theme(template_choice, customize=False)

with preset_col3:
    if not is_custom:
        _edit_same = has_style and template_choice == _base_theme
        if st.button("转为可编辑" if _edit_same else "套用并编辑", width="stretch",
                     help="把所选模板复制到存档，并解锁「画面参数」里的坐标 / 颜色 / 字号编辑"):
            _apply_preset_theme(template_choice, customize=True)

# 自定义模式下没有「转为可编辑」，删除按钮挪到它的位置，避免行中间空一格
_delete_col = preset_col3 if (is_custom and has_style) else preset_col4
if has_style:
    if _delete_col.button("删除模板", width="stretch",
                          help="删除存档内的样式文件（customization.json），回到未套用模板的状态"):
        _delete_style_file()

if is_custom:
    st.caption("当前：自定义模式（可编辑）——改完点下方「保存所有修改」")
elif has_style:
    st.caption(f"当前：{sel_preset_style} 模板 · 只读预览；要调整坐标与颜色，点「转为可编辑」")
else:
    st.caption("当前：尚未套用模板；「套用此模板」看效果，「套用并编辑」直接开改")

# 模板能力：不写死在页面里，改成「皮肤自己宣告」——读 assets/themes/<模板>.json 的
# capabilities（draw / edit / no），换模板就看该模板的宣告；改皮肤即改这张表。
_THEMES_DIR = os.path.join(root_path, "themes")


def _theme_capabilities(theme_name: str):
    """回傳該模板宣告的能力 dict；沒有檔案或沒有 capabilities 欄位就回 None。"""
    name = str(theme_name or "").strip()
    if name.startswith("custom_"):
        name = name[7:]
    path = os.path.join(_THEMES_DIR, f"{name}.json")
    if not name or not os.path.exists(path):
        return None
    try:
        data = load_config(path, use_cache=False)
    except Exception:
        return None
    caps = (data or {}).get("capabilities")
    return caps if isinstance(caps, dict) else None


def _caps_text(caps: dict, key: str) -> str:
    val = caps.get(key)
    if isinstance(val, (list, tuple)):
        return "、".join(str(v) for v in val if str(v).strip())
    return str(val or "").strip()


# 能力表跟着「所选模板」走（下拉换了就看新模板的能力）；没存过档时也一致。
_caps_theme = template_choice if template_choice else (_base_theme or "")
_caps = _theme_capabilities(_caps_theme)
if _caps:
    with st.container(border=True):
        st.markdown(f"**{_caps_theme} 模板：有什么 / 没什么**（宣告在 assets/themes/{_caps_theme}.json）")
        st.markdown(
            f"- **成绩图会画**：{_caps_text(_caps, 'draw')}\n"
            f"- **本页可改**：{_caps_text(_caps, 'edit')}\n"
            f"- **不支援**：{_caps_text(_caps, 'no')}\n"
            f"- **背景视频 / 背景音乐**：所有模板共用的全域素材，右栏随时能改"
        )
else:
    st.caption(f"{_caps_theme or '这个'} 模板没有在 assets/themes/ 里宣告能力，暂无说明。")

# 先绑定：custom_data/themes 只在下面的存在性分支里赋值，却在文件末尾的编辑区
# 无条件使用（实测 10 处）——customization.json 不存在时旧写法是 UnboundLocalError。
custom_data: dict = {}
themes = ""
if os.path.exists(custom_dir):
    custom_data = load_config(custom_dir)
    themes = custom_data['themes']
    custom_col1, custom_col2 = st.columns(2)
    with custom_col1:
        # 背景素材上传区域（用于替换曲目背景图和难度框图像）
        with st.expander("前景素材"):
                tab_bg, tab_frames = st.tabs(["谱面确认框架", "难度框"])
                with tab_bg:
                    if themes in ("default", "custom_default"):
                        st.info("上传谱面确认框架（.png，分辨率 1920 × 1080）")
                        
                        # 初始化状态
                        if "bg_image_upload_info" not in st.session_state:
                            st.session_state.bg_image_upload_info = None
                        
                        # 检查备份文件是否存在
                        bg_image_bak_path = os.path.join(f"{image_root_path}/Base/content/default", "content_base-bak.png")
                        has_bg_image_backup = os.path.exists(bg_image_bak_path)
                        
                        # 显示当前图片信息
                        current_bg_image_path = os.path.join(f"{image_root_path}/Base/content/default", "content_base.png")
                        if current_bg_image_path and os.path.exists(current_bg_image_path):
                            st.image(current_bg_image_path, caption="素材预览窗") # 添加窗口预览
                            bginfo_col1, bginfo_col2 = st.columns([.45, .55])
                            with bginfo_col1:
                                file_size = os.path.getsize(current_bg_image_path) / (1024 * 1024)  # MB
                                st.caption(f"当前使用 content_base.png ({file_size:.2f} MB)")
                            with bginfo_col2:
                                # 显示备份文件信息（如果有）
                                if has_bg_image_backup:
                                    bak_size = os.path.getsize(bg_image_bak_path) / (1024 * 1024)  # MB
                                    st.caption(f"原始备份 content_base-bak.png ({bak_size:.2f} MB)", help="如果自动还原失败，请手动复制 content_base-bak.png 修改为 content_base.png 还原")
                        
                        # 如果已经有上传信息，显示上传状态
                        if st.session_state.bg_image_upload_info:
                            bg_col1, bg_col2, bg_col3 = st.columns([1, .5, .5], vertical_alignment="center")
                            with bg_col1:
                                st.success(f"✅ 图片已更新为：{st.session_state.bg_image_upload_info['name']}")
                            with bg_col2:
                                if st.button("上传新图片", key="upload_new_bg_image", width='stretch'):
                                    st.session_state.bg_image_upload_info = None
                                    # 清掉上传控件残留的旧文件，避免弹回旧确认卡
                                    st.session_state.pop("bg_image_uploader", None)
                                    st.rerun()
                            with bg_col3:
                                # 只有存在备份文件时才显示还原按钮
                                if has_bg_image_backup:
                                    if st.button("还原图片", key="restore_bg_image", width='stretch'):
                                        try:
                                            # 还原操作：用备份文件替换当前文件
                                            if current_bg_image_path:
                                                # 删除当前文件
                                                if os.path.exists(current_bg_image_path):
                                                    os.remove(current_bg_image_path)
                                                # 复制备份文件
                                                shutil.copy2(bg_image_bak_path, current_bg_image_path)
                                                st.toast("✅ 图片已还原为原始素材！", icon="✅")
                                                st.session_state.bg_image_upload_info = None
                                                st.session_state.pop("bg_image_uploader", None)
                                                st.rerun()
                                        except Exception as e:
                                            st.error(f"还原失败：{str(e)}", icon="❌")
                                else:
                                    st.button("还原背景图片", key="restore_bg_image_disabled",
                                            width='stretch', disabled=True, 
                                            help="没有找到原始备份文件")
                        else:
                            # 显示文件上传器
                            bg_image_file = st.file_uploader(
                                "选择自定义背景图片", type="png",key="bg_image_uploader", disabled=sel_preset_style != "自定义", 
                                help="❌️ 仅自定义样式可修改" if sel_preset_style != "自定义" else "将替换现有的 content_base.png 文件（将应用到所有谱面确认）"
                            )
                            
                            # 如果选择了文件，显示文件信息和确认按钮
                            if bg_image_file is not None:
                                with st.container(border=True):
                                    st.write("**上传文件信息**")
                                    col1, col2 = st.columns(2)
                                    with col1:
                                        st.write(f"文件名：{bg_image_file.name}")
                                        st.write(f"大小：{bg_image_file.size / (1024 * 1024):.2f} MB")
                                    
                                    with col2:
                                        confirm_col1, confirm_col2 = st.columns(2)
                                        with confirm_col1:
                                            if st.button("确认替换", type="primary", key="confirm_bg_image", width='stretch'):
                                                if current_bg_image_path:
                                                    try:
                                                        # 备份当前文件（如果存在且没有备份）
                                                        if os.path.exists(current_bg_image_path) and not has_bg_image_backup:
                                                            shutil.copy2(current_bg_image_path, bg_image_bak_path)
                                                        
                                                        # 保存新文件
                                                        with open(current_bg_image_path, "wb") as f:
                                                            f.write(bg_image_file.getbuffer())
                                                        
                                                        # 存储上传信息
                                                        st.session_state.bg_image_upload_info = {
                                                            "name": bg_image_file.name,
                                                            "size": bg_image_file.size
                                                        }
                                                        st.rerun()
                                                    except Exception as e:
                                                        st.error(f"替换失败：{str(e)}", icon="❌")
                                                else:
                                                    st.error("无法保存：未找到有效的图片路径", icon="❌")
                                        
                                        with confirm_col2:
                                            if st.button("取消", key="cancel_bg_image", width='stretch'):
                                                # 清除上传的文件状态
                                                st.session_state.pop("bg_image_uploader", None)
                                                st.rerun()
                    elif themes in ("init", "custom_init"):
                        st.error("init 样式的谱面确认框架与难度框合并，无法在此处修改。", icon="❌")
                    elif themes in ("ra16", "custom_ra16"):
                        st.info("ra16 是单张底图（白框 + 评论框 + 曲目条一起画好的）。想换背景就替换 "
                                "assets/images/Base/content/ra16/content_base.png，这里暂不提供上传。", icon="ℹ️")
                        _ra16_base = os.path.join(image_root_path, "Base/content/ra16/content_base.png")
                        if os.path.exists(_ra16_base):
                            st.image(_ra16_base, caption="ra16 底图预览（只读）")
                    elif themes in ("mmj", "custom_mmj"):
                        st.info("mmj 是平面分表底图（带透明视频窗；曲绘与版本 Logo 由程序叠上去）。"
                                "想换底图就替换 assets/images/Base/content/mmj/content_base.png，这里不提供上传。",
                                icon="ℹ️")
                        _mmj_base = os.path.join(image_root_path, "Base/content/mmj/content_base.png")
                        if os.path.exists(_mmj_base):
                            st.image(_mmj_base, caption="mmj 底图预览（只读）")
                    else:
                        st.info("这个模板没有可替换的谱面确认框架素材。", icon="ℹ️")

                    if themes in ("mmj", "custom_mmj"):
                        st.divider()
                        st.markdown("**显示项目**")
                        _cur_show_logo = bool(custom_data.get("showVersionLogo", True))
                        _show_logo = st.checkbox(
                            "显示版本 Logo", value=_cur_show_logo, key="mmj_show_logo",
                            help="依曲目版本自动取 versions/{版本号}.png；没有图就显示版本名文字，都没有就留空",
                        )
                        if _show_logo != _cur_show_logo:
                            custom_data["showVersionLogo"] = _show_logo
                            save_config(custom_dir, custom_data)
                            st.rerun()
                        _cur_show_jacket = bool(custom_data.get("showJacket", True))
                        _show_jacket = st.checkbox(
                            "显示曲绘", value=_cur_show_jacket, key="mmj_show_jacket",
                            help="本机 jackets/{曲目ID}.png 优先，没有才去落雪 CDN 抓；关掉就留白框",
                        )
                        if _show_jacket != _cur_show_jacket:
                            custom_data["showJacket"] = _show_jacket
                            save_config(custom_dir, custom_data)
                            st.rerun()
                        st.caption("版本 Logo 素材放 assets/images/Base/content/versions/{版本号}.png"
                                   "（例：20500 = HERA 那一期）；曲绘放 "
                                   "assets/images/Base/content/mmj/jackets/{曲目ID}.png 或 {曲名}.png。")
                
                with tab_frames:
                    if themes in ("ra16", "custom_ra16", "mmj", "custom_mmj"):
                        st.info("此模板不提供难度框素材：难度是直接画在底图／程序文字里的，没有可替换的边框图。", icon="ℹ️")
                    else:
                        st.info("上传难度框图像（.png，对应不同难度等级的边框）")
                    
                        # 难度等级选择
                        frame_levels = {
                            # "0": "BASIC",
                            "2": "EXPERT", 
                            "3": "MASTER",
                            "4": "ULTIMA"
                        }
                    
                        selected_level = st.selectbox(
                            "选择要替换的难度等级",
                            options=list(frame_levels.keys()),
                            format_func=lambda x: f"{frame_levels[x]} (等级 {x})",
                            help="选择要替换的难度边框图片"
                        )
                    
                        # 初始化状态
                        frame_state_key = f"frame_{selected_level}_upload_info"
                        if frame_state_key not in st.session_state:
                            st.session_state[frame_state_key] = None
                    
                        # 检查备份文件是否存在
                        # 先给空串再判：themes 是存档里的自由字段，出现没枚举的名字时
                        # 旧写法根本没绑定 frame_bak_path，下一行 os.path.exists 直接
                        # UnboundLocalError。空串=没有备份，语义与"该模板不存备份"一致。
                        frame_bak_path = ""
                        if themes in ("default", "custom_default"):
                            frame_bak_path = os.path.join(image_root_path, f"Frames/{selected_level}-bak.png")
                        elif themes in ("init", "custom_init"):
                            frame_bak_path = os.path.join(image_root_path, f"Base/content/init/{selected_level}-bak.png")
                        has_frame_backup = bool(frame_bak_path) and os.path.exists(frame_bak_path)
                    
                        # 显示当前图片信息
                        # 先绑定再分支：themes 是存档里的自由字段，出现没枚举的名字时
                        # 旧写法根本不绑定，下一行 `if current_frame_path and ...` 就崩
                        current_frame_path = ""
                        if themes in ("default", "custom_default"):
                            current_frame_path = os.path.join(image_root_path, f"Frames/{selected_level}.png")
                        elif themes in ("init", "custom_init"):
                            current_frame_path = os.path.join(image_root_path, f"Base/content/init/{selected_level}.png")
                        if current_frame_path and os.path.exists(current_frame_path):
                            st.image(current_frame_path, caption="素材预览窗")
                            frameinfo_col1, frameinfo_col2 = st.columns(2)
                            with frameinfo_col1:
                                file_size = os.path.getsize(current_frame_path) / 1024  # KB
                                st.caption(f"当前使用 {selected_level}.png ({file_size:.2f} KB)")
                        
                            with frameinfo_col2:
                                # 显示备份文件信息（如果有）
                                if has_frame_backup:
                                    bak_size = os.path.getsize(frame_bak_path) / 1024  # KB
                                    st.caption(f"原始备份 {selected_level}-bak.png ({bak_size:.2f} KB)", help="如果自动还原失败，请手动复制备份文件还原")
                    
                        # 如果已经有上传信息，显示上传状态
                        if st.session_state[frame_state_key]:
                            frame_col1, frame_col2, frame_col3 = st.columns([1, .5, .5], vertical_alignment="center")
                            with frame_col1:
                                st.success(f"{frame_levels[selected_level]} 边框已更新为：{st.session_state[frame_state_key]['name']}", icon="✅")
                            with frame_col2:
                                if st.button("上传新边框", key=f"upload_new_frame_{selected_level}", width='stretch'):
                                    st.session_state[frame_state_key] = None
                                    # 清掉上传控件残留的旧文件，避免弹回旧确认卡
                                    st.session_state.pop(f"frame_uploader_{selected_level}", None)
                                    st.rerun()
                            with frame_col3:
                                # 只有存在备份文件时才显示还原按钮
                                if has_frame_backup:
                                    if st.button("还原边框图片", key=f"restore_frame_{selected_level}", width='stretch'):
                                        try:
                                            # 还原操作：用备份文件替换当前文件
                                            if current_frame_path:
                                                # 删除当前文件
                                                if os.path.exists(current_frame_path):
                                                    os.remove(current_frame_path)
                                                # 复制备份文件
                                                shutil.copy2(frame_bak_path, current_frame_path)
                                                st.toast(f"✅ {frame_levels[selected_level]} 边框已还原为原始素材！", icon="✅")
                                                st.session_state[frame_state_key] = None
                                                st.session_state.pop(f"frame_uploader_{selected_level}", None)
                                                st.rerun()
                                        except Exception as e:
                                            st.error(f"还原失败：{str(e)}", icon="❌")
                                else:
                                    st.button("还原边框图片", key=f"restore_frame_{selected_level}_disabled",
                                            width='stretch', disabled=True, 
                                            help="没有找到原始备份文件")
                        else:
                            # 显示文件上传器
                            frame_file = st.file_uploader(
                                f"选择 {frame_levels[selected_level]} 边框", type="png",
                                key=f"frame_uploader_{selected_level}", disabled=sel_preset_style != "自定义",
                                help="❌️ 仅自定义样式可修改" if sel_preset_style != "自定义" else f"将替换现有的 {selected_level}.png 文件（{frame_levels[selected_level]} 难度边框）"
                            )
                        
                            # 如果选择了文件，显示文件信息和确认按钮
                            if frame_file is not None:
                                with st.container(border=True):
                                    st.write("**上传文件信息**")
                                    col1, col2 = st.columns(2)
                                    with col1:
                                        st.write(f"文件名：{frame_file.name}")
                                        st.write(f"大小：{frame_file.size / 1024:.2f} KB")
                                
                                    with col2:
                                        confirm_col1, confirm_col2 = st.columns(2)
                                        with confirm_col1:
                                            if st.button("确认替换", type="primary", key=f"confirm_frame_{selected_level}", width='stretch'):
                                                if current_frame_path:
                                                    try:
                                                        # 备份当前文件（如果存在且没有备份）
                                                        if os.path.exists(current_frame_path) and not has_frame_backup:
                                                            shutil.copy2(current_frame_path, frame_bak_path)
                                                    
                                                        # 保存新文件
                                                        with open(current_frame_path, "wb") as f:
                                                            f.write(frame_file.getbuffer())
                                                    
                                                        # 存储上传信息
                                                        st.session_state[frame_state_key] = {
                                                            "name": frame_file.name,
                                                            "size": frame_file.size
                                                        }
                                                        st.rerun()
                                                    except Exception as e:
                                                        st.error(f"替换失败：{str(e)}", icon="❌")
                                                else:
                                                    st.error("无法保存：未找到有效的图片路径", icon="❌")
                                    
                                        with confirm_col2:
                                            if st.button("取消", key=f"cancel_frame_{selected_level}", width='stretch'):
                                                # 清除上传的文件状态
                                                st.session_state.pop(f"frame_uploader_{selected_level}", None)
                                                st.rerun()

    with custom_col2:
        # 背景素材上传区域（用于替换）
        with st.expander("背景素材"):
            tab_video, tab_audio = st.tabs(["背景视频", "背景音乐"])
            # 添加悬停效果CSS（和上面共用）
            with tab_video:
                # mmj 的片头背景是「背景图片」（Base/intro/mmj/Background.png），不是默认的 bg.mp4。
                # 先显示/允许替换这张图，再往下才是全片共用的背景视频。
                if themes in ("mmj", "custom_mmj"):
                    _mmj_bg_dir = os.path.join(image_root_path, "Base/intro", "mmj")
                    _mmj_bg_path = os.path.join(_mmj_bg_dir, "Background.png")
                    _mmj_bg_bak = os.path.join(_mmj_bg_dir, "Background_bak.png")
                    st.info("mmj 的**底图**是这张舞台图（不是默认的 bg.mp4）；成绩板透明处透出的就是它。", icon="ℹ️")
                    if os.path.exists(_mmj_bg_path):
                        st.image(_mmj_bg_path, caption="底图预览窗（mmj）", width=520)
                        st.caption(f"当前底图：Background.png ({os.path.getsize(_mmj_bg_path) / 1024 / 1024:.2f} MB)")
                    else:
                        st.warning("未找到 Background.png（mmj 片头背景图）。", icon="⚠️")
                    _mmj_bg_new = st.file_uploader(
                        "上传新的底图（.png，替换 mmj 舞台底图）",
                        type=["png"], key="mmj_bg_img_upload",
                        help="替换 assets/images/Base/intro/mmj/Background.png；原图会备份成 Background_bak.png",
                    )
                    if _mmj_bg_new is not None:
                        if st.button("确认替换底图", type="primary", key="mmj_bg_img_confirm", width="stretch"):
                            try:
                                if os.path.exists(_mmj_bg_path) and not os.path.exists(_mmj_bg_bak):
                                    shutil.copy2(_mmj_bg_path, _mmj_bg_bak)
                                with open(_mmj_bg_path, "wb") as _mmj_f:
                                    _mmj_f.write(_mmj_bg_new.getbuffer())
                                # 背景影片是從這張圖快取出來的，換圖就清掉讓它重生
                                _cached_intro_bg = os.path.join(bgclips_path, "bg_intro_mmj.mp4")
                                if os.path.exists(_cached_intro_bg):
                                    os.remove(_cached_intro_bg)
                                st.success("已更新 mmj 底图；底图影片快取已清除，出片时会依新图重生。", icon="✅")
                                st.rerun()
                            except Exception as _mmj_exc:
                                st.error(f"替换失败：{_mmj_exc}", icon="❌")
                    st.divider()
                    st.caption("以下是全片共用的背景视频 bg.mp4（没有专属底图的模板用）：")

                st.info("上传视频背景素材（.mp4，分辨率推荐 1080p）", icon="ℹ️")
                st.warning("请不要上传过长过大的文件（> 1min | > 10MB），否则会导致生成时因内存不足直接失败", icon="⚠️")
                
                # 初始化状态
                if "video_upload_info" not in st.session_state:
                    st.session_state.video_upload_info = None
                
                # 检查备份文件是否存在
                # 取不到目录时给空串而不是 None：下游一律是 `if x and os.path.exists(x)`
                # 这种真值判断，"" 与 None 同为假值，行为不变，但类型收成 str
                # （实测这一处消掉 10 条静态报错）。
                video_bak_path = os.path.join(bgclips_path, "bg_bak.mp4") if bgclips_path else ""
                has_video_backup = os.path.exists(video_bak_path) if video_bak_path else False
                

                
                # 显示当前视频信息（始终显示）
                current_video_path = os.path.join(bgclips_path, "bg.mp4") if bgclips_path else ""

                # 显示背景视频的预览窗口：优先播当前使用的 bg.mp4（含替换后的版本），
                # 文件缺失时回退原始备份，两者都没有则提示而不是渲染空播放器
                if current_video_path and os.path.exists(current_video_path):
                    st.video(current_video_path, format="video/mp4", start_time=0, width=520)
                    st.caption("背景视频预览窗", text_alignment="center")
                elif has_video_backup:
                    st.video(video_bak_path, format="video/mp4", start_time=0, width=520)
                    st.caption("背景视频预览窗（当前 bg.mp4 缺失，预览的是原始备份）", text_alignment="center")
                else:
                    st.warning("未找到背景视频素材（bg.mp4 与备份均不存在），已跳过预览。", icon="⚠️")
                if current_video_path and os.path.exists(current_video_path):
                    bginfo_col1, bginfo_col2 = st.columns(2)
                    with bginfo_col1:
                        file_size = os.path.getsize(current_video_path) / (1024 * 1024)  # MB
                        st.caption(f"当前视频：bg.mp4 ({file_size:.2f} MB)")
                    
                    with bginfo_col2:
                        # 显示备份文件信息（如果有）
                        if has_video_backup:
                            bak_size = os.path.getsize(video_bak_path) / (1024 * 1024)  # MB
                            st.caption(f"原始备份：bg_bak.mp4 ({bak_size:.2f} MB)", help="如果自动还原失败，请手动复制 bg_bak.mp4 修改为 bg.mp4 还原")
                
                # 如果已经有上传信息，显示上传状态
                if st.session_state.video_upload_info:
                    bg_col1, bg_col2, bg_col3 = st.columns([1, .5, .5], vertical_alignment="center")
                    with bg_col1:
                        st.success(f"✅ 视频已更新为：{st.session_state.video_upload_info['name']}")
                    with bg_col2:
                        if st.button("上传新视频", key="upload_new_video", width='stretch'):
                            st.session_state.video_upload_info = None
                            # 清掉上传控件残留的旧文件，避免弹回旧确认卡
                            st.session_state.pop("bg_video_uploader", None)
                            st.rerun()
                    with bg_col3:
                        # 只有存在备份文件时才显示还原按钮
                        if has_video_backup:
                            if st.button("还原背景素材", key="restore_video", width='stretch'):
                                try:
                                    # 还原操作：用备份文件替换当前文件
                                    if current_video_path:
                                        # 删除当前文件
                                        if os.path.exists(current_video_path):
                                            os.remove(current_video_path)
                                        # 复制备份文件
                                        shutil.copy2(video_bak_path, current_video_path)
                                        st.toast("✅ 视频已还原为原始素材！", icon="✅")
                                        st.session_state.video_upload_info = None
                                        st.session_state.pop("bg_video_uploader", None)
                                        st.rerun()
                                except Exception as e:
                                    st.error(f"还原失败：{str(e)}", icon="❌")
                        else:
                            st.button("还原背景素材", key="restore_video_disabled",
                                    width='stretch', disabled=True, 
                                    help="没有找到原始备份文件")
                else:
                    # 显示文件上传器（背景視頻是所有模板共用的全域素材，不再限制「自定义」模式）
                    video_file = st.file_uploader(
                        "选择视频文件",
                        type="mp4",
                        key="bg_video_uploader",
                        help="替换 assets/BgClips/bg.mp4，所有模板共用；ra16 这类全屏底图会把它盖住，但文件仍然生效"
                    )
                    
                    # 如果选择了文件，显示文件信息和确认按钮
                    if video_file is not None:
                        with st.container(border=True):
                            st.write("**上传文件信息**")
                            col1, col2 = st.columns(2)
                            with col1:
                                st.write(f"文件名：{video_file.name}")
                                st.write(f"大小：{video_file.size / (1024 * 1024):.2f} MB")
                            
                            with col2:
                                confirm_col1, confirm_col2 = st.columns(2)
                                with confirm_col1:
                                    if st.button("确认替换", type="primary", key="confirm_video", width='stretch'):
                                        if bgclips_path and current_video_path:
                                            try:
                                                # 备份当前文件（如果存在且没有备份）
                                                if os.path.exists(current_video_path) and not has_video_backup:
                                                    shutil.copy2(current_video_path, video_bak_path)
                                                
                                                # 保存新文件
                                                with open(current_video_path, "wb") as f:
                                                    f.write(video_file.getbuffer())
                                                
                                                # 存储上传信息
                                                st.session_state.video_upload_info = {
                                                    "name": video_file.name,
                                                    "size": video_file.size
                                                }
                                                st.rerun()
                                            except Exception as e:
                                                st.error(f"替换失败：{str(e)}", icon="❌")
                                        else:
                                            st.error("无法保存：未找到有效的存档路径", icon="❌")
                                
                                with confirm_col2:
                                    if st.button("取消", key="cancel_video", width='stretch'):
                                        # 清除上传的文件状态
                                        st.session_state.pop("bg_video_uploader", None)
                                        st.rerun()

            with tab_audio:
                st.info("上传背景音乐（.mp3 格式）")
                
                # 初始化状态
                if "audio_upload_info" not in st.session_state:
                    st.session_state.audio_upload_info = None
                
                # 检查备份文件是否存在
                audio_bak_path = os.path.join(audios_path, "bgm_bak.mp3") if audios_path else ""
                has_audio_backup = os.path.exists(audio_bak_path) if audio_bak_path else False
                

                
                # 显示当前音频信息（始终显示）
                current_audio_path = os.path.join(audios_path, "bgm.mp3") if audios_path else ""

                # 显示音频试听条：优先播当前使用的 bgm.mp3（含替换后的版本），
                # 文件缺失时回退原始备份，两者都没有则提示而不是渲染空播放器
                if current_audio_path and os.path.exists(current_audio_path):
                    st.audio(current_audio_path, format="audio/mp3", start_time=0)
                    st.caption("背景音乐试听", text_alignment="center")
                elif has_audio_backup:
                    st.audio(audio_bak_path, format="audio/mp3", start_time=0)
                    st.caption("背景音乐试听（当前 bgm.mp3 缺失，试听的是原始备份）", text_alignment="center")
                else:
                    st.warning("未找到背景音乐素材（bgm.mp3 与备份均不存在），已跳过试听。", icon="⚠️")
                if current_audio_path and os.path.exists(current_audio_path):
                    bgminfo_col1, bgminfo_col2 = st.columns(2)
                    with bgminfo_col1:
                        file_size = os.path.getsize(current_audio_path) / (1024 * 1024)  # MB
                        st.caption(f"当前音频：bgm.mp3 ({file_size:.2f} MB)")
                    
                    with bgminfo_col2:
                        # 显示备份文件信息（如果有）
                        if has_audio_backup:
                            bak_size = os.path.getsize(audio_bak_path) / (1024 * 1024)  # MB
                            st.caption(f"原始备份：bgm_bak.mp3 ({bak_size:.2f} MB)", help="如果自动还原失败，请手动复制 bgm_bak.mp3 修改为 bgm.mp3 还原")
                
                # 如果已经有上传信息，显示上传状态
                if st.session_state.audio_upload_info:
                    bgm_col1, bgm_col2, bgm_col3 = st.columns([1, .5, .5], vertical_alignment="center")
                    with bgm_col1:
                        st.success(f"✅ 音频已更新为：{st.session_state.audio_upload_info['name']}")
                    with bgm_col2:
                        if st.button("上传新音频", key="upload_new_audio", width='stretch'):
                            st.session_state.audio_upload_info = None
                            # 清掉上传控件残留的旧文件，避免弹回旧确认卡
                            st.session_state.pop("bgm_audio_uploader", None)
                            st.rerun()
                    with bgm_col3:
                        # 只有存在备份文件时才显示还原按钮
                        if has_audio_backup:
                            if st.button("还原背景音乐", key="restore_audio", width='stretch', help="如果自动还原失败，请手动复制 bgm_bak.mp4 修改为 bgm.mp4 还原"):
                                try:
                                    # 还原操作
                                    if current_audio_path:
                                        # 删除当前文件
                                        if os.path.exists(current_audio_path):
                                            os.remove(current_audio_path)
                                        # 复制备份文件
                                        shutil.copy2(audio_bak_path, current_audio_path)
                                        st.toast("✅ 音频已还原为原始素材！", icon="✅")
                                        st.session_state.audio_upload_info = None
                                        st.session_state.pop("bgm_audio_uploader", None)
                                        st.rerun()
                                except Exception as e:
                                    st.error(f"还原失败：{str(e)}", icon="❌")
                        else:
                            st.button("还原背景音乐", key="restore_audio_disabled",
                                    width='stretch', disabled=True,
                                    help="没有找到原始备份文件")
                else:
                    # 显示文件上传器（背景音樂同樣是全域素材，所有模板共用）
                    audio_file = st.file_uploader(
                        "选择音频文件",
                        type="mp3",
                        key="bgm_audio_uploader",
                        help="替换 assets/Audios/bgm.mp3，所有模板共用（只影响片头／片尾）"
                    )
                    
                    # 如果选择了文件，显示文件信息和确认按钮
                    if audio_file is not None:
                        with st.container(border=True):
                            st.write("**上传文件信息**")
                            col1, col2 = st.columns(2)
                            with col1:
                                st.write(f"文件名：{audio_file.name}")
                                st.write(f"大小：{audio_file.size / (1024 * 1024):.2f} MB")
                            
                            with col2:
                                confirm_col1, confirm_col2 = st.columns(2)
                                with confirm_col1:
                                    if st.button("确认替换", type="primary", key="confirm_audio", width='stretch'):
                                        if audios_path and current_audio_path:
                                            try:
                                                # 备份当前文件（如果存在且没有备份）
                                                if os.path.exists(current_audio_path) and not has_audio_backup:
                                                    shutil.copy2(current_audio_path, audio_bak_path)
                                                
                                                # 保存新文件
                                                with open(current_audio_path, "wb") as f:
                                                    f.write(audio_file.getbuffer())
                                                
                                                # 存储上传信息
                                                st.session_state.audio_upload_info = {
                                                    "name": audio_file.name,
                                                    "size": audio_file.size
                                                }
                                                st.rerun()
                                            except Exception as e:
                                                st.error(f"替换失败：{str(e)}", icon="❌")
                                        else:
                                            st.error("无法保存：未找到有效的存档路径", icon="❌")
                                
                                with confirm_col2:
                                    if st.button("取消", key="cancel_audio", width='stretch'):
                                        # 清除上传的文件状态
                                        st.session_state.pop("bgm_audio_uploader", None)
                                        st.rerun()

# 递归处理坐标输入框
def render_coordinates(key_prefix, data, base_path="", name_mapping=None, use_expander=True):
    """
    递归处理坐标输入框
    Args:
        key_prefix: 基础路径前缀（如 "position"）
        data: 要处理的JSON数据
        base_path: 当前处理的路径（用于生成唯一key）
        name_mapping: 键名到显示名称的映射字典
        use_expander: 是否对当前层的字典使用expander（默认为True）
    """
    if name_mapping is None:
        name_mapping = {}
    
    idx = 0
    for key, value in data.items():
        # 构建当前路径
        current_path = f"{base_path}.{key}" if base_path else key
        # 构建唯一key（包含基础前缀）
        unique_key = f"{key_prefix}.{current_path}" if key_prefix else current_path
        
        # 获取显示名称（如果有映射则使用映射，否则使用原键名）
        display_name = name_mapping.get(key, key)
        
        if isinstance(value, list) and len(value) == 2:  # 处理坐标 [x, y]
            # 判断是否为浮点数（比例系数）
            is_ratio_x = isinstance(value[0], float) and not value[0].is_integer()
            is_ratio_y = isinstance(value[1], float) and not value[1].is_integer()
            is_ratio = is_ratio_x or is_ratio_y
            
            title, col1, col2 = st.columns(3, vertical_alignment="center")
            
            with title:
                st.header(display_name)  # 使用显示名称
            with col1:
                # 检查原始值是否为整数，或者浮点数是否等于整数
                original_x = value[0]
                is_int_x = isinstance(original_x, int) or (isinstance(original_x, float) and original_x.is_integer())
                
                # 根据数据类型设置标签
                x_label = "X 比例系数" if is_ratio else "X 坐标(px)"
                x = st.number_input(
                    x_label, disabled=sel_preset_style != "自定义",
                    value=original_x, help="❌️ 仅自定义样式可修改" if sel_preset_style != "自定义" else None,
                    step=1 if is_int_x else 0.1,
                    format="%d" if is_int_x else "%f",
                    key=f"{unique_key}_x",
                )
            with col2:
                # 检查原始值是否为整数，或者浮点数是否等于整数
                original_y = value[1]
                is_int_y = isinstance(original_y, int) or (isinstance(original_y, float) and original_y.is_integer())
                
                # 根据数据类型设置标签
                y_label = "Y 比例系数" if is_ratio else "Y 坐标(px)"
                y = st.number_input(
                    y_label, disabled=sel_preset_style != "自定义",
                    value=original_y, help="❌️ 仅自定义样式可修改" if sel_preset_style != "自定义" else None,
                    step=1 if is_int_y else 0.1,
                    format="%d" if is_int_y else "%f",
                    key=f"{unique_key}_y",
                )
            
            # 根据原始数据类型决定返回整数还是浮点数
            if is_int_x and is_int_y:
                data[key] = [int(x), int(y)]
            else:
                data[key] = [float(x), float(y)]
                
            idx += 1
        
        elif isinstance(value, dict):  # 处理嵌套字典
            # 判断是否使用expander
            if use_expander:
                with st.expander(f"{display_name}"):
                    # 对下一级决定是否使用expander
                    # level 下面的 integer、current、next 可能也需要expander？根据需求调整
                    next_use_expander = key == "level"  # 如果是level，则它的子项也使用expander
                    render_coordinates(key_prefix, value, base_path=current_path, 
                                    name_mapping=name_mapping, use_expander=next_use_expander)
            else:
                # 不使用expander，直接渲染内容
                render_coordinates(key_prefix, value, base_path=current_path, 
                                name_mapping=name_mapping, use_expander=True)  # 内层默认使用expander

# 在文件开头添加通用配置渲染函数
def render_simple_config(data, config_type, display_names, columns_per_row=4, sel_preset_style=None):
    """
    渲染配置项（支持颜色、大小、宽度、对齐等）
    
    Args:
        data: 配置数据字典（支持嵌套结构）
        config_type: 配置类型 ('color', 'size', 'maxWidth', 'align')
        display_names: 键名到显示名称的映射字典
        columns_per_row: 每行显示的列数
        sel_preset_style: 当前选中的样式（用于判断是否可编辑）
    """
    # 配置类型信息
    config_info = {
        'color': {
            "name": "颜色配置",
            'info': "调整字体颜色",
            'help': "❌️ 仅自定义样式可修改",
            'widget': 'color_picker',
            'params': {}
        },
        'size': {
            "name": "字体大小配置",
            'info': "调整字体大小（单位：像素）",
            'help': "❌️ 仅自定义样式可修改",
            'widget': 'number_input',
            'params': {'min_value': 1, 'step': 1}
        },
        'maxWidth': {
            "name": "最大宽度配置",
            'info': "调整最大宽度（单位：像素）",
            'help': "❌️ 仅自定义样式可修改",
            'widget': 'number_input',
            'params': {'min_value': 1, 'step': 1}
        },
        'align': {
            "name": "对齐方式配置",
            'info': "调整文本对齐方式",
            'help': "❌️ 仅自定义样式可修改",
            'widget': 'selectbox',
            'params': {'options': ["left", "center", "right"]}
        }
    }
    
    info = config_info[config_type]
    is_color_config = config_type == 'color'
    
    # 收集所有配置项（支持嵌套结构）
    def collect_items(data, prefix="", items=None):
        """递归收集配置项"""
        if items is None:
            items = []
        
        for key, value in data.items():
            if isinstance(value, dict) and is_color_config:
                # 只有颜色配置需要递归处理嵌套字典
                collect_items(value, f"{prefix}{key}.", items)
            elif not isinstance(value, dict):  # 非字典类型作为配置项
                display_name = display_names.get(key, key)
                items.append({
                    'path': prefix + key,
                    'display': display_name,
                    'value': value,
                    'key_parts': key  # 用于非嵌套结构
                })
            elif not is_color_config:
                # 非颜色配置但遇到字典（不应该发生，但做个保护）
                collect_items(value, f"{prefix}{key}.", items)
        
        return items
    
    # 收集配置项
    config_items = collect_items(data)
    
    if not config_items:
        return
    
    # 使用expander和列布局
    with st.expander(f"{info['name']}"):
        st.info(info['info'])
        
        # 计算行数和列布局
        rows = (len(config_items) + columns_per_row - 1) // columns_per_row
        
        for row_idx in range(rows):
            cols = st.columns(columns_per_row)
            start_idx = row_idx * columns_per_row
            end_idx = min(start_idx + columns_per_row, len(config_items))
            
            for col_idx, item in enumerate(config_items[start_idx:end_idx]):
                with cols[col_idx]:
                    # 根据配置类型渲染不同的控件
                    if info['widget'] == 'color_picker':
                        # 颜色选择器
                        hex_color = f"#{item['value'][0]:02x}{item['value'][1]:02x}{item['value'][2]:02x}"
                        new_value_hex = st.color_picker(
                            item['display'],
                            hex_color,
                            key=f"color_{item['path'].replace('.', '_')}",
                            disabled=sel_preset_style != "自定义",
                            help=info['help']
                        )
                        
                        if new_value_hex:
                            # 转换回RGB
                            new_value = [
                                int(new_value_hex[1:3], 16),
                                int(new_value_hex[3:5], 16),
                                int(new_value_hex[5:7], 16)
                            ]
                            
                            # 更新原始数据（支持嵌套路径）
                            if '.' in item['path']:
                                parts = item['path'].split('.')
                                target = data
                                for part in parts[:-1]:
                                    target = target[part]
                                target[parts[-1]] = new_value
                            else:
                                data[item['path']] = new_value
                    
                    elif info['widget'] == 'number_input':
                        # 数字输入框
                        new_value = st.number_input(
                            item['display'],
                            value=item['value'],
                            key=f"{config_type}_{item['key_parts']}",
                            disabled=sel_preset_style != "自定义",
                            help=info['help'],
                            **info['params']
                        )
                        # 更新数据
                        data[item['key_parts']] = new_value
                    
                    elif info['widget'] == 'selectbox':
                        # 下拉选择框
                        options = info['params']['options']
                        current_index = options.index(item['value']) if item['value'] in options else 0
                        new_value = st.selectbox(
                            item['display'],
                            options,
                            index=current_index,
                            key=f"{config_type}_{item['key_parts']}",
                            disabled=sel_preset_style != "自定义",
                            help=info['help']
                        )
                        # 更新数据
                        data[item['key_parts']] = new_value

if os.path.exists(current_paths['custom_style']):
    # 在调用时指定要解析的标签和名称映射
    with st.expander("画面参数"):
        # 定义名称映射
        image_name_mapping = {
            "frame": "难度边框",
            "level": "等级信息",
            "integer": "整数等级",
            "current": "当前等级",
            "next": "下版本等级",
            "score": "分数",
            "rating": "定数",
            "combo": "连击数",
            "chain": "Chain 数",
            "title": "曲名",
            "artist": "艺术家",
            "bestNum": "Best 序号",
            "playCount": "游玩次数",
            "base": "背景位置",
            "text": "文本位置",
            "combined": "角标位置"  # init 模板特有
        }
        
        image_data = custom_data["position"]["image"]
        # 设置 use_expander=False 让 image 本身不使用 expander
        with st.expander("坐标设置"):
            render_coordinates("image", custom_data["position"]["image"], name_mapping=image_name_mapping, use_expander=False)
        
        display_names = {
            "title": "曲名",
            "artist": "曲师",
            "bestNum": "Best 序号",
            "playCount": "游玩次数",
            "level": "等级",
            "integer": "等级（整数）",
            "current": "当前版本等级",
            "next": "下版本等级",
            "rating": "Rating",
            "score": "得分",
            "number": "序号",
            "prefix": "前缀（角标）"
        }
        
        size_data = custom_data['size']
        render_simple_config(size_data, 'size', display_names, columns_per_row=len(size_data), sel_preset_style=sel_preset_style)

        # 颜色配置：两种模板均支持（早期版本 default 模板同样显示颜色编辑）
        color_data = custom_data['color']
        render_simple_config(color_data, 'color', display_names, columns_per_row=len(color_data), sel_preset_style=sel_preset_style)

        # maxWidth 仅 default 系列模板包含（init 模板无此配置项）
        if themes in ("default", "custom_default", "ra16", "custom_ra16"):
            width_data = custom_data['maxWidth']
            render_simple_config(width_data, 'maxWidth', display_names, columns_per_row=len(width_data), sel_preset_style=sel_preset_style)
        else:
            st.error("当前模版中未使用 maxWidth 配置项，已跳过", icon="❌️")

        align_data = custom_data["align"]
        render_simple_config(align_data, 'align', display_names, columns_per_row=len(align_data), sel_preset_style=sel_preset_style)
        
    col1, col2, col3, col4 = st.columns(4, vertical_alignment="center")
    with col1:
        if st.button("保存所有修改", width='stretch', disabled=sel_preset_style != "自定义"):
            try:
                # 保存新配置
                save_config(custom_dir, custom_data)
                
                st.toast("配置保存成功！", icon="✅")
                st.balloons()
                
            except Exception as e:
                st.error(f"保存失败：{str(e)}", icon="❌")

    with col2:
        if st.button("清除配置数据", width='stretch', help="将删除您的 customization.json 文件"):
            os.remove(current_paths['custom_style'])
            # 重置模式标记，避免下次进入仍停留在"自定义"状态
            st.session_state.preset_style = "default"
            st.toast("样式配置文件已删除，正在重载页面", icon="❗")
            time.sleep(3)
            st.rerun()
    with col3:
        if st.button("刷新坐标数据", width='stretch'):
            try:
                # 1. 清理所有相关的 session_state 键（这些是输入框存储的值）
                keys_to_clear = []
                for key in st.session_state.keys():
                    # 找出所有坐标相关的输入框键
                    # str(...) 是因为 streamlit 把 keys() 的返回写成 Key 而不是 str，
                    # Pylance 自带的引擎会在 `x in key` 上报"str 不在 Key 里"；运行时
                    # 这些键本来就是字符串（今天这句能跑就说明没有非 str 的键），包一层
                    # str 是空操作，只为把类型说清。
                    if any(x in str(key) for x in ['_x', '_y', 'image.']):
                        keys_to_clear.append(key)
                
                # 删除这些键
                for key in keys_to_clear:
                    del st.session_state[key]
                
                # 2. 重新读取配置文件
                fresh_data = load_config(current_paths['custom_style'])
                
                # 3. 清空并更新 custom_data
                custom_data.clear()
                if fresh_data and 'position' in fresh_data:
                    custom_data.update(fresh_data)
                    st.toast("坐标数据已刷新！", icon="✅")
                else:
                    st.toast("配置文件格式错误", icon="❌")
                
                time.sleep(3)
                # 4. 强制重新渲染页面
                st.rerun()
                
            except Exception as e:
                st.error(f"刷新失败：{str(e)}", icon="❌")
        
    with col4:
        preview_btn = st.button("生成预览图", type="primary", help="⚠️ 修改配置后，需要先保存，再重新生成 Best50 图像才能看到效果", width='stretch')

        # test_str = """
        # 啊🤪～啊🤪～啊咦😬啊咦😬啊→啊↑啊↓😨啊😰～嗯💥哎哎🤗哎哦哎嗯😋～哦哎🥳爱爱爱爱爱😍
        # 啊🤪～啊🤪～啊咦😬啊咦😬啊→啊↑啊↓😨啊😰～嗯💥嗯嗯👿滴嘚滴嘚😈唔😱嘟⬅️嘟↖️嘟⬆️嘟↗️嘟➡️嘟↘️嘟⬇️
        # """
    def update_preview_image(placeholder):
        b50_datas = load_config(current_paths['data_file'])
        # generate_single_image(b50_datas[0], custom_data, thumbnails_dir, "BEST", 1)
        try:
            generate_single_image(b50_datas[0], custom_data, thumbnails_dir)
        except Exception as e:
            # 失败时不落盘，此时不能再 st.image —— 目录里可能还留着上一次的预览图
            with placeholder:
                st.error(f"预览图生成失败：{e}", icon="❌")
            return
        with placeholder:
            st.image(f"{thumbnails_dir}/BEST_1.png")

    if preview_btn:
        preview_image_placeholder = st.expander("预览图", expanded=True)
        update_preview_image(preview_image_placeholder)

else:
    st.error("未找到自定义样式文件", icon="❌️")

# 使用说明
st.divider()
st.info("""
**使用说明**:
1. 选模板：「套用此模板」只做只读预览；选「套用并编辑 / 转为可编辑」才会复制进存档并开放「画面参数」编辑。
2. 改了坐标 / 颜色 / 字号后点「保存所有修改」，再点「生成预览图」看效果。
3. 样式改动要在「生成 Best50 图」页面重新出图，视频合成才会用上新样式。
""")

# 页面导航
# st.divider()
col_nav1, col_nav2 = st.columns(2)
with col_nav1:
    if st.button("返回首页", width='stretch'):
        st.switch_page("st_pages/0_homepage.py")

with col_nav2:
    if st.button("继续视频生成", width='stretch'):
        # 根据当前流程决定跳转到哪个页面
        if st.session_state.get('data_updated_step1', False):
            st.switch_page("st_pages/Generate_Pic_Resources.py")
        else:
            st.switch_page("st_pages/1_Setup_Achivments.py")
