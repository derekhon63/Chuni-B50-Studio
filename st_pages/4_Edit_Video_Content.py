import streamlit as st
import time, os, shutil, traceback
from datetime import datetime
from typing import Optional
from utils.PathUtils import *
from utils.DataUtils import gen_video_config, merge_b50_data
from utils.CommentEditorUI import render_nle_comment_tab, render_nle_style_tab
from utils.NleTimelineComponent import render_nle_timeline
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
    build_main_clip_from_b30,
    build_custom_main_clip,
    add_main_clip,
    calc_timeline_summary,
)
from utils.Variables import REVERSE_LEVEL_LABELS, image_root_path

DEFAULT_VIDEO_MAX_DURATION = 180


class overflowErr(Exception):
    """自定义异常，处理超出顺序 ID 限制的情况"""
    pass


# 剪辑工作台紧凑样式：压缩顶部留白并强化分区视觉
st.markdown(
    """
    <style>
    .block-container { padding-top: 1.4rem !important; padding-bottom: 1.5rem !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

G_config = read_global_config()

username = st.session_state.get("username", None)
save_id = st.session_state.get("save_id", None)
current_paths: dict = {}

if not username:
    st.error("请先获取 Best50 存档！", icon="❌")
    st.stop()

if save_id:
    current_paths = get_data_paths(username, save_id)

# 顶部极简工作室顶栏（含存档切换 Popover）
bar_col1, bar_col2 = st.columns([2.2, 1.3], vertical_alignment="center")
with bar_col1:
    st.markdown("### 🎬 Step 4-1 · B50 视频剪辑工作台")
with bar_col2:
    pop_label = f"💾 {username} / {save_id or '未选择存档'}"
    with st.popover(pop_label, width="stretch"):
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
            if st.button("使用此存档", width="stretch", icon="▶️"):
                if selected_save_id:
                    st.session_state.save_id = selected_save_id
                    st.session_state.pop("vc_missing_report", None)
                    st.session_state.pop("vc_pending_scan", None)
                    st.rerun()
        else:
            st.warning("未找到任何存档，请先在存档管理页获取！", icon="⚠️")

if not save_id or not current_paths:
    st.warning("未索引到存档，请在上方点击「💾 存档」选择一份存档！", icon="⚠️")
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
    print(f"已根据您的当前存档【用户名：{username}，存档时间：{save_id}】更新")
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
    print(f"已成功更新 {updated_count} 条记录的剪辑参数，跳过 {skipped_count} 条无需更新的记录")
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


def _format_clip_label(item: dict, idx: int) -> str:
    cid = str(item.get("clip_id") or f"#{idx + 1}")
    diff = REVERSE_LEVEL_LABELS.get(item.get("level_index"), "MAS")
    dur = int(item.get("duration") or 0)
    return f"{idx + 1:02d}. [{cid} | {diff}] {item.get('song_name', '')} ({dur}s)"


def _resolve_intro_bg_path() -> Optional[str]:
    style_path = current_paths.get("style_config")
    theme = "default"
    if style_path and os.path.exists(style_path):
        try:
            sc = load_config(style_path)
            t = str((sc or {}).get("themes") or "default")
            theme = t[7:] if t.startswith("custom_") else t
        except Exception:
            pass
    cand = os.path.join(image_root_path, "Base", "intro", theme, "IntroBase.png")
    return cand if is_artifact_valid(cand) else None


missing_report = st.session_state.get('vc_missing_report')
if missing_report:
    with st.container(border=True):
        st.warning("当前配置生成时存在缺失素材，缺失项在配置里是空路径，补齐素材并重新生成配置后才会填上。", icon="⚠️")
        render_missing_summary(missing_report)
        render_missing_guidance(config_exists=True)
        if st.button("不再提示", key="dismiss_vc_missing_report", icon="🔇"):
            st.session_state.pop('vc_missing_report', None)
            st.rerun()

if not video_config or 'main' not in video_config:
    col1, col2 = st.columns(2, vertical_alignment="center")
    with col1:
        st.warning("该存档还没有配置，请生成后再开启剪辑工作台。", icon="⚠️")
    with col2:
        if st.button("生成视频内容配置", icon="⏬", width='stretch', type="primary"):
            st.toast("正在扫描素材并生成配置……", icon="ℹ️")
            try:
                attempt_generate()
            except Exception:
                st.toast("视频配置生成失败，请检查步骤 1-3 是否正常完成！", icon="❌")
                st.error(f"详细错误信息：{traceback.format_exc()}", icon="❗")

    pending_scan = st.session_state.get('vc_pending_scan')
    if pending_scan:
        with st.container(border=True):
            st.warning("素材扫描发现以下缺口，已暂停生成（避免把空路径写进配置）。", icon="⚠️")
            render_missing_summary(pending_scan)
            render_missing_guidance(config_exists=False)
            gen_col1, gen_col2 = st.columns(2)
            with gen_col1:
                if st.button("仍要生成（缺失项留空）", key="vc_gen_anyway", icon="⏬", width='stretch'):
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
                if st.button("重新扫描（补齐素材后）", key="vc_rescan", icon="🔄", width='stretch'):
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

    sel_sec, sel_idx = st.session_state.editor_selection
    if sel_sec not in ("intro", "main", "ending"):
        sel_sec, sel_idx = "main", 0
    sec_list = video_config.get(sel_sec) or []
    if sec_list:
        sel_idx = max(0, min(sel_idx, len(sec_list) - 1))
    else:
        if video_config.get("intro"):
            sel_sec, sel_idx = "intro", 0
        else:
            sel_sec, sel_idx = "main", 0
    st.session_state.editor_selection = (sel_sec, sel_idx)
    if sel_sec == "main":
        st.session_state.current_index = sel_idx

    # ================= Zone 1: 顶部状态与导出控制栏 =================
    summary = calc_timeline_summary(video_config)
    tot_min, tot_sec = summary["total_seconds"] // 60, summary["total_seconds"] % 60
    with st.container(border=True):
        s_col1, s_col2, s_col3, s_col4 = st.columns([2.1, 1.0, 0.9, 1.0], vertical_alignment="center")
        with s_col1:
            st.markdown(
                f"**🎞️ 时间轴总览：** 片头 `{summary['intro_count']}` 页 ｜ "
                f"曲目 `{summary['main_count']}` 首 ｜ 片尾 `{summary['ending_count']}` 页"
            )
        with s_col2:
            st.markdown(f"**⏱️ 总时长：** `{tot_min:02d}:{tot_sec:02d}`")
        with s_col3:
            if st.button("💾 保存全部", key="timeline_save_all", type="primary", width="stretch"):
                _save_all_and_apply(video_config)
                st.toast("全部时间轴配置已保存！", icon="✅")
        with s_col4:
            if st.button("➡️ 下一步 (4-2)", key="goto_step42", width="stretch"):
                _save_all_and_apply(video_config)
                st.switch_page("st_pages/5_Edit_OpEd_Content.py")

    # ================= Zone 2: 上半部工作室台面（左：程式监视器｜右：属性检查器） =================
    col_monitor, col_inspector = st.columns([1.15, 1.35], gap="medium")

    active_list = video_config.get(sel_sec) or []
    active_item = active_list[sel_idx] if active_list else None

    with col_monitor:
        with st.container(border=True):
            if active_item is None:
                st.info("当前轨道为空，请在右侧「➕ 素材库」或下方时间轴添加片段。")
            elif sel_sec == "main":
                diff_lbl = REVERSE_LEVEL_LABELS.get(active_item.get("level_index"), "MASTER")
                mh1, mh2 = st.columns([2.4, 1.0], vertical_alignment="center")
                with mh1:
                    st.markdown(f"#### 📺 程式监视器 · `{active_item.get('clip_id')}`")
                    st.caption(f"{active_item.get('song_name', '')} `[{diff_lbl}]` · {os.path.basename(active_item.get('video') or '未指定视频')}")
                with mh2:
                    # 快捷曲目切换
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

                if active_item.get("main_image") and not os.path.exists(active_item["main_image"]):
                    st.warning("成绩图缺失，可前往 Step 2 生成成绩图或继续编辑剪辑区间。", icon="⚠️")

                video_path = active_item.get("video") or ""
                has_vid = bool(video_path and os.path.exists(video_path))
                has_img = bool(active_item.get("main_image") and os.path.exists(active_item["main_image"]))
                probed = get_video_duration(video_path) if is_artifact_valid(video_path) else None
                video_duration = max(2, int(probed) if probed else DEFAULT_VIDEO_MAX_DURATION)

                s_val = max(0, min(int(active_item.get("start", 0) or 0), video_duration - 1))
                e_val = max(s_val + 1, min(int(active_item.get("end", min(s_val + 10, video_duration)) or 10), video_duration))

                tab_v, tab_img, tab_both = st.tabs(["🎬 谱面视频", "🃏 成绩底图", "🖼️ 并排对照"])
                with tab_v:
                    if has_vid:
                        st.video(video_path, start_time=s_val)
                    else:
                        st.warning(
                            f"视频文件不存在：请放到 `videos/downloads/{active_item.get('id')}-{diff_lbl}.mp4`",
                            icon="⚠️",
                        )
                with tab_img:
                    if has_img:
                        st.image(active_item["main_image"], caption="成绩图（中间透明窗口将叠加谱面视频）")
                    else:
                        st.info("暂无成绩图预览", icon="🖼️")
                with tab_both:
                    bc1, bc2 = st.columns(2)
                    with bc1:
                        if has_img:
                            st.image(active_item["main_image"])
                        else:
                            st.info("缺成绩图")
                    with bc2:
                        if has_vid:
                            st.video(video_path, start_time=s_val)
                        else:
                            st.info("缺视频")

                # 入点 / 出点双滑块 + 快捷时长
                range_key = f"nle_trim_range_{active_item.get('clip_id')}_{sel_idx}"
                if range_key not in st.session_state:
                    st.session_state[range_key] = (s_val, e_val)
                else:
                    cur_r = st.session_state[range_key]
                    st.session_state[range_key] = (
                        max(0, min(int(cur_r[0]), video_duration - 1)),
                        max(1, min(int(cur_r[1]), video_duration)),
                    )

                def _set_quick_dur(dur_sec: int):
                    cur_s = int(st.session_state[range_key][0])
                    new_e = min(video_duration, cur_s + dur_sec)
                    if new_e <= cur_s:
                        cur_s = max(0, new_e - dur_sec)
                    st.session_state[range_key] = (cur_s, new_e)

                trim_s, trim_e = st.slider(
                    "✂️ 剪辑区间（入点 In ～ 出点 Out，秒）",
                    min_value=0,
                    max_value=video_duration,
                    key=range_key,
                    format="%ds",
                )
                if trim_e <= trim_s:
                    trim_e = min(trim_s + 1, video_duration)

                q_cols = st.columns([1.2, 1.2, 1.0, 0.7, 0.7, 0.7, 0.7], vertical_alignment="bottom")
                with q_cols[0]:
                    st.metric("入点 In", f"{trim_s // 60:02d}:{trim_s % 60:02d}")
                with q_cols[1]:
                    st.metric("出点 Out", f"{trim_e // 60:02d}:{trim_e % 60:02d}")
                with q_cols[2]:
                    st.metric("片段时长", f"{max(1, trim_e - trim_s)}s")
                for col, d_sec in zip(q_cols[3:], (8, 10, 12, 15)):
                    with col:
                        st.button(
                            f"{d_sec}s",
                            key=f"qdur_{d_sec}_{sel_idx}",
                            help=f"从当前入点起截取 {d_sec} 秒",
                            width="stretch",
                            on_click=_set_quick_dur,
                            args=(d_sec,),
                        )

                active_item["start"] = int(trim_s)
                active_item["end"] = int(trim_e)
                active_item["duration"] = max(1, int(trim_e - trim_s))

                @st.dialog("删除视频确认")
                def _delete_video_dialog():
                    st.warning("真的要删除这个本地视频文件吗？此操作不可撤销！", icon="⚠️")
                    st.success(f"目标文件：`{os.path.basename(video_path)}`")
                    if st.button("是的！我确定删除", key=f"confirm_del_vid_{sel_idx}", width="stretch", icon="🗑️"):
                        try:
                            os.remove(video_path)
                            st.toast("本地视频已删除！", icon="✅")
                            st.rerun()
                        except Exception:
                            st.error(f"删除失败：{traceback.format_exc()}")

                tr1, tr2, tr3, tr4 = st.columns(4)
                with tr1:
                    if st.button("⏮️ 上一段", key="mon_prev_main", width="stretch", disabled=(sel_idx == 0)):
                        _save_all_and_apply(video_config)
                        st.session_state.current_index = sel_idx - 1
                        st.session_state.editor_selection = ("main", sel_idx - 1)
                        st.rerun()
                with tr2:
                    if st.button("⏭️ 下一段", key="mon_next_main", width="stretch", disabled=(sel_idx >= len(video_config["main"]) - 1)):
                        _save_all_and_apply(video_config)
                        st.session_state.current_index = sel_idx + 1
                        st.session_state.editor_selection = ("main", sel_idx + 1)
                        st.rerun()
                with tr3:
                    vid_dir = os.path.abspath(os.path.dirname(video_path)) if video_path else os.path.abspath(video_download_path)
                    if st.button("📂 素材目录", key="mon_open_dir", width="stretch", help=vid_dir):
                        open_file_explorer(vid_dir)
                with tr4:
                    if st.button("🗑️ 删本地片", key="mon_del_vid", width="stretch", disabled=not has_vid):
                        _delete_video_dialog()
            else:
                # Intro / Ending 监视器
                sec_title = "⏮️ 片头介绍" if sel_sec == "intro" else "⏭️ 片尾介绍"
                st.markdown(f"#### 📺 程式监视器 · {sec_title} #{sel_idx + 1}")
                apply_oped_markers(active_item)
                flags_txt = []
                if active_item.get("no_sound"):
                    flags_txt.append("🔇 已静音")
                if active_item.get("no_overlay"):
                    flags_txt.append("🎞️ 无底图（纯背景影片）")
                st.caption(" ｜ ".join(flags_txt) if flags_txt else "🔊 含背景 BGM ｜ 🖼️ 叠加 IntroBase 底图")

                intro_bg = _resolve_intro_bg_path()
                if intro_bg and not active_item.get("no_overlay"):
                    st.image(intro_bg, caption="片头/片尾模板底图预览")
                else:
                    st.info("纯背景影片模式或未找到模板底图；文字将在右下角实时预览并烘焙到成片。", icon="🎬")

                oped_dur_key = f"nle_oped_dur_{sel_sec}_{sel_idx}"
                st.session_state.setdefault(oped_dur_key, max(0, min(60, int(active_item.get("duration") or 10))))
                new_oped_dur = st.slider("⏱️ 本页展示时长（秒）", 0, 60, key=oped_dur_key, format="%ds")
                active_item["duration"] = int(new_oped_dur)

                op1, op2, op3 = st.columns(3)
                with op1:
                    if st.button("⏮️ 上一页", key="mon_prev_oped", width="stretch", disabled=(sel_idx == 0)):
                        _save_all_and_apply(video_config)
                        st.session_state.editor_selection = (sel_sec, sel_idx - 1)
                        st.rerun()
                with op2:
                    if st.button("⏭️ 下一页", key="mon_next_oped", width="stretch", disabled=(sel_idx >= len(active_list) - 1)):
                        _save_all_and_apply(video_config)
                        st.session_state.editor_selection = (sel_sec, sel_idx + 1)
                        st.rerun()
                with op3:
                    if st.button("💾 保存此页", key="mon_save_oped", width="stretch"):
                        _save_all_and_apply(video_config)
                        st.toast("介绍页已保存！", icon="✅")

    with col_inspector:
        with st.container(border=True):
            st.markdown("#### 🎛️ 属性检查器 (Inspector)")
            tab_comment, tab_style, tab_media = st.tabs(["💬 评论与实时预览", "🎨 样式编辑器", "➕ 素材库"])

            if active_item is None:
                with tab_comment:
                    st.info("请先选定或添加片段。")
                with tab_style:
                    st.info("请先选定或添加片段。")
            elif sel_sec == "main":
                key_prefix = f"nle_main_{active_item.get('clip_id')}_{sel_idx}"
                text_key = f"text_{active_item.get('clip_id')}_{sel_idx}"
                with tab_comment:
                    render_nle_comment_tab(
                        active_item,
                        text_key=text_key,
                        key_prefix=key_prefix,
                        label="歌曲评论（支持富文本工具栏与自动实时预览）",
                        placeholder="填写 Best50 评论，例如：**手感极佳** / <color:#ff6699>15.1 必推</color>",
                        default_width=760,
                        default_font_size=26,
                        height=120,
                    )
                with tab_style:
                    def _apply_style_to_all_main(style_dict: dict):
                        for mc in video_config.get("main") or []:
                            mc["text_style"] = dict(style_dict)
                        _save_all_and_apply(video_config)
                        st.toast(f"已将当前样式应用到全部 {len(video_config['main'])} 首曲目并保存！", icon="🪄")

                    render_nle_style_tab(
                        active_item,
                        key_prefix=key_prefix,
                        default_width=760,
                        default_font_size=26,
                        on_apply_all=_apply_style_to_all_main,
                    )
            else:
                key_prefix = f"nle_{sel_sec}_{sel_idx}"
                text_key = f"timeline_{sel_sec}_{sel_idx}_text"
                with tab_comment:
                    render_nle_comment_tab(
                        active_item,
                        text_key=text_key,
                        key_prefix=key_prefix,
                        label="介绍页文本（支持富文本工具栏及 [静音] [无底图] 标记）",
                        placeholder="输入片头/片尾介绍文本，可用 [静音] [无底图] 与富文本语法",
                        default_width=1080,
                        default_font_size=34,
                        height=150,
                        help_text="内联标记：`[静音]` 关 BGM；`[无底图]` 纯背景视频页。",
                    )
                with tab_style:
                    render_nle_style_tab(
                        active_item,
                        key_prefix=key_prefix,
                        default_width=1080,
                        default_font_size=34,
                    )

            with tab_media:
                main_items = video_config.get("main") or []
                existing_pairs = {(str(c.get("clip_id")), int(c.get("level_index", -1))) for c in main_items}
                unused_b30 = [
                    s for s in (b30_config or [])
                    if s.get("clip_id") and (str(s.get("clip_id")), int(s.get("level_index", -1))) not in existing_pairs
                ]
                st.markdown("**从存档曲目补充到时间轴**")
                if unused_b30:
                    opt_labels = [
                        f"[{s.get('clip_id')}] {s.get('song_name', '')} ({REVERSE_LEVEL_LABELS.get(s.get('level_index'), '?')})"
                        for s in unused_b30
                    ]
                    pick_idx = st.selectbox("选择未上轨曲目", range(len(opt_labels)), format_func=lambda k: opt_labels[k], key="add_b30_pick")
                    if st.button("➕ 插入所选曲目", key="add_b30_btn", width="stretch"):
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
                        st.toast("已插入曲目片段！", icon="✅")
                        st.rerun()
                else:
                    st.caption("存档中的曲目已全部在时间轴上。")

                st.divider()
                st.markdown("**新增自定义曲目片段**")
                c_name = st.text_input("曲名", key="custom_add_name", placeholder="输入曲名")
                cm1, cm2 = st.columns(2)
                with cm1:
                    c_diff = st.selectbox("难度", options=list(REVERSE_LEVEL_LABELS.keys()), format_func=lambda k: REVERSE_LEVEL_LABELS[k], index=3, key="custom_add_diff")
                with cm2:
                    c_vid = st.text_input("视频路径（可选）", key="custom_add_vid", placeholder="videos/downloads/123-MASTER.mp4")
                if st.button("➕ 插入自定义曲目", key="custom_add_btn", width="stretch"):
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
                        st.toast("已插入自定义曲目！", icon="✅")
                        st.rerun()

    # ================= Zone 3: 底部全宽水平多轨时间轴 =================
    st.markdown("##### 🎞️ 多轨时间轴（点击选段 / 标尺跳转 / 同轨拖曳换位 / 拖拉右缘调时长）")
    nle_action = render_nle_timeline(video_config, sel_sec, sel_idx, key="chugen_nle_timeline")

    if nle_action:
        act_type = nle_action.get("type")
        if act_type == "select":
            sec = nle_action.get("section", "main")
            idx = int(nle_action.get("idx", 0))
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = (sec, idx)
            if sec == "main":
                st.session_state.current_index = idx
            st.rerun()
        elif act_type == "reorder":
            sec = nle_action.get("section", "main")
            f_i = int(nle_action.get("from_idx", 0))
            t_i = int(nle_action.get("to_idx", 0))
            new_i = reorder_section_clip(video_config, sec, f_i, t_i)
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = (sec, new_i)
            if sec == "main":
                st.session_state.current_index = new_i
            st.toast("片段顺序已调整！", icon="🔀")
            st.rerun()
        elif act_type == "resize":
            sec = nle_action.get("section", "main")
            idx = int(nle_action.get("idx", 0))
            new_dur = int(nle_action.get("duration", 10))
            applied_dur = resize_section_clip(video_config, sec, idx, new_dur)
            _save_all_and_apply(video_config)
            # 清除旧控件缓存状态，保证上方监视器滑块立即同步新时长
            if sec == "main" and 0 <= idx < len(video_config.get("main") or []):
                mc = video_config["main"][idx]
                st.session_state[f"nle_trim_range_{mc.get('clip_id')}_{idx}"] = (int(mc["start"]), int(mc["end"]))
            elif sec in ("intro", "ending"):
                st.session_state[f"nle_oped_dur_{sec}_{idx}"] = applied_dur
            st.session_state.editor_selection = (sec, idx)
            if sec == "main":
                st.session_state.current_index = idx
            st.toast(f"片段时长已调整为 {applied_dur} 秒", icon="✂️")
            st.rerun()
        elif act_type == "add_intro":
            new_i = add_oped_page(video_config, "intro")
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = ("intro", new_i)
            st.rerun()
        elif act_type == "add_ending":
            new_i = add_oped_page(video_config, "ending")
            _save_all_and_apply(video_config)
            st.session_state.editor_selection = ("ending", new_i)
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
                    st.rerun()
            else:
                new_i = delete_main_clip(video_config, sel_idx)
                _save_all_and_apply(video_config)
                st.session_state.current_index = new_i
                st.session_state.editor_selection = ("main", new_i)
                st.toast("已从时间轴移除该曲目片段", icon="🗑️")
                st.rerun()

# ================= 折叠高级设置 / 迁移 / 危险区域 =================
with st.expander("⚙️ 高级设置 / 存档迁移 / 危险区域", expanded=False):
    video_config_file = current_paths['video_config']
    absolute_path = os.path.abspath(os.path.dirname(video_config_file))
    additional_setting1, additional_setting2 = st.columns(2)
    with additional_setting1:
        st.markdown("**📁 目录快捷入口**")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("打开配置文件夹", key="open_folder_video_config", icon="📂", width='stretch'):
                open_file_explorer(absolute_path)
        with col2:
            download_folder_path = os.path.abspath(video_download_path)
            if st.button("打开谱面确认下载文件夹", key="open_folder_video_downloaded", icon="🎥", width='stretch'):
                open_file_explorer(download_folder_path)

    with additional_setting2:
        st.markdown("**💾 迁移 / 更新配置路径**")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("更新成绩图存档路径", icon="🔄", width='stretch'):
                try:
                    refresh_main_image_paths(video_config_output_file, username, save_id)
                    st.toast("配置路径已更新，3 秒后刷新", icon="✅")
                    time.sleep(3)
                    st.rerun()
                except Exception as e:
                    st.error(f"更新失败：{e}", icon="❌")
        with col2:
            if st.button("迁移旧存档剪辑数据", icon="⏫", width='stretch'):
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
            if st.button("是的！请删掉吧", key="confirm_delete_video_config", icon="🗑️", width='stretch'):
                try:
                    os.remove(file)
                    st.session_state.pop('vc_missing_report', None)
                    st.session_state.pop('vc_pending_scan', None)
                    st.rerun()
                except Exception:
                    st.error(f"删除当前配置文件失败：{traceback.format_exc()}", icon="❌")

        if os.path.exists(video_config_file):
            if st.button("删除视频配置文件", key="delete_btn_video_config", icon="↩️", width='stretch'):
                delete_video_config_dialog(video_config_file)
        else:
            st.info("当前还没有生成视频配置文件", icon="ℹ️")

    with dcol2:
        @st.dialog("删除视频确认")
        def delete_videoes_dialog(file_path):
            st.warning("真的要删除所有视频吗？此操作不可撤销！", icon="⚠️")
            if st.button("是的！我确定要删除所有视频", key="confirm_delete_videoes", icon="🗑️", width='stretch'):
                try:
                    for file in os.listdir(file_path):
                        os.remove(os.path.join(file_path, file))
                    st.toast("所有已下载视频已清空！", icon="✅")
                    st.rerun()
                except Exception:
                    st.error(f"删除视频失败：{traceback.format_exc()}", icon="❗")

        if os.path.exists(video_download_path):
            if st.button("删除所有已下载视频", key="delete_btn_videoes", icon="🗑️", width='stretch'):
                delete_videoes_dialog(video_download_path)
        else:
            st.info("当前还没有下载任何视频")
