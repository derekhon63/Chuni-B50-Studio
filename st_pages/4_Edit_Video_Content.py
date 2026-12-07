import streamlit as st
import time, os, shutil, traceback
from datetime import datetime
from utils.PathUtils import *
from utils.DataUtils import gen_video_config, merge_b50_data
from utils.TextRenderer import render_text_to_image
from utils.TimelineUtils import (
    ensure_oped_sections,
    apply_oped_markers,
    add_oped_page,
    delete_oped_page,
    move_oped_page,
    move_main_clip,
    delete_main_clip,
    build_main_clip_from_b30,
    build_custom_main_clip,
    add_main_clip,
    calc_timeline_summary,
)
from utils.Variables import REVERSE_LEVEL_LABELS, ui_font_path

DEFAULT_VIDEO_MAX_DURATION = 180

class overflowErr(Exception):
    """自定义异常，处理超出顺序 ID 限制的情况"""
    pass

st.header("Step 4-1: 视频内容编辑")

G_config = read_global_config()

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
                label="👤 当前用户",
                value=username
            )
        with info_col2:
            st.metric(
                label="⏰ 存档时间", 
                value=save_id
            )

    else:
        st.warning("未索引到存档，请先加载存档数据！", icon="⚠️")

    with st.expander("更换 Best50 存档", icon="💾"):
        st.info("要更换不同用户的存档，请回到存档管理页指定其他用户名。", icon="ℹ️")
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
                if st.button("使用此存档", help="（只需要点击一次！）", width='stretch', icon="▶️"):
                    if selected_save_id:
                        st.session_state.save_id = selected_save_id
                        # 缺失汇总与挂起的素材扫描都指向旧存档的文件路径，切档后一并作废
                        st.session_state.pop('vc_missing_report', None)
                        st.session_state.pop('vc_pending_scan', None)
                        st.rerun()
                    else:
                        st.error("存档路径无效！", icon="❌")
        else:
            st.warning("未找到任何存档，请先在存档管理页获取！", icon="⚠️")
            st.stop()
    if not save_id or not current_paths:
        # current_paths 只在上面 `if save_id:` 分支里赋值；把这条约定写进代码，
        # 而不是让后面每一处 current_paths['...'] 都靠人记住（页 6 同型问题实测 42 条）。
        st.stop()
### Savefile Management - End ###

image_output_path = f"{current_paths['image_dir']}/background"
video_config_output_file = current_paths['video_config']
old_video_config_file = current_paths['old_video_config']
video_download_path = DOWNLOADS_DIR

def refresh_main_image_paths(config_path, username, save_id, max_order_id=None):
    """
    更新 video_config.json 中 main_image 字段的路径，使用当前的 username 和 save_id。

    Args:
        config_path: video_config.json 的完整路径
        username: 当前存档用户名
        save_id: 当前存档时间 ID（如 '20250410_123456'）
        max_order_id: 序号上限，缺省取本存档的片段数（超过它的名次就是错的名次）
    """
    if not os.path.exists(config_path):
        raise FileNotFoundError("找不到配置文件：" + config_path)

    config_data = load_config(config_path)
    if max_order_id is None:
        max_order_id = len(config_data.get("main", []))

    new_base_path = os.path.normpath(f"b30_datas/{username}/{save_id}/images/background")

    for clip in config_data.get("main", []):
        if "main_image" in clip:
            current_image_path = clip["main_image"]
            # 通过当前路径提取出文件名部分，文件名是 Best_1.png 的格式
            file_name = current_image_path.split("\\")[-1]  # 获取文件名部分（如 Best_1.png）
            
            # 文件名始终是 Best_ + 顺序ID（Best_1.png, Best_2.png）
            # order_id = file_name.split("_")[1].split(".")[0]  # 提取顺序ID
            
            try:
                # 提取顺序ID
                order_id = int(file_name.split("_")[1].split(".")[0])
                if order_id > max_order_id:
                    raise overflowErr(f"您的 Best50 曲目数据存在问题（序号错误：{order_id}）")
                
            except overflowErr as e:
                # 在出现 overflowErr 错误时，继续调整顺序 ID
                order_id = max_order_id  # 从最大顺序 ID 开始递减
                max_order_id -= 1  # 递减，准备处理下一个顺序 ID
                print(f"{e}，调整为 {order_id}")
                if max_order_id < 1:  # 防止递减到小于1
                    max_order_id = 1

            # 构建新的路径
            new_image_path = os.path.join(new_base_path, f"{clip['clip_id'].split('_')[0]}_{order_id}.png")
            clip["main_image"] = os.path.normpath(new_image_path)

    save_config(config_path, config_data)

    print(f"已根据您的当前存档【用户名：{username}，存档时间：{save_id}】更新")
    return config_data

