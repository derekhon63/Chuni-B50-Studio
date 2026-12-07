"""
ProgramMonitorComponent.py - Premiere Pro 風格程式監視器（合成預覽）＋ Photoshop 式可拖曳圖片圖層
支援將底圖、譜面影片實幀、富文本渲染文字合成為 16:9 畫面，並把使用者插入的圖片圖層疊在文本前方自由拖移縮放。
"""

import base64
from io import BytesIO
import os
import subprocess
from typing import Optional, Tuple
from PIL import Image
import streamlit as st
import streamlit.components.v2 as st_v2

from utils.PageUtils import parse_oped_text_markers
from utils.PathUtils import is_artifact_valid
from utils.SegmentUtils import board_has_transparency
from utils.TextRenderer import render_text_to_image, resolve_text_style_params
from utils.Variables import font_path as FONTS_DIR, image_root_path, ui_font_path, bgclips_path

_PM_HTML = """
<div class="pm-shell">
  <div class="pm-stage" id="pm-stage">
    <img class="pm-base" id="pm-base" alt="合成預覽" />
    <div class="pm-layers" id="pm-layers"></div>
    <div class="pm-hud" id="pm-hud" hidden></div>
  </div>
</div>
"""

_PM_CSS = """
* { box-sizing: border-box; user-select: none; }
.pm-shell {
  width: 100%;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 4px;
  display: flex;
  justify-content: center;
}
.pm-stage {
  position: relative;
  width: 100%;
  max-width: min(100%, 840px, calc(48vh * 16 / 9));
  aspect-ratio: 16 / 9;
  background: #121620;
  border-radius: 4px;
  overflow: hidden;
}
.pm-base {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  pointer-events: none;
}
.pm-layers {
  position: absolute;
  inset: 0;
  z-index: 10;
  pointer-events: none;
}
.pm-ov {
  position: absolute;
  transform: translate(-50%, -50%);
  cursor: move;
  pointer-events: auto;
  border: 1px dashed transparent;
  transition: border-color 0.1s;
}
.pm-ov:hover, .pm-ov.selected {
  border: 1.5px solid #38bdf8;
  box-shadow: 0 0 0 1px rgba(15, 23, 42, 0.7);
}
.pm-ov img {
  width: 100%;
  height: auto;
  display: block;
  pointer-events: none;
}
.pm-resize {
  position: absolute;
  right: -6px;
  bottom: -6px;
  width: 12px;
  height: 12px;
  background: #38bdf8;
  border: 1.5px solid #0f172a;
  border-radius: 2px;
  cursor: nwse-resize;
  display: none;
}
.pm-ov:hover .pm-resize, .pm-ov.selected .pm-resize {
  display: block;
}
.pm-hud {
  position: absolute;
  top: 8px;
  left: 8px;
  z-index: 20;
  background: rgba(15, 23, 42, 0.85);
  color: #38bdf8;
  border: 1px solid rgba(56, 189, 248, 0.45);
  border-radius: 4px;
  padding: 2px 8px;
  font-family: Consolas, monospace;
  font-size: 11px;
  pointer-events: none;
}
"""

