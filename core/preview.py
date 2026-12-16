"""③ 剪輯的監視器單幀合成：底圖／譜面實幀／成績板／文字圖層 → 一張 16:9 JPEG 預覽。

由舊 `_tmp/legacy_src/ProgramMonitorComponent.py` 第 282–589 行搬入
（`_rgb_to_hex`、`bg_frame_rgba`、`extract_video_frame_bytes`、
`encode_overlay_layer_data_url`、`_get_base_render_config`、`compose_program_frame`），
加上 `utils/SegmentUtils.py` 的 `board_has_transparency`（原樣搬，utils 不 import）。
圖層疊法與座標計算逐行照搬，各圖層「為什麼這樣疊」的註解原樣保留 —— 這裡的
順序就是出片端 Step 5/6 的順序，改了預覽就跟成品對不上。

與舊版的差別只有三點（都是切分邊界要求，不是順手改進）：
1. 不 import streamlit / utils：`@st.cache_data` 換成 `functools.lru_cache`，鍵含
   呼叫端傳進來的 `mtime`（沿用舊版「mtime 當快取鍵」的語義，改檔後不會讀到舊圖）；
   `parse_oped_text_markers` 改走 `core.page_utils`，文字渲染走 `core.text_render`。
2. 路徑全部顯式解析，不看 cwd：存檔內的 `b30_datas\\...`、`videos\\downloads\\...`
   走 `core.paths.resolve_data_path`；`assets/fonts`、`assets/BgClips`、`assets/images`
   走 `core.paths.resolve_app_path`（`core.variables` 裡那些路徑是相對 `./assets/...`）。
3. `_get_base_render_config` 改名公開的 `base_render_config`（cli 要接），其餘函式名
   照舊；`compose_program_frame` 的回傳值仍是 `(jpeg_bytes, width, height)`。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
from functools import lru_cache
from io import BytesIO
from typing import Optional, Tuple

from PIL import Image

from core.image_common import board_has_transparency as _board_has_transparency, rgb_to_hex
from core.page_utils import parse_oped_text_markers
from core.paths import is_artifact_valid, resolve_app_path, resolve_data_path
from core.text_render import render_text_to_image, resolve_text_style_params
from core.variables import bgclips_path, font_path as FONTS_DIR, image_root_path, ui_font_path


def _asset_path(*parts) -> str:
    """隨程式分發的資產路徑（assets/ 底下的字體／底圖／BgClips）：錨在 APP_ROOT。"""
    return resolve_app_path(os.path.join(*parts))


def board_has_transparency(path: Optional[str]) -> bool:
    """成績板是否帶透明洞；預覽這條路徑的 path 是存檔內相對路徑，要先錨到 DATA_ROOT。

    實作在 `core.image_common`（與渲染共用同一份判定），這裡只補路徑解析。
    """
    return _board_has_transparency(path, resolve_data=True)


def bg_frame_rgba(style_cfg: Optional[dict], width: int = 1920, height: int = 1080):
    """「底圖」那一層的一帧：模板有專屬底圖（例 mmj 的舞台圖 Background.png）就用它，
    否則用全片共用的 bg.mp4 一帧（套上出片同样的 darkness）。

    曲目片段的成绩板是透明的，出片时透明处透出的就是这一层。
    """
    theme = str((style_cfg or {}).get("themes") or "default")
    theme = theme[7:] if theme.startswith("custom_") else theme
    still_bg = _asset_path(image_root_path, "Base", "intro", theme, "Background.png")
    if is_artifact_valid(still_bg):
        try:
            with Image.open(still_bg) as s_im:
                img = s_im.convert("RGB")
                if img.size != (width, height):
                    img = img.resize((width, height), Image.Resampling.LANCZOS)
                return img.convert("RGBA")
        except Exception:
            pass

    bg_clip = _asset_path(bgclips_path, "bg.mp4")
    if not is_artifact_valid(bg_clip):
        return None
    try:
        fb = extract_video_frame_bytes(bg_clip, 0, mtime=os.path.getmtime(bg_clip))
        if not fb:
            return None
        with Image.open(BytesIO(fb)) as b_im:
            img = b_im.convert("RGB")
            sc = max(width / max(1, img.width), height / max(1, img.height))
            nw = max(1, int(round(img.width * sc)))
            nh = max(1, int(round(img.height * sc)))
            img = img.resize((nw, nh), Image.Resampling.LANCZOS)
            left = max(0, (nw - width) // 2)
            top = max(0, (nh - height) // 2)
            img = img.crop((left, top, left + width, top + height))
        try:
            darkness = float((style_cfg or {}).get("darkness") or 0)
        except (TypeError, ValueError):
            darkness = 0.0
        if darkness:
            shift = int(round(darkness * 255))
            channels = img.split()
            img = Image.merge(
                "RGB",
                tuple(Image.eval(c, lambda v: max(0, min(255, v + shift))) for c in channels),
            )
        return img.convert("RGBA")
    except Exception:
        return None


@lru_cache(maxsize=32)
def _extract_video_frame_bytes_cached(video_path: str, sec: int, mtime: float) -> Optional[bytes]:
    """ffmpeg 抽幀的實作本體；`mtime` 只當快取鍵（沿用舊版 st.cache_data 的鍵語義），
    改檔後呼叫端傳新的 mtime 就不會吃到舊幀。"""
    if not video_path or not is_artifact_valid(video_path):
        return None
    try:
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{max(0, int(sec))}",
            "-i", video_path,
            "-frames:v", "1",
            "-f", "image2pipe",
            "-vcodec", "png",
            "-",
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=8)
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
    except Exception:
        return None
    return None


def extract_video_frame_bytes(video_path: str, sec: int, mtime: float = 0.0) -> Optional[bytes]:
    """用 FFmpeg 擷取譜面影片指定秒數的單幀 PNG（供程式監視器合成預覽使用）。"""
    return _extract_video_frame_bytes_cached(resolve_data_path(video_path), int(sec), mtime)


@lru_cache(maxsize=48)
def _encode_overlay_layer_data_url_cached(img_path: str, mtime: float, max_w: int) -> Optional[str]:
    """貼圖編碼的實作本體；`mtime` 只當快取鍵（同上）。"""
    if not img_path or not is_artifact_valid(img_path):
        return None
    try:
        with Image.open(img_path) as im:
            im_rgba = im.convert("RGBA")
            if im_rgba.width > max_w:
                h = max(1, int(round(im_rgba.height * (max_w / im_rgba.width))))
                im_rgba = im_rgba.resize((max_w, h), Image.Resampling.LANCZOS)
            buf = BytesIO()
            im_rgba.save(buf, format="PNG", optimize=True)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/png;base64,{b64}"
    except Exception:
        return None


def encode_overlay_layer_data_url(img_path: str, mtime: float = 0.0, max_w: int = 480) -> Optional[str]:
    """將貼圖檔案編碼為保留透明度的 PNG Data URL 供監視器拖曳圖層顯示。"""
    return _encode_overlay_layer_data_url_cached(resolve_data_path(img_path), mtime, max_w)


def base_render_config(style_cfg: Optional[dict], section: str) -> Tuple[dict, Tuple[float, float]]:
    """舊 `_get_base_render_config`：全域樣式配置 → 該段落的文字渲染參數與位置比例。"""
    cfg = style_cfg or {}
    sec_key = "content" if section == "main" else "intro"
    styles = cfg.get("styleConfig") or {}
    layouts = cfg.get("layoutConfig") or {}
    st_sec = styles.get(sec_key) or {}
    ly_sec = layouts.get(sec_key) or {}
    stroke_cfg = st_sec.get("stroke") or {}
    align_cfg = ly_sec.get("AlignConfig") or {}

    font_file = st_sec.get("font")
    resolved_font = _asset_path(FONTS_DIR, font_file) if font_file else _asset_path(ui_font_path)
    if not os.path.exists(resolved_font):
        resolved_font = _asset_path(ui_font_path)

    base_params = {
        "font_path": resolved_font,
        "font_size": int(st_sec.get("size") or (29 if section == "main" else 44)),
        "color": rgb_to_hex(st_sec.get("color", [255, 255, 255])),
        "stroke_color": rgb_to_hex(stroke_cfg.get("color", [17, 24, 39])) if stroke_cfg.get("enable") else None,
        "stroke_width": int(stroke_cfg.get("width") or 0) if stroke_cfg.get("enable") else 0,
        "width": int(ly_sec.get("width") or (436 if section == "main" else 1080)),
        "padding": tuple(ly_sec.get("padding") or (16, 16, 16, 16)),
        "line_spacing": int(ly_sec.get("lineSpacing") or 8),
        "horizontal_align": str(align_cfg.get("horizontal") or "left"),
        "vertical_align": str(align_cfg.get("vertical") or "top"),
        "auto_height": bool(ly_sec.get("autoHeight", True)),
    }
    pos_vid = (cfg.get("position") or {}).get("video") or {}
    ratio = pos_vid.get(sec_key) or ([0.748, 0.139] if section == "main" else [0.155, 0.09])
    return base_params, (float(ratio[0]), float(ratio[1]))


def compose_program_frame(
    item: dict,
    section: str,
    style_cfg: Optional[dict],
    text_val: str,
    preview_sec: Optional[int] = None,
    max_w: int = 960,
) -> Tuple[bytes, int, int]:
    """依與 Step 5/6 相同的圖層座標，合成單幀 16:9 預覽圖（不含互動圖片圖層）。"""
    canvas = Image.new("RGBA", (1920, 1080), (18, 22, 32, 255))
    cfg = style_cfg or {}

    if section == "main" and item.get("is_transition"):
        vid_path = resolve_data_path(str(item.get("video") or ""))
        sec_to_grab = int(preview_sec if preview_sec is not None else (item.get("start") or 0))
        mtime = os.path.getmtime(vid_path) if vid_path and os.path.exists(vid_path) else 0.0
        frame_bytes = extract_video_frame_bytes(vid_path, sec_to_grab, mtime=mtime)
        if frame_bytes:
            try:
                with Image.open(BytesIO(frame_bytes)) as f_im:
                    f_rgba = f_im.convert("RGBA")
                    ratio = min(1920 / max(1, f_rgba.width), 1080 / max(1, f_rgba.height))
                    nw = max(1, int(round(f_rgba.width * ratio)))
                    nh = max(1, int(round(f_rgba.height * ratio)))
                    resized = f_rgba.resize((nw, nh), Image.Resampling.LANCZOS)
                    canvas.paste(resized, ((1920 - nw) // 2, (1080 - nh) // 2), resized)
            except Exception:
                pass
    elif section == "main":
        # 先鋪全片背景影片的一幀：出片時成績板的透明處就是透出這層背景视频，
        # 預覽少了它就會看起來像「沒有背景」。
        _bg_frame = bg_frame_rgba(cfg)
        if _bg_frame is not None:
            canvas.paste(_bg_frame, (0, 0))
        pos_vid = (cfg.get("position") or {}).get("video") or {}
        overlay_ratio = pos_vid.get("overlay") or [0.02135, 0.03056]
        vid_h = int(pos_vid.get("height") or 742)
        vid_left = int(float(overlay_ratio[0]) * 1920)
        vid_top = int(float(overlay_ratio[1]) * 1080)

        vid_path = resolve_data_path(str(item.get("video") or ""))
        sec_to_grab = int(preview_sec if preview_sec is not None else (item.get("start") or 0))
        mtime = os.path.getmtime(vid_path) if vid_path and os.path.exists(vid_path) else 0.0
        frame_bytes = extract_video_frame_bytes(vid_path, sec_to_grab, mtime=mtime)

        vid_img = None
        if frame_bytes:
            try:
                with Image.open(BytesIO(frame_bytes)) as f_im:
                    f_rgba = f_im.convert("RGBA")
                    vid_w = max(1, int(round(f_rgba.width * (vid_h / max(1, f_rgba.height)))))
                    vid_img = f_rgba.resize((vid_w, vid_h), Image.Resampling.LANCZOS)
            except Exception:
                vid_img = None

        board_path = resolve_data_path(str(item.get("main_image") or ""))
        board_img = None
        board_above = False
        if board_path and is_artifact_valid(board_path):
            board_above = board_has_transparency(board_path)
            with Image.open(board_path) as b_im:
                board_img = b_im.convert("RGBA")
                if board_img.size != (1920, 1080):
                    board_img = board_img.resize((1920, 1080), Image.Resampling.LANCZOS)

        if board_above:
            if vid_img is not None:
                canvas.paste(vid_img, (vid_left, vid_top), vid_img)
            if board_img is not None:
                canvas.alpha_composite(board_img)
        else:
            if board_img is not None:
                canvas.alpha_composite(board_img)
            if vid_img is not None:
                canvas.paste(vid_img, (vid_left, vid_top), vid_img)
    else:
        # 片頭／片尾：預覽要跟成品影片的那一幀一致——
        # 成品 = 背景影片 bg.mp4（出片時調暗）＋（依設定）片頭模板底圖＋文字。
        # 底圖規則與出片端 ImageUtils 對齊：
        #   [无底图] → 不疊；背景板頁 → 疊模板；有文字 → 疊模板再由下方文字層疊字；
        #   沒文字又非背景板 → 出片就是純背景影片，這裡也不疊。
        _raw_theme = str(cfg.get("themes") or "default")
        _intro_theme = _raw_theme[7:] if _raw_theme.startswith("custom_") else _raw_theme
        still_bg = _asset_path(image_root_path, "Base", "intro", _intro_theme, "Background.png")
        bg_clip = _asset_path(bgclips_path, "bg.mp4")
        if is_artifact_valid(still_bg):
            # 片頭──用主題專屬的固定背景圖（舞台／角色／填色已合成在圖內），
            # 不再從通用背景影片抽幀，也不必再套一次調暗。
            try:
                with Image.open(still_bg) as s_im:
                    s_rgb = s_im.convert("RGB")
                    if s_rgb.size != (1920, 1080):
                        s_rgb = s_rgb.resize((1920, 1080), Image.Resampling.LANCZOS)
                    canvas.paste(s_rgb, (0, 0))
            except Exception:
                pass
        elif is_artifact_valid(bg_clip):
            try:
                fb = extract_video_frame_bytes(bg_clip, 0, mtime=os.path.getmtime(bg_clip))
                if fb:
                    with Image.open(BytesIO(fb)) as b_im:
                        b_rgba = b_im.convert("RGBA")
                        sc = max(1920 / max(1, b_rgba.width), 1080 / max(1, b_rgba.height))
                        nw = max(1, int(round(b_rgba.width * sc)))
                        nh = max(1, int(round(b_rgba.height * sc)))
                        b_rgba = b_rgba.resize((nw, nh), Image.Resampling.LANCZOS)
                        try:
                            darkness = float(cfg.get("darkness") or 0)
                        except (TypeError, ValueError):
                            darkness = 0.0
                        b_rgb = b_rgba.convert("RGB")
                        if darkness:
                            # 對齊出片 ffmpeg 的 eq=brightness（-1..1 對應 ±255 的加值）；
                            # 只調 RGB 三個通道，alpha 不參與，否則會變半透明透出底色。
                            shift = int(round(darkness * 255))
                            _ch = b_rgb.split()
                            b_rgb = Image.merge(
                                "RGB",
                                tuple(Image.eval(c, lambda v: max(0, min(255, v + shift))) for c in _ch),
                            )
                        canvas.paste(b_rgb, ((1920 - nw) // 2, (1080 - nh) // 2))
            except Exception:
                pass

        from core.oped_templates import normalize_oped_template, render_oped_template

        raw_oped_text, _ = parse_oped_text_markers(text_val or "")
        has_oped_template = bool(normalize_oped_template(item.get("oped_template")))
        oped_has_text = (
            bool(raw_oped_text.strip())
            or bool(item.get("overlay_images"))
            or has_oped_template
        )
        show_board = (not item.get("no_overlay")) and (bool(item.get("bg_page")) or oped_has_text)
        if show_board:
            raw_theme = str(cfg.get("themes") or "default")
            intro_theme = raw_theme[7:] if raw_theme.startswith("custom_") else raw_theme
            intro_bg = _asset_path(image_root_path, "Base", "intro", intro_theme, "IntroBase.png")
            if is_artifact_valid(intro_bg):
                with Image.open(intro_bg) as ib_im:
                    ib_rgba = ib_im.convert("RGBA")
                    if ib_rgba.size != (1920, 1080):
                        ib_rgba = ib_rgba.resize((1920, 1080), Image.Resampling.LANCZOS)
                    canvas.alpha_composite(ib_rgba)

        if has_oped_template and not item.get("no_overlay"):
            tpl_img = render_oped_template(item.get("oped_template"), cfg)
            if tpl_img is not None:
                canvas.alpha_composite(tpl_img)

    # 渲染文字圖層並依位置比例貼上（啟用 oped_template 時由模板負責版面，避免重疊）
    use_oped_template = (
        section in ("intro", "ending")
        and bool(item.get("oped_template"))
        and not item.get("no_overlay")
    )
    clean_txt = "" if use_oped_template else (text_val or "").strip()
    if section in ("intro", "ending") and clean_txt:
        clean_txt, _ = parse_oped_text_markers(clean_txt)
        clean_txt = clean_txt.strip()
    if clean_txt and not (section in ("intro", "ending") and item.get("no_overlay")):
        base_params, pos_ratio = base_render_config(cfg, section)
        # fonts_dir 也顯式解析：resolve_font_path 會拿它搜尋字體，相對路徑會隨 cwd 漂移。
        eff = resolve_text_style_params(base_params, item.get("text_style"), _asset_path(FONTS_DIR))
        txt_img = render_text_to_image(
            text=clean_txt,
            font_path=eff["font_path"],
            font_size=eff["font_size"],
            color=eff["color"],
            stroke_color=eff["stroke_color"],
            stroke_width=eff["stroke_width"],
            width=eff["width"],
            height=None,
            padding=eff["padding"],
            line_spacing=eff["line_spacing"],
            horizontal_align=eff["horizontal_align"],
            vertical_align=eff.get("vertical_align", "top"),
            auto_height=True,
        )
        tx = max(0, min(int(1920 * pos_ratio[0]), 1920 - txt_img.width))
        ty = max(0, min(int(1080 * pos_ratio[1]), 1080 - txt_img.height))
        canvas.paste(txt_img, (tx, ty), txt_img)

    if canvas.width > max_w:
        new_h = max(1, int(round(canvas.height * (max_w / canvas.width))))
        out_im = canvas.convert("RGB").resize((max_w, new_h), Image.Resampling.LANCZOS)
    else:
        out_im = canvas.convert("RGB")

    buf = BytesIO()
    out_im.save(buf, format="JPEG", quality=86, optimize=True)
    return buf.getvalue(), out_im.width, out_im.height


def load_style_config(path) -> dict:
    """讀存檔的 `customization.json`（給 cli 用）：不存在、壞掉、不是映射都回 `{}`。

    監視器預覽是輔助功能，讀不到樣式就退成預設值，不該把整個剪輯流程炸掉。
    """
    if not path:
        return {}
    resolved = resolve_data_path(path)
    try:
        with open(resolved, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
