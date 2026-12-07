"""
富文本评论工具栏、单片段样式编辑器与自动实时预览组件（Streamlit 共用）。
"""

from io import BytesIO
import os
from typing import Callable, Optional
from PIL import Image
import streamlit as st

from utils.TextRenderer import (
    list_available_fonts,
    render_text_to_image,
    resolve_font_path,
    resolve_text_style_params,
)
from utils.Variables import font_path as FONTS_DIR, ui_font_path

STYLE_PRESETS = {
    "白字": {
        "color": "#FFFFFF",
        "stroke_enable": True,
        "stroke_color": "#111827",
        "stroke_width": 2,
    },
    "粉紫": {
        "color": "#FF80BF",
        "stroke_enable": True,
        "stroke_color": "#2E1065",
        "stroke_width": 3,
    },
    "金色": {
        "color": "#FDE047",
        "stroke_enable": True,
        "stroke_color": "#451A03",
        "stroke_width": 3,
    },
    "冰蓝": {
        "color": "#7DD3FC",
        "stroke_enable": True,
        "stroke_color": "#0F172A",
        "stroke_width": 3,
    },
    "无边": {
        "color": "#F8FAFC",
        "stroke_enable": False,
        "stroke_color": "#000000",
        "stroke_width": 0,
    },
}


@st.cache_data(show_spinner=False, max_entries=64)
def _cached_render_preview_png(
    text: str,
    font_file_path: str,
    font_size: int,
    color: str,
    stroke_color: Optional[str],
    stroke_width: int,
    width: int,
    line_spacing: int,
    horizontal_align: str,
) -> bytes:
    """将富文本渲染到深色预览底板上并缓存 PNG 字节，支撑输入后自动实时刷新。"""
    txt_img = render_text_to_image(
        text,
        font_path=font_file_path,
        font_size=font_size,
        color=color,
        stroke_color=stroke_color,
        stroke_width=stroke_width,
        width=width,
        height=None,
        padding=(16, 16, 16, 16),
        line_spacing=line_spacing,
        horizontal_align=horizontal_align,
        auto_height=True,
    )
    bg = Image.new("RGBA", txt_img.size, (28, 33, 46, 255))
    bg.alpha_composite(txt_img)
    buf = BytesIO()
    bg.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _append_snippet_cb(text_key: str, snippet: str, block_line: bool = False) -> None:
    cur = str(st.session_state.get(text_key) or "")
    if block_line:
        if not cur or cur.endswith("\n"):
            st.session_state[text_key] = cur + snippet
        else:
            st.session_state[text_key] = cur + "\n" + snippet
    else:
        sep = "" if (not cur or cur.endswith((" ", "\n", "\t"))) else " "
        st.session_state[text_key] = cur + sep + snippet


def _apply_preset_cb(key_prefix: str, preset: dict, item: dict) -> None:
    st.session_state[f"{key_prefix}_sty_color"] = preset["color"]
    st.session_state[f"{key_prefix}_sty_stroke_en"] = preset["stroke_enable"]
    st.session_state[f"{key_prefix}_sty_stroke_col"] = preset["stroke_color"]
    st.session_state[f"{key_prefix}_sty_stroke_w"] = preset["stroke_width"]
    cur_style = dict(item.get("text_style") or {})
    cur_style.update(preset)
    item["text_style"] = cur_style


def _reset_style_cb(key_prefix: str, item: dict, default_font_size: int) -> None:
    item.pop("text_style", None)
    default_font_name = os.path.basename(ui_font_path)
    st.session_state[f"{key_prefix}_sty_font"] = default_font_name
    st.session_state[f"{key_prefix}_sty_size"] = default_font_size
    st.session_state[f"{key_prefix}_sty_color"] = "#FFFFFF"
    st.session_state[f"{key_prefix}_sty_stroke_en"] = True
    st.session_state[f"{key_prefix}_sty_stroke_col"] = "#111827"
    st.session_state[f"{key_prefix}_sty_stroke_w"] = 2
    st.session_state[f"{key_prefix}_sty_lspace"] = 8
    st.session_state[f"{key_prefix}_sty_align"] = "left"