_PM_JS = """
export default function(component) {
  const { data, setTriggerValue, parentElement } = component;
  if (!data) return;

  const stage = parentElement.querySelector('#pm-stage');
  const baseImg = parentElement.querySelector('#pm-base');
  const layersEl = parentElement.querySelector('#pm-layers');
  const hudEl = parentElement.querySelector('#pm-hud');
  if (!stage || !baseImg || !layersEl) return;

  if (data.baseDataUrl) {
    baseImg.src = data.baseDataUrl;
  }

  function esc(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function showHud(msg) {
    if (!hudEl) return;
    hudEl.textContent = msg;
    hudEl.hidden = false;
  }

  function hideHud() {
    if (hudEl) hudEl.hidden = true;
  }

  function emitAction(payload) {
    setTriggerValue('action', {
      ...payload,
      nonce: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    });
  }

  const overlays = data.overlays || [];
  layersEl.innerHTML = overlays.map((ov) => {
    const isSel = data.selectedId && ov.id === data.selectedId;
    const xPct = (Number(ov.x ?? 0.5) * 100).toFixed(3);
    const yPct = (Number(ov.y ?? 0.5) * 100).toFixed(3);
    const wPct = (Number(ov.scale ?? 0.25) * 100).toFixed(3);
    const op = Number(ov.opacity ?? 1.0);
    return `
      <div class="pm-ov ${isSel ? 'selected' : ''}" data-id="${esc(ov.id)}" style="left:${xPct}%;top:${yPct}%;width:${wPct}%;opacity:${op}">
        <img src="${ov.dataUrl}" alt="${esc(ov.name || '')}" />
        <div class="pm-resize" data-id="${esc(ov.id)}" title="拖拉縮放圖層大小"></div>
      </div>
    `;
  }).join('');

  layersEl.querySelectorAll('.pm-ov').forEach((box) => {
    const ovId = box.dataset.id;
    const ovObj = overlays.find((o) => o.id === ovId);
    if (!ovObj) return;

    box.onpointerdown = (e) => {
      if (e.target.classList.contains('pm-resize')) return;
      e.preventDefault();
      e.stopPropagation();
      box.setPointerCapture(e.pointerId);

      const rect = stage.getBoundingClientRect();
      const startClientX = e.clientX;
      const startClientY = e.clientY;
      let curX = Number(ovObj.x ?? 0.5);
      let curY = Number(ovObj.y ?? 0.5);
      const origX = curX;
      const origY = curY;
      let moved = false;

      box.classList.add('selected');
      showHud(`◫ ${ovObj.name || '貼圖'} · X:${Math.round(curX * 100)}% Y:${Math.round(curY * 100)}%`);

      box.onpointermove = (mv) => {
        const dx = mv.clientX - startClientX;
        const dy = mv.clientY - startClientY;
        if (Math.abs(dx) > 2 || Math.abs(dy) > 2) moved = true;
        curX = Math.max(0.02, Math.min(0.98, origX + dx / Math.max(1, rect.width)));
        curY = Math.max(0.02, Math.min(0.98, origY + dy / Math.max(1, rect.height)));
        box.style.left = `${(curX * 100).toFixed(3)}%`;
        box.style.top = `${(curY * 100).toFixed(3)}%`;
        showHud(`◫ ${ovObj.name || '貼圖'} · X:${Math.round(curX * 100)}% Y:${Math.round(curY * 100)}%`);
      };

      const finishMove = () => {
        box.onpointermove = null;
        box.onpointerup = null;
        box.onpointercancel = null;
        hideHud();
        if (moved) {
          emitAction({
            type: 'update_overlay',
            id: ovId,
            x: Number(curX.toFixed(4)),
            y: Number(curY.toFixed(4)),
            scale: Number(ovObj.scale ?? 0.25),
          });
        } else {
          emitAction({ type: 'select_overlay', id: ovId });
        }
      };
      box.onpointerup = finishMove;
      box.onpointercancel = finishMove;
    };
  });

  layersEl.querySelectorAll('.pm-resize').forEach((handle) => {
    const ovId = handle.dataset.id;
    const ovObj = overlays.find((o) => o.id === ovId);
    const box = handle.closest('.pm-ov');
    if (!ovObj || !box) return;

    handle.onpointerdown = (e) => {
      e.preventDefault();
      e.stopPropagation();
      handle.setPointerCapture(e.pointerId);

      const rect = stage.getBoundingClientRect();
      const startClientX = e.clientX;
      const origScale = Number(ovObj.scale ?? 0.25);
      let curScale = origScale;
      let resized = false;

      showHud(`⇔ 縮放 ${Math.round(curScale * 100)}%`);

      handle.onpointermove = (mv) => {
        const dx = mv.clientX - startClientX;
        if (Math.abs(dx) > 2) resized = true;
        curScale = Math.max(0.05, Math.min(0.95, origScale + (dx * 2) / Math.max(1, rect.width)));
        box.style.width = `${(curScale * 100).toFixed(3)}%`;
        showHud(`⇔ 縮放 ${Math.round(curScale * 100)}%`);
      };

      const finishResize = () => {
        handle.onpointermove = null;
        handle.onpointerup = null;
        handle.onpointercancel = null;
        hideHud();
        if (resized) {
          emitAction({
            type: 'update_overlay',
            id: ovId,
            x: Number(ovObj.x ?? 0.5),
            y: Number(ovObj.y ?? 0.5),
            scale: Number(curScale.toFixed(4)),
          });
        }
      };
      handle.onpointerup = finishResize;
      handle.onpointercancel = finishResize;
    };
  });
}
"""

