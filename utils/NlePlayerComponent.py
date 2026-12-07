"""
NlePlayerComponent.py - Step 4-1 左上 Program 監視器的剪輯預覽播放器。

功能：
- 靜止時顯示「當前片段的合成畫面」：譜面影片（入點那一幀）＋成績底圖＋文字圖層＋貼圖圖層，
  圖層座標與 Step 5/6 出片路徑同一套參數（position.video / position.text）。
- 監視器內播放鍵：只播當前片段（入點 → 出點）。
- 全序列播放（由頁面按鈕觸發，PR 式）：從當前片段一路播到序列尾，跨片段自動接播。
- 貼圖圖層可在畫面內拖曳／縮放（暫停時），動作以 action 回傳給頁面存檔。
- 全域鍵盤：空白＝播放/暫停、←/→＝上一個/下一個片段；焦點在輸入框或文字編輯區時不攔。

媒體供應：影片／底圖由 PreviewMedia 的本機 loopback media 服務提供（不在 static 內），文字圖層是
PIL 生成的透明 PNG，同樣經靜態目錄給同源 iframe 讀取（/app/static/nle/...）。
"""

import hashlib
import json
import os
import time
from functools import lru_cache
from io import BytesIO
from typing import Optional

import streamlit as st
import streamlit.components.v2 as st_v2
from PIL import Image

from utils.PageUtils import parse_oped_text_markers
from utils.PathUtils import is_artifact_valid
from utils.PreviewMedia import media_bytes_url, media_url, prune_cache
from utils.ProgramMonitorComponent import _get_base_render_config, compose_program_frame
from utils.SegmentUtils import board_has_transparency
from utils.TextRenderer import render_text_to_image, resolve_text_style_params
from utils.Variables import font_path as FONTS_DIR, image_root_path, bgclips_path

# 注意：utils.Variables.root_path 是 ./assets（素材根），不是專案根；
# 這裡要的是專案根的 cache/ 目錄（與 video cache 同一層），所以由本檔位置推算。
_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CACHE_DIR = os.path.join(_APP_ROOT, "cache", "nle_player")
_PRUNE_TS_KEY = "_nle_player_prune_ts"


def _cache_dir() -> str:
    os.makedirs(_CACHE_DIR, exist_ok=True)
    return _CACHE_DIR


def _hash_key(obj) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


@lru_cache(maxsize=512)
def _board_above_cached(path: str, mtime_ns: int) -> bool:
    """底圖是否有透明影片窗（要看像素，快取住免得每趟重開 50 多張 1080p PNG）。"""
    return bool(board_has_transparency(path))


def _text_layer_png(item: dict, section: str, style_cfg: Optional[dict]) -> bytes:
    """把評論文文字渲染成 1920x1080 透明 PNG（位置／字型與出片一致）。"""
    clean_txt = str(item.get("text") or "").strip()
    if section in ("intro", "ending") and clean_txt:
        clean_txt, _ = parse_oped_text_markers(clean_txt)
        clean_txt = clean_txt.strip()
    if not clean_txt:
        return b""
    if section in ("intro", "ending") and item.get("no_overlay"):
        return b""
    canvas = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    try:
        base_params, pos_ratio = _get_base_render_config(style_cfg, section)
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
    except Exception as exc:
        print(f"[NlePlayer] 文字圖層生成失敗：{exc}")
        return b""
    buf = BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _cached_media_file(tag: str, key_payload, builder, ext: str) -> str:
    """依內容 hash 快取生成檔（cache/nle_player/），再硬連結給靜態目錄；回傳 URL。"""
    path = os.path.join(_cache_dir(), f"{tag}_{_hash_key(key_payload)}{ext}")
    if not os.path.exists(path):
        data = builder()
        if not data:
            return ""
        try:
            with open(path, "wb") as f:
                f.write(data)
        except OSError:
            return ""
    return media_url(path)


def _text_layer_url(item: dict, section: str, style_cfg: Optional[dict]) -> str:
    key = {"kind": "text", "text": item.get("text") or "", "style": item.get("text_style") or {},
           "section": section, "no_overlay": bool(item.get("no_overlay"))}
    # style_cfg 影響字級／上限寬度等，整份納入 key（內容不大）
    key["cfg"] = style_cfg or {}
    return _cached_media_file("text", key, lambda: _text_layer_png(item, section, style_cfg), ".png")


def _bg_still_url(style_cfg: Optional[dict]) -> str:
    """全片背景影片的一幀（套出片 darkness），當作播放器最底層的背景圖。"""
    key = {"kind": "bgstill", "v": 2, "cfg": style_cfg or {}}

    def _build():
        from utils.ProgramMonitorComponent import bg_frame_rgba
        img = bg_frame_rgba(style_cfg)
        if img is None:
            return b""
        buf = BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=86, optimize=True)
        return buf.getvalue()

    return _cached_media_file("bgstill", key, _build, ".jpg")


def _still_url(item: dict, section: str, style_cfg: Optional[dict]) -> str:    # v3：片頭／片尾改成「主題背景圖＋文字底板」，舊快取（黑底／背景影片抽幀那幾版）作廢。
    # v4：底圖層改成模板專屬底圖（mmj 舞台圖），舊快取作廢。
    key = {"v": 4, "kind": "still", "text": item.get("text") or "", "style": item.get("text_style") or {},
           "section": section, "no_overlay": bool(item.get("no_overlay")), "bg_page": bool(item.get("bg_page")),
           "cfg": style_cfg or {}}
    def _build():
        jpeg, _, _ = compose_program_frame(item, section, style_cfg, item.get("text") or "", max_w=1280)
        return jpeg
    return _cached_media_file("still", key, _build, ".jpg")


