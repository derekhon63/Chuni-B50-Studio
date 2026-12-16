"""NLE 播放器 payload 的純資料建構（零 UI 框架、零 URL 生成）。

由舊 `_tmp/legacy_src/NlePlayerComponent.py` 的純資料段搬入（`_clip_duration`、
`_overlays_payload`、`_main_clip_payload`、`_oped_clip_payload`、
`build_player_payload`、`_video_rect`、`_still_url`、`_bg_still_url`、
`_text_layer_url`、`_text_layer_png`、`_cached_media_file`、`_hash_key`）。
payload 的 key 名與結構逐字照舊（前端 JS 直接吃 `data.clips` / `data.current`），
與舊版只有三點差別，全部是切分邊界要求：

1. 不 import streamlit / utils：`_get_base_render_config` 改走
   `core.preview.base_render_config`；底圖／靜態合成／透明板判定走
   `core.preview` 的 `bg_frame_rgba` / `compose_program_frame` /
   `board_has_transparency`；文字渲染走 `core.text_render`；片頭片尾標記走
   `core.page_utils`。
2. 不自己產生媒體 URL：舊版 payload 裡直接塞 `utils.PreviewMedia.media_url(path)`
   的結果，這裡改成呼叫端注入 `media_url(abs_path) -> str`。core 只交「解析後的
   絕對檔案路徑」，URL 形狀（http://…/media?t=&p= 或測試用的假 URL）由 app_ui 決定。
3. 生成物落盤改用 `core.media.store_bytes`（內容定址、同內容只寫一次），舊
   `media_bytes_url(data, ext, tag)` 不再需要；快取目錄由 `cache_dir` 參數注入
   （預設 `core.media.media_cache_dir()`），沒有模組級可變狀態。

路徑分流：存檔內路徑（`videos/downloads/...`、`b30_datas/...`）走
`core.paths.resolve_data_path`；`assets/...`（字體、底圖、BgClips）走
`core.paths.resolve_app_path`。舊版靠「啟動時 chdir 到資料根」，這裡改成顯式解析。
"""
from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from io import BytesIO
from typing import Callable, Optional

from PIL import Image

from core import media
from core.page_utils import parse_oped_text_markers
from core.paths import is_artifact_valid, resolve_app_path, resolve_data_path
from core.preview import (
    base_render_config,
    bg_frame_rgba,
    board_has_transparency,
    compose_program_frame,
)
from core.text_render import render_text_to_image, resolve_text_style_params
from core.variables import font_path as FONTS_DIR

# 注入的媒體 URL 產生器：吃絕對檔案路徑，回可直接餵給 <video>/<img> 的 URL。
MediaUrl = Callable[[str], str]

_SECTIONS = ("intro", "main", "ending")


# ---------------------------------------------------------------- 小工具


def _hash_key(obj) -> str:
    """輸入鍵的短 hash（沿用舊版：json 排序序列化 + sha1 前 16 位），快取檔名用。"""
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _cache_dir(cache_dir: Optional[str] = None) -> str:
    """生成物快取目錄：顯式注入優先（測試／多存檔隔離），否則 core.media 的預設。

    刻意不做成模組級常數：同一進程可能同時服務多份存檔與測試，目錄只能由呼叫端決定。
    """
    target = cache_dir or media.media_cache_dir()
    os.makedirs(target, exist_ok=True)
    return os.path.abspath(target)


def _url(media_url: Optional[MediaUrl], path: str) -> str:
    """把解析後的絕對路徑交給注入的 media_url；供應端失敗就當作沒有這個媒體。

    舊版 `media_url` 自己吞掉「檔案不存在／埠綁不到」並回空字串；這裡保留同一語義
    （播放器退回沒有影片，不炸整頁），也避免注入物件回 None 讓 payload 帶出 null。
    """
    if not path or not callable(media_url):
        return ""
    try:
        return str(media_url(path) or "")
    except Exception:  # noqa: BLE001 - 媒體供應是輔助功能，不該讓 payload 失敗
        return ""


def _write_bytes_into(directory: str, data: bytes, ext: str, tag: str) -> str:
    """把生成物寫進指定目錄，回絕對路徑（空資料或寫入失敗回空字串）。

    命名跟 `core.media.store_bytes` 一致（內容 sha1 前 16 位 + 可讀 tag 前綴）；
    存在的理由只有一個：`store_bytes` 固定錨在 `media_cache_dir()`，沒有目錄參數，
    而 `cache_dir` 注入（測試、同進程多存檔）必須把生成物關進指定目錄。
    """
    if not data:
        return ""
    digest = hashlib.sha1(data).hexdigest()[:16]
    name = f"{tag}_{digest}{ext}" if tag else f"{digest}{ext}"
    target = os.path.join(directory, name)
    try:
        if not os.path.exists(target):
            with open(target, "wb") as handle:
                handle.write(data)
    except OSError:
        return ""
    return target