_program_monitor_component = st_v2.component(
    "chugen_program_monitor",
    html=_PM_HTML,
    css=_PM_CSS,
    js=_PM_JS,
    isolate_styles=True,
)


def _rgb_to_hex(rgb) -> str:
    if not isinstance(rgb, (list, tuple)) or len(rgb) < 3:
        return "#FFFFFF"
    return "#{:02x}{:02x}{:02x}".format(*[max(0, min(255, int(c))) for c in rgb[:3]])


def bg_frame_rgba(style_cfg: Optional[dict], width: int = 1920, height: int = 1080):
    """「底圖」那一層的一帧：模板有專屬底圖（例 mmj 的舞台圖 Background.png）就用它，
    否則用全片共用的 bg.mp4 一帧（套上出片同样的 darkness）。

    曲目片段的成绩板是透明的，出片时透明处透出的就是这一层。
    """
    from utils.Variables import bgclips_path, image_root_path

    theme = str((style_cfg or {}).get("themes") or "default")
    theme = theme[7:] if theme.startswith("custom_") else theme
    still_bg = os.path.join(image_root_path, "Base", "intro", theme, "Background.png")
    if is_artifact_valid(still_bg):
        try:
            with Image.open(still_bg) as s_im:
                img = s_im.convert("RGB")
                if img.size != (width, height):
                    img = img.resize((width, height), Image.Resampling.LANCZOS)
                return img.convert("RGBA")
        except Exception:
            pass

    bg_clip = os.path.join(bgclips_path, "bg.mp4")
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


@st.cache_data(show_spinner=False, max_entries=32)
def extract_video_frame_bytes(video_path: str, sec: int, mtime: float = 0.0) -> Optional[bytes]:
    """用 FFmpeg 擷取譜面影片指定秒數的單幀 PNG（供程式監視器合成預覽使用）。"""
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


@st.cache_data(show_spinner=False, max_entries=48)
def encode_overlay_layer_data_url(img_path: str, mtime: float = 0.0, max_w: int = 480) -> Optional[str]:
    """將貼圖檔案編碼為保留透明度的 PNG Data URL 供監視器拖曳圖層顯示。"""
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