def _video_rect(style_cfg: Optional[dict]) -> dict:
    pos_vid = (style_cfg or {}).get("position", {}).get("video") or {}
    overlay = pos_vid.get("overlay") or [0.02135, 0.03056]
    try:
        left = float(overlay[0])
        top = float(overlay[1])
    except (TypeError, ValueError, IndexError):
        left, top = 0.02135, 0.03056
    try:
        h = int(pos_vid.get("height") or 742)
    except (TypeError, ValueError):
        h = 742
    return {"l": left, "t": top, "h": h}


def _overlays_payload(item: dict) -> list:
    out = []
    for ov in item.get("overlay_images") or []:
        p = str(ov.get("path") or "")
        if not p or not is_artifact_valid(p):
            continue
        url = media_url(p)
        if not url:
            continue
        out.append({
            "id": str(ov.get("id") or ""),
            "src": url,
            "x": float(ov.get("x", 0.5)),
            "y": float(ov.get("y", 0.5)),
            "scale": float(ov.get("scale", 0.25)),
            "opacity": float(ov.get("opacity", 1.0)),
        })
    return out


def _clip_duration(item: dict) -> int:
    try:
        dur = int(item.get("duration") or 10)
    except (TypeError, ValueError):
        dur = 10
    return max(1, dur)


def _main_clip_payload(item: dict, idx: int, section: str, style_cfg: Optional[dict]) -> dict:
    clip = {
        "key": f"{section}:{idx}",
        "section": section,
        "idx": idx,
        "id": str(item.get("clip_id") or f"{section}_{idx}"),
        "label": str(item.get("song_name") or item.get("clip_id") or f"片段 {idx + 1}"),
        "kind": "video",
        "videoRect": _video_rect(style_cfg),
        "boardAbove": False,
        "board": "",
        "text": "",
        "overlays": [],
        "src": "",
        "still": "",
        "dur": _clip_duration(item),
        "in": 0.0,
        "out": 0.0,
    }
    dur = clip["dur"]
    try:
        start = max(0, int(item.get("start") or 0))
        end = int(item.get("end") or (start + dur))
    except (TypeError, ValueError):
        start, end = 0, dur
    end = max(start + 1, end)
    clip["in"] = float(start)
    clip["out"] = float(end)
    clip["dur"] = max(dur, end - start)

    if item.get("is_transition"):
        clip["kind"] = "transition"
        video_path = str(item.get("video") or "")
        if is_artifact_valid(video_path):
            clip["src"] = media_url(video_path)
        return clip

    video_path = str(item.get("video") or "")
    if is_artifact_valid(video_path):
        clip["src"] = media_url(video_path)

    board_path = str(item.get("main_image") or "")
    if is_artifact_valid(board_path):
        clip["board"] = media_url(board_path)
        try:
            clip["boardAbove"] = _board_above_cached(board_path, int(os.stat(board_path).st_mtime_ns))
        except Exception:
            clip["boardAbove"] = False

    clip["text"] = _text_layer_url(item, section, style_cfg)
    clip["overlays"] = _overlays_payload(item)
    # 全片背景影片的一幀：成績板透明處在出片時透出的就是它
    clip["bgStill"] = _bg_still_url(style_cfg)

    if not clip["src"]:
        # 沒影片：退回靜態合成圖（仍可看文字/底圖，只是不會動）
        clip["kind"] = "still"
        clip["still"] = _still_url(item, section, style_cfg)
        clip["in"] = 0.0
        clip["out"] = float(clip["dur"])
        clip["overlays"] = []
    return clip


def _oped_clip_payload(item: dict, idx: int, section: str, style_cfg: Optional[dict]) -> dict:
    """片頭／片尾片段：一個固定畫面播滿設定的秒數（不出現影片）。

    畫面內容＝主題背景圖（舞台／角色／填色）＋文字底板＋文字，由 compose_program_frame
    一次合成；播放器用 still 模式跑進度條，時間就等於該頁的 duration。
    """
    dur = _clip_duration(item)
    label = f"{'片头' if section == 'intro' else '片尾'} #{idx + 1}"
    return {
        "key": f"{section}:{idx}",
        "section": section,
        "idx": idx,
        "id": f"{section}_{idx}",
        "label": label,
        "kind": "still",
        "videoRect": {"l": 0.0, "t": 0.0, "h": 1080},
        "boardAbove": False,
        "board": "",
        "text": "",
        "overlays": _overlays_payload(item),
        "src": "",
        "still": _still_url(item, section, style_cfg),
        "dur": dur,
        "in": 0.0,
        "out": float(dur),
    }


def build_player_payload(
    video_config: dict,
    sel_section: str,
    sel_idx: int,
    style_cfg: Optional[dict] = None,
    autoplay: Optional[dict] = None,
) -> dict:
    """把 video_config 序列化成播放器 payload（含整條序列，供跨片段連續播放）。"""
    # 靜態目錄偶爾清一次舊掛檔（硬連結不佔空間，但檔名會累積）
    try:
        last = st.session_state.get(_PRUNE_TS_KEY, 0)
        if time.time() - last > 1800:
            prune_cache()
            st.session_state[_PRUNE_TS_KEY] = time.time()
    except Exception:
        pass

    clips = []
    current = 0
    for sec in ("intro", "main", "ending"):
        for i, item in enumerate(video_config.get(sec) or []):
            if sec == "main":
                clips.append(_main_clip_payload(item, i, sec, style_cfg))
            else:
                clips.append(_oped_clip_payload(item, i, sec, style_cfg))
            if sec == sel_section and i == sel_idx:
                current = len(clips) - 1

    return {
        "clips": clips,
        "current": current,
        "selSection": sel_section,
        "selIdx": int(sel_idx),
        "autoplay": autoplay or None,
    }