def copy_video_args(config_path, old_config_path):
    """
    复制旧存档的 start, end, duration, text 到新存档

    Args:
        config_path: 新的 video_config.json 完整路径
        old_config_path: 旧的 video_config.json 完整路径
        username: 用户名
        save_id: 存档 ID

    Raises:
        FileNotFoundError: 未找到存档数据

    Returns:
        new_config_data(dict): 更新后的配置数据
    """
    if not os.path.exists(config_path) or not os.path.exists(old_config_path):
        missing_file = config_path if not os.path.exists(config_path) else old_config_path
        raise FileNotFoundError("找不到配置文件：" + missing_file)

    # 读取配置文件
    old_config_data = load_config(old_config_path)
    new_config_data = load_config(config_path)

    updated_count = 0
    skipped_count = 0

    # 获取对应的记录列表
    try:
        old_records = old_config_data["main"]
        new_records = new_config_data["main"]
    except KeyError as e:
        raise FileNotFoundError(f"在配置中找不到对应的数据: {e}")

    # 遍历所有记录进行匹配和更新
    for old_record in old_records:
        for new_record in new_records:
            # 检查匹配条件：id, song_name, artist, level_index
            if (old_record.get('id') == new_record.get('id') and
                old_record.get('song_name') == new_record.get('song_name') and
                old_record.get('artist') == new_record.get('artist') and
                old_record.get('level_index') == new_record.get('level_index')):
                
                # 检查需要更新的字段是否相同
                need_update = False
                fields_to_check = ['start', 'end', 'duration', 'text']
                
                for field in fields_to_check:
                    if old_record.get(field) != new_record.get(field):
                        need_update = True
                        break
                
                if need_update:
                    # 更新剪辑参数
                    new_record['start'] = old_record.get('start')
                    new_record['end'] = old_record.get('end')
                    new_record['duration'] = old_record.get('duration')
                    new_record['text'] = old_record.get('text')
                    updated_count += 1
                else:
                    skipped_count += 1
                
                break  # 找到匹配后跳出内层循环

    # 保存更新后的配置
    save_config(config_path, new_config_data)

    print(f"已成功更新 {updated_count} 条记录的剪辑参数，跳过 {skipped_count} 条无需更新（不符合）的记录")
    return new_config_data

def _render_md_preview_box(text: str, key_prefix: str, width: int = 760, font_size: int = 28):
    """在页面中按需预览 Markdown 文字渲染结果（使用 TextRenderer 实际绘制）。"""
    with st.expander("Markdown 语法说明（支持在评论与片头/片尾中使用）", expanded=False):
        st.markdown(
            "- `**粗体**`、`*斜体*`、`~~删除线~~`、`` `高亮` ``\n"
            "- `# 大标题`、`## 中标题`、`### 小标题`\n"
            "- `- 列表项`、`> 引用提示`\n"
            "- `<color:#ff6699>自定义颜色</color>`（支持十六进制与常见颜色名）"
        )
    if st.button("🖼️ 预览文字渲染效果", key=f"{key_prefix}_md_preview_btn"):
        if not (text or "").strip():
            st.info("当前内容为空。")
        else:
            from PIL import Image
            txt_img = render_text_to_image(
                text,
                font_path=ui_font_path,
                font_size=font_size,
                color="#FFFFFF",
                stroke_color="#111827",
                stroke_width=2,
                width=width,
                height=None,
                padding=(16, 16, 16, 16),
                line_spacing=8,
                auto_height=True,
            )
            bg = Image.new("RGBA", txt_img.size, (28, 33, 46, 255))
            bg.alpha_composite(txt_img)
            st.image(bg, caption="实际出片文字渲染效果预览")


def _format_clip_label(item: dict, idx: int) -> str:
    cid = str(item.get("clip_id") or f"#{idx + 1}")
    diff = REVERSE_LEVEL_LABELS.get(item.get("level_index"), "MAS")
    dur = int(item.get("duration") or 0)
    return f"{idx + 1:02d}. [{cid} | {diff}] {item.get('song_name', '')} ({dur}s)"


