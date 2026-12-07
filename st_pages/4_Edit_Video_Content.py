import streamlit as st
import json, time, os, re, shutil, traceback, unicodedata
from datetime import datetime
from typing import Optional
from utils.PathUtils import *
from utils.DataUtils import gen_video_config, get_b50_data, merge_b50_data
from utils.PageUtils import read_save_meta
from utils.CommentEditorUI import render_nle_comment_tab, render_nle_style_tab
from utils.NleTimelineComponent import render_nle_timeline
from utils.ProgramMonitorComponent import compose_program_frame, render_program_monitor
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
from utils.Variables import REVERSE_LEVEL_LABELS, image_root_path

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
        _main_list = video_config.get("main") or []
        _nav_i = max(0, min(int(_nav_pending), max(0, len(_main_list) - 1)))
        st.session_state.editor_selection = ("main", _nav_i)
        st.session_state.current_index = _nav_i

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
                f"**序列：** 片头 `{summary['intro_count']}` ｜ 曲目 `{summary['main_count']}` ｜ 片尾 `{summary['ending_count']}`"
            )
        with s_col2:
            st.markdown(f"**** `{tot_min:02d}:{tot_sec:02d}`")
        with s_col4:
            if st.button("保存", key="timeline_save_all", type="primary", width="stretch"):
                _save_all_and_apply(video_config)
                st.toast("全部时间轴配置已保存！", icon="✅")
        with s_col5:
            if st.button("下一步 4-2", key="goto_step42", type="tertiary", width="stretch"):
                _save_all_and_apply(video_config)
                st.switch_page("st_pages/5_Edit_OpEd_Content.py")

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
                            height=95,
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
                            height=105,
                            sync_item_text=True,
                            show_live_preview=False,
                        )

                    # PS 式图片图层管理（位于文本前方，支持在左侧监视器直接拖曳移动）
                    st.divider()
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

            with tab_media:
                main_items = video_config.get("main") or []

                media_mode = st.radio(
                    "新增类型",
                    ["存档曲目", "插入过渡影片", "插入 B30 模版卡"],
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

                else:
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

                range_key = f"nle_trim_range_{active_item.get('clip_id')}_{sel_idx}"
                if range_key not in st.session_state:
                    st.session_state[range_key] = (s_val, e_val)
                else:
                    cur_r = st.session_state[range_key]
                    st.session_state[range_key] = (
                        max(0, min(int(cur_r[0]), video_duration - 1)),
                        max(1, min(int(cur_r[1]), video_duration)),
                    )
                cur_s_preview = int(st.session_state[range_key][0])

                # 顶部 PR 监视器选段列：片段跳转／檔案操作／快速時長收進「⋯」，
                # 監視器下方只留 播放 / 入點 / 出點（依使用者要求）
                def _set_quick_dur(dur_sec: int):
                    cur_s = int(st.session_state[range_key][0])
                    new_e = min(video_duration, cur_s + dur_sec)
                    if new_e <= cur_s:
                        cur_s = max(0, new_e - dur_sec)
                    st.session_state[range_key] = (cur_s, new_e)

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
                    st.markdown(f"**`{active_item.get('clip_id')}` · {active_item.get('song_name', '')}** `[{diff_lbl}]`")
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
                    with st.popover("⋯", width="stretch", help="片段跳转、打开目录、删除视频、快速时长"):
                        pn1, pn2 = st.columns(2, gap="small")
                        with pn1:
                            if st.button("上一段", key="mon_prev_main", width="stretch",
                                         disabled=(sel_idx == 0)):
                                _goto_clip(-1)
                        with pn2:
                            if st.button("下一段", key="mon_next_main", width="stretch",
                                         disabled=(sel_idx >= len(video_config["main"]) - 1)):
                                _goto_clip(1)
                        st.caption("快速设定本段时长")
                        qcols = st.columns(4, gap="small")
                        for qc, d_sec in zip(qcols, (8, 10, 12, 15)):
                            with qc:
                                st.button(f"{d_sec}s", key=f"qdur_{d_sec}_{sel_idx}", width="stretch",
                                          on_click=_set_quick_dur, args=(d_sec,))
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
                    # Program 監視器＝播放器：靜止時顯示當前片段合成畫面（影片幀＋成績底圖＋文字＋貼圖），
                    # 中央 ▶ 只播本段；頁面下方「播放全序列」跨片段連播。圖層座標與出片參數同一套。
                    autoplay_cmd = st.session_state.pop("_nle_autoplay", None)
                    player_payload = build_player_payload(
                        video_config, "main", sel_idx, style_cfg, autoplay=autoplay_cmd
                    )
                    paction = render_nle_player(player_payload, key="chugen_nle_player")
                    if paction:
                        pa_type = paction.get("type")
                        if pa_type == "select_step":
                            delta = int(paction.get("delta") or 0)
                            if delta:
                                _goto_clip(delta)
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

                # 緊湊走帶：只留 播放全序列 / 入點 / 出點（其餘操作收進上方「⋯」）
                nc1, nc2 = st.columns([1.05, 2.95], vertical_alignment="center")
                with nc1:
                    if st.button("播放全序列", key=f"play_all_{sel_idx}", type="primary", width="stretch",
                                 help="從當前片段開始，跨片段連續播放到序列尾；要停就按空白鍵"):
                        _save_all_and_apply(video_config)
                        st.session_state["_nle_autoplay"] = {"mode": "sequence", "nonce": time.time()}
                        st.rerun()
                with nc2:
                    st.caption(f"片段 {sel_idx + 1}/{len(video_config['main'])} · 中央 ▶ 播本段 · 空白/←→ 快捷鍵")

                trim_s, trim_e = st.slider(
                    "入点 In ～ 出点 Out（秒）",
                    min_value=0,
                    max_value=video_duration,
                    key=range_key,
                    format="%ds",
                )
                if trim_e <= trim_s:
                    trim_e = min(trim_s + 1, video_duration)

                active_item["start"] = int(trim_s)
                active_item["end"] = int(trim_e)
                active_item["duration"] = max(1, int(trim_e - trim_s))
            else:
                sec_title = "片头" if sel_sec == "intro" else "片尾"
                apply_oped_markers(active_item)
                st.markdown(f"**{sec_title} #{sel_idx + 1}**")

                tab_prog, tab_src = st.tabs([f"Program: {sec_title}合成预览", "Source: 底图原素材"])
                with tab_prog:
                    base_jpeg, _, _ = compose_program_frame(active_item, sel_sec, style_cfg, active_text_val)
                    pm_action = render_program_monitor(
                        base_jpeg,
                        active_item.get("overlay_images") or [],
                        selected_overlay_id=st.session_state.get("selected_overlay_id"),
                        key="chugen_prog_mon_oped",
                    )
                    if pm_action and pm_action.get("type") == "update_overlay":
                        tid = pm_action.get("id")
                        for ov in active_item.get("overlay_images") or []:
                            if str(ov.get("id")) == str(tid):
                                ov["x"] = float(pm_action.get("x", ov.get("x", 0.5)))
                                ov["y"] = float(pm_action.get("y", ov.get("y", 0.5)))
                                ov["scale"] = float(pm_action.get("scale", ov.get("scale", 0.25)))
                                break
                        st.session_state["selected_overlay_id"] = tid
                        _save_all_and_apply(video_config)
                        st.rerun()
                with tab_src:
                    intro_bg = _resolve_intro_bg_path(style_cfg)
                    if intro_bg and not active_item.get("no_overlay"):
                        st.image(intro_bg, caption="IntroBase 底图")
                    else:
                        st.info("纯背景视频模式（无底图）")

                oped_dur_key = f"nle_oped_dur_{sel_sec}_{sel_idx}"
                st.session_state.setdefault(oped_dur_key, max(0, min(60, int(active_item.get("duration") or 10))))
                new_oped_dur = st.slider("时长（秒）", 0, 60, key=oped_dur_key, format="%ds")
                active_item["duration"] = int(new_oped_dur)

                op1, op2, op3 = st.columns(3)
                with op1:
                    if st.button("上页", key="mon_prev_oped", type="tertiary", width="stretch", disabled=(sel_idx == 0)):
                        _save_all_and_apply(video_config)
                        st.session_state.editor_selection = (sel_sec, sel_idx - 1)
                        st.rerun()
                with op2:
                    if st.button("下页", key="mon_next_oped", type="tertiary", width="stretch", disabled=(sel_idx >= len(active_list) - 1)):
                        _save_all_and_apply(video_config)
                        st.session_state.editor_selection = (sel_sec, sel_idx + 1)
                        st.rerun()
                with op3:
                    if st.button("保存页", key="mon_save_oped", type="tertiary", width="stretch"):
                        _save_all_and_apply(video_config)
                        st.toast("介绍页已保存！", icon="✅")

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
