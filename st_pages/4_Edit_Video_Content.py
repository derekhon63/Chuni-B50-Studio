import streamlit as st
import json, time, os, re, shutil, traceback, unicodedata
from datetime import datetime
from typing import Optional
from utils.PathUtils import *
from utils.DataUtils import gen_video_config, get_b50_data, merge_b50_data
from utils.PageUtils import read_save_meta
from utils.CommentEditorUI import render_nle_comment_tab, render_nle_style_tab
from utils.NleTimelineComponent import render_nle_timeline
from utils.NlePlayerComponent import build_player_payload, render_nle_player
from utils.TimelineUtils import (
    ensure_oped_sections,
    apply_oped_markers,
    add_oped_page,
    delete_oped_page,
    move_oped_page,
    move_main_clip,
    delete_main_clip,
    reorder_section_clip,
    resize_section_clip,
    sort_main_clips_countdown,
    import_transition_video,
    parse_b30_json_records,
    load_save_score_pool,
    create_b30_template_clip,
    start_background_clip_download,
    get_background_download_jobs,
    mark_background_download_synced,
    dismiss_background_download_job,
    split_timeline_clip,
    split_clip_text_segment,
    delete_clip_text_segment,
    build_main_clip_from_b30,
    build_custom_main_clip,
    add_main_clip,
    calc_timeline_summary,
)
from utils.Variables import REVERSE_LEVEL_LABELS, image_root_path, font_path
from utils.ImageUtils import render_all_images
from utils import SaveChips
from utils import SaveState as SS

DEFAULT_VIDEO_MAX_DURATION = 180


class overflowErr(Exception):
    """自定义异常，处理超出顺序 ID 限制的情况"""
    pass