_PLAYER_HTML = """
<div class="pl-shell">
  <div class="pl-stage" id="pl-stage">
    <img class="pl-bg" id="pl-bg" alt="" />
    <video class="pl-video" id="pl-video" playsinline preload="auto"></video>
    <img class="pl-board" id="pl-board" alt="" />
    <img class="pl-text" id="pl-text" alt="" />
    <img class="pl-still" id="pl-still" alt="" />
    <div class="pl-layers" id="pl-layers"></div>
    <button class="pl-play" id="pl-play" type="button" title="只播本段（入点→出点）">▶</button>
    <div class="pl-hud"><span id="pl-time">00:00 / 00:00</span><span id="pl-mode"></span></div>
    <div class="pl-badge" id="pl-badge"></div>
    <div class="pl-tip" id="pl-tip" hidden></div>
  </div>
  <div class="pl-transport">
    <button class="pl-tb" id="pl-prev" type="button" title="上一个片段（←）">⏮</button>
    <button class="pl-tb pl-tb-main" id="pl-playall" type="button" title="播放／暂停整条序列（PR 式；監視器上的 ▶ 才是只播本段）">▶</button>
    <button class="pl-tb" id="pl-next" type="button" title="下一个片段（→）">⏭</button>
    <span class="pl-clock" id="pl-clock">00:00 / 00:00</span>
    <span class="pl-spacer"></span>
    <span class="pl-trim" id="pl-trim"></span>
    <button class="pl-tb" id="pl-mark-in" type="button" title="把当前帧设为入点（快捷键 I）">设入点</button>
    <button class="pl-tb" id="pl-mark-out" type="button" title="把当前帧设为出点（快捷键 O）">设出点</button>
  </div>
  <div class="pl-scrub" id="pl-scrub" title="点击或拖动跳转（只作用在当前这段视频，不改入出点）">
    <div class="pl-scrub-track" id="pl-scrub-track">
      <div class="pl-scrub-trim" id="pl-scrub-trim"></div>
      <div class="pl-mark pl-mark-in" id="pl-mark-in-line" title="入点"><span>入</span></div>
      <div class="pl-mark pl-mark-out" id="pl-mark-out-line" title="出点"><span>出</span></div>
      <div class="pl-playhead" id="pl-playhead"></div>
    </div>
  </div>
</div>
"""

_PLAYER_CSS = """
* { box-sizing: border-box; }
.pl-shell {
  width: 100%;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 4px;
  display: flex;
  flex-direction: column;
  align-items: stretch;
}
.pl-stage {
  position: relative;
  width: 100%;
  max-width: min(100%, 840px, calc(48vh * 16 / 9));
  aspect-ratio: 16 / 9;
  background: #0d1117;
  border-radius: 4px;
  overflow: hidden;
  user-select: none;
  margin: 0 auto;
}
.pl-bg, .pl-video, .pl-board, .pl-text, .pl-still {
  position: absolute;
  display: none;
  pointer-events: none;
}
.pl-bg { left: 0; top: 0; width: 100%; height: 100%; object-fit: cover; z-index: 5; }
.pl-video { object-fit: contain; }
.pl-board, .pl-text, .pl-still { left: 0; top: 0; width: 100%; height: 100%; object-fit: fill; }
.pl-layers { position: absolute; inset: 0; pointer-events: none; z-index: 60; }
.pl-ov {
  position: absolute;
  transform: translate(-50%, -50%);
  cursor: move;
  pointer-events: auto;
  border: 1px dashed transparent;
}
.pl-ov:hover, .pl-ov.selected { border-color: #38bdf8; box-shadow: 0 0 0 1px rgba(15, 23, 42, .7); }
.pl-ov img { width: 100%; height: auto; display: block; pointer-events: none; }
.pl-resize {
  position: absolute; right: -6px; bottom: -6px; width: 12px; height: 12px;
  background: #38bdf8; border: 1.5px solid #0f172a; border-radius: 2px;
  cursor: nwse-resize; display: none;
}
.pl-ov:hover .pl-resize, .pl-ov.selected .pl-resize { display: block; }
.pl-play {
  position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
  z-index: 80; width: 54px; height: 54px; border-radius: 50%;
  border: none; background: rgba(15, 23, 42, .62); color: #fff;
  font-size: 20px; line-height: 1; cursor: pointer;
}
.pl-play:hover { background: rgba(217, 79, 116, .92); }
.pl-hud {
  position: absolute; left: 8px; bottom: 8px; z-index: 85;
  display: flex; gap: 10px; align-items: center;
  background: rgba(15, 23, 42, .82); color: #e2e8f0;
  border-radius: 4px; padding: 2px 8px;
  font-family: Consolas, monospace; font-size: 11px; pointer-events: none;
}
.pl-hud #pl-mode { color: #38bdf8; }
.pl-badge {
  position: absolute; right: 8px; top: 8px; z-index: 85;
  background: rgba(15, 23, 42, .82); color: #f1f5f9;
  border-radius: 4px; padding: 2px 8px; font-size: 11px; pointer-events: none;
}
.pl-tip {
  position: absolute; left: 50%; bottom: 34px; transform: translateX(-50%);
  z-index: 90; background: rgba(190, 18, 60, .92); color: #fff;
  border-radius: 4px; padding: 3px 10px; font-size: 11px;
}
/* ---- 走帶 / 時間軸（與監視器同一個元件，PR 式） ---- */
.pl-transport {
  display: flex; align-items: center; gap: .35rem;
  margin-top: 4px; padding: 0 2px;
}
.pl-tb {
  border: 1px solid #cbd5e1; background: #ffffff; color: #334155;
  border-radius: 4px; height: 24px; min-width: 26px; padding: 0 7px;
  font-size: 12px; line-height: 1; cursor: pointer;
}
.pl-tb:hover { border-color: #38bdf8; color: #0f172a; background: #f1f5f9; }
.pl-tb-main { min-width: 34px; font-size: 13px; }
.pl-clock { font-family: Consolas, monospace; font-size: 11px; color: #475569; margin-left: 4px; }
.pl-spacer { flex: 1 1 auto; }
.pl-trim { font-family: Consolas, monospace; font-size: 11px; color: #64748b; }
.pl-scrub { padding: 6px 8px 16px; cursor: pointer; }
.pl-scrub-track {
  position: relative; height: 16px; background: #e2e8f0;
  border-radius: 3px; overflow: visible;
}
.pl-scrub-trim {
  position: absolute; top: 0; bottom: 0; background: rgba(217, 79, 116, .28);
  pointer-events: none; border-radius: 2px;
}
.pl-mark {
  position: absolute; top: -4px; bottom: -4px; width: 2px;
  pointer-events: none;
}
.pl-mark span {
  position: absolute; bottom: -14px; left: 50%; transform: translateX(-50%);
  font-size: 9px; line-height: 1; padding: 1px 3px; border-radius: 2px;
  color: #fff; white-space: nowrap;
}
.pl-mark-in { background: #16a34a; }
.pl-mark-in span { background: #16a34a; }
.pl-mark-out { background: #d97706; }
.pl-mark-out span { background: #d97706; }
.pl-playhead {
  position: absolute; top: -2px; bottom: -2px; width: 2px;
  background: #d94f74; pointer-events: none;
}
"""