def _cached_media_file(
    tag: str,
    key_payload,
    builder: Callable[[], bytes],
    ext: str,
    media_url: Optional[MediaUrl],
    cache_dir: Optional[str],
) -> str:
    """同輸入鍵只 render／落盤一次，回注入 media_url 產生的 URL。

    沿用舊版 `_cached_media_file` 的鍵快取語義（`key_payload` → `_hash_key` 檔名），
    命中就直接回 URL，不重跑 builder（文字層要跑 PIL，50 段序列每次重畫太貴）。
    未命中時：正式路徑（cache_dir=None）交給 `core.media.store_bytes` 內容定址落盤，
    再把結果 `os.replace` 成鍵名（同一目錄內原子改名，只留一份檔）；顯式 cache_dir
    時用同樣的內容定址命名寫進該目錄再改名。改名失敗（例如別條執行緒搶先改名）就回
    內容定址檔的 URL；連它也不在了才回空字串 —— 下一趟會重建，只損失快取，不影響
    正確性。
    """
    directory = _cache_dir(cache_dir)
    key_path = os.path.join(directory, f"{tag}_{_hash_key(key_payload)}{ext}")
    if os.path.exists(key_path):
        return _url(media_url, key_path)
    data = builder()
    if not data:
        return ""
    if cache_dir is None:
        stored = media.store_bytes(data, ext, tag)
    else:
        stored = _write_bytes_into(directory, data, ext, tag)
    if not stored:
        return ""
    if os.path.abspath(stored) != os.path.abspath(key_path):
        try:
            os.replace(stored, key_path)
        except OSError:
            # 併發時另一條執行緒可能已把同內容改名成鍵名：先認鍵名，再退回內容檔。
            return _url(media_url, key_path if os.path.exists(key_path) else stored)
    return _url(media_url, key_path)


# ---------------------------------------------------------------- 圖層


@lru_cache(maxsize=512)
def _board_above_cached(path: str, mtime_ns: int) -> bool:
    """底圖是否有透明影片窗（要看像素，快取住免得每趟重開 50 多張 1080p PNG）。

    `mtime_ns` 只當快取鍵：卡片重畫後 mtime 變了就不會吃到舊判定（沿用舊版語義）。
    """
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
        base_params, pos_ratio = base_render_config(style_cfg, section)
        # fonts_dir 顯式解析：resolve_font_path 會拿它搜尋字體，相對路徑會隨 cwd 漂移。
        eff = resolve_text_style_params(
            base_params, item.get("text_style"), resolve_app_path(FONTS_DIR)
        )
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
    except Exception as exc:  # noqa: BLE001 - 文字圖層失敗退回沒有文字，不炸 payload
        print(f"[nle_payload] 文字圖層生成失敗：{exc}")
        return b""
    buf = BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _text_layer_url(
    item: dict,
    section: str,
    style_cfg: Optional[dict],
    media_url: Optional[MediaUrl],
    cache_dir: Optional[str],
) -> str:
    key = {
        "kind": "text",
        "text": item.get("text") or "",
        "style": item.get("text_style") or {},
        "section": section,
        "no_overlay": bool(item.get("no_overlay")),
    }
    # style_cfg 影響字級／上限寬度等，整份納入 key（內容不大）
    key["cfg"] = style_cfg or {}
    return _cached_media_file(
        "text",
        key,
        lambda: _text_layer_png(item, section, style_cfg),
        ".png",
        media_url,
        cache_dir,
    )


def _bg_still_url(
    style_cfg: Optional[dict],
    media_url: Optional[MediaUrl],
    cache_dir: Optional[str],
) -> str:
    """全片背景影片的一幀（套出片 darkness），當作播放器最底層的背景圖。"""
    key = {"kind": "bgstill", "v": 2, "cfg": style_cfg or {}}

    def _build() -> bytes:
        img = bg_frame_rgba(style_cfg)
        if img is None:
            return b""
        buf = BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=86, optimize=True)
        return buf.getvalue()

    return _cached_media_file("bgstill", key, _build, ".jpg", media_url, cache_dir)


def _still_url(
    item: dict,
    section: str,
    style_cfg: Optional[dict],
    media_url: Optional[MediaUrl],
    cache_dir: Optional[str],
) -> str:
    # v3：片頭／片尾改成「主題背景圖＋文字底板」，舊快取（黑底／背景影片抽幀那幾版）作廢。
    # v4：底圖層改成模板專屬底圖（mmj 舞台圖），舊快取作廢。
    # v5：片頭／片尾支援結構化模板（oped_template）。
    from core.oped_templates import template_render_signature

    key = {
        "v": 5,
        "kind": "still",
        "text": item.get("text") or "",
        "style": item.get("text_style") or {},
        "section": section,
        "no_overlay": bool(item.get("no_overlay")),
        "bg_page": bool(item.get("bg_page")),
        "oped_template_sig": template_render_signature(item.get("oped_template")),
        "cfg": style_cfg or {},
    }

    def _build() -> bytes:
        jpeg, _, _ = compose_program_frame(
            item, section, style_cfg, item.get("text") or "", max_w=1280
        )
        return jpeg

    return _cached_media_file("still", key, _build, ".jpg", media_url, cache_dir)