def _init_style_session(item: dict, key_prefix: str, default_font_size: int) -> tuple[list[str], str]:
    saved_style = dict(item.get("text_style") or {})
    fonts = list_available_fonts(FONTS_DIR)
    default_font_name = os.path.basename(ui_font_path)
    if default_font_name not in fonts and fonts:
        default_font_name = fonts[0]

    init_font = saved_style.get("font_name") or default_font_name
    if init_font not in fonts and fonts:
        init_font = default_font_name

    st.session_state.setdefault(f"{key_prefix}_sty_font", init_font)
    st.session_state.setdefault(f"{key_prefix}_sty_size", int(saved_style.get("font_size") or default_font_size))
    st.session_state.setdefault(f"{key_prefix}_sty_color", str(saved_style.get("color") or "#FFFFFF"))
    st.session_state.setdefault(f"{key_prefix}_sty_stroke_en", bool(saved_style.get("stroke_enable", True)))
    st.session_state.setdefault(f"{key_prefix}_sty_stroke_col", str(saved_style.get("stroke_color") or "#111827"))
    st.session_state.setdefault(f"{key_prefix}_sty_stroke_w", int(saved_style.get("stroke_width", 2)))
    st.session_state.setdefault(f"{key_prefix}_sty_lspace", int(saved_style.get("line_spacing", 8)))
    st.session_state.setdefault(f"{key_prefix}_sty_align", str(saved_style.get("horizontal_align") or "left"))
    return fonts, default_font_name


def _render_toolbar(text_key: str, key_prefix: str, default_font_size: int) -> None:
    # 颜色按钮要容得下「颜色 + 折叠箭头」；以前给 0.62 单位（约 30px），标题被挤成「颜」
    tb_cols = st.columns([0.52, 0.52, 0.52, 0.52, 0.58, 0.58, 0.52, 0.52, 1.6, 2.8], gap="small")
    toolbar_specs = [
        ("B", "**粗体文字**", False, "粗体 **...**"),
        ("I", "*斜体文字*", False, "斜体 *...*"),
        ("U", "<u>下划线</u>", False, "下划线 <u>...</u>"),
        ("S", "~~删除线~~", False, "删除线 ~~...~~"),
        ("<>", "`高亮标签`", False, "高亮胶囊 `...`"),
        ("H1", "# 大标题", True, "大标题 # "),
        ("❞", "> 引用说明", True, "引用区块 > "),
        ("⫶", "[center] 居中文字", True, "段落居中 [center] "),
    ]
    for col, (btn_txt, snippet, is_block, tip) in zip(tb_cols[:8], toolbar_specs):
        with col:
            st.button(
                btn_txt,
                key=f"{key_prefix}_tb_{btn_txt}",
                help=tip,
                type="tertiary",
                width="stretch",
                on_click=_append_snippet_cb,
                args=(text_key, snippet, is_block),
            )
    with tb_cols[8]:
        with st.popover("颜色", type="tertiary", width="stretch", help="插入彩色、背景底色或局部字号标签"):
            tag_fg = st.color_picker("文字颜色", "#FF6699", key=f"{key_prefix}_tag_fg")
            tag_bg = st.color_picker("背景底色", "#1E293B", key=f"{key_prefix}_tag_bg")
            tag_sz = st.slider("局部字号", 16, 60, max(30, default_font_size + 6), key=f"{key_prefix}_tag_sz")
            tag_sample = st.text_input("标签示例文字", "重点内容", key=f"{key_prefix}_tag_txt")
            pcol1, pcol2, pcol3 = st.columns(3, gap="small")
            with pcol1:
                st.button(
                    "彩色",
                    key=f"{key_prefix}_ins_fg",
                    width="stretch",
                    on_click=_append_snippet_cb,
                    args=(text_key, f"<color:{tag_fg}>{tag_sample}</color>", False),
                )
            with pcol2:
                st.button(
                    "底色",
                    key=f"{key_prefix}_ins_bg",
                    width="stretch",
                    on_click=_append_snippet_cb,
                    args=(text_key, f"<bg:{tag_bg}>{tag_sample}</bg>", False),
                )
            with pcol3:
                st.button(
                    "字号",
                    key=f"{key_prefix}_ins_sz",
                    width="stretch",
                    on_click=_append_snippet_cb,
                    args=(text_key, f"<size:{tag_sz}>{tag_sample}</size>", False),
                )