def _get_base_render_config(style_cfg: Optional[dict], section: str) -> Tuple[dict, Tuple[float, float]]:
    cfg = style_cfg or {}
    sec_key = "content" if section == "main" else "intro"
    styles = cfg.get("styleConfig") or {}
    layouts = cfg.get("layoutConfig") or {}
    st_sec = styles.get(sec_key) or {}
    ly_sec = layouts.get(sec_key) or {}
    stroke_cfg = st_sec.get("stroke") or {}
    align_cfg = ly_sec.get("AlignConfig") or {}

    font_file = st_sec.get("font")
    resolved_font = os.path.join(FONTS_DIR, font_file) if font_file else ui_font_path
    if not os.path.exists(resolved_font):
        resolved_font = ui_font_path

    base_params = {
        "font_path": resolved_font,
        "font_size": int(st_sec.get("size") or (29 if section == "main" else 44)),
        "color": _rgb_to_hex(st_sec.get("color", [255, 255, 255])),
        "stroke_color": _rgb_to_hex(stroke_cfg.get("color", [17, 24, 39])) if stroke_cfg.get("enable") else None,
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
        vid_path = str(item.get("video") or "")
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

        vid_path = str(item.get("video") or "")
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

        board_path = str(item.get("main_image") or "")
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
        still_bg = os.path.join(image_root_path, "Base", "intro", _intro_theme, "Background.png")
        bg_clip = os.path.join(bgclips_path, "bg.mp4")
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

        raw_oped_text, _ = parse_oped_text_markers(text_val or "")
        oped_has_text = bool(raw_oped_text.strip()) or bool(item.get("overlay_images"))
        show_board = (not item.get("no_overlay")) and (bool(item.get("bg_page")) or oped_has_text)
        if show_board:
            raw_theme = str(cfg.get("themes") or "default")
            intro_theme = raw_theme[7:] if raw_theme.startswith("custom_") else raw_theme
            intro_bg = os.path.join(image_root_path, "Base", "intro", intro_theme, "IntroBase.png")
            if is_artifact_valid(intro_bg):
                with Image.open(intro_bg) as ib_im:
                    ib_rgba = ib_im.convert("RGBA")
                    if ib_rgba.size != (1920, 1080):
                        ib_rgba = ib_rgba.resize((1920, 1080), Image.Resampling.LANCZOS)
                    canvas.alpha_composite(ib_rgba)

    # 渲染文字圖層並依位置比例貼上
    clean_txt = (text_val or "").strip()
    if section in ("intro", "ending") and clean_txt:
        clean_txt, _ = parse_oped_text_markers(clean_txt)
        clean_txt = clean_txt.strip()
    if clean_txt and not (section in ("intro", "ending") and item.get("no_overlay")):
        base_params, pos_ratio = _get_base_render_config(cfg, section)
        eff = resolve_text_style_params(base_params, item.get("text_style"), FONTS_DIR)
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


def render_program_monitor(
    base_jpeg_bytes: bytes,
    overlay_images: list,
    selected_overlay_id: Optional[str] = None,
    key: str = "chugen_program_monitor",
) -> Optional[dict]:
    """掛載 PR 合成程式監視器並支援 PS 式圖片圖層拖曳移動與縮放。"""
    b64 = base64.b64encode(base_jpeg_bytes).decode("ascii")
    overlays_payload = []
    for ov in overlay_images or []:
        p = str(ov.get("path") or "")
        if not p or not is_artifact_valid(p):
            continue
        mtime = os.path.getmtime(p)
        durl = encode_overlay_layer_data_url(p, mtime=mtime)
        if not durl:
            continue
        overlays_payload.append({
            "id": str(ov.get("id") or ""),
            "name": str(ov.get("name") or os.path.basename(p)),
            "dataUrl": durl,
            "x": float(ov.get("x", 0.5)),
            "y": float(ov.get("y", 0.5)),
            "scale": float(ov.get("scale", 0.25)),
            "opacity": float(ov.get("opacity", 1.0)),
        })

    result = _program_monitor_component(
        data={
            "baseDataUrl": f"data:image/jpeg;base64,{b64}",
            "overlays": overlays_payload,
            "selectedId": selected_overlay_id,
        },
        key=key,
        width="stretch",
        height="content",
        on_action_change=lambda: None,
    )
    action = getattr(result, "action", None)
    if not isinstance(action, dict):
        return None
    nonce = action.get("nonce")
    last_key = f"_pm_last_nonce_{key}"
    if nonce and st.session_state.get(last_key) == nonce:
        return None
    if nonce:
        st.session_state[last_key] = nonce
    return action