_PLAYER_JS = r"""
export default function(component) {
  const { data, setTriggerValue, parentElement } = component;
  if (!data || !Array.isArray(data.clips) || !data.clips.length) return;

  const stage = parentElement.querySelector('#pl-stage');
  const video = parentElement.querySelector('#pl-video');
  const board = parentElement.querySelector('#pl-board');
  const textImg = parentElement.querySelector('#pl-text');
  const still = parentElement.querySelector('#pl-still');
  const bgImg = parentElement.querySelector('#pl-bg');
  const layersEl = parentElement.querySelector('#pl-layers');
  const playBtn = parentElement.querySelector('#pl-play');
  const hudTime = parentElement.querySelector('#pl-time');
  const hudMode = parentElement.querySelector('#pl-mode');
  const badge = parentElement.querySelector('#pl-badge');
  const tip = parentElement.querySelector('#pl-tip');
  const btnPrev = parentElement.querySelector('#pl-prev');
  const btnNext = parentElement.querySelector('#pl-next');
  const btnPlayAll = parentElement.querySelector('#pl-playall');
  const btnIn = parentElement.querySelector('#pl-mark-in');
  const btnOut = parentElement.querySelector('#pl-mark-out');
  const clock = parentElement.querySelector('#pl-clock');
  const trimLabel = parentElement.querySelector('#pl-trim');
  const scrub = parentElement.querySelector('#pl-scrub');
  const scrubTrack = parentElement.querySelector('#pl-scrub-track');
  const scrubTrim = parentElement.querySelector('#pl-scrub-trim');
  const markInLine = parentElement.querySelector('#pl-mark-in-line');
  const markOutLine = parentElement.querySelector('#pl-mark-out-line');
  const playhead = parentElement.querySelector('#pl-playhead');
  if (!stage || !video) return;

  const doc = parentElement.ownerDocument;
  const win = doc.defaultView;
  const S = win.__nlePlayer || (win.__nlePlayer = {
    cur: -1, playing: false, mode: 'clip', timer: null, raf: null,
    keyBound: false, keyDispatch: null, lastCmdNonce: null, playingKey: '',
    scrubDrag: false, stillStart: 0,
  });

  const clips = data.clips;
  const pyCurrent = Math.max(0, Math.min(Number(data.current) || 0, clips.length - 1));
  let cur = Math.max(0, Math.min(Number(data.current) || 0, clips.length - 1));
  const clipAt = (i) => clips[i] || null;

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const fmt = (s) => {
    s = Math.max(0, Math.floor(Number(s) || 0));
    return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
  };
  const emit = (payload) => {
    setTriggerValue('action', Object.assign({}, payload, {
      nonce: Date.now() + '_' + Math.random().toString(36).slice(2, 7),
    }));
  };
  const show = (el, on) => { if (el) el.style.display = on ? 'block' : 'none'; };
  const setTip = (msg) => {
    if (!tip) return;
    tip.textContent = msg || '';
    tip.hidden = !msg;
    if (S.tipTimer) clearTimeout(S.tipTimer);
    if (msg) S.tipTimer = setTimeout(() => { tip.hidden = true; }, 4000);
  };

  function currentClip() { return clipAt(S.cur); }
  function clipSrc(clip) { return (clip && clip.src) || ''; }
  function isVideoClip(clip) { return !!clip && (clip.kind === 'video' || clip.kind === 'transition'); }
  function playDur(clip) {
    if (!clip) return 0.2;
    if (clip.kind === 'still') return Math.max(0.4, Number(clip.dur || 10));
    return Math.max(0.4, Number(clip.out || 10) - Number(clip.in || 0));
  }
  // 播放條長度＝這條影片的實際長度（靜態頁用它的時長）
  function clipLength() {
    const clip = currentClip();
    if (!clip) return 1;
    if (clip.kind === 'still') return Math.max(0.4, Number(clip.dur || 10));
    const d = Number(video.duration || 0);
    if (isFinite(d) && d > 0.05) return d;
    return Math.max(Number(clip.out || 10) + 1, Number(clip.dur || 10), 10);
  }
  function clipTime() {
    const clip = currentClip();
    if (!clip) return 0;
    if (isVideoClip(clip)) return Number(video.currentTime || 0);
    return Number(clip.in || 0);
  }
  const pct = (v, len) => (clamp(Number(v) / Math.max(0.001, len), 0, 1) * 100).toFixed(3) + '%';

  function updateScrub() {
    const clip = currentClip();
    if (!clip) return;
    const len = clipLength();
    const t = clipTime();
    const inS = Number(clip.in || 0);
    const outS = Number(clip.out || (inS + playDur(clip)));
    if (playhead) playhead.style.left = pct(t, len);
    if (markInLine) markInLine.style.left = pct(inS, len);
    if (markOutLine) markOutLine.style.left = pct(outS, len);
    if (scrubTrim) {
      scrubTrim.style.left = pct(inS, len);
      scrubTrim.style.width = ('calc(' + pct(outS, len) + ' - ' + pct(inS, len) + ')');
    }
    if (clock) clock.textContent = fmt(t) + ' / ' + fmt(len);
    if (trimLabel) trimLabel.textContent = '入 ' + fmt(inS) + ' · 出 ' + fmt(outS) + ' · 本段 ' + Math.max(0, Math.round(outS - inS)) + 's';
  }

  function setHud(clip, tNow) {
    const inS = Number(clip.in || 0);
    const outS = Number(clip.out || clip.dur || 0);
    hudTime.textContent = fmt(Math.max(0, (tNow || 0) - inS)) + ' / ' + fmt(Math.max(0, outS - inS));
    hudMode.textContent = S.mode === 'sequence' ? '全序列' : '本段';
    badge.textContent = clip.label + ' · ' + (S.cur + 1) + '/' + clips.length;
  }

  function applyLayout(clip) {
    const isTransition = clip.kind === 'transition';
    const isOped = clip.section === 'intro' || clip.section === 'ending';
    const v = clip.videoRect || { l: 0, t: 0, h: 742 };
    if (isTransition || isOped) {
      // 過場與片頭／片尾都是整屏背景影片：cover 鋪滿，避免拉伸變形。
      video.style.left = '0%'; video.style.top = '0%';
      video.style.width = '100%'; video.style.height = '100%';
      video.style.objectFit = isOped ? 'cover' : 'contain';
    } else {
      video.style.left = (v.l * 100).toFixed(4) + '%';
      video.style.top = (v.t * 100).toFixed(4) + '%';
      video.style.height = ((Number(v.h) || 742) / 1080 * 100).toFixed(4) + '%';
      video.style.width = 'auto';
      video.style.objectFit = 'fill';
    }
    board.style.zIndex = clip.boardAbove ? '40' : '20';
    video.style.zIndex = '30';
    textImg.style.zIndex = '50';
  }

  function renderLayers(clip) {
    // 最底層：全片背景影片的一幀（成績板透明處在出片時透出的就是它）
    const hasBg = !!clip.bgStill;
    show(bgImg, hasBg);
    if (hasBg) bgImg.src = clip.bgStill;
    const hasBoard = !!clip.board;
    show(board, hasBoard);
    if (hasBoard) board.src = clip.board;
    const hasText = !!clip.text;
    show(textImg, hasText);
    if (hasText) textImg.src = clip.text;
    const isStill = clip.kind === 'still';
    show(still, isStill && !!clip.still);
    if (isStill && clip.still) still.src = clip.still;
    show(video, isVideoClip(clip));
    layersEl.innerHTML = '';
    (clip.overlays || []).forEach((ov) => {
      const box = doc.createElement('div');
      box.className = 'pl-ov';
      box.dataset.id = ov.id || '';
      box.style.left = (Number(ov.x) * 100).toFixed(3) + '%';
      box.style.top = (Number(ov.y) * 100).toFixed(3) + '%';
      box.style.width = (Number(ov.scale) * 100).toFixed(3) + '%';
      box.style.opacity = String(Math.max(0, Math.min(1, Number(ov.opacity) || 1)));
      const im = doc.createElement('img');
      im.src = ov.src;
      im.alt = '';
      box.appendChild(im);
      const handle = doc.createElement('div');
      handle.className = 'pl-resize';
      box.appendChild(handle);
      layersEl.appendChild(box);
      bindOverlayDrag(box, handle, ov);
    });
  }

  function bindOverlayDrag(box, handle, ov) {
    box.addEventListener('pointerdown', (e) => {
      if (S.playing) return;
      if (e.target === handle) return;
      e.preventDefault();
      try { box.setPointerCapture(e.pointerId); } catch (err) {}
      const rect = stage.getBoundingClientRect();
      const sx = e.clientX, sy = e.clientY;
      let ox = Number(ov.x), oy = Number(ov.y), moved = false;
      box.onpointermove = (mv) => {
        const dx = mv.clientX - sx, dy = mv.clientY - sy;
        if (Math.abs(dx) > 2 || Math.abs(dy) > 2) moved = true;
        ov.x = clamp(ox + dx / Math.max(1, rect.width), 0.02, 0.98);
        ov.y = clamp(oy + dy / Math.max(1, rect.height), 0.02, 0.98);
        box.style.left = (ov.x * 100).toFixed(3) + '%';
        box.style.top = (ov.y * 100).toFixed(3) + '%';
      };
      const done = () => {
        box.onpointermove = null;
        if (moved) {
          emit({ type: 'update_overlay', id: ov.id, x: +ov.x.toFixed(4), y: +ov.y.toFixed(4), scale: +Number(ov.scale).toFixed(4) });
        } else {
          emit({ type: 'select_overlay', id: ov.id });
        }
      };
      box.onpointerup = done;
      box.onpointercancel = done;
    });
    handle.addEventListener('pointerdown', (e) => {
      if (S.playing) return;
      e.preventDefault();
      e.stopPropagation();
      try { handle.setPointerCapture(e.pointerId); } catch (err) {}
      const rect = stage.getBoundingClientRect();
      const sx = e.clientX;
      const s0 = Number(ov.scale);
      let resized = false;
      handle.onpointermove = (mv) => {
        const dx = mv.clientX - sx;
        if (Math.abs(dx) > 2) resized = true;
        ov.scale = clamp(s0 + (dx * 2) / Math.max(1, rect.width), 0.05, 0.95);
        box.style.width = (ov.scale * 100).toFixed(3) + '%';
      };
      const done = () => {
        handle.onpointermove = null;
        if (resized) {
          emit({ type: 'update_overlay', id: ov.id, x: +Number(ov.x).toFixed(4), y: +Number(ov.y).toFixed(4), scale: +ov.scale.toFixed(4) });
        }
      };
      handle.onpointerup = done;
      handle.onpointercancel = done;
    });
  }

  function stopPlayback(seekToIn) {
    S.playing = false;
    S.escapeOut = false;
    if (S.raf) { cancelAnimationFrame(S.raf); S.raf = null; }
    if (S.timer) { clearTimeout(S.timer); S.timer = null; }
    try { video.pause(); } catch (e) {}
    const clip = currentClip();
    if (clip && seekToIn) {
      const inS = Number(clip.in || 0);
      if (isVideoClip(clip)) {
        try { video.currentTime = inS; } catch (e) {}
      }
      setHud(clip, inS);
    }
    if (playBtn) playBtn.style.display = '';
    if (btnPlayAll) btnPlayAll.textContent = '▶';
    updateScrub();
    pushPlayhead(true);
  }

  function applyClip(i, opts) {
    const clip = clipAt(i);
    if (!clip) return;
    opts = opts || {};
    cur = i;
    S.cur = i;
    S.escapeOut = false;
    applyLayout(clip);
    renderLayers(clip);
    setHud(clip, Number(clip.in || 0));
    const wantSrc = clipSrc(clip);
    const srcChanged = video.getAttribute('src') !== wantSrc;
    if (isVideoClip(clip)) {
      if (srcChanged) {
        video.setAttribute('src', wantSrc);
        video.load();
      }
      const target = (opts.seekTo !== undefined && opts.seekTo !== null) ? Number(opts.seekTo) : Number(clip.in || 0);
      const seekNow = () => {
        try { video.currentTime = clamp(target, 0, Math.max(0, (video.duration || target + 1) - 0.05)); } catch (e) {}
        setHud(clip, target);
        updateScrub();
        pushPlayhead(true);
      };
      if (video.readyState >= 1) seekNow();
      else video.addEventListener('loadedmetadata', seekNow, { once: true });
    } else {
      try { video.pause(); } catch (e) {}
      setHud(clip, Number(clip.in || 0));
    }
    updateScrub();
    pushPlayhead(true);
    if (opts.play) startPlayback();
    else stopPlayback(false);
  }

  function resumeTime(clip) {
    if (!isVideoClip(clip)) return Number(clip.in || 0);
    const dur = Number(video.duration || 0);
    const raw = Number(video.currentTime || 0);
    const t = dur > 0 ? clamp(raw, 0, Math.max(0, dur - 0.05)) : raw;
    const inS = Number(clip.in || 0);
    // 入點之前 → 跳到入點；出點之外不貼齊，照目前位置播到影片本身結束
    if (t < inS) return inS;
    return t;
  }

  // 通知下方多軌時間軸播放頭位置（同一個 window，component 之間用自訂事件同步）
  let lastPlayheadPush = 0;
  function pushPlayhead(force) {
    const now = performance.now();
    if (!force && now - lastPlayheadPush < 90) return;
    lastPlayheadPush = now;
    const clip = currentClip();
    if (!clip) return;
    let t = Number(clip.in || 0);
    if (isVideoClip(clip) && video.readyState >= 1) t = Number(video.currentTime || 0);
    else if (!isVideoClip(clip) && S.playing) t = Number(clip.in || 0) + (performance.now() - S.stillStart) / 1000;
    try {
      win.dispatchEvent(new CustomEvent('chugen-nle-playhead', {
        detail: { section: clip.section || 'main', idx: Number(clip.idx ?? 0), t: t },
      }));
    } catch (e) {}
  }

  function tick() {
    if (!S.playing) return;
    const clip = currentClip();
    if (!clip) { stopPlayback(false); return; }
    const inS = Number(clip.in || 0);
    const outS = Number(clip.out || (inS + playDur(clip)));
    if (!isVideoClip(clip)) {
      const el = (performance.now() - S.stillStart) / 1000;
      setHud(clip, inS + el);
      updateScrub();
      if (el >= playDur(clip)) { advance(); return; }
    } else {
      const t = Number(video.currentTime || 0);
      const dur = Number(video.duration || 0);
      const hardEnd = dur > 0 ? dur - 0.05 : outS;
      // 正常情況播到出點停；若是在出點之外起播（escapeOut），一路播到影片本身結束。
      // video.ended 也要算結束：片頭背景影片比設定時長短時，不能卡在最後一幀不動。
      const limit = S.escapeOut ? hardEnd : (outS - 0.05);
      if (t >= limit || video.ended) { advance(); return; }
      setHud(clip, Math.max(inS, t));
      updateScrub();
      pushPlayhead(false);
    }
    S.raf = requestAnimationFrame(tick);
  }

  function advance() {
    const clip = currentClip();
    if (!clip) { stopPlayback(false); return; }
    if (S.mode === 'sequence' && S.cur < clips.length - 1) {
      const nextIdx = S.cur + 1;
      S.escapeOut = false;
      applyClip(nextIdx, { play: true });
      // 通知 Python：右側檢視器跟著正在播的片段走（標題/標題列不再跟畫面不一致）
      const nc = clipAt(nextIdx);
      if (nc) emit({ type: 'sync_clip', section: nc.section || 'main', idx: Number(nc.idx ?? 0) });
      return;
    }
    stopPlayback(true);
  }

  function startPlayback() {
    const clip = currentClip();
    if (!clip) return;
    if (S.raf) { cancelAnimationFrame(S.raf); S.raf = null; }
    if (S.timer) { clearTimeout(S.timer); S.timer = null; }
    S.playing = true;
    if (playBtn) playBtn.style.display = 'none';
    if (btnPlayAll) btnPlayAll.textContent = '⏸';
    const startAt = resumeTime(clip);
    if (!isVideoClip(clip)) {
      S.stillStart = performance.now() - Math.max(0, (startAt - Number(clip.in || 0)) * 1000);
      S.raf = requestAnimationFrame(tick);
      return;
    }
    const kick = () => {
      try { video.currentTime = startAt; } catch (e) {}
      const p = video.play();
      if (p && p.catch) {
        p.catch(() => {
          video.muted = true;
          video.play().then(() => setTip('浏览器阻止了自动播放，已静音播放')).catch(() => {
            S.playing = false;
            if (playBtn) playBtn.style.display = '';
            setTip('此片段无法播放（文件缺失或被占用）');
          });
        });
      }
      S.raf = requestAnimationFrame(tick);
    };
    if (video.readyState >= 2) kick();
    else video.addEventListener('canplay', kick, { once: true });
  }

  function beginPlayback(mode) {
    const clip = currentClip();
    if (!clip) return;
    if (isVideoClip(clip)) {
      const t = Number(video.currentTime || 0);
      const inS = Number(clip.in || 0);
      const outS = Number(clip.out || (inS + playDur(clip)));
      if (t < inS - 0.05) {
        // 入點之前 → 跳到入點再播
        S.escapeOut = false;
        seekLocal(inS);
      } else if (t >= outS - 0.05) {
        // 出點之後 → 不貼齊，直接播到影片本身結束（使用者要求）
        S.escapeOut = true;
        setTip('播放头在出点之外：将播到视频结尾');
      } else {
        S.escapeOut = false;
      }
    } else {
      S.escapeOut = false;
    }
    S.mode = mode || 'clip';
    startPlayback();
  }

  function togglePlayback(mode) {
    if (S.playing) { stopPlayback(true); return; }
    beginPlayback(mode || 'clip');
  }

  // ---- 播放條：只作用在「當前這段影片」上，點擊/拖曳＝跳轉，不改入出點 ----
  function seekLocal(t) {
    const clip = currentClip();
    if (!clip) return;
    const len = clipLength();
    t = clamp(Number(t), 0, Math.max(0, len - 0.05));
    if (isVideoClip(clip)) {
      try { video.currentTime = t; } catch (e) {}
    }
    setHud(clip, t);
    updateScrub();
  }
  if (scrub && scrubTrack) {
    const ratio = (e) => {
      const r = scrubTrack.getBoundingClientRect();
      return clamp((e.clientX - r.left) / Math.max(1, r.width), 0, 0.9999);
    };
    scrub.addEventListener('pointerdown', (e) => {
      e.preventDefault();
      S.scrubDrag = true;
      try { scrub.setPointerCapture(e.pointerId); } catch (err) {}
      if (S.playing) stopPlayback(false);
      seekLocal(ratio(e) * clipLength());
    });
    scrub.addEventListener('pointermove', (e) => {
      if (!S.scrubDrag) return;
      seekLocal(ratio(e) * clipLength());
    });
    const end = () => { S.scrubDrag = false; };
    scrub.addEventListener('pointerup', end);
    scrub.addEventListener('pointercancel', end);
  }

  // ---- 走帶按鈕 ----
  const setMark = (which) => {
    const clip = currentClip();
    if (!clip) return;
    const t = clipTime();
    // 先在本地更新標記，回寫 Python 前就能看到效果
    if (which === 'in') {
      if (t < Number(clip.out || 1e9) - 0.2) clip.in = t;
    } else {
      if (t > Number(clip.in || 0) + 0.2) clip.out = t;
    }
    setHud(clip, t);
    updateScrub();
    emit({ type: 'set_trim', which: which, time: +Number(t).toFixed(3) });
    setTip((which === 'in' ? '入点已设为 ' : '出点已设为 ') + fmt(t));
  };

  // 用 onclick 指派而不是 addEventListener：元件 JS 每次 Streamlit 重跑都會再執行一次
  if (playBtn) { playBtn.textContent = '▶'; playBtn.onclick = (e) => { e.stopPropagation(); togglePlayback('clip'); }; }
  if (btnPlayAll) btnPlayAll.onclick = (e) => { e.stopPropagation(); togglePlayback('sequence'); };
  if (btnPrev) btnPrev.onclick = (e) => { e.stopPropagation(); stopPlayback(true); emit({ type: 'select_step', delta: -1 }); };
  if (btnNext) btnNext.onclick = (e) => { e.stopPropagation(); stopPlayback(true); emit({ type: 'select_step', delta: 1 }); };
  if (btnIn) btnIn.onclick = (e) => { e.stopPropagation(); setMark('in'); };
  if (btnOut) btnOut.onclick = (e) => { e.stopPropagation(); setMark('out'); };
  // 點監視器畫面＝播放／暫停「這一段」；貼圖圖層的點擊不算
  stage.onclick = (e) => {
    const t = e.target;
    if (t && t.closest && t.closest('.pl-ov')) return;
    if (S.playing) stopPlayback(true);
    else togglePlayback('clip');
  };

  function bindKeys() {
    // 這支 handler 每次重跑都重新指派：keydown 監聽只掛一次，但呼叫到的必須是「當輪」的
    // setTriggerValue／DOM 參照。早先只有第一次掛的那份閉包，Streamlit 重跑後
    // setTriggerValue 已失效，方向鍵看起來完全沒反應（空白鍵只動本機播放所以看起來正常）。
    S.keyDispatch = (e) => {
      // 元件渲染在 shadow DOM，事件冒泡到 document 時 target 會被 retarget 成宿主元素，
      // 所以要用 composedPath() 才能看到真正的焦點元素（輸入框/富文本編輯區）。
      const path = (e.composedPath && e.composedPath()) || [];
      const isTyping = path.some((n) => {
        if (!n || typeof n !== 'object') return false;
        const tag = String(n.tagName || '').toUpperCase();
        return n.isContentEditable || tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
      });
      if (isTyping) return;
      // 空白鍵＝照最下面那條多軌時間軸連續播放（PR 式）；監視器上的 ▶ 才是只播本段
      if (e.code === 'Space' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); togglePlayback(S.playing ? S.mode : 'sequence'); }
      else if (e.code === 'ArrowRight') { e.preventDefault(); e.stopPropagation(); stopPlayback(true); emit({ type: 'select_step', delta: 1 }); }
      else if (e.code === 'ArrowLeft') { e.preventDefault(); e.stopPropagation(); stopPlayback(true); emit({ type: 'select_step', delta: -1 }); }
      else if (e.code === 'KeyI') { e.preventDefault(); e.stopPropagation(); setMark('in'); }
      else if (e.code === 'KeyO') { e.preventDefault(); e.stopPropagation(); setMark('out'); }
    };
    if (S.keyBound) return;
    S.keyBound = true;
    let parentDoc = null;
    try { if (win.parent && win.parent !== win) parentDoc = win.parent.document; } catch (e) { parentDoc = null; }
    const relay = (e) => { if (S.keyDispatch) S.keyDispatch(e); };
    doc.addEventListener('keydown', relay, true);
    if (parentDoc && parentDoc !== doc) parentDoc.addEventListener('keydown', relay, true);
  }
  bindKeys();

  function refreshClipData() {
    const clip = currentClip();
    if (!clip) return;
    applyLayout(clip);
    renderLayers(clip);
    setHud(clip, clipTime());
    updateScrub();
    pushPlayhead(true);
    // 跨片段同步會讓 Streamlit 重跑一次（右側檢視器跟上）；重跑後影片可能被重置，
    // 這裡自動續播，避免全序列連播在每段交界停住。
    if (S.playing) {
      if (video.paused) { startPlayback(); return; }
      if (!S.raf) S.raf = requestAnimationFrame(tick);
    }
  }

  // 影片載入後才知道實際長度，用來校正播放條
  video.addEventListener('loadedmetadata', () => { if (currentClip()) updateScrub(); });
  video.addEventListener('durationchange', () => { if (currentClip()) updateScrub(); });

  // 每趟 Streamlit 重跑都會執行到這裡
  const auto = data.autoplay || null;
  if (auto && auto.nonce && auto.nonce !== S.lastCmdNonce) {
    S.lastCmdNonce = auto.nonce;
    S.mode = auto.mode === 'sequence' ? 'sequence' : 'clip';
    setTimeout(() => startPlayback(), 30);
  } else if (S.cur !== cur) {
    // Python 換了選中的片段：重新載入並停在入點
    S.mode = 'clip';
    S.playing = false;
    applyClip(cur, { play: false });
  } else {
    // 同一片段：資料（入出點/評論/貼圖）更新時只重畫，不動播放頭
    refreshClipData();
  }
}
"""

_nle_player_component = st_v2.component(
    "chugen_nle_player",
    html=_PLAYER_HTML,
    css=_PLAYER_CSS,
    js=_PLAYER_JS,
    isolate_styles=True,
)


def render_nle_player(payload: dict, key: str = "chugen_nle_player") -> Optional[dict]:
    """掛載播放器元件並回傳一次性的 action（select_step / update_overlay / select_overlay）。"""
    result = _nle_player_component(
        data=payload,
        key=key,
        width="stretch",
        height="content",
        on_action_change=lambda: None,
    )
    action = getattr(result, "action", None)
    if not isinstance(action, dict):
        return None
    nonce = action.get("nonce")
    last_key = f"_nle_player_nonce_{key}"
    if nonce and st.session_state.get(last_key) == nonce:
        return None
    if nonce:
        st.session_state[last_key] = nonce
    return action