def _render_style_controls(
    item: dict,
    key_prefix: str,
    default_font_size: int,
    on_apply_all: Optional[Callable[[dict], None]] = None,
) -> dict:
    fonts, default_font_name = _init_style_session(item, key_prefix, default_font_size)

    preset_cols = st.columns([0.85] * (len(STYLE_PRESETS) + 1) + [3.6], gap="small")
    for pcol, (pname, pvals) in zip(preset_cols[:len(STYLE_PRESETS)], STYLE_PRESETS.items()):
        with pcol:
            st.button(
                pname,
                key=f"{key_prefix}_preset_{pname}",
                help=f"套用「{pname}」预设样式",
                type="tertiary",
                width="stretch",
                on_click=_apply_preset_cb,
                args=(key_prefix, pvals, item),
            )
    with preset_cols[len(STYLE_PRESETS)]:
        st.button(
            "重设",
            key=f"{key_prefix}_preset_reset",
            help="恢复为全局默认样式",
            type="tertiary",
            width="stretch",
            on_click=_reset_style_cb,
            args=(key_prefix, item, default_font_size),
        )

    sc1, sc2, sc3, sc4 = st.columns([1.4, 1.0, 0.7, 1.0])
    with sc1:
        sel_font = st.selectbox("字体", fonts or [default_font_name], key=f"{key_prefix}_sty_font")
    with sc2:
        sel_size = st.slider("字号 (px)", 16, 56, key=f"{key_prefix}_sty_size")
    with sc3:
        sel_color = st.color_picker("主文字色", key=f"{key_prefix}_sty_color")
    with sc4:
        sel_align = st.radio(
            "段落对齐",
            ["left", "center", "right"],
            horizontal=True,
            format_func=lambda x: {"left": "左", "center": "中", "right": "右"}[x],
            key=f"{key_prefix}_sty_align",
        )

    sk1, sk2, sk3, sk4 = st.columns([0.9, 0.8, 1.1, 1.2])
    with sk1:
        sel_stroke_en = st.checkbox("启用描边", key=f"{key_prefix}_sty_stroke_en")
    with sk2:
        sel_stroke_col = st.color_picker("描边色", key=f"{key_prefix}_sty_stroke_col", disabled=not sel_stroke_en)
    with sk3:
        sel_stroke_w = st.slider("描边宽度", 0, 6, key=f"{key_prefix}_sty_stroke_w", disabled=not sel_stroke_en)
    with sk4:
        sel_lspace = st.slider("行间距 (px)", 0, 24, key=f"{key_prefix}_sty_lspace")

    new_style = {
        "font_name": sel_font,
        "font_size": int(sel_size),
        "color": sel_color,
        "stroke_enable": bool(sel_stroke_en),
        "stroke_color": sel_stroke_col,
        "stroke_width": int(sel_stroke_w) if sel_stroke_en else 0,
        "line_spacing": int(sel_lspace),
        "horizontal_align": sel_align,
    }
    is_default = (
        new_style["font_name"] == default_font_name
        and new_style["font_size"] == default_font_size
        and new_style["color"].upper() == "#FFFFFF"
        and new_style["stroke_enable"] is True
        and new_style["stroke_color"].upper() == "#111827"
        and new_style["stroke_width"] == 2
        and new_style["line_spacing"] == 8
        and new_style["horizontal_align"] == "left"
    )
    if not is_default or "text_style" in item:
        item["text_style"] = new_style

    if on_apply_all is not None:
        if st.button("将此样式套用到全部曲目", key=f"{key_prefix}_apply_all_btn", width="stretch"):
            on_apply_all(dict(new_style))

    return new_style