# Premiere Pro 风格紧凑工具栏、无框扁平按钮与统一浅色工作室样式
st.markdown(
    """
    <style>
    .block-container { padding-top: 1.05rem !important; padding-bottom: 1.0rem !important; }
    div[data-testid="stButton"] > button,
    div[data-testid="stPopover"] > button {
        min-height: 1.75rem !important;
        padding: 0.16rem 0.42rem !important;
        font-size: 0.78rem !important;
        line-height: 1.15 !important;
        white-space: nowrap !important;
        border-radius: 4px !important;
    }
    div[data-testid="stButton"] > button[kind="tertiary"],
    div[data-testid="stPopover"] > button[kind="tertiary"] {
        border: none !important;
        background: transparent !important;
        box-shadow: none !important;
        padding: 0.14rem 0.34rem !important;
        min-height: 1.6rem !important;
        color: #334155 !important;
        font-weight: 600 !important;
    }
    div[data-testid="stButton"] > button[kind="tertiary"]:hover,
    div[data-testid="stPopover"] > button[kind="tertiary"]:hover {
        background: rgba(15, 23, 42, 0.08) !important;
        color: #0f172a !important;
    }
    div[data-testid="stButton"] > button[kind="tertiary"]:disabled {
        opacity: 0.35 !important;
    }
    div[data-testid="stHorizontalBlock"] { gap: 0.32rem !important; }
    button[data-baseweb="tab"] {
        padding: 0.25rem 0.65rem !important;
        font-size: 0.82rem !important;
        font-weight: 600 !important;
    }
    [data-testid="stMainBlockContainer"] {
        max-width: min(1800px, 100%) !important;
        margin-left: auto !important;
        margin-right: auto !important;
    }
    div[data-testid="stVideo"] video {
        max-height: 440px !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

G_config = read_global_config()

# 存檔列（改造報告 §4）：頂部一列 chips 取代「只有 popover 下拉」的舊做法。
# 重整頁面或換瀏覽器後 session 會消失，這條會從 b30_datas/.last_save.json 還原上次那份存檔，
# 不再出現「回來只剩首頁、要一路重選」。
_save_entry = SaveChips.render_save_bar("edit_save_bar")
SaveChips.render_state_banner(_save_entry)

username = st.session_state.get("username", None)
save_id = st.session_state.get("save_id", None)
current_paths: dict = {}

if not username:
    st.error("请先获取 Best50 存档！", icon="❌")
    st.stop()

if save_id:
    current_paths = get_data_paths(username, save_id)

# Zone 0: 顶部极简工作台栏
bar_col1, bar_col2 = st.columns([2.4, 1.1], vertical_alignment="center")
with bar_col1:
    st.markdown("#### Step 4-1 · B50 视频剪辑工作台")
with bar_col2:
    pop_label = f"{username} / {save_id or '未选择存档'}"
    with st.popover(pop_label, type="tertiary", width="stretch"):
        st.caption("切换当前用户的 Best50 存档（更换用户请回到 Step 1）")
        versions = get_user_versions(username)
        if versions:
            default_ver_idx = versions.index(save_id) if save_id in versions else 0
            selected_save_id = st.selectbox(
                "选择存档",
                versions,
                index=default_ver_idx,
                format_func=lambda x: f"{x} ({datetime.strptime(x.split('_')[0], '%Y%m%d').strftime('%Y-%m-%d')})",
            )
            if st.button("使用此存档", width="stretch"):
                if selected_save_id:
                    st.session_state.save_id = selected_save_id
                    st.session_state.pop("vc_missing_report", None)
                    st.session_state.pop("vc_pending_scan", None)
                    st.rerun()
        else:
            st.warning("未找到任何存档，请先在存档管理页获取！", icon="⚠️")

if not save_id or not current_paths:
    st.warning("未索引到存档，请在上方点击「存档」选择一份存档！", icon="⚠️")
    st.stop()

# 準備頁正在生成卡片／抓素材時，images/ 與 videos/downloads 都在被寫入：
# 這時進剪輯會拿到半套圖或正在替換的素材（報告 §5「生成中要鎖住會讀 images/ 的入口」）。
# 鎖是檔案事實（save_manifest.json 的 run 欄），超過 15 分鐘沒心跳就自動失效，
# 不會因為上次關了頁面就永久鎖住。
_edit_state = SS.derive(current_paths, username=username)
if _edit_state.get("running"):
    _run = _edit_state["running"]
    st.warning(
        f"準備頁正在生成（{_run.get('kind', 'prepare')}，開始於 {_run.get('started', '')}），"
        "卡片與素材可能只有半套。生成完成後再進來，或到「準備」頁等它結束。",
        icon="⏳",
    )
    st.stop()

image_output_path = f"{current_paths['image_dir']}/background"
video_config_output_file = current_paths['video_config']
old_video_config_file = current_paths['old_video_config']
video_download_path = DOWNLOADS_DIR


def refresh_main_image_paths(config_path, username, save_id, max_order_id=None):
    """更新 video_config.json 中 main_image 字段的路径。"""
    if not os.path.exists(config_path):
        raise FileNotFoundError("找不到配置文件：" + config_path)

    config_data = load_config(config_path)
    if max_order_id is None:
        max_order_id = len(config_data.get("main", []))

    new_base_path = os.path.normpath(f"b30_datas/{username}/{save_id}/images/background")

    for clip in config_data.get("main", []):
        if "main_image" in clip:
            current_image_path = clip["main_image"]
            file_name = current_image_path.split("\\")[-1]
            try:
                order_id = int(file_name.split("_")[1].split(".")[0])
                if order_id > max_order_id:
                    raise overflowErr(f"您的 Best50 曲目数据存在问题（序号错误：{order_id}）")
            except overflowErr as e:
                order_id = max_order_id
                max_order_id -= 1
                print(f"{e}，调整为 {order_id}")
                if max_order_id < 1:
                    max_order_id = 1
            new_image_path = os.path.join(new_base_path, f"{clip['clip_id'].split('_')[0]}_{order_id}.png")
            clip["main_image"] = os.path.normpath(new_image_path)

    save_config(config_path, config_data)
    return config_data


def copy_video_args(config_path, old_config_path):
    """复制旧存档的 start, end, duration, text 到新存档。"""
    if not os.path.exists(config_path) or not os.path.exists(old_config_path):
        missing_file = config_path if not os.path.exists(config_path) else old_config_path
        raise FileNotFoundError("找不到配置文件：" + missing_file)

    old_config_data = load_config(old_config_path)
    new_config_data = load_config(config_path)
    updated_count = 0
    skipped_count = 0

    try:
        old_records = old_config_data["main"]
        new_records = new_config_data["main"]
    except KeyError as e:
        raise FileNotFoundError(f"在配置中找不到对应的数据: {e}")

    for old_record in old_records:
        for new_record in new_records:
            if (old_record.get('id') == new_record.get('id') and
                old_record.get('song_name') == new_record.get('song_name') and
                old_record.get('artist') == new_record.get('artist') and
                old_record.get('level_index') == new_record.get('level_index')):
                need_update = any(old_record.get(f) != new_record.get(f) for f in ['start', 'end', 'duration', 'text'])
                if need_update:
                    for f in ['start', 'end', 'duration', 'text']:
                        new_record[f] = old_record.get(f)
                    updated_count += 1
                else:
                    skipped_count += 1
                break

    save_config(config_path, new_config_data)
    return new_config_data


# 读取下载器配置与索引文件
downloader_type = st.session_state.get('downloader_type', G_config['DOWNLOADER'])
b30_config_file = ""
if downloader_type in ("youtube", "yt-dlp"):
    b30_config_file = current_paths['config_yt']
elif downloader_type == "bilibili":
    b30_config_file = current_paths['config_bi']
else:
    st.error(f"不支持的下载器【{downloader_type}】，请在设置页选择 bilibili / youtube / yt-dlp。", icon="❌")
    st.stop()

if not os.path.exists(b30_config_file):
    data_file = current_paths['data_file']
    if os.path.exists(data_file):
        shutil.copy(data_file, b30_config_file)
        st.toast(f"已从数据主文件创建 {os.path.basename(b30_config_file)}", icon="ℹ️")
    else:
        st.error(f"未找到配置文件【{b30_config_file}】与数据主文件，请检查 Best50 存档数据完整性！", icon="⚠️")
        st.stop()

b30_config = load_config(b30_config_file)
video_config = load_config(video_config_output_file, use_cache=False) if os.path.exists(video_config_output_file) else None


def sync_downloader_index():
    data_file = current_paths['data_file']
    if not os.path.exists(data_file):
        return None
    merged_config, update_count = merge_b50_data(load_config(data_file), load_config(b30_config_file))
    save_config(b30_config_file, merged_config)
    return f"索引副本落后于数据主文件，已同步 {update_count} 条" if update_count > 0 else None


def build_missing_report(b50_data, images_path, videos_path):
    images, videos = [], []
    for song in b50_data:
        if not song.get('clip_id'):
            continue
        image_path = os.path.normpath(os.path.join(images_path, song['clip_id'] + '.png'))
        if not is_artifact_valid(image_path):
            images.append(song['clip_id'])
        video_tag = f"{song['id']}-{REVERSE_LEVEL_LABELS.get(song['level_index'])}.mp4"
        if not is_artifact_valid(os.path.normpath(os.path.join(videos_path, video_tag))):
            videos.append(video_tag)
    report = {}
    if images:
        report['images'] = images
    if videos:
        report['videos'] = videos
    return report


def render_missing_summary(report):
    for key, label, unit in (('images', '缺图片', '张'), ('videos', '缺视频', '个')):
        items = report.get(key)
        if not items:
            continue
        shown = "、".join(items[:10])
        more = f" ……等共 {len(items)} {unit}" if len(items) > 10 else ""
        st.markdown(f"- **{label} {len(items)} {unit}**：`{shown}`{more}")


def render_missing_guidance(config_exists):
    st.markdown(
        "- 缺图片 → 到【生成 Best50 图 / 查看数据】页重新生成图片\n"
        "- 缺视频 → 到【搜索、检查和下载视频】页补齐，或将视频以 `曲ID-难度.mp4` 命名放入 `videos/downloads`"
    )
    if config_exists:
        st.markdown("- 补齐后 → 在下方「高级设置 / 危险区域」删除视频配置文件后重新生成")
    else:
        st.markdown("- 补齐后 → 点下方「重新扫描」，素材齐全时会直接生成配置")


def attempt_generate():
    sync_note = sync_downloader_index()
    if sync_note:
        st.toast(sync_note, icon="ℹ️")
    missing = build_missing_report(load_config(b30_config_file), image_output_path, video_download_path)
    if missing:
        st.session_state['vc_pending_scan'] = missing
        st.rerun()
    st.session_state.pop('vc_pending_scan', None)
    gen_video_config(
        load_config(b30_config_file), image_output_path, video_download_path, video_config_output_file,
        G_config['CLIP_START_INTERVAL'], G_config['CLIP_PLAY_TIME'], G_config['DEFAULT_COMMENT_PLACEHOLDERS']
    )
    st.session_state.pop('vc_missing_report', None)
    st.success("视频配置已生成！", icon="✅")
    st.rerun()


def _save_all_and_apply(vc: dict):
    for sec_name in ("intro", "ending"):
        for pg in vc.get(sec_name) or []:
            apply_oped_markers(pg)
    save_config(video_config_output_file, vc)


def _switch_b50_version(vc: dict, version_info: dict) -> dict:
    """切換主軌到另一個 B50 版本（重建前／目前），並把每首歌的編輯內容搬過去。

    只換「排名與順序」，不碰 intro/ending；自訂與過渡片段保持在後方。
    切換前會先備份目前的 video_configs。
    """
    save_dir = os.path.dirname(current_paths["video_config"])
    snap_path = version_info.get("path") or ""
    snapshot = load_config(snap_path, use_cache=False)
    if not isinstance(snapshot, list) or not snapshot:
        raise ValueError("這個版本的 B50 快照讀不到內容")

    backup_path = os.path.join(save_dir, f"video_configs_backup_{time.strftime('%Y%m%d_%H%M%S')}.json")
    save_config(backup_path, vc)

    tmp_path = os.path.join(save_dir, "_switch_b50_tmp.json")
    try:
        gen_video_config(
            snapshot, image_output_path, video_download_path, tmp_path,
            G_config["CLIP_START_INTERVAL"], G_config["CLIP_PLAY_TIME"],
            G_config["DEFAULT_COMMENT_PLACEHOLDERS"],
        )
        new_vc = load_config(tmp_path, use_cache=False) or {}
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    new_main = new_vc.get("main") or []
    if not new_main:
        raise ValueError("新版本的 B50 沒有可用的曲目片段")

    def _key(clip):
        return (str(clip.get("id")), str(clip.get("level_index")))

    edit_map = {}
    extras = []
    for clip in vc.get("main") or []:
        cid = str(clip.get("clip_id") or "")
        if cid.startswith(("Best_", "New_")):
            edit_map[_key(clip)] = clip
        else:
            extras.append(clip)

    carried = 0
    for clip in new_main:
        old = edit_map.get(_key(clip))
        if not old:
            continue
        carried += 1
        for field in ("text", "text_segments", "text_style", "overlay_images",
                      "start", "end", "duration", "video", "main_image"):
            if field in old:
                clip[field] = old[field]

    vc["main"] = new_main + extras
    vc["b50_version"] = version_info.get("version") or "current"
    return {"main_count": len(new_main), "carried": carried, "extras": len(extras), "backup": backup_path}


def _format_clip_label(item: dict, idx: int) -> str:
    cid = str(item.get("clip_id") or f"#{idx + 1}")
    diff = REVERSE_LEVEL_LABELS.get(item.get("level_index"), "MAS")
    dur = int(item.get("duration") or 0)
    return f"{idx + 1:02d}. [{cid} | {diff}] {item.get('song_name', '')} ({dur}s)"


def _load_style_cfg() -> dict:
    style_path = current_paths.get("custom_style")
    if style_path and os.path.exists(style_path):
        try:
            loaded = load_config(style_path)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _resolve_intro_bg_path(style_cfg: dict) -> Optional[str]:
    t = str((style_cfg or {}).get("themes") or "default")
    theme = t[7:] if t.startswith("custom_") else t
    cand = os.path.join(image_root_path, "Base", "intro", theme, "IntroBase.png")
    return cand if is_artifact_valid(cand) else None


@st.fragment
def _render_oped_style_settings(config_file_path):
    """全域文本渲染參數（自 Step 4-2 併入 4-1）。

    這裡改的是 custom_style 檔裡 styleConfig / layoutConfig 的 intro、content 兩組，
    出片時 ImageUtils 與監視器實際吃的是這一層；「評論 & 貼圖」工具列改的是單片段覆寫。
    """
    if not config_file_path or not os.path.exists(config_file_path):
        st.info("未找到样式配置文件，请先到「视频样式编辑器」生成样式。", icon="ℹ️")
        return
    config = load_config(config_file_path)
    if not isinstance(config, dict):
        st.warning("样式配置读取失败，请到「视频样式编辑器」重新保存一次。", icon="⚠️")
        return

    with st.expander("文本渲染参数（全片）", expanded=False):
        st.caption("这里的字体与布局是全片出片用的底层样式；评论输入框工具列里改的是单个片段的覆盖。")
        setting_area = st.selectbox(
            "要修改的区域",
            ["intro", "content"],
            key="oped_style_area",
            help="intro 为片头／片尾，content 为谱面确认片段",
            format_func=lambda x: "片头 / 片尾（intro）" if x == "intro" else "曲目评论（content）",
        )
        try:
            style_config = config['styleConfig'][setting_area]
            layout_config = config['layoutConfig'][setting_area]
        except (KeyError, TypeError):
            st.warning("样式配置缺少 intro / content 结构，请到「视频样式编辑器」重新保存一次。", icon="⚠️")
            return

        st.markdown("**文本样式**")
        f_col1, f_col2 = st.columns([1.4, 0.9], vertical_alignment="bottom")
        with f_col1:
            font_options = sorted(os.listdir(font_path))
            saved_font = style_config.get('font')
            font_index = font_options.index(saved_font) if saved_font in font_options else 0
            new_font = st.selectbox("字体", font_options, index=font_index, key=f"oped_style_font_{setting_area}")
            style_config['font'] = new_font
        with f_col2:
            new_font_size = st.number_input(
                "字体大小", min_value=1, step=1,
                value=int(style_config.get("size", 34)),
                key=f"oped_style_size_{setting_area}",
            )
            style_config['size'] = int(new_font_size)

        cur_color = style_config.get("color") or [255, 255, 255]
        hex_color = "#{:02x}{:02x}{:02x}".format(*[max(0, min(255, int(v))) for v in cur_color])
        new_color = st.color_picker("文本颜色", hex_color, key=f"oped_style_color_{setting_area}")
        style_config['color'] = [int(new_color[1:3], 16), int(new_color[3:5], 16), int(new_color[5:7], 16)]

        stroke_settings = style_config.setdefault('stroke', {"enable": False, "color": [0, 0, 0], "width": 2})
        st.markdown("**描边**")
        s_col1, s_col2, s_col3 = st.columns(3, vertical_alignment="bottom")
        with s_col1:
            stroke_settings["enable"] = st.checkbox(
                "启用描边", value=bool(stroke_settings.get("enable", False)),
                key=f"oped_style_stroke_on_{setting_area}",
            )
        with s_col2:
            cur_sc = stroke_settings.get("color") or [0, 0, 0]
            hex_sc = "#{:02x}{:02x}{:02x}".format(*[max(0, min(255, int(v))) for v in cur_sc])
            new_sc = st.color_picker("描边颜色", hex_sc, key=f"oped_style_stroke_color_{setting_area}")
            stroke_settings["color"] = [int(new_sc[1:3], 16), int(new_sc[3:5], 16), int(new_sc[5:7], 16)]
        with s_col3:
            stroke_settings["width"] = int(st.number_input(
                "描边线宽", min_value=0, step=1,
                value=int(stroke_settings.get("width", 2)),
                help="px（0 则不显示）",
                key=f"oped_style_stroke_width_{setting_area}",
            ))

        st.markdown("**文本布局**")
        l_col1, l_col2 = st.columns(2, vertical_alignment="bottom")
        with l_col1:
            layout_config["width"] = int(st.number_input(
                "宽度(px)", min_value=1, step=1,
                value=int(layout_config.get("width", 1080)),
                key=f"oped_layout_width_{setting_area}",
            ))
        with l_col2:
            layout_config["lineSpacing"] = int(st.number_input(
                "行间距(px)", min_value=1, step=1,
                value=int(layout_config.get("lineSpacing", 12)),
                key=f"oped_layout_spacing_{setting_area}",
            ))

        p_top, p_right, p_bottom, p_left = layout_config.get("padding") or (0, 0, 0, 0)
        p_col1, p_col2 = st.columns(2, vertical_alignment="bottom")
        with p_col1:
            new_top = st.number_input("内边距上(px)", min_value=0, step=1, value=int(p_top), key=f"oped_pad_top_{setting_area}")
            new_right = st.number_input("内边距右(px)", min_value=0, step=1, value=int(p_right), key=f"oped_pad_right_{setting_area}")
        with p_col2:
            new_bottom = st.number_input("内边距下(px)", min_value=0, step=1, value=int(p_bottom), key=f"oped_pad_bottom_{setting_area}")
            new_left = st.number_input("内边距左(px)", min_value=0, step=1, value=int(p_left), key=f"oped_pad_left_{setting_area}")
        layout_config["padding"] = (int(new_top), int(new_right), int(new_bottom), int(new_left))

        h_col1, h_col2 = st.columns(2, vertical_alignment="bottom")
        with h_col1:
            auto_height = st.checkbox(
                "自动计算高度", value=bool(layout_config.get("autoHeight", False)),
                help="若启用，则高度将自动适配内容",
                key=f"oped_layout_auto_h_{setting_area}",
            )
            layout_config["autoHeight"] = auto_height
        with h_col2:
            layout_config["height"] = int(st.number_input(
                "高度(px)", min_value=1, step=1,
                value=int(layout_config.get("height", 300)),
                disabled=auto_height,
                key=f"oped_layout_height_{setting_area}",
            ))

        align_cfg = layout_config.setdefault('AlignConfig', {"horizontal": "center", "vertical": "center"})
        a_col1, a_col2 = st.columns(2, vertical_alignment="bottom")
        with a_col1:
            cur_h = str(align_cfg.get("horizontal", "center"))
            align_cfg["horizontal"] = st.selectbox(
                "水平对齐", ["left", "center", "right"],
                index=["left", "center", "right"].index(cur_h) if cur_h in ("left", "center", "right") else 1,
                key=f"oped_align_h_{setting_area}",
            )
        with a_col2:
            cur_v = str(align_cfg.get("vertical", "center"))
            align_cfg["vertical"] = st.selectbox(
                "垂直对齐", ["top", "center", "bottom"],
                index=["top", "center", "bottom"].index(cur_v) if cur_v in ("top", "center", "bottom") else 1,
                key=f"oped_align_v_{setting_area}",
            )

        if st.button("保存文本渲染参数", key="oped_style_save", type="primary", width="stretch"):
            try:
                save_config(config_file_path, config)
                st.toast("文本渲染参数已保存！", icon="✅")
            except Exception as e:
                st.toast(f"保存失败：{str(e)}", icon="❌")
                st.error(traceback.format_exc(), icon="❗")


@st.fragment
def _render_comment_image_tools(video_config, video_config_file, style_file, save_paths):
    """生成评论图 / 图像预览（自 Step 4-2 併入 4-1，可选的预先生成步骤）。"""
    # 沒有配置時整頁只顯示「還沒有配置」提示；這個區塊不該出現（否則 video_config 是 None）。
    if not isinstance(video_config, dict) or not video_config.get("main"):
        return
    with st.expander("生成评论图 / 图像预览", expanded=False):
        st.info(
            "出片时文字会先「印」成透明文字图再贴到底图；这里可以先一次性印好，出片阶段更省时。"
            "不按也能出片，只是改到出片时才现印。",
            icon="ℹ️",
        )
        col1, col2 = st.columns(2)
        main_items = video_config.get('main') or []
        first_main = main_items[0] if main_items else {}
        main_preview = (first_main.get('full_image') or '').strip()
        main_fallback = (first_main.get('main_image') or '').strip()
        if not main_fallback and first_main.get('clip_id'):
            main_fallback = os.path.join(
                save_paths['image_dir'], 'background', f"{first_main['clip_id']}.png"
            )
        with col1:
            if is_artifact_valid(main_preview):
                st.image(main_preview, caption="Best #1 预览")
            elif is_artifact_valid(main_fallback):
                st.warning("未找到带文字的 Best #1 图像，显示无文字版本", icon="⚠️")
                st.image(main_fallback, caption="Best #1（无文字）预览")
            else:
                st.warning("未找到 Best #1 图像，请先生成成绩板底图", icon="⚠️")
        with col2:
            intro_preview = ""
            for seg in (video_config.get('intro') or []) + (video_config.get('ending') or []):
                candidate = (seg.get('full_image') or '').strip()
                if is_artifact_valid(candidate):
                    intro_preview = candidate
                    break
            if intro_preview:
                st.image(intro_preview, caption="片头/尾预览")
            else:
                st.warning("未找到片头/尾图像，您是否【作为背景板展示】或【未渲染图像】！", icon="⚠️")

        r_info, r_force, r_btn = st.columns([1.1, 0.7, 0.9], vertical_alignment="center")
        with r_info:
            st.caption("【可选】预先生成所需的评论文本图像。")
        with r_force:
            force_render = st.checkbox(
                "强制重新生成", value=False,
                help="强制重新生成已存在的文件，无论其是否已存在。",
                key="oped_render_force",
            )
        with r_btn:
            if st.button("生成评论图", key="oped_render_text_btn", width="stretch",
                         help="如果上方没有文字版图像预览，也请使用此按钮生成"):
                # 先把当前时间轴/文字状态写盘，生成用的就是画面上这一版
                _save_all_and_apply(video_config)
                st.toast("正在生成图像。", icon="⏳")
                st.session_state.pop('render_error', None)
                render_all_images(video_config_file, style_file, save_paths, force_render)
                st.rerun()


missing_report = st.session_state.get('vc_missing_report')
if missing_report:
    with st.container(border=True):
        st.warning("当前配置生成时存在缺失素材，缺失项在配置里是空路径，补齐素材并重新生成配置后才会填上。", icon="⚠️")
        render_missing_summary(missing_report)
        render_missing_guidance(config_exists=True)
        if st.button("不再提示", key="dismiss_vc_missing_report"):
            st.session_state.pop('vc_missing_report', None)
            st.rerun()

if not video_config or 'main' not in video_config:
    col1, col2 = st.columns(2, vertical_alignment="center")
    with col1:
        st.warning("该存档还没有配置，请生成后再开启剪辑工作台。", icon="⚠️")
    with col2:
        if st.button("生成视频内容配置", width='stretch', type="primary"):
            st.toast("正在扫描素材并生成配置……", icon="ℹ️")
            try:
                attempt_generate()
            except Exception:
                st.error(f"详细错误信息：{traceback.format_exc()}", icon="❗")

    pending_scan = st.session_state.get('vc_pending_scan')
    if pending_scan:
        with st.container(border=True):
            st.warning("素材扫描发现以下缺口，已暂停生成（避免把空路径写进配置）。", icon="⚠️")
            render_missing_summary(pending_scan)
            render_missing_guidance(config_exists=False)
            gen_col1, gen_col2 = st.columns(2)
            with gen_col1:
                if st.button("仍要生成（缺失项留空）", key="vc_gen_anyway", width='stretch'):
                    st.session_state.pop('vc_pending_scan', None)
                    try:
                        gen_video_config(
                            b30_config, image_output_path, video_download_path, video_config_output_file,
                            G_config['CLIP_START_INTERVAL'], G_config['CLIP_PLAY_TIME'],
                            G_config['DEFAULT_COMMENT_PLACEHOLDERS']
                        )
                        st.session_state['vc_missing_report'] = pending_scan
                        st.success("视频配置已生成（缺失项留空）！", icon="✅")
                        st.rerun()
                    except Exception:
                        st.error(f"详细错误信息：{traceback.format_exc()}", icon="❗")
            with gen_col2:
                if st.button("重新扫描（补齐素材后）", key="vc_rescan", width='stretch'):
                    try:
                        attempt_generate()
                    except Exception:
                        st.error(f"详细错误信息：{traceback.format_exc()}", icon="❗")

if video_config:
    st.session_state.pop('vc_pending_scan', None)
    ensure_oped_sections(video_config)

    if 'current_index' not in st.session_state:
        st.session_state.current_index = 0
    if 'editor_selection' not in st.session_state:
        st.session_state.editor_selection = ("main", st.session_state.current_index)

    # 播放器方向鍵要求「上一個／下一個片段」：元件 action 觸發的重跑裡直接改
    # editor_selection 會被 Streamlit 的 widget 狀態同步沖回原值（實測 probe 保留、
    # editor_selection 卻回到舊值），所以改成先記一個 pending 索引，下一趟開頭再套用。
    _nav_pending = st.session_state.pop("_nle_nav_pending", None)
    if _nav_pending is not None:
        if isinstance(_nav_pending, (list, tuple)) and len(_nav_pending) == 2:
            _p_sec, _p_idx = str(_nav_pending[0]), int(_nav_pending[1])
        else:
            _p_sec, _p_idx = "main", int(_nav_pending)
        if _p_sec not in ("intro", "main", "ending"):
            _p_sec, _p_idx = "main", 0
        _p_list = video_config.get(_p_sec) or []
        _p_idx = max(0, min(_p_idx, max(0, len(_p_list) - 1)))
        st.session_state.editor_selection = (_p_sec, _p_idx)
        if _p_sec == "main":
            st.session_state.current_index = _p_idx

    sel_sec, sel_idx = st.session_state.editor_selection
    if sel_sec not in ("intro", "main", "ending"):
        sel_sec, sel_idx = "main", 0
    sec_list = video_config.get(sel_sec) or []
    if sec_list:
        sel_idx = max(0, min(sel_idx, len(sec_list) - 1))
    else:
        sel_sec, sel_idx = ("intro", 0) if video_config.get("intro") else ("main", 0)
    st.session_state.editor_selection = (sel_sec, sel_idx)
    if sel_sec == "main":
        st.session_state.current_index = sel_idx

    style_cfg = _load_style_cfg()
    save_dir = os.path.dirname(current_paths["data_file"])
    save_meta = read_save_meta(current_paths.get("meta_file")) or {}
    save_region = str(
        save_meta.get("region")
        or ("CN" if save_meta.get("server") in ("fish", "lxns") else "INT")
    ).upper()

    def _resolve_insert_pos(pos_choice: str) -> Optional[int]:
        cur_main = video_config.get("main") or []
        if pos_choice == "当前片段之后" and sel_sec == "main":
            return sel_idx + 1
        if pos_choice == "N1 与 B30 交界处":
            for k, c in enumerate(cur_main):
                if str(c.get("clip_id") or "").startswith("Best_"):
                    return k
        return None

    def _insert_b30_template_and_download(
        rec: dict,
        insert_pos_choice: str = "当前片段之后",
        video_path: str = "",
        is_other_card: bool = True,
    ):
        rec_payload = dict(rec)
        if is_other_card:
            rec_payload["clip_id"] = None
        new_clip = create_b30_template_clip(
            rec_payload,
            style_cfg,
            current_paths["image_dir"],
            video_download_path,
            existing_clips=video_config.get("main") or [],
            video_path=video_path,
            duration=G_config.get("CLIP_PLAY_TIME", 10),
            region=save_region,
            is_other_card=is_other_card,
        )
        new_i = add_main_clip(video_config, new_clip, insert_at=_resolve_insert_pos(insert_pos_choice))
        _save_all_and_apply(video_config)
        st.session_state.current_index = new_i
        st.session_state.editor_selection = ("main", new_i)
        if not new_clip.get("video"):
            start_background_clip_download(
                save_id,
                new_clip["clip_id"],
                new_clip,
                video_config_output_file,
                video_download_path,
                G_config,
            )
            st.toast(f"已插入 {new_clip['clip_id']} · {new_clip['song_name']}，正在后台自动下载谱面视频...")
        else:
            st.toast(f"已插入 {new_clip['clip_id']} · {new_clip['song_name']}（已匹配本地视频）")

    @st.dialog("搜索并选择曲目", width="large")
    def _open_b30_song_picker_dialog(pool: list[dict], source_label: str, default_pos: str):
        st.caption(f"来源：{source_label} ｜ 共 {len(pool)} 条成绩（将生成 OTHER 卡片并自动下载缺失谱面视频）")
        d_col1, d_col2 = st.columns([2.2, 1.0], vertical_alignment="bottom")
        with d_col1:
            query_raw = st.text_input(
                "输入歌名或曲师关键词",
                key="tpl_dlg_query",
                placeholder="输入歌名搜索（支持模糊/空格分词匹配）",
            )
        with d_col2:
            dlg_pos = st.selectbox(
                "插入位置",
                ["当前片段之后", "N1 与 B30 交界处", "轨道末尾"],
                index=["当前片段之后", "N1 与 B30 交界处", "轨道末尾"].index(default_pos)
                if default_pos in ("当前片段之后", "N1 与 B30 交界处", "轨道末尾")
                else 0,
                key="tpl_dlg_pos",
            )
        diff_filter = st.radio(
            "难度筛选",
            ["全部", "MASTER", "ULTIMA", "EXPERT", "ADVANCED", "BASIC"],
            horizontal=True,
            key="tpl_dlg_diff",
        )

        norm_q = unicodedata.normalize("NFKC", query_raw or "").casefold().strip()
        tokens = [t for t in norm_q.split() if t]

        filtered = []
        for rec in pool:
            diff_name = REVERSE_LEVEL_LABELS.get(int(rec.get("level_index", 3)), "MASTER")
            if diff_filter != "全部" and diff_name != diff_filter:
                continue
            if tokens:
                hay = unicodedata.normalize(
                    "NFKC", f"{rec.get('song_name', '')} {rec.get('artist', '')}"
                ).casefold()
                if not all(tok in hay for tok in tokens):
                    continue
            filtered.append(rec)

        st.caption(f"匹配到 {len(filtered)} 首" + ("（仅显示前 30 条，请输入更具体的歌名缩小范围）" if len(filtered) > 30 else ""))
        if not filtered:
            st.info("没有符合条件的曲目，请尝试更换关键词或切换难度筛选。")
            return

        with st.container(height=460, border=True):
            for idx_item, rec in enumerate(filtered[:30]):
                diff_name = REVERSE_LEVEL_LABELS.get(int(rec.get("level_index", 3)), "MASTER")
                lvl_val = float(rec.get("level") or 0.0)
                rating_val = float(rec.get("rating") or 0.0)
                score_val = int(rec.get("score") or 0)
                fc_tag = ""
                if rec.get("full_combo") == "alljustice":
                    fc_tag = " · `AJC`" if score_val == 1010000 else " · `AJ`"
                elif rec.get("full_combo") == "fullcombo":
                    fc_tag = " · `FC`"

                r_col1, r_col2 = st.columns([4.5, 0.85], vertical_alignment="center")
                with r_col1:
                    st.markdown(
                        f"**{rec.get('song_name', '')}** "
                        f"`[{diff_name} {lvl_val:.1f}]` · `{score_val:,}` · R `{rating_val:.2f}`{fc_tag}"
                    )
                with r_col2:
                    if st.button(
                        "插入",
                        key=f"tpl_dlg_pick_{idx_item}_{rec.get('id')}_{rec.get('level_index')}",
                        type="primary",
                        width="stretch",
                    ):
                        try:
                            _insert_b30_template_and_download(rec, insert_pos_choice=dlg_pos, is_other_card=True)
                            st.rerun()
                        except Exception as exc:
                            st.error(f"生成模版卡失败：{exc}", icon="❌")

    def _render_bg_download_status_items(jobs_list: list[dict], allow_actions: bool) -> None:
        running = [j for j in jobs_list if j.get("status") == "running"]
        errors = [j for j in jobs_list if j.get("status") == "error"]
        if running:
            names = "、".join(f"{j.get('clip_id')} ({j.get('song_name')})" for j in running)
            st.info(f"⏳ 后台正在自动搜索并下载谱面确认视频：{names}")
        for err_job in errors:
            c_err, c_retry, c_dismiss = st.columns([4.2, 0.85, 0.65], vertical_alignment="center")
            with c_err:
                st.error(
                    f"❌ 谱面视频自动下载失败 [{err_job.get('clip_id')} · {err_job.get('song_name')}]：{err_job.get('error')}",
                    icon="❌",
                )
            if allow_actions:
                cid = str(err_job.get("clip_id") or "")
                with c_retry:
                    if st.button("重试", key=f"bg_dl_retry_{cid}", width="stretch"):
                        target_clip = next(
                            (c for c in (video_config.get("main") or []) if str(c.get("clip_id") or "") == cid),
                            None,
                        )
                        if target_clip is not None:
                            start_background_clip_download(
                                save_id, cid, target_clip, video_config_output_file, video_download_path, G_config
                            )
                        else:
                            dismiss_background_download_job(save_id, cid)
                        st.rerun()
                with c_dismiss:
                    if st.button("忽略", key=f"bg_dl_dismiss_{cid}", width="stretch"):
                        dismiss_background_download_job(save_id, cid)
                        st.rerun()

    @st.fragment(run_every=2)
    def _render_bg_download_banner_live():
        jobs_now = get_background_download_jobs(save_id)
        unsynced_done = [j for j in jobs_now if j.get("status") == "done" and not j.get("synced")]
        any_error = any(j.get("status") == "error" for j in jobs_now)
        if unsynced_done or (any_error and not any(j.get("status") == "running" for j in jobs_now)):
            st.rerun(scope="app")
            return
        _render_bg_download_status_items(jobs_now, allow_actions=False)

    bg_jobs = get_background_download_jobs(save_id)
    if any(j.get("status") == "running" for j in bg_jobs):
        _render_bg_download_banner_live()
    elif bg_jobs:
        did_sync = False
        for done_job in bg_jobs:
            if done_job.get("status") == "done" and not done_job.get("synced"):
                cid = str(done_job.get("clip_id") or "")
                vpath = str(done_job.get("video_path") or "")
                for c in video_config.get("main") or []:
                    if str(c.get("clip_id") or "") == cid and vpath:
                        c["video"] = vpath
                mark_background_download_synced(save_id, cid)
                st.toast(f"后台谱面视频已就绪：{cid} · {done_job.get('song_name')}", icon="✅")
                did_sync = True
        if did_sync:
            # 重新读取确保页面持有的 video_config 与磁盘一致
            reloaded = load_config(video_config_output_file, use_cache=False)
            if isinstance(reloaded, dict) and "main" in reloaded:
                video_config.update(reloaded)
        _render_bg_download_status_items(bg_jobs, allow_actions=True)

    # 顶部紧凑状态条
    summary = calc_timeline_summary(video_config)
    tot_min, tot_sec = summary["total_seconds"] // 60, summary["total_seconds"] % 60
    with st.container(border=True):
        s_col1, s_col2, s_col4, s_col5 = st.columns([2.6, 0.7, 0.7, 0.9], vertical_alignment="center")
        with s_col1:
            st.markdown(
                f"**序列：** 片头 {summary['intro_count']} ｜ 曲目 {summary['main_count']} ｜ 片尾 {summary['ending_count']}"
            )
        with s_col2:
            st.markdown(f"**总长** {tot_min:02d}:{tot_sec:02d}")
        with s_col4:
            if st.button("保存", key="timeline_save_all", type="primary", width="stretch"):
                _save_all_and_apply(video_config)
                st.toast("全部时间轴配置已保存！", icon="✅")
        with s_col5:
            if st.button("下一步 生成影片", key="goto_step6", type="tertiary", width="stretch"):
                _save_all_and_apply(video_config)
                st.switch_page("st_pages/6_Compostie_Videos.py")

    # ================= B50 版本切換（重建前的舊版 / 目前新版） =================
    try:
        from utils.CardLibrary import list_b50_versions
        _b50_save_dir = os.path.dirname(current_paths["video_config"])
        _b50_versions = list_b50_versions(_b50_save_dir)
    except Exception:
        _b50_versions = []

    if len(_b50_versions) > 1:
        with st.container(border=True):
            _cur_ver = str(video_config.get("b50_version") or "current")
            _ver_labels = []
            _cur_idx = 0
            for _i, _v in enumerate(_b50_versions):
                _ver_labels.append(_v["label"] + ("（目前使用）" if _v["version"] == _cur_ver else ""))
                if _v["version"] == _cur_ver:
                    _cur_idx = _i
            _vcol1, _vcol2 = st.columns([2.4, 1.0], vertical_alignment="center")
            with _vcol1:
                _picked_ver = st.selectbox(
                    "B50 版本", range(len(_ver_labels)), index=_cur_idx,
                    format_func=lambda k: _ver_labels[k], key="b50_version_pick",
                )
            with _vcol2:
                if st.button("切换到此版本", key="b50_version_switch_btn", width="stretch"):
                    try:
                        _switch_res = _switch_b50_version(video_config, _b50_versions[_picked_ver])
                        _save_all_and_apply(video_config)
                        st.session_state.current_index = 0
                        st.session_state.editor_selection = ("main", 0)
                        st.session_state["sel_text_seg_idx"] = 0
                        st.toast(
                            f"已切换：主轨 {_switch_res['main_count']} 首，沿用编辑 {_switch_res['carried']} 首（原配置已备份）",
                            icon="✅",
                        )
                        st.rerun()
                    except Exception as _exc:
                        st.error(f"切换失败：{_exc}", icon="❌")
            st.caption("切換會重排主軌順序，並按曲目把評論／樣式／貼圖／入出點搬過去；自訂與過渡片段保留在後方。切換前會先備份原配置。")

    active_list = video_config.get(sel_sec) or []
    active_item = active_list[sel_idx] if active_list else None

    # 计算当前激活的文字分段索引
    sel_text_seg_idx = 0
    if active_item and isinstance(active_item.get("text_segments"), list) and active_item["text_segments"]:
        sel_text_seg_idx = max(
            0, min(int(st.session_state.get("sel_text_seg_idx", 0)), len(active_item["text_segments"]) - 1)
        )
    st.session_state["sel_text_seg_idx"] = sel_text_seg_idx

    # ================= Zone 1 & 2: 左監視器 + 右檢查器 =================
    # 先執行 col_inspector 讓評論/樣式/貼圖改動立即更新，左側 col_monitor 即可在同一輪呈現最新合成畫面！
    col_monitor, col_inspector = st.columns([1.22, 1.28], gap="small")
    active_text_val = active_item.get("text", "") if active_item else ""

    with col_inspector:
        with st.container(border=True, height="stretch"):
            tab_comment, tab_style, tab_media = st.tabs(["评论 & 贴图", "样式", "素材库"])

            if active_item is None:
                with tab_comment:
                    st.info("请先选定或添加片段。")
                with tab_style:
                    st.info("请先选定或添加片段。")
            else:
                segs = active_item.get("text_segments")
                has_multi_seg = isinstance(segs, list) and len(segs) > 1
                is_main = (sel_sec == "main")
                default_w = 436 if is_main else 1080
                default_fs = 29 if is_main else 44
                key_prefix = f"nle_{sel_sec}_{active_item.get('clip_id') or sel_idx}_{sel_idx}"

                with tab_comment:
                    if has_multi_seg:
                        seg_c1, seg_c2 = st.columns([3.2, 0.8], vertical_alignment="center")
                        with seg_c1:
                            picked_seg = st.radio(
                                "文字分段",
                                range(len(segs)),
                                index=sel_text_seg_idx,
                                horizontal=True,
                                format_func=lambda k: f"段{k + 1} ({segs[k]['start']}s~{segs[k]['end']}s)",
                                key=f"seg_pick_{key_prefix}_{len(segs)}",
                                label_visibility="collapsed",
                            )
                            if picked_seg != sel_text_seg_idx:
                                st.session_state["sel_text_seg_idx"] = picked_seg
                                sel_text_seg_idx = picked_seg
                        with seg_c2:
                            if st.button("删段", key=f"del_seg_{key_prefix}_{sel_text_seg_idx}", type="tertiary", width="stretch"):
                                new_si = delete_clip_text_segment(video_config, sel_sec, sel_idx, sel_text_seg_idx)
                                st.session_state["sel_text_seg_idx"] = new_si
                                _save_all_and_apply(video_config)
                                st.rerun()

                        seg_text_key = f"text_{key_prefix}_seg_{sel_text_seg_idx}"
                        active_text_val = render_nle_comment_tab(
                            active_item,
                            text_key=seg_text_key,
                            key_prefix=f"{key_prefix}_s{sel_text_seg_idx}",
                            label=f"段 {sel_text_seg_idx + 1} 文本（左方合成预览即时更新）",
                            placeholder="填写此分段评论文本…",
                            default_width=default_w,
                            default_font_size=default_fs,
                            height=170,
                            initial_text=str(segs[sel_text_seg_idx].get("text") or ""),
                            sync_item_text=False,
                            show_live_preview=False,
                        )
                        segs[sel_text_seg_idx]["text"] = active_text_val
                        active_item["text"] = str(segs[0].get("text") or "")
                    else:
                        text_key = f"text_{key_prefix}"
                        active_text_val = render_nle_comment_tab(
                            active_item,
                            text_key=text_key,
                            key_prefix=key_prefix,
                            label="评论 / 字幕文本（左侧监视器实时合成）" if is_main else "介绍页文本（支持 [静音] [无底图]）",
                            placeholder="填写 Best50 评论，例如：**手感极佳** / <color:#ff6699>15.1 必推</color>",
                            default_width=default_w,
                            default_font_size=default_fs,
                            height=320,
                            sync_item_text=True,
                            show_live_preview=False,
                        )

                    # PS 式图片图层管理（位于文本前方，支持在左侧监视器直接拖曳移动）
                    ov_list = active_item.setdefault("overlay_images", [])
                    ov_up_key = f"ov_up_{key_prefix}"
                    uploaded_ov = st.file_uploader(
                        "插入图片图层（图层在文本前，可在左侧画面直接拖移/缩放）",
                        type=["png", "jpg", "jpeg", "webp"],
                        key=ov_up_key,
                    )
                    if uploaded_ov is not None:
                        up_sig = f"{uploaded_ov.name}:{uploaded_ov.size}"
                        sig_state_key = f"_last_{ov_up_key}"
                        if st.session_state.get(sig_state_key) != up_sig:
                            ov_dir = os.path.join(current_paths["image_dir"], "overlays")
                            os.makedirs(ov_dir, exist_ok=True)
                            safe_fn = re.sub(r"[^0-9A-Za-z._-]+", "_", uploaded_ov.name) or "overlay.png"
                            clip_tag = str(active_item.get("clip_id") or active_item.get("id") or f"{sel_sec}_{sel_idx}")
                            ov_id = f"ov_{int(time.time() * 1000) % 10000000}"
                            dest_path = os.path.join(ov_dir, f"{clip_tag}_{ov_id}_{safe_fn}")
                            with open(dest_path, "wb") as f:
                                f.write(uploaded_ov.getvalue())
                            ov_list.append({
                                "id": ov_id,
                                "path": dest_path,
                                "name": uploaded_ov.name,
                                "x": 0.50,
                                "y": 0.50,
                                "scale": 0.24,
                                "opacity": 1.0,
                            })
                            st.session_state[sig_state_key] = up_sig
                            st.session_state["selected_overlay_id"] = ov_id
                            _save_all_and_apply(video_config)
                            st.toast(f"已插入图片图层：{uploaded_ov.name}")
                            st.rerun()

                    if ov_list:
                        for oi, ov in enumerate(list(ov_list)):
                            ov_id = str(ov.get("id") or oi)
                            oc1, oc2, oc3, oc4 = st.columns([1.4, 1.1, 0.9, 0.45], vertical_alignment="center")
                            with oc1:
                                st.caption(f"{ov.get('name', '贴图')[:16]} ({int(ov.get('x', 0.5)*100)}%,{int(ov.get('y', 0.5)*100)}%)")
                            with oc2:
                                new_sc = st.slider(
                                    "大小",
                                    0.05, 0.95,
                                    float(ov.get("scale", 0.24)),
                                    step=0.01,
                                    key=f"ov_sc_{key_prefix}_{ov_id}",
                                    label_visibility="collapsed",
                                )
                                ov["scale"] = float(new_sc)
                            with oc3:
                                new_op = st.slider(
                                    "透明",
                                    0.1, 1.0,
                                    float(ov.get("opacity", 1.0)),
                                    step=0.05,
                                    key=f"ov_op_{key_prefix}_{ov_id}",
                                    label_visibility="collapsed",
                                )
                                ov["opacity"] = float(new_op)
                            with oc4:
                                if st.button("✕", key=f"ov_del_{key_prefix}_{ov_id}", type="tertiary", help="删除此图片图层", width="stretch"):
                                    ov_list.pop(oi)
                                    _save_all_and_apply(video_config)
                                    st.rerun()

                with tab_style:
                    def _apply_style_to_all_main(style_dict: dict):
                        for mc in video_config.get("main") or []:
                            mc["text_style"] = dict(style_dict)
                        _save_all_and_apply(video_config)
                        st.toast(f"已将当前样式套用到全部 {len(video_config['main'])} 首曲目！")

                    render_nle_style_tab(
                        active_item,
                        key_prefix=key_prefix,
                        default_width=default_w,
                        default_font_size=default_fs,
                        on_apply_all=_apply_style_to_all_main if is_main else None,
                        show_live_preview=False,
                        preview_text=active_text_val,
                    )

                    # 片頭／片尾與全片共用的底層渲染參數（原 Step 4-2 搬入）
                    _render_oped_style_settings(current_paths.get("custom_style"))

            with tab_media:
                main_items = video_config.get("main") or []

                media_mode = st.radio(
                    "新增类型",
                    ["存档曲目", "插入过渡影片", "插入 B30 模版卡", "插入旧卡"],
                    horizontal=True,
                    key="media_bin_mode",
                    label_visibility="collapsed",
                )

                if media_mode == "存档曲目":
                    existing_pairs = {(str(c.get("clip_id")), int(c.get("level_index", -1))) for c in main_items}
                    unused_b30 = [
                        s for s in (b30_config or [])
                        if s.get("clip_id") and (str(s.get("clip_id")), int(s.get("level_index", -1))) not in existing_pairs
                    ]
                    if unused_b30:
                        opt_labels = [
                            f"[{s.get('clip_id')}] {s.get('song_name', '')} ({REVERSE_LEVEL_LABELS.get(s.get('level_index'), '?')})"
                            for s in unused_b30
                        ]
                        pick_idx = st.selectbox("未上轨曲目", range(len(opt_labels)), format_func=lambda k: opt_labels[k], key="add_b30_pick")
                        if st.button("插入所选曲目", key="add_b30_btn", width="stretch"):
                            new_clip = build_main_clip_from_b30(
                                unused_b30[pick_idx],
                                image_output_path,
                                video_download_path,
                                duration=G_config.get("CLIP_PLAY_TIME", 10),
                            )
                            ins_pos = (sel_idx + 1) if sel_sec == "main" else None
                            new_i = add_main_clip(video_config, new_clip, insert_at=ins_pos)
                            _save_all_and_apply(video_config)
                            st.session_state.current_index = new_i
                            st.session_state.editor_selection = ("main", new_i)
                            st.rerun()
                    else:
                        st.caption("存档曲目已全在时间轴上。")

                    st.divider()
                    st.markdown("**快速新增无图自定义片段**")
                    c_name = st.text_input("曲名", key="custom_add_name", placeholder="输入曲名")
                    cm1, cm2 = st.columns(2)
                    with cm1:
                        c_diff = st.selectbox("难度", options=list(REVERSE_LEVEL_LABELS.keys()), format_func=lambda k: REVERSE_LEVEL_LABELS[k], index=3, key="custom_add_diff")
                    with cm2:
                        c_vid = st.text_input("视频路径", key="custom_add_vid", placeholder="videos/downloads/123-MASTER.mp4")
                    if st.button("插入自定义曲目", key="custom_add_btn", width="stretch"):
                        if not c_name.strip():
                            st.warning("请先填写曲名")
                        else:
                            new_clip = build_custom_main_clip(
                                song_name=c_name,
                                level_index=int(c_diff),
                                video_path=c_vid,
                                duration=G_config.get("CLIP_PLAY_TIME", 10),
                            )
                            ins_pos = (sel_idx + 1) if sel_sec == "main" else None
                            new_i = add_main_clip(video_config, new_clip, insert_at=ins_pos)
                            _save_all_and_apply(video_config)
                            st.session_state.current_index = new_i
                            st.session_state.editor_selection = ("main", new_i)
                            st.rerun()

                elif media_mode == "插入过渡影片":
                    tr_title = st.text_input("过渡片段名称", value="B30 过渡过场", key="tr_title")
                    tr_upload = st.file_uploader("上传过渡影片 (mp4/mov/mkv/webm)", type=["mp4", "mov", "mkv", "webm"], key="tr_upload")
                    tr_path = st.text_input("或输入本机视频路径（大文件免上传）", key="tr_path", placeholder=r"例如 D:\Videos\transition.mp4")
                    tr_c1, tr_c2, tr_c3 = st.columns([1.0, 1.0, 0.8], vertical_alignment="bottom")
                    with tr_c1:
                        tr_dur = st.number_input("时长(秒, 0=自动)", min_value=0, max_value=180, value=0, step=1, key="tr_dur")
                    with tr_c2:
                        tr_pos = st.selectbox("插入位置", ["当前片段之后", "N1 与 B30 交界处", "轨道末尾"], key="tr_pos")
                    with tr_c3:
                        tr_mute = st.checkbox("静音", value=False, key="tr_mute")
                    if st.button("汇入并插入过渡影片", key="tr_insert_btn", type="primary", width="stretch", disabled=(tr_upload is None and not tr_path.strip())):
                        try:
                            up_b = tr_upload.getvalue() if tr_upload is not None else None
                            up_n = tr_upload.name if tr_upload is not None else None
                            new_tr = import_transition_video(
                                tr_title,
                                os.path.join("videos", "transitions"),
                                src_path=tr_path if up_b is None else None,
                                uploaded_bytes=up_b,
                                original_name=up_n,
                                duration=int(tr_dur) if tr_dur > 0 else None,
                                no_sound=tr_mute,
                            )
                            new_i = add_main_clip(video_config, new_tr, insert_at=_resolve_insert_pos(tr_pos))
                            _save_all_and_apply(video_config)
                            st.session_state.current_index = new_i
                            st.session_state.editor_selection = ("main", new_i)
                            st.toast(f"已插入过渡影片：{new_tr['song_name']}")
                            st.rerun()
                        except Exception as exc:
                            st.error(f"插入过渡影片失败：{exc}", icon="❌")

                elif media_mode == "插入 B30 模版卡":
                    tpl_src = st.radio(
                        "分数来源",
                        ["存档成绩 / JSON", "导入查分器", "自己填"],
                        horizontal=True,
                        key="tpl_src_mode",
                        label_visibility="collapsed",
                    )
                    tpl_pos = st.selectbox("插入位置", ["当前片段之后", "N1 与 B30 交界处", "轨道末尾"], key="tpl_pos")
                    if tpl_src == "存档成绩 / JSON":
                        pool_files = ("all_records_raw.json", "b30_raw.json", "b30_config.json")
                        pool_sig = (
                            save_id,
                            save_region,
                            tuple(
                                (fn, os.path.getmtime(os.path.join(save_dir, fn)))
                                if os.path.exists(os.path.join(save_dir, fn))
                                else (fn, 0)
                                for fn in pool_files
                            ),
                        )
                        cached_pool = st.session_state.get("tpl_auto_pool_cache")
                        if not isinstance(cached_pool, dict) or cached_pool.get("sig") != pool_sig:
                            auto_pool, auto_label = load_save_score_pool(save_dir, region=save_region)
                            cached_pool = {"sig": pool_sig, "pool": auto_pool, "label": auto_label}
                            st.session_state["tpl_auto_pool_cache"] = cached_pool

                        active_pool = cached_pool.get("pool") or []
                        active_label = cached_pool.get("label") or ""
                        if active_pool:
                            st.success(f"已自动读取：{active_label}（共 {len(active_pool)} 条）", icon="✅")
                            if st.button("输入歌名搜索并插入", key="tpl_open_auto_picker", type="primary", width="stretch"):
                                _open_b30_song_picker_dialog(active_pool, active_label, tpl_pos)
                        else:
                            st.info("当前存档未找到可用成绩 JSON，请在下方导入或切换到查分器／手动填写。", icon="ℹ️")

                        with st.expander("导入 / 更换成绩 JSON（可选）", expanded=(not active_pool)):
                            j_up = st.file_uploader("上传成绩 JSON 文件", type=["json"], key="tpl_json_up")
                            j_txt = st.text_area(
                                "或直接粘贴单条/数组/查分器 JSON",
                                key="tpl_json_txt",
                                height=75,
                                placeholder='{"song_name": "...", "level_index": 3, "level": 14.9, "score": 1009500}',
                            )
                            if st.button("解析 JSON 并选歌", key="tpl_json_parse_btn", width="stretch"):
                                try:
                                    raw_str = j_up.getvalue().decode("utf-8") if j_up is not None else j_txt
                                    raw_obj = json.loads(raw_str)
                                    parsed_pool = parse_b30_json_records(raw_obj, region=save_region)
                                    save_config(os.path.join(save_dir, "all_records_raw.json"), raw_obj)
                                    st.session_state.pop("tpl_auto_pool_cache", None)
                                    st.toast(f"已解析并保存 {len(parsed_pool)} 条成绩！", icon="✅")
                                    _open_b30_song_picker_dialog(parsed_pool, "手动导入 JSON", tpl_pos)
                                except Exception as exc:
                                    st.error(f"JSON 解析失败：{exc}", icon="❌")
                    elif tpl_src == "导入查分器":
                        pr1, pr2 = st.columns([1.2, 1.0], vertical_alignment="bottom")
                        with pr1:
                            prober_srv = st.selectbox("选择查分器", ["fish", "lxns"], format_func=lambda s: "水鱼 (Diving-Fish)" if s == "fish" else "落雪 (LXNS)", key="tpl_prober_srv")
                        with pr2:
                            if st.button("拉取查分器成绩", key="tpl_prober_fetch", width="stretch"):
                                try:
                                    raw_resp = get_b50_data(prober_srv)
                                    if isinstance(raw_resp, dict) and raw_resp.get("error"):
                                        st.error(f"查分器未授权或请求失败：{raw_resp['error']}（请先在 Step 1 登录授权）", icon="❌")
                                    else:
                                        parsed_p = parse_b30_json_records(raw_resp, region="CN")
                                        st.session_state["tpl_prober_pool"] = parsed_p
                                        st.session_state["tpl_prober_srv_lbl"] = "水鱼查分器" if prober_srv == "fish" else "落雪查分器"
                                        st.toast(f"已拉取 {len(parsed_p)} 条成绩！", icon="✅")
                                        _open_b30_song_picker_dialog(parsed_p, st.session_state["tpl_prober_srv_lbl"], tpl_pos)
                                except Exception as exc:
                                    st.error(f"拉取失败：{exc}", icon="❌")
                        p_pool = st.session_state.get("tpl_prober_pool") or []
                        if p_pool:
                            st.caption(f"已缓存 {len(p_pool)} 条查分器成绩")
                            if st.button("搜索并选择查分器曲目", key="tpl_prober_open_picker", type="primary", width="stretch"):
                                _open_b30_song_picker_dialog(p_pool, st.session_state.get("tpl_prober_srv_lbl", "查分器"), tpl_pos)
                    else:
                        m1, m2 = st.columns([1.6, 1.0])
                        with m1:
                            t_song = st.text_input("曲名 *", key="tpl_song", placeholder="输入曲库中存在的准确曲名")
                        with m2:
                            t_cid = st.text_input("编号 (留空显示 OTHER)", key="tpl_cid", placeholder="留空自动分配 Other_N")
                        m3, m4, m5 = st.columns(3)
                        with m3:
                            t_diff = st.selectbox("难度", list(REVERSE_LEVEL_LABELS.keys()), index=3, format_func=lambda k: REVERSE_LEVEL_LABELS[k], key="tpl_diff")
                        with m4:
                            t_lvl = st.number_input("定数", min_value=1.0, max_value=16.0, value=14.5, step=0.1, format="%.1f", key="tpl_lvl")
                        with m5:
                            t_score = st.number_input("分数", min_value=0, max_value=1010000, value=1009000, step=100, key="tpl_score")
                        m6, m7, m8 = st.columns(3)
                        with m6:
                            t_fc = st.selectbox("FC/AJ", ["", "fullcombo", "alljustice"], format_func=lambda x: {"": "无", "fullcombo": "FC", "alljustice": "AJ"}[x], key="tpl_fc")
                        with m7:
                            t_artist = st.text_input("曲师 (可选)", key="tpl_artist")
                        with m8:
                            t_vid = st.text_input("谱面视频 (可选)", key="tpl_vid", placeholder="留空自动匹配/下载")
                        if st.button("生成 B30 模版卡并插入", key="tpl_manual_btn", type="primary", width="stretch"):
                            if not t_song.strip():
                                st.warning("请先填写曲名")
                            else:
                                try:
                                    custom_cid = t_cid.strip()
                                    rec = {
                                        "clip_id": custom_cid or None,
                                        "song_name": t_song.strip(),
                                        "artist": t_artist.strip(),
                                        "level_index": int(t_diff),
                                        "level": float(t_lvl),
                                        "score": int(t_score),
                                        "full_combo": t_fc or None,
                                    }
                                    _insert_b30_template_and_download(
                                        rec,
                                        insert_pos_choice=tpl_pos,
                                        video_path=t_vid,
                                        is_other_card=(not bool(custom_cid)),
                                    )
                                    st.rerun()
                                except Exception as exc:
                                    st.error(f"生成模版卡失败：{exc}", icon="❌")

                elif media_mode == "插入旧卡":
                    from utils.CardLibrary import load_cards, card_to_clip

                    _card_save_dir = os.path.dirname(current_paths["video_config"])
                    _cards = load_cards(_card_save_dir)
                    if not _cards:
                        st.info(
                            "小卡库是空的。只有「B50 数据过时、重新建立存档」时，旧片段才会自动存成小卡；"
                            "建好之后回到这一页就会看到。",
                            icon="ℹ️",
                        )
                    else:
                        st.caption(f"小卡库里共 {len(_cards)} 张卡（含评论、样式、贴图与入出点）。")
                        _card_labels = [
                            f"{c.get('song_name') or '?'}"
                            f" · {REVERSE_LEVEL_LABELS.get(c.get('level_index'), '?')}"
                            f" · 来自 {c.get('origin_save') or '旧存档'}"
                            for c in _cards
                        ]
                        _card_pick = st.selectbox(
                            "选择小卡", range(len(_card_labels)),
                            format_func=lambda k: _card_labels[k], key="card_lib_pick",
                        )
                        _card = _cards[_card_pick]
                        _card_clip = _card.get("clip") or {}
                        _card_text = str(_card_clip.get("text") or "").strip()
                        st.caption("评论：" + (_card_text[:80] if _card_text else "（无）"))
                        _ov_n = len(_card_clip.get("overlay_images") or [])
                        if _ov_n:
                            st.caption(f"贴图 {_ov_n} 张；入点 {_card_clip.get('start')}s / 出点 {_card_clip.get('end')}s")
                        if st.button("插入所选小卡", key="card_lib_insert_btn", width="stretch", type="primary"):
                            _existing_ids = [str(c.get("clip_id") or "") for c in (video_config.get("main") or [])]
                            _new_card_clip = card_to_clip(
                                _card, _existing_ids,
                                default_duration=G_config.get("CLIP_PLAY_TIME", 10),
                            )
                            _ins_pos = (sel_idx + 1) if sel_sec == "main" else None
                            _new_i = add_main_clip(video_config, _new_card_clip, insert_at=_ins_pos)
                            _save_all_and_apply(video_config)
                            st.session_state.current_index = _new_i
                            st.session_state.editor_selection = ("main", _new_i)
                            st.toast(f"已插入小卡：{_card.get('song_name') or ''}", icon="✅")
                            st.rerun()

    with col_monitor:
        with st.container(border=True, height="stretch"):
            if active_item is None:
                st.info("当前轨道为空，请在右侧或下方时间轴添加片段。")
            elif sel_sec == "main":
                diff_lbl = REVERSE_LEVEL_LABELS.get(active_item.get("level_index"), "MASTER")
                video_path = active_item.get("video") or ""
                has_vid = bool(video_path and os.path.exists(video_path))
                has_img = bool(active_item.get("main_image") and os.path.exists(active_item["main_image"]))
                probed = get_video_duration(video_path) if is_artifact_valid(video_path) else None
                video_duration = max(2, int(probed) if probed else DEFAULT_VIDEO_MAX_DURATION)

                s_val = max(0, min(int(active_item.get("start", 0) or 0), video_duration - 1))
                e_val = max(s_val + 1, min(int(active_item.get("end", min(s_val + 10, video_duration)) or 10), video_duration))
                active_item["start"] = int(s_val)
                active_item["end"] = int(e_val)
                active_item["duration"] = max(1, int(e_val - s_val))
                cur_s_preview = int(s_val)

                # 片段跳轉／檔案操作／快速時長收進標題列右側「⋯」，
                # 走帶（播放、時間軸、入出點）已經整合進左側播放器元件。
                def _set_quick_dur(dur_sec: int):
                    new_s = int(active_item.get("start") or 0)
                    new_e = min(video_duration, new_s + int(dur_sec))
                    if new_e <= new_s:
                        new_s = max(0, new_e - int(dur_sec))
                    active_item["start"] = int(new_s)
                    active_item["end"] = int(new_e)
                    active_item["duration"] = max(1, int(new_e - new_s))
                    _save_all_and_apply(video_config)
                    st.rerun()

                def _goto_clip(delta: int):
                    new_i = max(0, min(sel_idx + delta, len(video_config["main"]) - 1))
                    if new_i == sel_idx:
                        return
                    _save_all_and_apply(video_config)
                    st.session_state["_nle_nav_pending"] = int(new_i)
                    st.rerun()

                @st.dialog("删除视频确认")
                def _delete_video_dialog():
                    st.warning("真的要删除这个本地视频文件吗？此操作不可撤销！", icon="⚠️")
                    st.success(f"目标文件：`{os.path.basename(video_path)}`")
                    if st.button("确定删除", key=f"confirm_del_vid_{sel_idx}", width="stretch"):
                        try:
                            os.remove(video_path)
                            st.toast("本地视频已删除！", icon="✅")
                            st.rerun()
                        except Exception:
                            st.error(f"删除失败：{traceback.format_exc()}")

                mh1, mh2, mh3 = st.columns([1.62, 1.3, 0.4], vertical_alignment="center")
                with mh1:
                    st.markdown(f"**{active_item.get('clip_id')} · {active_item.get('song_name', '')}** [{diff_lbl}]")
                with mh2:
                    main_items = video_config["main"]
                    main_opts = [_format_clip_label(it, i) for i, it in enumerate(main_items)]
                    picked = st.selectbox(
                        "快速跳转",
                        range(len(main_opts)),
                        index=sel_idx,
                        format_func=lambda k: main_opts[k],
                        key=f"nle_jump_{len(main_opts)}_{sel_idx}",
                        label_visibility="collapsed",
                    )
                    if picked != sel_idx:
                        _save_all_and_apply(video_config)
                        st.session_state.current_index = picked
                        st.session_state.editor_selection = ("main", picked)
                        st.rerun()
                with mh3:
                    with st.popover("⋯", width="stretch", help="快速時長、打开目录、删除视频"):
                        st.caption("快速设定本段时长")
                        qcols = st.columns(4, gap="small")
                        for qc, d_sec in zip(qcols, (8, 10, 12, 15)):
                            with qc:
                                if st.button(f"{d_sec}s", key=f"qdur_{d_sec}_{sel_idx}", width="stretch"):
                                    _set_quick_dur(d_sec)
                        vid_dir = os.path.abspath(os.path.dirname(video_path)) if video_path else os.path.abspath(video_download_path)
                        if st.button("打开影片目录", key="mon_open_dir", width="stretch"):
                            open_file_explorer(vid_dir)
                        if st.button("删除本地视频", key="mon_del_vid", width="stretch",
                                     disabled=not has_vid):
                            _delete_video_dialog()

                tab_prog, tab_src = st.tabs([
                    f"Program: 合成预览 ({active_item.get('clip_id')})",
                    f"Source: {os.path.basename(video_path) if video_path else '原素材'}",
                ])
                with tab_prog:
                    # Program 監視器＝播放器：監視器＋走帶／時間軸在同一個元件裡。
                    # 監視器上的 ▶＝只播本段；走帶的 ▶＝整條序列（PR 式）。
                    player_payload = build_player_payload(
                        video_config, "main", sel_idx, style_cfg
                    )
                    paction = render_nle_player(player_payload, key="chugen_nle_player")
                    if paction:
                        pa_type = paction.get("type")
                        if pa_type == "select_step":
                            delta = int(paction.get("delta") or 0)
                            if delta:
                                _goto_clip(delta)
                        elif pa_type == "sync_clip":
                            # 全序列播放跨到下一段時，右側檢視器／標題跟著正在播的片段走
                            _sync_sec = str(paction.get("section") or "main")
                            _sync_idx = int(paction.get("idx") or 0)
                            st.session_state["_nle_nav_pending"] = (_sync_sec, _sync_idx)
                            st.rerun()
                        elif pa_type == "set_trim":
                            which = str(paction.get("which") or "")
                            t = float(paction.get("time") or 0)
                            t = max(0.0, min(t, float(video_duration)))
                            cur_s = int(active_item.get("start") or 0)
                            cur_e = int(active_item.get("end") or (cur_s + 10))
                            if which == "in":
                                # 入點拖到出點之後就一起把出點往後推（PR 手感），而不是把入點夾回出點前
                                new_s = int(t)
                                new_e = int(max(new_s + 1, cur_e))
                                if new_e > video_duration:
                                    new_e = video_duration
                                    new_s = max(0, new_e - 1)
                            else:
                                new_e = int(t)
                                new_s = int(min(cur_s, max(0, new_e - 1)))
                            active_item["start"] = new_s
                            active_item["end"] = max(new_s + 1, new_e)
                            active_item["duration"] = max(1, active_item["end"] - new_s)
                            _save_all_and_apply(video_config)
                            st.rerun()
                        elif pa_type == "select_overlay":
                            st.session_state["selected_overlay_id"] = paction.get("id")
                            st.rerun()
                        elif pa_type == "update_overlay":
                            tid = paction.get("id")
                            for ov in active_item.get("overlay_images") or []:
                                if str(ov.get("id")) == str(tid):
                                    ov["x"] = float(paction.get("x", ov.get("x", 0.5)))
                                    ov["y"] = float(paction.get("y", ov.get("y", 0.5)))
                                    ov["scale"] = float(paction.get("scale", ov.get("scale", 0.25)))
                                    break
                            st.session_state["selected_overlay_id"] = tid
                            _save_all_and_apply(video_config)
                            st.rerun()

                with tab_src:
                    sc_v, sc_i = st.columns([1.3, 1.0])
                    with sc_v:
                        if has_vid:
                            st.video(video_path, start_time=cur_s_preview)
                        else:
                            st.warning(f"缺失视频：`{active_item.get('id')}-{diff_lbl}.mp4`")
                    with sc_i:
                        if has_img:
                            st.image(active_item["main_image"], caption="成绩底图")
                        else:
                            st.info("暂无成绩底图")
            else:
                sec_title = "片头" if sel_sec == "intro" else "片尾"
                apply_oped_markers(active_item)
                oped_pages = active_list
                oped_label = f"{sec_title} #{sel_idx + 1}"

                def _goto_oped(delta: int):
                    new_i = max(0, min(sel_idx + delta, len(oped_pages) - 1))
                    if new_i == sel_idx:
                        return
                    _save_all_and_apply(video_config)
                    st.session_state["_nle_nav_pending"] = (sel_sec, new_i)
                    st.rerun()

                def _set_oped_dur(dur_sec: int):
                    active_item["duration"] = max(1, int(dur_sec))
                    _save_all_and_apply(video_config)
                    st.rerun()

                mh1, mh2, mh3 = st.columns([1.62, 1.3, 0.4], vertical_alignment="center")
                with mh1:
                    st.markdown(f"**{oped_label}**")
                with mh2:
                    oped_opts = [
                        f"{sec_title} #{i + 1}（{max(1, int(it.get('duration') or 10))}s）"
                        for i, it in enumerate(oped_pages)
                    ]
                    picked = st.selectbox(
                        "快速跳转",
                        range(len(oped_opts)),
                        index=sel_idx,
                        format_func=lambda k: oped_opts[k],
                        key=f"oped_jump_{sel_sec}_{len(oped_opts)}_{sel_idx}",
                        label_visibility="collapsed",
                    )
                    if picked != sel_idx:
                        _save_all_and_apply(video_config)
                        st.session_state["_nle_nav_pending"] = (sel_sec, picked)
                        st.rerun()
                with mh3:
                    with st.popover("⋯", width="stretch", help="时长、新增/删除页"):
                        st.caption("本页时长（秒）")
                        cur_dur = max(1, int(active_item.get("duration") or 10))
                        new_dur = st.number_input(
                            "时长", min_value=1, max_value=60, value=cur_dur, step=1,
                            key=f"oped_dur_num_{sel_sec}_{sel_idx}", label_visibility="collapsed",
                        )
                        if int(new_dur) != cur_dur:
                            _set_oped_dur(int(new_dur))
                        qcols = st.columns(4, gap="small")
                        for qc, d_sec in zip(qcols, (8, 10, 12, 15)):
                            with qc:
                                if st.button(f"{d_sec}s", key=f"oped_qdur_{d_sec}_{sel_sec}_{sel_idx}", width="stretch"):
                                    _set_oped_dur(d_sec)
                        if st.button("新增一页", key=f"oped_add_{sel_sec}", width="stretch"):
                            new_i = add_oped_page(video_config, sel_sec)
                            _save_all_and_apply(video_config)
                            st.session_state.editor_selection = (sel_sec, new_i)
                            st.rerun()
                        if st.button("删除本页", key=f"oped_del_{sel_sec}", width="stretch",
                                     disabled=(len(oped_pages) <= 1)):
                            if len(oped_pages) > 1:
                                new_i = delete_oped_page(video_config, sel_sec, sel_idx)
                                _save_all_and_apply(video_config)
                                st.session_state.editor_selection = (sel_sec, new_i)
                                st.rerun()

                tab_prog, tab_src = st.tabs([
                    f"Program: {sec_title}合成预览（与成品一致）",
                    "Source: 底图原素材",
                ])
                with tab_prog:
                    # 與曲目片段同一套播放器走帶：◀/▶ 換頁、播放整條序列、I/O 設點。
                    # key 必須跟曲目片段那支完全相同：片頭→第一首跨段時若 key 不同，
                    # Streamlit 會把整個播放器元件換掉，播放中斷、畫面停在黑底。
                    oped_payload = build_player_payload(video_config, sel_sec, sel_idx, style_cfg)
                    opaction = render_nle_player(oped_payload, key="chugen_nle_player")
                    if opaction:
                        oa_type = opaction.get("type")
                        if oa_type == "select_step":
                            delta = int(opaction.get("delta") or 0)
                            if delta:
                                _goto_oped(delta)
                        elif oa_type == "sync_clip":
                            _sync_sec = str(opaction.get("section") or sel_sec)
                            _sync_idx = int(opaction.get("idx") or 0)
                            st.session_state["_nle_nav_pending"] = (_sync_sec, _sync_idx)
                            st.rerun()
                        elif oa_type == "select_overlay":
                            st.session_state["selected_overlay_id"] = opaction.get("id")
                            st.rerun()
                        elif oa_type == "update_overlay":
                            tid = opaction.get("id")
                            for ov in active_item.get("overlay_images") or []:
                                if str(ov.get("id")) == str(tid):
                                    ov["x"] = float(opaction.get("x", ov.get("x", 0.5)))
                                    ov["y"] = float(opaction.get("y", ov.get("y", 0.5)))
                                    ov["scale"] = float(opaction.get("scale", ov.get("scale", 0.25)))
                                    break
                            st.session_state["selected_overlay_id"] = tid
                            _save_all_and_apply(video_config)
                            st.rerun()
                with tab_src:
                    intro_bg = _resolve_intro_bg_path(style_cfg)
                    if intro_bg and not active_item.get("no_overlay"):
                        st.image(intro_bg, caption="IntroBase 底图")
                    else:
                        st.info("纯背景视频模式（[无底图]）：成品只有背景影片与 BGM。")
                    # 背景板页＝成品会铺上片头模板底图（不论有没有文字），对应存檔的 bg_page。
                    cur_bg_page = bool(active_item.get("bg_page"))
                    new_bg_page = st.checkbox(
                        "以背景板展示（铺上片头模板底图）",
                        value=cur_bg_page,
                        key=f"oped_bgpage_{sel_sec}_{sel_idx}",
                        help="勾选后，这一页的成品＝背景影片＋片头模板底图（可再叠文字）；不勾则只有填了文字才会叠模板。",
                    )
                    if new_bg_page != cur_bg_page:
                        active_item["bg_page"] = new_bg_page
                        _save_all_and_apply(video_config)
                        st.rerun()

    # ================= Zone 3: 底部全宽水平多轨时间轴 =================
    nle_action = render_nle_timeline(
        video_config,
        sel_sec,
        sel_idx,
        sel_text_seg_idx=sel_text_seg_idx,
        key="chugen_nle_timeline",
    )

    if nle_action:
        act_type = nle_action.get("type")
        if act_type == "select":
            sec = nle_action.get("section", "main")
            idx = int(nle_action.get("idx", 0))
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = (sec, idx)
            st.session_state["sel_text_seg_idx"] = 0
            if sec == "main":
                st.session_state.current_index = idx
            st.rerun()
        elif act_type == "select_text_seg":
            sec = nle_action.get("section", "main")
            idx = int(nle_action.get("idx", 0))
            seg_i = int(nle_action.get("seg_idx", 0))
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = (sec, idx)
            st.session_state["sel_text_seg_idx"] = seg_i
            if sec == "main":
                st.session_state.current_index = idx
            st.rerun()
        elif act_type == "sort_countdown":
            video_config["main"] = sort_main_clips_countdown(video_config.get("main") or [])
            _save_all_and_apply(video_config)
            st.session_state.current_index = 0
            st.session_state.editor_selection = ("main", 0)
            st.session_state["sel_text_seg_idx"] = 0
            st.toast("已按 N20 → N1 → B30 → B1 倒序排列！")
            st.rerun()
        elif act_type in ("split_clip", "split_text"):
            try:
                new_i = split_timeline_clip(
                    video_config,
                    sel_sec,
                    sel_idx,
                    split_offset=nle_action.get("offset_sec"),
                )
                _save_all_and_apply(video_config)
                st.session_state.editor_selection = (sel_sec, new_i)
                if sel_sec == "main":
                    st.session_state.current_index = new_i
                st.session_state["sel_text_seg_idx"] = 0
                st.toast("已将影片与评论一起剪开成两段！")
                st.rerun()
            except ValueError as exc:
                st.warning(str(exc), icon="⚠️")
        elif act_type == "reorder":
            sec = nle_action.get("section", "main")
            f_i = int(nle_action.get("from_idx", 0))
            t_i = int(nle_action.get("to_idx", 0))
            new_i = reorder_section_clip(video_config, sec, f_i, t_i)
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = (sec, new_i)
            st.session_state["sel_text_seg_idx"] = 0
            if sec == "main":
                st.session_state.current_index = new_i
            st.toast("片段顺序已调整！")
            st.rerun()
        elif act_type == "resize":
            sec = nle_action.get("section", "main")
            idx = int(nle_action.get("idx", 0))
            new_dur = int(nle_action.get("duration", 10))
            applied_dur = resize_section_clip(video_config, sec, idx, new_dur)
            _save_all_and_apply(video_config)
            if sec == "main" and 0 <= idx < len(video_config.get("main") or []):
                mc = video_config["main"][idx]
                st.session_state[f"nle_trim_range_{mc.get('clip_id')}_{idx}"] = (int(mc["start"]), int(mc["end"]))
            elif sec in ("intro", "ending"):
                st.session_state[f"nle_oped_dur_{sec}_{idx}"] = applied_dur
            st.session_state.editor_selection = (sec, idx)
            if sec == "main":
                st.session_state.current_index = idx
            st.toast(f"片段时长已调整为 {applied_dur} 秒")
            st.rerun()
        elif act_type == "add_intro":
            new_i = add_oped_page(video_config, "intro")
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = ("intro", new_i)
            st.session_state["sel_text_seg_idx"] = 0
            st.rerun()
        elif act_type == "add_ending":
            new_i = add_oped_page(video_config, "ending")
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = ("ending", new_i)
            st.session_state["sel_text_seg_idx"] = 0
            st.rerun()
        elif act_type in ("move_left", "move_right"):
            delta = -1 if act_type == "move_left" else 1
            if sel_sec in ("intro", "ending"):
                new_i = move_oped_page(video_config, sel_sec, sel_idx, delta)
            else:
                new_i = move_main_clip(video_config, sel_idx, delta)
                st.session_state.current_index = new_i
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = (sel_sec, new_i)
            st.rerun()
        elif act_type == "delete":
            if sel_sec in ("intro", "ending"):
                if len(video_config.get(sel_sec) or []) <= 1:
                    st.toast("片头/片尾至少保留 1 页", icon="⚠️")
                else:
                    new_i = delete_oped_page(video_config, sel_sec, sel_idx)
                    _save_all_and_apply(video_config)
                    st.session_state.editor_selection = (sel_sec, new_i)
                    st.session_state["sel_text_seg_idx"] = 0
                    st.rerun()
            else:
                new_i = delete_main_clip(video_config, sel_idx)
                _save_all_and_apply(video_config)
                st.session_state.current_index = new_i
                st.session_state.editor_selection = ("main", new_i)
                st.session_state["sel_text_seg_idx"] = 0
                st.toast("已从时间轴移除该曲目片段")
                st.rerun()

    # ================= 生成评论图 / 图像预览（原 Step 4-2 搬入，需有配置才显示） =================
    _render_comment_image_tools(
        video_config,
        current_paths.get('video_config'),
        current_paths.get('custom_style'),
        current_paths,
    )

# ================= 折叠高级设置 / 迁移 / 危险区域 =================
with st.expander("高级设置 / 存档迁移 / 危险区域", expanded=False):
    video_config_file = current_paths['video_config']
    absolute_path = os.path.abspath(os.path.dirname(video_config_file))
    additional_setting1, additional_setting2 = st.columns(2)
    with additional_setting1:
        st.markdown("**目录快捷入口**")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("打开配置文件夹", key="open_folder_video_config", width='stretch'):
                open_file_explorer(absolute_path)
        with col2:
            download_folder_path = os.path.abspath(video_download_path)
            if st.button("打开谱面确认下载文件夹", key="open_folder_video_downloaded", width='stretch'):
                open_file_explorer(download_folder_path)

    with additional_setting2:
        st.markdown("**迁移 / 更新配置路径**")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("更新成绩图存档路径", width='stretch'):
                try:
                    refresh_main_image_paths(video_config_output_file, username, save_id)
                    st.toast("配置路径已更新，3 秒后刷新", icon="✅")
                    time.sleep(3)
                    st.rerun()
                except Exception as e:
                    st.error(f"更新失败：{e}", icon="❌")
        with col2:
            if st.button("迁移旧存档剪辑数据", width='stretch'):
                try:
                    copy_video_args(video_config_output_file, old_video_config_file)
                    st.toast("数据迁移成功！3 秒后刷新", icon="✅")
                    time.sleep(3)
                    st.rerun()
                except Exception as e:
                    st.error(f"迁移失败：{e}", icon="❌")

    st.divider()
    st.info(f"`{os.path.basename(b30_config_file)}` 是当前平台 b30 数据，`video_configs.json` 是视频生成配置", icon="ℹ️")
    dcol1, dcol2 = st.columns(2)
    with dcol1:
        @st.dialog("删除配置确认")
        def delete_video_config_dialog(file):
            st.warning("真的要强制刷新吗？此操作将删除您的配置文件且不可撤销！", icon="⚠️")
            if st.button("是的！请删掉吧", key="confirm_delete_video_config", width='stretch'):
                try:
                    os.remove(file)
                    st.session_state.pop('vc_missing_report', None)
                    st.session_state.pop('vc_pending_scan', None)
                    st.rerun()
                except Exception:
                    st.error(f"删除当前配置文件失败：{traceback.format_exc()}", icon="❌")

        if os.path.exists(video_config_file):
            if st.button("删除视频配置文件", key="delete_btn_video_config", width='stretch'):
                delete_video_config_dialog(video_config_file)
        else:
            st.info("当前还没有生成视频配置文件", icon="ℹ️")

    with dcol2:
        @st.dialog("删除视频确认")
        def delete_videoes_dialog(file_path):
            st.warning("真的要删除所有视频吗？此操作不可撤销！", icon="⚠️")
            if st.button("是的！我确定要删除所有视频", key="confirm_delete_videoes", width='stretch'):
                try:
                    for file in os.listdir(file_path):
                        os.remove(os.path.join(file_path, file))
                    st.toast("所有已下载视频已清空！", icon="✅")
                    st.rerun()
                except Exception:
                    st.error(f"删除视频失败：{traceback.format_exc()}", icon="❗")

        if os.path.exists(video_download_path):
            if st.button("删除所有已下载视频", key="delete_btn_videoes", width='stretch'):
                delete_videoes_dialog(video_download_path)
        else:
            st.info("当前还没有下载任何视频")
