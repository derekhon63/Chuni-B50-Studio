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
from utils.RichTextEditorComponent import render_rich_text_editor as _mount_rich_text_editor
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


def _render_rich_text_editor(
    item: dict,
    text_key: str,
    label: str,
    placeholder: str,
    height: int,
    help_text: Optional[str],
    default_font_size: int,
    key_prefix: str = "",
    initial_text: Optional[str] = None,
    sync_item: bool = True,
) -> str:
    """掛載所見即所得富文本編輯器，並把值同步回 session_state 與 item["text"]。

    工具列右側的片段樣式控制（字體/字號/主色/描邊/對齊）回寫時，同步 *_sty_* session
    state 與 item["text_style"]，讓預設 chips／套用到全部／預覽都共用同一份狀態。
    """
    if text_key not in st.session_state:
        st.session_state[text_key] = item.get("text", "") if initial_text is None else initial_text
    style_now = None
    default_font_name = ""
    if key_prefix:
        fonts, default_font_name = _init_style_session(item, key_prefix, default_font_size)
        style_now = _style_from_session(key_prefix, default_font_size)
    else:
        fonts = list_available_fonts(FONTS_DIR)
        default_font_name = os.path.basename(ui_font_path)
    text_val, style_act = _mount_rich_text_editor(
        str(st.session_state.get(text_key) or ""),
        key=text_key,
        label=label,
        help_text=help_text,
        placeholder=placeholder,
        min_height=height,
        base_font_size=default_font_size,
        current_style=style_now,
        font_options=fonts,
    )
    st.session_state[text_key] = text_val
    if sync_item:
        item["text"] = text_val
    if style_act and key_prefix:
        _write_style_to_session(key_prefix, style_act)
        _commit_style(item, dict(style_act), default_font_name, default_font_size)
    return text_val


def _write_style_to_session(key_prefix: str, style: dict) -> None:
    st.session_state[f"{key_prefix}_sty_font"] = str(style.get("font_name") or st.session_state.get(f"{key_prefix}_sty_font") or "")
    st.session_state[f"{key_prefix}_sty_size"] = int(style.get("font_size") or st.session_state.get(f"{key_prefix}_sty_size") or 26)
    st.session_state[f"{key_prefix}_sty_color"] = str(style.get("color") or "#FFFFFF")
    st.session_state[f"{key_prefix}_sty_stroke_en"] = bool(style.get("stroke_enable", True))
    st.session_state[f"{key_prefix}_sty_stroke_col"] = str(style.get("stroke_color") or "#111827")
    st.session_state[f"{key_prefix}_sty_stroke_w"] = int(style.get("stroke_width", 2))
    st.session_state[f"{key_prefix}_sty_lspace"] = int(style.get("line_spacing", 8))
    st.session_state[f"{key_prefix}_sty_align"] = str(style.get("horizontal_align") or "left")


def _commit_style(item: dict, style: dict, default_font_name: str, default_font_size: int) -> dict:
    """把目前樣式寫回 item；等於預設值且原本沒有覆寫時就不留 text_style。"""
    is_default = (
        style["font_name"] == default_font_name
        and style["font_size"] == default_font_size
        and style["color"].upper() == "#FFFFFF"
        and style["stroke_enable"] is True
        and style["stroke_color"].upper() == "#111827"
        and style["stroke_width"] == 2
        and style["line_spacing"] == 8
        and style["horizontal_align"] == "left"
    )
    if not is_default or "text_style" in item:
        item["text_style"] = dict(style)
    return style


def _style_from_session(key_prefix: str, default_font_size: int) -> dict:
    """從 session_state 的 _sty_* 讀回目前樣式（給風格分頁的「套用到全部」用）。"""
    return {
        "font_name": str(st.session_state.get(f"{key_prefix}_sty_font") or ""),
        "font_size": int(st.session_state.get(f"{key_prefix}_sty_size") or default_font_size),
        "color": str(st.session_state.get(f"{key_prefix}_sty_color") or "#FFFFFF"),
        "stroke_enable": bool(st.session_state.get(f"{key_prefix}_sty_stroke_en", True)),
        "stroke_color": str(st.session_state.get(f"{key_prefix}_sty_stroke_col") or "#111827"),
        "stroke_width": int(st.session_state.get(f"{key_prefix}_sty_stroke_w", 2)),
        "line_spacing": int(st.session_state.get(f"{key_prefix}_sty_lspace", 8)),
        "horizontal_align": str(st.session_state.get(f"{key_prefix}_sty_align") or "left"),
    }


def get_current_style(key_prefix: str, default_font_size: int = 26) -> dict:
    """外部（例如「套用到全部曲目」按鈕）讀取目前片段樣式。"""
    return _style_from_session(key_prefix, default_font_size)


def _render_presets_row(item: dict, key_prefix: str, default_font_size: int) -> None:
    """預設樣式 chips：白字 / 粉紫 / 金色 / 冰藍 / 無邊 / 重設。"""
    preset_cols = st.columns(len(STYLE_PRESETS) + 1, gap="small")
    for pcol, (pname, pvals) in zip(preset_cols[:-1], STYLE_PRESETS.items()):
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
    with preset_cols[-1]:
        st.button(
            "重设",
            key=f"{key_prefix}_preset_reset",
            help="恢复为全局默认样式",
            type="tertiary",
            width="stretch",
            on_click=_reset_style_cb,
            args=(key_prefix, item, default_font_size),
        )