def _render_live_preview_block(
    item: dict,
    text_val: str,
    key_prefix: str,
    default_width: int,
    default_font_size: int,
    toggle_suffix: str = "live_preview",
) -> None:
    prev_bar1, prev_bar2 = st.columns([1.4, 2.6], vertical_alignment="center")
    with prev_bar1:
        live_enabled = st.toggle("自动实时预览出片效果", value=True, key=f"{key_prefix}_{toggle_suffix}")
    with prev_bar2:
        st.caption(
            "语法：`**粗体**` `*斜体*` `<u>下划线</u>` `~~删除线~~` `` `高亮` `` "
            "`<color:#hex>` `<bg:#hex>` `<size:34>` `<stroke:#hex>` `[center]`"
        )

    if not live_enabled:
        return
    if not (text_val or "").strip():
        st.caption("（输入评论后将自动实时预览渲染效果）")
        return

    style_src = dict(item.get("text_style") or {})
    eff = resolve_text_style_params(
        {
            "font_path": ui_font_path,
            "font_size": default_font_size,
            "color": "#FFFFFF",
            "stroke_color": "#111827",
            "stroke_width": 2,
            "width": default_width,
            "line_spacing": 8,
            "horizontal_align": "left",
        },
        style_src,
        FONTS_DIR,
    )
    png_bytes = _cached_render_preview_png(
        text_val,
        eff["font_path"],
        eff["font_size"],
        eff["color"],
        eff["stroke_color"],
        eff["stroke_width"],
        eff["width"],
        eff["line_spacing"],
        eff["horizontal_align"],
    )
    st.image(png_bytes, caption="实时出片文字渲染预览（与 Step 5/6 出片完全一致）")


def render_nle_comment_tab(
    item: dict,
    text_key: str,
    key_prefix: str,
    label: str,
    placeholder: str,
    default_width: int = 760,
    default_font_size: int = 26,
    height: int = 120,
    help_text: Optional[str] = None,
    initial_text: Optional[str] = None,
    sync_item_text: bool = True,
    show_live_preview: bool = True,
) -> str:
    """NLE 检视器分頁1：紧凑型富文本工具栏 + 编辑框 + 可选单图层预览。"""
    if text_key not in st.session_state:
        st.session_state[text_key] = item.get("text", "") if initial_text is None else initial_text
    _init_style_session(item, key_prefix, default_font_size)
    _render_toolbar(text_key, key_prefix, default_font_size)
    text_val = st.text_area(
        label,
        key=text_key,
        placeholder=placeholder,
        height=height,
        help=help_text,
    )
    if sync_item_text:
        item["text"] = text_val
    if show_live_preview:
        _render_live_preview_block(item, text_val, key_prefix, default_width, default_font_size, "live_prev_c")
    else:
        with st.expander("单独查看透明文字渲染图层", expanded=False):
            _render_live_preview_block(item, text_val, key_prefix, default_width, default_font_size, "live_prev_c")
    return text_val


def render_nle_style_tab(
    item: dict,
    key_prefix: str,
    default_width: int = 760,
    default_font_size: int = 26,
    on_apply_all: Optional[Callable[[dict], None]] = None,
    show_live_preview: bool = True,
    preview_text: Optional[str] = None,
) -> dict:
    """NLE 检视器分頁2：样式编辑器 + 可选单图层实时预览。"""
    new_style = _render_style_controls(item, key_prefix, default_font_size, on_apply_all=on_apply_all)
    txt = item.get("text", "") if preview_text is None else preview_text
    if show_live_preview:
        _render_live_preview_block(item, txt, key_prefix, default_width, default_font_size, "live_prev_s")
    else:
        with st.expander("单独查看透明文字渲染图层", expanded=False):
            _render_live_preview_block(item, txt, key_prefix, default_width, default_font_size, "live_prev_s")
    return new_style


def render_rich_comment_editor(
    item: dict,
    text_key: str,
    key_prefix: str,
    label: str,
    placeholder: str,
    default_width: int = 760,
    default_font_size: int = 26,
    height: int = 135,
    help_text: Optional[str] = None,
    on_apply_all: Optional[Callable[[dict], None]] = None,
) -> str:
    """渲染富文本编辑框、快捷格式工具栏、单片段样式编辑器与自动实时预览。"""
    if text_key not in st.session_state:
        st.session_state[text_key] = item.get("text", "")

    _render_toolbar(text_key, key_prefix, default_font_size)
    text_val = st.text_area(
        label,
        key=text_key,
        placeholder=placeholder,
        height=height,
        help=help_text,
    )
    item["text"] = text_val

    with st.expander("评论样式编辑器（预设 / 字体 / 字号 / 描边 / 对齐）", expanded=False):
        _render_style_controls(item, key_prefix, default_font_size, on_apply_all=on_apply_all)

    _render_live_preview_block(item, text_val, key_prefix, default_width, default_font_size, "live_preview")
    return text_val