def render_main_inspector(config: dict, current_index: int):
    """右侧主曲目片段编辑器：保留成绩图、视频预览、Markdown 评论与时间剪辑。"""
    main_items = config.get("main") or []
    if not main_items:
        st.info("当前时间轴没有曲目片段，请在左侧点击「➕ 添加曲目片段」。")
        return
    current_index = max(0, min(current_index, len(main_items) - 1))
    item = main_items[current_index]

    with st.container(border=True):
        # 快速跳转选择框
        video_ids = [_format_clip_label(it, i) for i, it in enumerate(main_items)]
        col1, col2, col3 = st.columns([0.7, 3.0, 0.9], vertical_alignment="center")
        with col1:
            st.write("**快速跳转**")
        with col2:
            clip_selector = st.selectbox(
                label="快速跳转到指定曲目",
                options=video_ids,
                key=f"video_selector_{current_index}_{len(main_items)}",
                index=current_index,
                label_visibility="collapsed",
            )
        with col3:
            if st.button("跳转", key=f"jump_btn_inside_{current_index}", width='stretch', icon="🔜"):
                target_index = video_ids.index(clip_selector)
                if target_index != current_index:
                    save_config(video_config_output_file, config)
                    st.session_state.current_index = target_index
                    st.session_state.editor_selection = ("main", target_index)
                    st.toast("配置已保存！", icon="✅")
                    st.rerun()

        if item.get('main_image') and not os.path.exists(item['main_image']):
            st.warning(
                f"图片 {item['main_image']} 不存在：可到【生成 Best50 图 / 查看数据】页重新生成，"
                "或继续编辑本片段评论与时间区间。",
                icon="⚠️",
            )

        info_col1, info_col2 = st.columns(2)
        with info_col1:
            st.write(f"**谱面与难度：** {item.get('song_name', '')} [{REVERSE_LEVEL_LABELS.get(item.get('level_index'), '?')}]")
        with info_col2:
            vid_name = os.path.basename(item['video']) if item.get('video') else "（未指定视频）"
            st.write(f"**谱面确认视频文件：** {vid_name}")

        @st.dialog("删除视频确认")
        def delete_video_dialog():
            st.warning(
                "真的要删除这个本地视频文件吗？此操作不可撤销！\n"
                "- 若仅需从成片时间轴移除该曲目，请点左侧轨道的移除按钮。",
                icon="⚠️",
            )
            st.success(f"目标文件名：`{os.path.basename(item['video'])}`", icon="💬")
            if st.button("是的！我确定", key=f"confirm_delete_{item['id']}_{current_index}", width='stretch', icon="☑️"):
                try:
                    os.remove(item['video'])
                    st.toast("视频已删除！", icon="✅")
                    st.rerun()
                except Exception:
                    st.error(f"删除失败：{traceback.format_exc()}")

        main_col1, main_col2 = st.columns(2)
        with main_col1:
            if item.get('main_image') and os.path.exists(item['main_image']):
                st.image(item['main_image'], caption="成绩图（中间的视频预览窗是透明的）")
            else:
                st.info(f"暂无成绩图预览（clip_id: {item.get('clip_id', '')}）", icon="🖼️")
            vid_dir = os.path.abspath(os.path.dirname(item['video'])) if item.get('video') else os.path.abspath(video_download_path)
            if st.button("打开视频存储文件夹", key=f"open_folder_{item.get('clip_id')}_{current_index}", help=vid_dir, width='stretch', icon="📂"):
                open_file_explorer(vid_dir)

        with main_col2:
            if item.get('video') and os.path.exists(item['video']):
                st.video(item['video'])
                if st.button(
                    "删除本地谱面视频文件",
                    key=f"delete_btn_{item.get('clip_id')}_{current_index}",
                    help="删除下载的 mp4 文件，之后可在上一步重新搜索下载",
                    width='stretch',
                    icon="🗑️",
                ):
                    delete_video_dialog()
            else:
                diff_lbl = REVERSE_LEVEL_LABELS.get(item.get('level_index'), 'MASTER')
                st.warning(
                    f"视频文件不存在，请检查是否已下载！\n"
                    f"- 替换则命名为 `{item.get('id')}-{diff_lbl}.mp4` 放入 `videos/downloads`",
                    icon="⚠️",
                )

        # Markdown 评论编辑 + 预览
        item['text'] = st.text_area(
            "编辑评论（支持 Markdown 与 <color:#hex>颜色</color>）",
            value=item.get('text', ''),
            key=f"text_{item.get('clip_id')}_{current_index}",
            placeholder="填写 Best50 评论，例如：**手感极佳** / <color:#ff6699>15.1 必推</color>",
            height=130,
        )
        _render_md_preview_box(item['text'], f"main_{current_index}", width=760, font_size=26)

        # 时间区间控制
        video_path = item.get('video') or ''
        probed = get_video_duration(video_path) if is_artifact_valid(video_path) else None
        video_duration = int(probed) if probed else DEFAULT_VIDEO_MAX_DURATION

        def get_valid_time_range(config_item, max_dur=DEFAULT_VIDEO_MAX_DURATION):
            s = max(0, min(int(config_item.get('start', 0) or 0), max_dur - 1))
            e = max(1, min(int(config_item.get('end', max_dur) or max_dur), max_dur))
            if e <= s:
                e = min(s + 1, max_dur)
            return s, e

        start_time, end_time = get_valid_time_range(item, video_duration)
        show_start_min, show_start_sec = int(start_time // 60), int(start_time % 60)
        show_end_min, show_end_sec = int(end_time // 60), int(end_time % 60)
        max_minutes = video_duration // 60

        scol1, scol2, scol3 = st.columns(3, vertical_alignment="bottom")
        with scol1:
            st.subheader("于此时开始：")
        with scol2:
            start_min = st.number_input("分钟", min_value=0, max_value=max_minutes, value=show_start_min, step=1, key=f"start_min_{item.get('clip_id')}_{current_index}")
        with scol3:
            max_start_sec = int(video_duration % 60) if start_min == max_minutes else 59
            start_sec = st.number_input("秒", min_value=0, max_value=max_start_sec, value=min(show_start_sec, max_start_sec), step=1, key=f"start_sec_{item.get('clip_id')}_{current_index}")
        current_start_time = start_min * 60 + start_sec

        ecol1, ecol2, ecol3 = st.columns(3, vertical_alignment="bottom")
        with ecol1:
            st.subheader("于此时结束：")
        with ecol2:
            end_min = st.number_input(
                "分钟",
                min_value=start_min,
                max_value=max_minutes,
                value=max(start_min, show_end_min),
                step=1,
                label_visibility="collapsed",
                key=f"end_min_{item.get('clip_id')}_{current_index}",
            )
        with ecol3:
            max_end_sec = int(video_duration % 60) if end_min == max_minutes else 59
            min_end_sec = min(start_sec + 1, max_end_sec) if end_min == start_min else 0
            pref_end_sec = max(show_end_sec, min_end_sec) if end_min == start_min else show_end_sec
            pref_end_sec = min(pref_end_sec, max_end_sec)
            end_sec = st.number_input(
                "秒",
                min_value=min_end_sec,
                max_value=max_end_sec,
                value=pref_end_sec,
                step=1,
                label_visibility="collapsed",
                key=f"end_sec_{item.get('clip_id')}_{current_index}",
            )

        end_time = end_min * 60 + end_sec
        if end_time <= current_start_time:
            st.error("⚠️ 结束时间必须大于开始时间")
            if end_time == current_start_time:
                end_time = min(current_start_time + 1, video_duration)
        if end_time > video_duration:
            end_time = video_duration

        item['start'] = current_start_time
        item['end'] = end_time
        item['duration'] = max(1, end_time - current_start_time)

        t1, t2, t3 = st.columns(3)
        with t1:
            st.metric("开始", f"{current_start_time // 60:02d}:{current_start_time % 60:02d}")
        with t2:
            st.metric("结束", f"{end_time // 60:02d}:{end_time % 60:02d}")
        with t3:
            st.metric("片段长度", f"{item['duration']} 秒")

        # 片段底部操作栏
        nav1, nav2, nav3 = st.columns(3)
        with nav1:
            if st.button("上一片段", key=f"prev_clip_{current_index}", icon="⏮️", width='stretch'):
                if current_index > 0:
                    save_config(video_config_output_file, config)
                    st.session_state.current_index = current_index - 1
                    st.session_state.editor_selection = ("main", current_index - 1)
                    st.toast("配置已保存！", icon="✅")
                    st.rerun()
                else:
                    st.toast("到顶啦！", icon="❗")
        with nav2:
            if st.button("下一片段", key=f"next_clip_{current_index}", icon="⏭️", width='stretch'):
                if current_index < len(main_items) - 1:
                    save_config(video_config_output_file, config)
                    st.session_state.current_index = current_index + 1
                    st.session_state.editor_selection = ("main", current_index + 1)
                    st.toast("配置已保存！", icon="✅")
                    st.rerun()
                else:
                    st.toast("到底啦！", icon="❗")
        with nav3:
            if st.button("保存当前配置", key=f"save_clip_{current_index}", icon="💾", width='stretch'):
                save_config(video_config_output_file, config)
                st.toast("配置已保存！", icon="✅")


def render_oped_inspector(config: dict, section: str, idx: int):
    """右侧片头/片尾介绍页编辑器（与 Step 4-2 共享同一份 intro/ending 结构）。"""
    items = config.get(section) or []
    if not items:
        ensure_oped_sections(config)
        items = config[section]
    idx = max(0, min(idx, len(items) - 1))
    item = items[idx]
    title_label = "⏮️ 片头介绍" if section == "intro" else "⏭️ 片尾介绍"

    with st.container(border=True):
        st.subheader(f"{title_label} — 第 {idx + 1} 页 / 共 {len(items)} 页")
        item["text"] = st.text_area(
            "文本内容（支持 Markdown 及 [静音] [无底图] 标记）",
            value=item.get("text", ""),
            key=f"timeline_{section}_{idx}_text",
            height=180,
            help=(
                "内联标记（保存时自动解析生效）：\n"
                "- `[静音]` 本页不放 BGM；\n"
                "- `[无底图]` 本页不叠加任何底图（纯背景视频页）。\n"
                "同时支持 Markdown 语法与 `<color:#hex>颜色</color>`。"
            ),
            placeholder="输入片头/片尾介绍文本，可用 [静音] [无底图] 与 Markdown 语法",
        )
        _render_md_preview_box(item["text"], f"{section}_{idx}", width=1080, font_size=34)

        dcol1, dcol2 = st.columns([1, 1], vertical_alignment="bottom")
        with dcol1:
            item["duration"] = int(st.number_input(
                "本页时长（秒）",
                min_value=0,
                max_value=60,
                value=int(item.get("duration") or 10),
                step=1,
                key=f"timeline_{section}_{idx}_dur",
            ))
        with dcol2:
            if st.button("保存介绍页", key=f"timeline_save_{section}_{idx}", icon="💾", width='stretch'):
                apply_oped_markers(item)
                save_config(video_config_output_file, config)
                st.toast("介绍页已保存！", icon="✅")

        bcol1, bcol2, bcol3, bcol4 = st.columns(4)
        with bcol1:
            if st.button("上移", key=f"oped_up_{section}_{idx}", icon="⬆️", disabled=(idx == 0), width='stretch'):
                new_i = move_oped_page(config, section, idx, -1)
                save_config(video_config_output_file, config)
                st.session_state.editor_selection = (section, new_i)
                st.rerun()
        with bcol2:
            if st.button("下移", key=f"oped_dn_{section}_{idx}", icon="⬇️", disabled=(idx >= len(items) - 1), width='stretch'):
                new_i = move_oped_page(config, section, idx, 1)
                save_config(video_config_output_file, config)
                st.session_state.editor_selection = (section, new_i)
                st.rerun()
        with bcol3:
            if st.button("插入一页", key=f"oped_add_{section}_{idx}", icon="➕", width='stretch'):
                new_i = add_oped_page(config, section, insert_at=idx + 1)
                save_config(video_config_output_file, config)
                st.session_state.editor_selection = (section, new_i)
                st.rerun()
        with bcol4:
            if st.button("删除本页", key=f"oped_del_{section}_{idx}", icon="🗑️", disabled=(len(items) <= 1), width='stretch'):
                new_i = delete_oped_page(config, section, idx)
                save_config(video_config_output_file, config)
                st.session_state.editor_selection = (section, new_i)
                st.rerun()
    
# 读取下载器配置
if 'downloader_type' in st.session_state:
    downloader_type = st.session_state.downloader_type
else:
    downloader_type = G_config['DOWNLOADER']

# 读取存档的b30 config文件
# 先无条件绑定（同页 3）：下面 else 里已经 st.stop()，但 pyright 仍把这个变量判成
# "可能未绑定"，后面每一处使用全红；绑定交给这一行说，else 继续负责给用户可操作的报错。
b30_config_file = ""
if downloader_type in ("youtube", "yt-dlp"):
    b30_config_file = current_paths['config_yt']
elif downloader_type == "bilibili":
    b30_config_file = current_paths['config_bi']
else:
    # 同页 3：缺 else 时下面第一次读 b30_config_file 就是 UnboundLocalError
    st.error(f"不支持的下载器【{downloader_type}】，请回到设置页选择 bilibili / youtube / yt-dlp。", icon="❌")
    st.stop()
if not os.path.exists(b30_config_file):
    # 索引副本只在进入搜索/下载页时才从数据主文件复制出来；直接来本页生成配置时补上这一步，
    # 免得让人折返（数据主文件也缺失时才真的是存档损坏）。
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
    """
    把数据主文件（b30_config.json）合并进当前平台的索引副本，行为与搜索/下载页加载时一致。
    「编辑 Best50 数据」只写主文件，索引副本要等搜索/下载页加载才会同步；生成配置前先对齐，
    避免「改完数据直接来生成」时按旧 clip_id 建档。返回需要提示用户的同步动作，无需同步为 None。
    """
    data_file = current_paths['data_file']
    if not os.path.exists(data_file):
        return None
    merged_config, update_count = merge_b50_data(load_config(data_file), load_config(b30_config_file))
    save_config(b30_config_file, merged_config)
    return f"索引副本落后于数据主文件，已同步 {update_count} 条" if update_count > 0 else None

def build_missing_report(b50_data, images_path, videos_path):
    """
    与 gen_video_config 同口径的素材扫描：逐条检查 {clip_id}.png 与 {曲ID}-{难度}.mp4。
    返回 {'images': [clip_id...], 'videos': ['曲ID-难度.mp4'...]}，素材齐全时为空 dict。
    """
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
    """缺失清单摘要（超过 10 条折叠显示），供生成前确认框与生成后持久提示复用。"""
    for key, label, unit in (('images', '缺图片', '张'), ('videos', '缺视频', '个')):
        items = report.get(key)
        if not items:
            continue
        shown = "、".join(items[:10])
        more = f" ……等共 {len(items)} {unit}" if len(items) > 10 else ""
        st.markdown(f"- **{label} {len(items)} {unit}**：`{shown}`{more}")

def render_missing_guidance(config_exists):
    """缺失素材的处理指引；两处缺失提示共用，补齐素材后的动作取决于配置是否已生成。"""
    st.markdown(
        "- 缺图片 → 到【生成 Best50 图 / 查看数据】页重新生成图片（建档较早的存档建议先在该页点「回填曲库字段」）\n"
        "- 缺视频 → 到【搜索、检查和下载视频】页补齐，或将视频以 `曲ID-难度.mp4` 命名放入 `videos/downloads`"
    )
    if config_exists:
        st.markdown(
            "- 补齐后 → 在本页下方危险区「删除视频配置文件」，再重新生成配置"
            "（配置里的空路径不会自行恢复；已填写评论请先备份或迁移）"
        )
    else:
        st.markdown("- 补齐后 → 点下方「重新扫描」，素材齐全时会直接生成配置")

def attempt_generate():
    """
    生成配置的统一入口：对齐索引副本 → 扫描素材 → 全齐直接生成；
    有缺口则挂起（vc_pending_scan）并 rerun，由确认框决定补素材还是带缺口强制生成。
    """
    sync_note = sync_downloader_index()
    if sync_note:
        st.toast(sync_note, icon="ℹ️")
    missing = build_missing_report(load_config(b30_config_file), image_output_path, video_download_path)
    if missing:
        st.session_state['vc_pending_scan'] = missing
        st.rerun()
    st.session_state.pop('vc_pending_scan', None)
    gen_video_config(load_config(b30_config_file), image_output_path, video_download_path, video_config_output_file,
                     G_config['CLIP_START_INTERVAL'], G_config['CLIP_PLAY_TIME'], G_config['DEFAULT_COMMENT_PLACEHOLDERS'])
    st.session_state.pop('vc_missing_report', None)
    st.success("视频配置已生成！", icon="✅")
    st.rerun()

# 生成配置时的素材缺失汇总：生成过程的逐条 warning 会被 rerun 刷掉，这里持久展示直到用户处理完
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
        st.warning("该存档还没有配置，请生成后再编辑。", icon="⚠️")
    with col2:
        if st.button("生成视频内容配置", icon="⏬", width='stretch'):
            st.toast("正在扫描素材并生成配置……", icon="ℹ️")
            try:
                attempt_generate()
            except Exception:
                st.toast("视频配置生成失败，请检查步骤 1-3 是否正常完成！", icon="❌")
                st.error(f"详细错误信息（请将这部分内容拷贝或截图发给开发者）：{traceback.format_exc()}", icon="❗")

    # 上次点击「生成」时发现素材缺口：暂停生成，先让人补齐或明确选择带缺口生成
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
                        gen_video_config(b30_config, image_output_path, video_download_path, video_config_output_file,
                                         G_config['CLIP_START_INTERVAL'], G_config['CLIP_PLAY_TIME'],
                                         G_config['DEFAULT_COMMENT_PLACEHOLDERS'])
                        st.session_state['vc_missing_report'] = pending_scan
                        st.success("视频配置已生成（缺失项留空）！", icon="✅")
                        st.rerun()
                    except Exception:
                        st.toast("视频配置生成失败，请检查步骤 1-3 是否正常完成！", icon="❌")
                        st.error(f"详细错误信息（请将这部分内容拷贝或截图发给开发者）：{traceback.format_exc()}", icon="❗")
            with gen_col2:
                if st.button("重新扫描（补齐素材后）", key="vc_rescan", icon="🔄", width='stretch',
                             help="素材齐全时会直接生成配置"):
                    st.toast("正在重新扫描……", icon="ℹ️")
                    try:
                        attempt_generate()
                    except Exception:
                        st.toast("视频配置生成失败，请检查步骤 1-3 是否正常完成！", icon="❌")
                        st.error(f"详细错误信息（请将这部分内容拷贝或截图发给开发者）：{traceback.format_exc()}", icon="❗")

if video_config:
    # 配置已存在时，生成前挂起的缺口确认框已无意义（说明配置经由其他路径生成好了）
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
        sel_idx = 0
    st.session_state.editor_selection = (sel_sec, sel_idx)
    if sel_sec == "main":
        st.session_state.current_index = sel_idx

    # 顶部时间轴总览栏
    summary = calc_timeline_summary(video_config)
    tot_min, tot_sec = summary["total_seconds"] // 60, summary["total_seconds"] % 60
    sum_col1, sum_col2, sum_col3 = st.columns([2.2, 1.3, 1.0], vertical_alignment="center")
    with sum_col1:
        st.markdown(
            f"**🎞️ 时间轴总览：** 片头 `{summary['intro_count']}` 页 ｜ "
            f"曲目 `{summary['main_count']}` 首 ｜ 片尾 `{summary['ending_count']}` 页"
        )
    with sum_col2:
        st.markdown(f"**⏱️ 预计总时长：** `{tot_min:02d}:{tot_sec:02d}`")
    with sum_col3:
        if st.button("💾 保存全部配置", key="timeline_save_all", width='stretch'):
            for sec_name in ("intro", "ending"):
                for pg in video_config.get(sec_name) or []:
                    apply_oped_markers(pg)
            save_config(video_config_output_file, video_config)
            st.toast("全部时间轴配置已保存！", icon="✅")

    col_track, col_inspector = st.columns([1.15, 2.35], gap="medium")

    with col_track:
        with st.container(border=True):
            st.markdown("#### 🎛️ 时间轴轨道")

            # 1. 片头介绍轨道
            st.caption("⏮️ 片头介绍 (Intro)")
            for i, pg in enumerate(video_config["intro"]):
                is_cur = (sel_sec == "intro" and sel_idx == i)
                dur = int(pg.get("duration") or 0)
                preview_txt = (pg.get("text") or "").replace("\n", " ").strip()[:12] or "（空白页）"
                if st.button(
                    f"{'▶ ' if is_cur else ''}片头 #{i + 1} ({dur}s) {preview_txt}",
                    key=f"track_intro_{i}",
                    type="primary" if is_cur else "secondary",
                    width='stretch',
                ):
                    save_config(video_config_output_file, video_config)
                    st.session_state.editor_selection = ("intro", i)
                    st.rerun()
            if st.button("➕ 添加片头页", key="track_add_intro", width='stretch'):
                new_i = add_oped_page(video_config, "intro")
                save_config(video_config_output_file, video_config)
                st.session_state.editor_selection = ("intro", new_i)
                st.rerun()

            st.divider()

            # 2. 主曲目轨道（可滚动 + 增删排序）
            st.caption(f"🎬 曲目轨道 ({len(video_config['main'])} 首)")
            main_items = video_config["main"]
            with st.container(height=420):
                for i, mc in enumerate(main_items):
                    is_cur = (sel_sec == "main" and sel_idx == i)
                    if st.button(
                        f"{'▶ ' if is_cur else ''}{_format_clip_label(mc, i)}",
                        key=f"track_main_{i}",
                        type="primary" if is_cur else "secondary",
                        width='stretch',
                    ):
                        save_config(video_config_output_file, video_config)
                        st.session_state.current_index = i
                        st.session_state.editor_selection = ("main", i)
                        st.rerun()

            if sel_sec == "main" and main_items:
                act1, act2, act3 = st.columns(3)
                with act1:
                    if st.button("⬆️ 上移", key="track_main_up", disabled=(sel_idx == 0), width='stretch'):
                        new_i = move_main_clip(video_config, sel_idx, -1)
                        save_config(video_config_output_file, video_config)
                        st.session_state.current_index = new_i
                        st.session_state.editor_selection = ("main", new_i)
                        st.rerun()
                with act2:
                    if st.button("⬇️ 下移", key="track_main_dn", disabled=(sel_idx >= len(main_items) - 1), width='stretch'):
                        new_i = move_main_clip(video_config, sel_idx, 1)
                        save_config(video_config_output_file, video_config)
                        st.session_state.current_index = new_i
                        st.session_state.editor_selection = ("main", new_i)
                        st.rerun()
                with act3:
                    if st.button("🗑️ 移除", key="track_main_del", width='stretch'):
                        new_i = delete_main_clip(video_config, sel_idx)
                        save_config(video_config_output_file, video_config)
                        st.session_state.current_index = new_i
                        st.session_state.editor_selection = ("main", new_i)
                        st.toast("已从时间轴移除该曲目片段", icon="🗑️")
                        st.rerun()

            with st.expander("➕ 添加曲目片段", expanded=False):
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
                    pick_idx = st.selectbox("从存档曲目恢复/添加", range(len(opt_labels)), format_func=lambda k: opt_labels[k], key="add_b30_pick")
                    if st.button("插入所选曲目", key="add_b30_btn", width='stretch'):
                        new_clip = build_main_clip_from_b30(
                            unused_b30[pick_idx],
                            image_output_path,
                            video_download_path,
                            duration=G_config.get("CLIP_PLAY_TIME", 10),
                        )
                        ins_pos = (sel_idx + 1) if sel_sec == "main" else None
                        new_i = add_main_clip(video_config, new_clip, insert_at=ins_pos)
                        save_config(video_config_output_file, video_config)
                        st.session_state.current_index = new_i
                        st.session_state.editor_selection = ("main", new_i)
                        st.toast("已添加曲目片段！", icon="✅")
                        st.rerun()
                else:
                    st.caption("存档中的曲目已全部在时间轴上。")

                st.markdown("**或手动新增自定义曲目**")
                c_name = st.text_input("曲名", key="custom_add_name", placeholder="输入曲名")
                c_diff = st.selectbox("难度", options=list(REVERSE_LEVEL_LABELS.keys()), format_func=lambda k: REVERSE_LEVEL_LABELS[k], index=3, key="custom_add_diff")
                c_vid = st.text_input("视频文件名/路径（可选）", key="custom_add_vid", placeholder="如 videos/downloads/123-MASTER.mp4")
                if st.button("插入自定义曲目", key="custom_add_btn", width='stretch'):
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
                        save_config(video_config_output_file, video_config)
                        st.session_state.current_index = new_i
                        st.session_state.editor_selection = ("main", new_i)
                        st.toast("已插入自定义曲目！", icon="✅")
                        st.rerun()

            st.divider()

            # 3. 片尾介绍轨道
            st.caption("⏭️ 片尾介绍 (Ending)")
            for i, pg in enumerate(video_config["ending"]):
                is_cur = (sel_sec == "ending" and sel_idx == i)
                dur = int(pg.get("duration") or 0)
                preview_txt = (pg.get("text") or "").replace("\n", " ").strip()[:12] or "（空白页）"
                if st.button(
                    f"{'▶ ' if is_cur else ''}片尾 #{i + 1} ({dur}s) {preview_txt}",
                    key=f"track_ending_{i}",
                    type="primary" if is_cur else "secondary",
                    width='stretch',
                ):
                    save_config(video_config_output_file, video_config)
                    st.session_state.editor_selection = ("ending", i)
                    st.rerun()
            if st.button("➕ 添加片尾页", key="track_add_ending", width='stretch'):
                new_i = add_oped_page(video_config, "ending")
                save_config(video_config_output_file, video_config)
                st.session_state.editor_selection = ("ending", new_i)
                st.rerun()

    with col_inspector:
        if sel_sec in ("intro", "ending"):
            render_oped_inspector(video_config, sel_sec, sel_idx)
        else:
            render_main_inspector(video_config, sel_idx)

if st.button("下一步（也可在 Step 4-2 继续微调片头/片尾）", icon="➡️", width='stretch'):
    st.switch_page("st_pages/5_Edit_OpEd_Content.py")
    
st.header("⚙️附加设置", divider="rainbow")
with st.container(border=False):
    video_config_file = current_paths['video_config']
    video_download_path = DOWNLOADS_DIR
    absolute_path = os.path.abspath(os.path.dirname(video_config_file))
    additional_setting1, additional_setting2 = st.columns(2)
    # st.write("若因手动更新 b50 等原因需要检查和修改配置，点击下方按钮打开配置文件夹。")
    with additional_setting1:
        with st.expander("因手动更新 Best50 或替换谱面确认等原因，需要检查和修改配置？", icon="❓️"):
            col1, col2 = st.columns(2)
            with col1:
                if st.button("打开配置文件夹", key=f"open_folder_video_config", icon="📂",
                            help=f"""
                            {absolute_path}
                            - `images` 为 Best50 图像，`videos` 为生成片段
                            """, width='stretch'):
                    open_file_explorer(absolute_path)
            
            with col2:
                download_folder_path = os.path.abspath(video_download_path)
                if video_config is not None and st.button("打开谱面确认下载文件夹", key=f"open_folder_video_downloaded", icon="🎥",
                            help=f"""
                            {download_folder_path}
                            - 将谱面确认以 [ID]-[难度] 命名，拷贝至此目录，例如 `{video_config['main'][0]['id']}-{REVERSE_LEVEL_LABELS.get(video_config['main'][0]['level_index'])}.mp4`
                            """, width='stretch'):
                    open_file_explorer(download_folder_path)
    
    with additional_setting2:
        with st.expander("需要（从其他的、别人的存档）迁移 / 更新数据？", icon="💾"):
            st.warning("""
            如果存档中有数据需要修改，请在生成配置之前，前往【生成成绩图】页修改
            - 配置生成后将难于修改，若已经生成，请（迁移）剪辑数据
            - 要迁移的数据若均不在新数据内，请（刷新配置）重新生成
                - 请注意**先备份原来的配置文件，再进行操作**！
            - ［仍要强制迁移］将新数据中要迁移曲目的以下字段，复制到对应旧数据：
                - `id`(曲目 ID), `song_name`(曲名), `artist`(曲师), `level_index`(难度)
                - 两份数据中以上字段需相互符合才会被复制，请确保其内部无任何变化。
            """, icon="💬")
            col1, col2 = st.columns(2)
            with col1:
                if st.button("更新成绩图存档路径", icon="🔄", help="""
                            如果您对本存档的配置文件执行了以下这些操作，需更新路径：
                            - 您 `拷贝了` 其他玩家的配置文件来使用
                            - 您的配置文件 `在生成后提示图片/视频路径不存在`
                                - 请确定图片和视频文件均已存在后再执行。
                            """, width='stretch'):
                    try:
                        refresh_main_image_paths(video_config_output_file, username, save_id)
                        st.toast("配置路径已更新，3 秒后刷新", icon="✅")
                        time.sleep(3)
                        st.rerun()
                    except Exception as e:
                        st.error(f"更新失败：{e}", icon="❌")
            with col2:
                if st.button("迁移旧存档剪辑数据", icon="⏫", help=f"""
                            如果您需要迁移剪辑数据，请完成以下操作后，使用此项
                             - 将旧存档的配置文件命名为 `old_video_configs.json`
                             - 放置在当前存档 `{save_id}` 配置文件相同位置下
                            """, width='stretch'):
                    try:
                        copy_video_args(video_config_output_file, old_video_config_file)
                        st.toast("数据迁移成功！3 秒后刷新", icon="✅")
                        time.sleep(3)
                        st.rerun()
                    except Exception as e:
                        st.error(f"迁移失败：{e}", icon="❌")
    st.info(f"`{os.path.basename(b30_config_file)}` 是当前平台 b30 数据，`video_configs.json` 是视频生成配置", icon="ℹ️")
    with st.expander("危险区域 Danger Zone", icon="❗"):
        st.warning("若已填写内容，则操作前必须备份 `video_configs.json`", icon="⚠️")
        # st.write("如果无法正常读取图片、视频或评论，请尝试强制刷新配置文件。")
        # st.warning("将清空所有已填写评论和时长数据，如有需要请备份 `video_configs.json`", icon="⚠️")
        col1, col2 = st.columns(2, vertical_alignment="center")
        with col1:
            @st.dialog("删除配置确认")
            def delete_video_config_dialog(file):
                st.warning("""
                        真的要强制刷新吗？
                        - 此操作需删除您的配置文件，且不可撤销！
                        """, icon="⚠️")
                if st.button("是的！请删掉吧", key=f"confirm_delete_video_config", icon="🗑️", width='stretch'):
                    try:
                        os.remove(file)
                        # 配置已删除，此前的缺失汇总与挂起扫描一并作废
                        st.session_state.pop('vc_missing_report', None)
                        st.session_state.pop('vc_pending_scan', None)
                        st.rerun()
                    except Exception as e:
                        st.error(f"删除当前配置文件失败：{traceback.format_exc()}", icon="❌")

            if os.path.exists(video_config_file):
                if st.button("删除视频配置文件", key=f"delete_btn_video_config", icon="↩️", width='stretch', help="仅限于无法正常读取图片、视频或评论时使用"):
                    delete_video_config_dialog(video_config_file)
            else:
                st.info("当前还没有生成视频配置文件", icon="ℹ️")

        with col2: 
            @st.dialog("删除视频确认")
            def delete_videoes_dialog(file_path):
                st.warning("真的要删除所有视频吗？此操作不可撤销！", icon="⚠️")
                if st.button("是的！我确定要删除所有视频", key=f"confirm_delete_videoes", icon="🗑️", width='stretch'):
                    try:
                        for file in os.listdir(file_path):
                            os.remove(os.path.join(file_path, file))
                        st.toast("所有已下载视频已清空！", icon="✅")
                        st.rerun()
                    except Exception as e:
                        st.error(f"删除视频失败：{traceback.format_exc()}", icon="❗")

            if os.path.exists(video_download_path):
                if st.button("删除所有已下载视频", key=f"delete_btn_videoes", icon="🗑️", width='stretch', help="如果你的全部视频在编辑过程中损坏，请使用此项后前往上一步重新下载视频"):
                    delete_videoes_dialog(video_download_path)
            else:
                st.info("当前还没有下载任何视频")