def _render_compact_style_bar(item: dict, key_prefix: str, default_font_size: int) -> dict:
    """評論輸入框上方那一排：字體 / 字號 / 主色 / 描邊(彈出) / 對齊。

    把原本「樣式」分頁的設定搬到評論分頁，改字時不用切分頁；session key 仍是
    {key_prefix}_sty_*，跟預設 chips 與「套用到全部」共用同一份狀態。
    """
    fonts, default_font_name = _init_style_session(item, key_prefix, default_font_size)
    c1, c2, c3, c4, c5 = st.columns([1.5, 1.0, 0.62, 0.72, 1.26], gap="small", vertical_alignment="bottom")
    with c1:
        sel_font = st.selectbox("字体", fonts or [default_font_name], key=f"{key_prefix}_sty_font")
    with c2:
        sel_size = st.slider("字号", 16, 56, key=f"{key_prefix}_sty_size")
    with c3:
        sel_color = st.color_picker("主文字色", key=f"{key_prefix}_sty_color")
    with c4:
        with st.popover("描边", width="stretch", help="描边开关、颜色、宽度与行距"):
            sel_stroke_en = st.checkbox("启用描边", key=f"{key_prefix}_sty_stroke_en")
            sel_stroke_col = st.color_picker("描边色", key=f"{key_prefix}_sty_stroke_col", disabled=not sel_stroke_en)
            sel_stroke_w = st.slider("描边宽度", 0, 6, key=f"{key_prefix}_sty_stroke_w", disabled=not sel_stroke_en)
            sel_lspace = st.slider("行间距 (px)", 0, 24, key=f"{key_prefix}_sty_lspace")
    with c5:
        sel_align = st.radio(
            "段落对齐",
            ["left", "center", "right"],
            horizontal=True,
            format_func=lambda x: {"left": "左", "center": "中", "right": "右"}[x],
            key=f"{key_prefix}_sty_align",
        )
    style = {
        "font_name": sel_font,
        "font_size": int(sel_size),
        "color": sel_color,
        "stroke_enable": bool(sel_stroke_en),
        "stroke_color": sel_stroke_col,
        "stroke_width": int(sel_stroke_w) if sel_stroke_en else 0,
        "line_spacing": int(sel_lspace),
        "horizontal_align": sel_align,
    }
    return _commit_style(item, style, default_font_name, default_font_size)


def _render_style_controls(
    item: dict,
    key_prefix: str,
    default_font_size: int,
    on_apply_all: Optional[Callable[[dict], None]] = None,
) -> dict:
    fonts, default_font_name = _init_style_session(item, key_prefix, default_font_size)

    _render_presets_row(item, key_prefix, default_font_size)

    # ---- 文字 ----
    st.caption("文字")
    tc1, tc2 = st.columns([1.55, 1.0], gap="small")
    with tc1:
        sel_font = st.selectbox("字体", fonts or [default_font_name], key=f"{key_prefix}_sty_font")
    with tc2:
        sel_color = st.color_picker("主文字色", key=f"{key_prefix}_sty_color")
    td1, td2 = st.columns([1.0, 1.62], gap="small")
    with td1:
        sel_size = st.slider("字号 (px)", 16, 56, key=f"{key_prefix}_sty_size")
    with td2:
        sel_align = st.radio(
            "段落对齐",
            ["left", "center", "right"],
            horizontal=True,
            format_func=lambda x: {"left": "左", "center": "中", "right": "右"}[x],
            key=f"{key_prefix}_sty_align",
        )

    # ---- 描边 ----
    st.caption("描边")
    sk1, sk2, sk3, sk4 = st.columns([1.02, 0.92, 1.0, 1.0], gap="small")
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
    """NLE 检视器分頁1：工具栏内建样式控制（字体/字号/主色/描边/对齐）+ 富文本编辑框。"""
    _init_style_session(item, key_prefix, default_font_size)
    text_val = _render_rich_text_editor(
        item,
        text_key,
        label,
        placeholder,
        height,
        help_text,
        default_font_size,
        key_prefix=key_prefix,
        initial_text=initial_text,
        sync_item=sync_item_text,
    )
    if show_live_preview:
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
    """NLE 检视器分頁2：預設樣式 chips + 套用到全部（沙盒頁面以外仍可沿用）。"""
    _init_style_session(item, key_prefix, default_font_size)
    _render_presets_row(item, key_prefix, default_font_size)
    st.caption("字体、字重、颜色、字号与描边都在「评论 & 贴图」分页的评论输入框工具栏里。")
    new_style = _style_from_session(key_prefix, default_font_size)
    if on_apply_all is not None:
        if st.button("将此样式套用到全部曲目", key=f"{key_prefix}_apply_all_btn", width="stretch"):
            on_apply_all(dict(new_style))
    txt = item.get("text", "") if preview_text is None else preview_text
    if show_live_preview:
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
    """渲染富文本编辑框（工具栏内建字體/字重/顏色）、预设样式与自动实时预览。"""
    text_val = _render_rich_text_editor(
        item,
        text_key,
        label,
        placeholder,
        height,
        help_text,
        default_font_size,
        key_prefix=key_prefix,
    )

    with st.expander("预设样式", expanded=False):
        _render_presets_row(item, key_prefix, default_font_size)
        if on_apply_all is not None:
            if st.button("将此样式套用到全部曲目", key=f"{key_prefix}_apply_all_btn", width="stretch"):
                on_apply_all(dict(_style_from_session(key_prefix, default_font_size)))

    _render_live_preview_block(item, text_val, key_prefix, default_width, default_font_size, "live_preview")
    return text_val