# ---------------------------------------------------------------- clip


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


def _overlays_payload(item: dict, media_url: Optional[MediaUrl]) -> list:
    out = []
    for ov in item.get("overlay_images") or []:
        if not isinstance(ov, dict):
            continue
        p = str(ov.get("path") or "")
        # 貼圖路徑跟其他存檔內素材一樣是相對路徑（b30_datas/...）：先解析再判有效性。
        resolved = resolve_data_path(p)
        if not p or not is_artifact_valid(resolved):
            continue
        url = _url(media_url, resolved)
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


def _main_clip_payload(
    item: dict,
    idx: int,
    section: str,
    style_cfg: Optional[dict],
    media_url: Optional[MediaUrl],
    cache_dir: Optional[str] = None,
) -> dict:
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
        video_path = resolve_data_path(str(item.get("video") or ""))
        if is_artifact_valid(video_path):
            clip["src"] = _url(media_url, video_path)
        return clip

    video_path = resolve_data_path(str(item.get("video") or ""))
    if is_artifact_valid(video_path):
        clip["src"] = _url(media_url, video_path)

    board_path = resolve_data_path(str(item.get("main_image") or ""))
    if is_artifact_valid(board_path):
        clip["board"] = _url(media_url, board_path)
        try:
            clip["boardAbove"] = _board_above_cached(
                board_path, int(os.stat(board_path).st_mtime_ns)
            )
        except Exception:  # noqa: BLE001 - 讀不到 mtime 就當沒有透明窗
            clip["boardAbove"] = False

    clip["text"] = _text_layer_url(item, section, style_cfg, media_url, cache_dir)
    clip["overlays"] = _overlays_payload(item, media_url)
    # 全片背景影片的一幀：成績板透明處在出片時透出的就是它
    clip["bgStill"] = _bg_still_url(style_cfg, media_url, cache_dir)

    if not clip["src"]:
        # 沒影片：退回靜態合成圖（仍可看文字/底圖，只是不會動）
        clip["kind"] = "still"
        clip["still"] = _still_url(item, section, style_cfg, media_url, cache_dir)
        clip["in"] = 0.0
        clip["out"] = float(clip["dur"])
        clip["overlays"] = []
    return clip


def _oped_clip_payload(
    item: dict,
    idx: int,
    section: str,
    style_cfg: Optional[dict],
    media_url: Optional[MediaUrl],
    cache_dir: Optional[str] = None,
) -> dict:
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
        "overlays": _overlays_payload(item, media_url),
        "src": "",
        "still": _still_url(item, section, style_cfg, media_url, cache_dir),
        "dur": dur,
        "in": 0.0,
        "out": float(dur),
    }


# ---------------------------------------------------------------- 對外 API


def build_player_payload(
    video_config: dict,
    sel_section: str,
    sel_idx: int,
    style_cfg: Optional[dict],
    media_url: Optional[MediaUrl],
    *,
    cache_dir: Optional[str] = None,
    autoplay: Optional[dict] = None,
) -> dict:
    """把整份 video_config 序列化成播放器 payload（含整條序列，供跨片段連續播放）。

    簽名說明（與舊版 `build_player_payload(video_config, sel_section, sel_idx,
    style_cfg=None, autoplay=None)` 的差異）：舊版第 4 個位置參數是 `autoplay`，這裡
    第 5 個位置參數是必填的 `media_url`（切分邊界要求），`autoplay` 改成關鍵字參數。
    回傳結構完全不變：`{"clips", "current", "selSection", "selIdx", "autoplay"}`。

    `cache_dir` 只影響生成物（文字層／靜態圖／背景幀）寫哪裡，預設
    `core.media.media_cache_dir()`；`media_url` 由 app_ui 注入，core 不認識 URL 形狀。
    """
    clips = []
    current = 0
    for sec in _SECTIONS:
        for i, item in enumerate(video_config.get(sec) or []):
            if sec == "main":
                clips.append(
                    _main_clip_payload(item, i, sec, style_cfg, media_url, cache_dir)
                )
            else:
                clips.append(
                    _oped_clip_payload(item, i, sec, style_cfg, media_url, cache_dir)
                )
            if sec == sel_section and i == sel_idx:
                current = len(clips) - 1

    return {
        "clips": clips,
        "current": current,
        "selSection": sel_section,
        "selIdx": int(sel_idx),
        "autoplay": autoplay or None,
    }


__all__ = ["build_player_payload"]
