"""片頭／片尾結構化模板：資料契約、曲庫曲繪檢索與 PIL 1920×1080 渲染器。

純業務＋渲染層（不 import UI 框架，受 `tests/test_no_ui_imports.py` 守門）。
所有模板輸出 1920×1080 透明 RGBA 圖層，疊在主題 `IntroBase.png` 半透明底板上，
讓「剪輯頁即時預覽（`core/preview.py`）」與「最終出片（`core/image_utils.py`）」
共用同一份渲染管線，畫面完全一致。

內建 5 套模板：
  1. `two_col_showcase` — 成分表／雙欄對照（左右欄各自支援網格或列表，曲繪與自訂圖混用）
  2. `jacket_grid`      — 曲繪牆／遺珠列舉（標題＋副標＋多格曲繪與短評）
  3. `player_overview`  — 玩家總覽卡（自動帶入存檔 Rating／B30／N20／區服＋頭像＋標籤）
  4. `credits_list`     — 致謝／分組清單（1 或 2 欄「項目：內容」對齊列表）
  5. `inline_richtext`  — 行內嵌圖段落（文字流中直接嵌入 `[song:曲名]` 或 `[img:別名]` 曲繪）
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import unicodedata
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from core.paths import DATA_ROOT, is_artifact_valid, load_config, resolve_app_path, resolve_data_path
from core.text_render import resolve_font_path
from core.variables import (
    font_path as FONTS_DIR,
    image_root_path,
    intl_music_info_path,
    jp_music_info_path,
    music_info_path,
)

TEMPLATE_SCHEMA_VERSION = 1

# 安全繪製區域：對齊 IntroBase.png 內部 (192, 90, 1728, 954) 並留出內邊距
SAFE_BOX = (240, 128, 1680, 922)

TEMPLATE_KINDS = (
    "two_col_showcase",
    "jacket_grid",
    "player_overview",
    "credits_list",
    "inline_richtext",
)

_INLINE_TOKEN_RE = re.compile(r"\[(song|img):([^\[\]]+)\]")
_SONG_INDEX_CACHE: dict[str, Any] = {"sig": None, "entries": [], "by_title": {}, "by_id": {}}
_THUMB_CACHE: dict[tuple[str, str, int], str] = {}


# --------------------------------------------------------------------- 工具函式
def _file_sig(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _norm_key(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).strip().casefold()


def _resolve_asset_dir(*parts: str) -> str:
    base = resolve_data_path(image_root_path)
    return os.path.normpath(os.path.join(base, *parts))


def _jacket_cache_dir() -> str:
    return _resolve_asset_dir("Base", "content", "mmj", "jackets")


def _load_optional_json(path: str):
    if not path or not os.path.exists(path):
        return None
    try:
        return load_config(path, use_cache=True)
    except Exception:
        return None


# --------------------------------------------------------------------- 曲庫檢索與曲繪解析
def _load_song_jacket_index() -> dict[str, Any]:
    """合併三服曲庫成 (id, title, artist, img_hash) 索引，依檔案 mtime 自動重載。"""
    cn_path = resolve_data_path(music_info_path)
    intl_path = resolve_data_path(intl_music_info_path)
    jp_path = resolve_data_path(jp_music_info_path)
    sig = (_file_sig(cn_path), _file_sig(intl_path), _file_sig(jp_path))
    if _SONG_INDEX_CACHE["sig"] == sig and _SONG_INDEX_CACHE["entries"]:
        return _SONG_INDEX_CACHE

    by_norm: dict[str, dict[str, str]] = {}

    def _upsert(title: str, artist: str, song_id: str, img_hash: str) -> None:
        t = str(title or "").strip()
        if not t:
            return
        nk = _norm_key(t)
        rec = by_norm.get(nk)
        if rec is None:
            rec = {"id": "", "title": t, "artist": "", "img": ""}
            by_norm[nk] = rec
        if song_id and not rec["id"]:
            rec["id"] = str(song_id).strip()
        if artist and not rec["artist"]:
            rec["artist"] = str(artist).strip()
        if img_hash and not rec["img"]:
            rec["img"] = str(img_hash).strip()

    for song in _load_optional_json(cn_path) or []:
        if isinstance(song, dict):
            sid = song.get("id")
            _upsert(
                str(song.get("title") or ""),
                str(song.get("artist") or ""),
                str(sid) if sid is not None else "",
                "",
            )

    for path in (jp_path, intl_path):
        for song in _load_optional_json(path) or []:
            if not isinstance(song, dict):
                continue
            meta = song.get("meta") if isinstance(song.get("meta"), dict) else song
            _upsert(
                str(meta.get("title") or ""),
                str(meta.get("artist") or ""),
                str(meta.get("idx") or meta.get("id") or ""),
                str(meta.get("img") or ""),
            )

    entries = sorted(by_norm.values(), key=lambda r: r["title"].casefold())
    by_id = {r["id"]: r for r in entries if r["id"]}
    _SONG_INDEX_CACHE.update({
        "sig": sig,
        "entries": entries,
        "by_title": by_norm,
        "by_id": by_id,
    })
    return _SONG_INDEX_CACHE


def search_songs_for_template(query: str = "", limit: int = 30) -> list[dict[str, str]]:
    """關鍵字搜尋三服曲庫，回傳 `[{id, title, artist}]` 供模板選曲繪。"""
    index = _load_song_jacket_index()
    entries = index["entries"]
    q = _norm_key(query)
    cap = max(1, min(int(limit or 30), 100))
    if not q:
        return [{"id": r["id"], "title": r["title"], "artist": r["artist"]} for r in entries[:cap]]

    exact, prefix, contains = [], [], []
    for rec in entries:
        tn = _norm_key(rec["title"])
        an = _norm_key(rec["artist"])
        if tn == q or rec["id"] == q:
            exact.append(rec)
        elif tn.startswith(q):
            prefix.append(rec)
        elif q in tn or q in an:
            contains.append(rec)
    merged = (exact + prefix + contains)[:cap]
    return [{"id": r["id"], "title": r["title"], "artist": r["artist"]} for r in merged]


def lookup_song_for_template(song_id: str = "", song_name: str = "") -> dict[str, str] | None:
    """依 song_id 或曲名反查標準曲庫條目。"""
    index = _load_song_jacket_index()
    sid = str(song_id or "").strip()
    if sid and sid in index["by_id"]:
        return index["by_id"][sid]
    nk = _norm_key(song_name)
    if nk and nk in index["by_title"]:
        return index["by_title"][nk]
    return None


def resolve_song_jacket_path(
    song_id: str = "",
    song_name: str = "",
    *,
    allow_fetch: bool = True,
) -> str | None:
    """回傳本機快取的曲繪路徑；缺少且允許時嘗試從鏡像／CDN 下載快取。"""
    rec = lookup_song_for_template(song_id, song_name)
    sid = str(song_id or (rec["id"] if rec else "")).strip()
    sname = str(song_name or (rec["title"] if rec else "")).strip()
    if not sid and not sname:
        return None

    jdir = _jacket_cache_dir()
    os.makedirs(jdir, exist_ok=True)
    for key in (sid, sname):
        if not key:
            continue
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            cand = os.path.join(jdir, f"{key}{ext}")
            if is_artifact_valid(cand):
                return cand

    if allow_fetch and sid:
        try:
            from core.image_utils import _mmj_fetch_jacket

            dest = os.path.join(jdir, f"{sid}.png")
            if _mmj_fetch_jacket(sid, dest, song_name=sname or None) and is_artifact_valid(dest):
                return dest
        except Exception:
            pass
    return None


# --------------------------------------------------------------------- 預設範本與正規化
def _norm_item(raw: Any) -> dict[str, str]:
    d = raw if isinstance(raw, dict) else {}
    kind = str(d.get("image_kind") or "song").strip().lower()
    if kind not in ("song", "file", "none"):
        kind = "song"
    return {
        "image_kind": kind,
        "song_id": str(d.get("song_id") or "").strip(),
        "song_name": str(d.get("song_name") or "").strip(),
        "image_path": str(d.get("image_path") or "").strip(),
        "label": str(d.get("label") or "").strip(),
        "sublabel": str(d.get("sublabel") or "").strip(),
    }


def _norm_asset(raw: Any) -> dict[str, str]:
    d = raw if isinstance(raw, dict) else {}
    kind = str(d.get("image_kind") or "song").strip().lower()
    if kind not in ("song", "file"):
        kind = "song"
    return {
        "alias": str(d.get("alias") or "").strip(),
        "image_kind": kind,
        "song_id": str(d.get("song_id") or "").strip(),
        "song_name": str(d.get("song_name") or "").strip(),
        "image_path": str(d.get("image_path") or "").strip(),
    }


def _norm_credit(raw: Any) -> dict[str, str]:
    d = raw if isinstance(raw, dict) else {}
    return {
        "role": str(d.get("role") or "").strip(),
        "value": str(d.get("value") or "").strip(),
    }


def _clamp_int(val: Any, low: int, high: int, default: int) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, n))


def normalize_oped_template(raw: Any) -> dict[str, Any] | None:
    """正規化並驗證 `oped_template`；為 None／空／kind=none 時回傳 None（代表純文字模式）。"""
    if not raw or not isinstance(raw, dict):
        return None
    kind = str(raw.get("kind") or "").strip()
    if not kind or kind == "none":
        return None
    if kind not in TEMPLATE_KINDS:
        return None

    if kind == "two_col_showcase":
        left_layout = str(raw.get("left_layout") or "grid").strip().lower()
        right_layout = str(raw.get("right_layout") or "list").strip().lower()
        return {
            "schema": TEMPLATE_SCHEMA_VERSION,
            "kind": kind,
            "left_title": str(raw.get("left_title") or "").strip(),
            "left_layout": left_layout if left_layout in ("grid", "list") else "grid",
            "left_items": [_norm_item(x) for x in (raw.get("left_items") or [])][:12],
            "right_title": str(raw.get("right_title") or "").strip(),
            "right_layout": right_layout if right_layout in ("grid", "list") else "list",
            "right_items": [_norm_item(x) for x in (raw.get("right_items") or [])][:12],
        }

    if kind == "jacket_grid":
        return {
            "schema": TEMPLATE_SCHEMA_VERSION,
            "kind": kind,
            "title": str(raw.get("title") or "").strip(),
            "subtitle": str(raw.get("subtitle") or "").strip(),
            "columns": _clamp_int(raw.get("columns"), 0, 5, 0),
            "items": [_norm_item(x) for x in (raw.get("items") or [])][:12],
        }

    if kind == "player_overview":
        badges = [str(b).strip() for b in (raw.get("badges") or []) if str(b).strip()][:8]
        return {
            "schema": TEMPLATE_SCHEMA_VERSION,
            "kind": kind,
            "title": str(raw.get("title") or "").strip(),
            "player_name": str(raw.get("player_name") or "").strip(),
            "rating": str(raw.get("rating") or "").strip(),
            "b30_avg": str(raw.get("b30_avg") or "").strip(),
            "n20_avg": str(raw.get("n20_avg") or "").strip(),
            "region": str(raw.get("region") or "").strip(),
            "subtitle": str(raw.get("subtitle") or "").strip(),
            "avatar_kind": str(raw.get("avatar_kind") or "file").strip().lower()
            if str(raw.get("avatar_kind") or "").strip().lower() in ("song", "file", "none")
            else "file",
            "avatar_song_id": str(raw.get("avatar_song_id") or "").strip(),
            "avatar_song_name": str(raw.get("avatar_song_name") or "").strip(),
            "avatar_path": str(raw.get("avatar_path") or "").strip(),
            "badges": badges,
        }

    if kind == "credits_list":
        return {
            "schema": TEMPLATE_SCHEMA_VERSION,
            "kind": kind,
            "title": str(raw.get("title") or "").strip(),
            "subtitle": str(raw.get("subtitle") or "").strip(),
            "columns": _clamp_int(raw.get("columns"), 1, 2, 1),
            "entries": [_norm_credit(x) for x in (raw.get("entries") or [])][:20],
        }

    # inline_richtext
    return {
        "schema": TEMPLATE_SCHEMA_VERSION,
        "kind": kind,
        "title": str(raw.get("title") or "").strip(),
        "body": str(raw.get("body") or ""),
        "font_size": _clamp_int(raw.get("font_size"), 24, 64, 40),
        "assets": [_norm_asset(x) for x in (raw.get("assets") or [])][:16],
    }


def prefill_player_overview(save_paths: dict | None) -> dict[str, Any]:
    """從當前存檔自動讀取玩家名稱、總 Rating、B30／N20 均分與區服。"""
    base = {
        "schema": TEMPLATE_SCHEMA_VERSION,
        "kind": "player_overview",
        "title": "CHUNITHM B50",
        "player_name": "PLAYER",
        "rating": "--",
        "b30_avg": "--",
        "n20_avg": "--",
        "region": "CN",
        "subtitle": "歡迎收看本期 B50 成績回顧",
        "avatar_kind": "none",
        "avatar_song_id": "",
        "avatar_song_name": "",
        "avatar_path": "",
        "badges": ["B30 + N20"],
    }
    if not isinstance(save_paths, dict):
        return base

    # 讀區服與玩家名
    meta_file = resolve_data_path(str(save_paths.get("meta_file") or ""))
    meta = _load_optional_json(meta_file) if meta_file else None
    if isinstance(meta, dict):
        reg = str(meta.get("region") or "").upper()
        if reg:
            base["region"] = reg
        uname = str(meta.get("username") or "").strip()
        if uname:
            base["player_name"] = uname

    # 讀 b30_config 計算 B30 / N20 / 總 Rating
    data_file = resolve_data_path(str(save_paths.get("data_file") or ""))
    raw_data = _load_optional_json(data_file) if data_file else None
    records: list[dict] = []
    if isinstance(raw_data, list):
        records = [r for r in raw_data if isinstance(r, dict)]
    elif isinstance(raw_data, dict):
        if raw_data.get("player_name"):
            base["player_name"] = str(raw_data["player_name"])
        for k in ("records", "best", "b30", "new", "n20"):
            val = raw_data.get(k)
            if isinstance(val, list):
                records.extend(r for r in val if isinstance(r, dict))

    b_ratings: list[float] = []
    n_ratings: list[float] = []
    for rec in records:
        try:
            rt = float(rec.get("rating") or 0)
        except (TypeError, ValueError):
            continue
        if rt <= 0:
            continue
        cid = str(rec.get("clip_id") or "")
        if cid.startswith("New_"):
            n_ratings.append(rt)
        elif cid.startswith("Best_") or not cid:
            b_ratings.append(rt)

    if b_ratings:
        b_avg = sum(b_ratings) / len(b_ratings)
        base["b30_avg"] = f"{b_avg:.4f}"
    if n_ratings:
        n_avg = sum(n_ratings) / len(n_ratings)
        base["n20_avg"] = f"{n_avg:.4f}"
    all_rt = b_ratings + n_ratings
    if all_rt:
        total_avg = sum(all_rt) / len(all_rt)
        base["rating"] = f"{total_avg:.2f}"
        base["badges"] = [
            f"區服 {base['region']}",
            f"收錄 {len(all_rt)} 曲",
        ]
    return base


def default_template_data(kind: str, save_paths: dict | None = None) -> dict[str, Any]:
    """回傳指定模板的預設範本（開箱即可直接預覽效果）。"""
    if kind == "two_col_showcase":
        return normalize_oped_template({
            "kind": "two_col_showcase",
            "left_title": "本表不包含",
            "left_layout": "grid",
            "left_items": [
                {"image_kind": "song", "song_name": "DA'AT -The First Seeker of Souls-", "label": "不會鍵盤"},
                {"image_kind": "song", "song_name": "IMPACT", "label": "不會拍磚"},
                {"image_kind": "song", "song_name": "宛城、炎上！！", "label": "不會劃鍵"},
                {"image_kind": "song", "song_name": "PACA PACA PASSION SPECIAL", "label": "已經拉黑"},
            ],
            "right_title": "但是包含",
            "right_layout": "list",
            "right_items": [
                {"image_kind": "song", "song_name": "B.B.K.K.B.K.K.", "label": "大量底力"},
                {"image_kind": "song", "song_name": "TiamaT:F minor", "label": "小量手法"},
            ],
        })
    if kind == "jacket_grid":
        return normalize_oped_template({
            "kind": "jacket_grid",
            "title": "本期焦點曲目",
            "subtitle": "距離目標還差一點的遺珠與高光",
            "columns": 0,
            "items": [
                {"image_kind": "song", "song_name": "B.B.K.K.B.K.K.", "label": "B.B.K.K.B.K.K.", "sublabel": "高光回顧"},
                {"image_kind": "song", "song_name": "TiamaT:F minor", "label": "TiamaT:F minor", "sublabel": "差一點鳥"},
                {"image_kind": "song", "song_name": "IMPACT", "label": "IMPACT", "sublabel": "下次必過"},
                {"image_kind": "song", "song_name": "DA'AT -The First Seeker of Souls-", "label": "DA'AT", "sublabel": "練習中"},
            ],
        })
    if kind == "player_overview":
        return normalize_oped_template(prefill_player_overview(save_paths))
    if kind == "credits_list":
        return normalize_oped_template({
            "kind": "credits_list",
            "title": "感謝觀看",
            "subtitle": "Thanks for Watching",
            "columns": 1,
            "entries": [
                {"role": "影片製作", "value": "Chuni B50 Studio"},
                {"role": "成績數據", "value": "落雪咖啡屋 / 水魚查分器"},
                {"role": "譜面錄製", "value": "Bilibili / YouTube 各位 UP 主"},
                {"role": "特別鳴謝", "value": "螢幕前的每一位觀眾"},
            ],
        })
    if kind == "inline_richtext":
        return normalize_oped_template({
            "kind": "inline_richtext",
            "title": "本期打歌碎碎念",
            "body": (
                "這次 B50 主要靠 [song:B.B.K.K.B.K.K.] 撐住下限，\n"
                "但 [song:IMPACT] 還是差一點點沒鳥，\n"
                "下次目標先把 [song:TiamaT:F minor] 補上來！"
            ),
            "font_size": 42,
            "assets": [],
        })
    return {}


def template_render_signature(tpl: dict | None) -> str:
    """回傳模板內容＋引用外部圖片 mtime 的穩定雜湊（供快取與增量出片使用）。"""
    norm = normalize_oped_template(tpl)
    if not norm:
        return ""
    stamps: dict[str, str] = {}

    def _stamp_path(p: str) -> None:
        if not p:
            return
        resolved = resolve_data_path(p)
        sig = _file_sig(resolved)
        stamps[p] = f"{sig[0]}:{sig[1]}" if sig else "missing"

    for key in ("left_items", "right_items", "items", "assets"):
        for item in norm.get(key) or []:
            if item.get("image_kind") == "file":
                _stamp_path(item.get("image_path") or "")
    if norm.get("avatar_kind") == "file":
        _stamp_path(norm.get("avatar_path") or "")

    payload = {"tpl": norm, "stamps": stamps}
    return hashlib.sha1(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


# --------------------------------------------------------------------- 字體與繪製輔助
def _extract_theme_palette(style_cfg: dict | None) -> dict[str, Any]:
    """從當前主題 styleConfig.intro 抽取字體路徑與配色。"""
    intro_style = ((style_cfg or {}).get("styleConfig") or {}).get("intro") or {}
    font_name = str(intro_style.get("font") or "SOURCEHANSANSSC-BOLD.OTF")
    fonts_dir = resolve_app_path(FONTS_DIR)
    default_font = os.path.join(fonts_dir, "SOURCEHANSANSSC-BOLD.OTF")
    try:
        font_path = resolve_font_path(font_name, default_font, fonts_dir=fonts_dir)
    except Exception:
        font_path = default_font
    if not os.path.exists(font_path):
        font_path = default_font

    raw_color = intro_style.get("color") or [28, 32, 42]
    try:
        r, g, b = int(raw_color[0]), int(raw_color[1]), int(raw_color[2])
    except (TypeError, ValueError, IndexError):
        r, g, b = 28, 32, 42

    # 計算亮度，決定副色與卡片半透明底色（深字配淡底、淺字配深底）
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    is_light_text = luma > 165
    if is_light_text:
        text_color = (r, g, b, 255)
        muted_color = (min(255, r), min(255, g), min(255, b), 190)
        accent_color = (120, 210, 255, 255)
        card_fill = (18, 24, 38, 130)
        card_border = (255, 255, 255, 70)
        divider_color = (255, 255, 255, 65)
        placeholder_bg = (40, 48, 68, 220)
    else:
        text_color = (r, g, b, 255)
        muted_color = (min(255, r + 65), min(255, g + 65), min(255, b + 75), 215)
        accent_color = (42, 118, 226, 255)
        card_fill = (255, 255, 255, 145)
        card_border = (30, 45, 70, 50)
        divider_color = (30, 45, 70, 55)
        placeholder_bg = (228, 234, 246, 235)

    return {
        "font_path": font_path,
        "text": text_color,
        "muted": muted_color,
        "accent": accent_color,
        "card_fill": card_fill,
        "card_border": card_border,
        "divider": divider_color,
        "placeholder_bg": placeholder_bg,
        "is_light_text": is_light_text,
    }


def _load_font(font_path: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    sz = max(12, int(size))
    try:
        if font_path and os.path.exists(font_path):
            return ImageFont.truetype(font_path, sz)
    except Exception:
        pass
    return ImageFont.load_default()


def _text_size(draw: ImageDraw.ImageDraw, text: str, font) -> tuple[int, int]:
    if not text:
        return (0, 0)
    bbox = draw.textbbox((0, 0), text, font=font)
    return (max(0, bbox[2] - bbox[0]), max(0, bbox[3] - bbox[1]))


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int = 2) -> list[str]:
    """支援中日英混排的自動換行，超出行數尾端加省略號。"""
    raw = str(text or "").strip()
    if not raw or max_width <= 20:
        return []
    lines: list[str] = []
    for para in raw.splitlines():
        cur = ""
        for ch in para:
            cand = cur + ch
            w, _ = _text_size(draw, cand, font)
            if w <= max_width or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = ch
        if cur:
            lines.append(cur)
    if len(lines) <= max_lines:
        return lines
    kept = lines[:max_lines]
    last = kept[-1]
    while len(last) > 1 and _text_size(draw, last + "…", font)[0] > max_width:
        last = last[:-1]
    kept[-1] = last + "…"
    return kept


def _draw_fitted_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    box: tuple[int, int, int, int],
    font_path: str,
    base_size: int,
    color: tuple[int, int, int, int],
    *,
    align: str = "center",
    valign: str = "center",
    max_lines: int = 2,
    min_size: int = 18,
) -> None:
    """在指定矩形內繪製文字，必要時自動縮小字級或換行防爆框。"""
    x0, y0, x1, y1 = box
    bw, bh = max(1, x1 - x0), max(1, y1 - y0)
    chosen_font = _load_font(font_path, base_size)
    chosen_lines: list[str] = []
    line_gap = 6

    for sz in range(base_size, min_size - 1, -2):
        fnt = _load_font(font_path, sz)
        lines = _wrap_text(draw, text, fnt, bw, max_lines=max_lines)
        if not lines:
            return
        heights = [_text_size(draw, ln, fnt)[1] for ln in lines]
        total_h = sum(heights) + line_gap * max(0, len(lines) - 1)
        if total_h <= bh or sz == min_size:
            chosen_font = fnt
            chosen_lines = lines
            break

    line_metrics = [_text_size(draw, ln, chosen_font) for ln in chosen_lines]
    total_h = sum(h for _, h in line_metrics) + line_gap * max(0, len(chosen_lines) - 1)
    if valign == "top":
        cy = y0
    elif valign == "bottom":
        cy = y1 - total_h
    else:
        cy = y0 + (bh - total_h) // 2

    for ln, (lw, lh) in zip(chosen_lines, line_metrics):
        if align == "left":
            cx = x0
        elif align == "right":
            cx = x1 - lw
        else:
            cx = x0 + (bw - lw) // 2
        draw.text((cx, cy), ln, font=chosen_font, fill=color)
        cy += lh + line_gap


def _rounded_image(img: Image.Image, radius: int) -> Image.Image:
    rgba = img.convert("RGBA")
    if radius <= 0:
        return rgba
    mask = Image.new("L", rgba.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, rgba.width - 1, rgba.height - 1), radius=radius, fill=255
    )
    out = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    out.paste(rgba, (0, 0), mask)
    return out


def _placeholder_tile(size: tuple[int, int], title: str, palette: dict[str, Any]) -> Image.Image:
    w, h = max(32, int(size[0])), max(32, int(size[1]))
    tile = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(tile)
    radius = max(8, min(w, h) // 10)
    draw.rounded_rectangle(
        (1, 1, w - 2, h - 2),
        radius=radius,
        fill=palette["placeholder_bg"],
        outline=palette["card_border"],
        width=2,
    )
    tag = (title or "♪").strip()[:10]
    _draw_fitted_lines(
        draw,
        tag,
        (10, 10, w - 10, h - 10),
        palette["font_path"],
        max(16, min(w, h) // 6),
        palette["muted"],
        align="center",
        valign="center",
        max_lines=2,
        min_size=12,
    )
    return tile


def _load_item_image(
    item: dict[str, str],
    target_w: int,
    target_h: int,
    palette: dict[str, Any],
    *,
    allow_fetch: bool = True,
    force_square: bool = False,
) -> Image.Image | None:
    """載入單個項目的圖片（曲庫曲繪正方裁切圓角；本機自訂圖保留原比例與透明去背）。"""
    kind = item.get("image_kind") or "song"
    if kind == "none":
        return None

    img_path: str | None = None
    is_song = kind == "song"
    if is_song:
        img_path = resolve_song_jacket_path(
            item.get("song_id") or "",
            item.get("song_name") or "",
            allow_fetch=allow_fetch,
        )
    else:
        raw_p = str(item.get("image_path") or "").strip()
        if raw_p:
            cand = resolve_data_path(raw_p)
            if is_artifact_valid(cand):
                img_path = cand

    if not img_path:
        side = min(target_w, target_h)
        return _placeholder_tile(
            (side, side),
            item.get("song_name") or item.get("label") or "IMAGE",
            palette,
        )

    try:
        with Image.open(img_path) as src:
            rgba = src.convert("RGBA")
    except Exception:
        side = min(target_w, target_h)
        return _placeholder_tile((side, side), item.get("label") or "IMG", palette)

    if is_song or force_square:
        side = max(24, min(target_w, target_h))
        fitted = ImageOps.fit(rgba, (side, side), method=Image.Resampling.LANCZOS)
        rounded = _rounded_image(fitted, max(8, side // 14))
        # 加一層細緻邊框提升辨識度
        draw = ImageDraw.Draw(rounded)
        draw.rounded_rectangle(
            (0, 0, side - 1, side - 1),
            radius=max(8, side // 14),
            outline=palette["card_border"],
            width=2,
        )
        return rounded

    # 自訂貼圖（如參考圖右欄的去背 PNG）：保留透明通道與原始長寬比
    contained = ImageOps.contain(rgba, (max(24, target_w), max(24, target_h)), method=Image.Resampling.LANCZOS)
    return contained


def _paste_centered(canvas: Image.Image, img: Image.Image, box: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = box
    px = x0 + (x1 - x0 - img.width) // 2
    py = y0 + (y1 - y0 - img.height) // 2
    canvas.alpha_composite(img, (px, py))


# --------------------------------------------------------------------- 5 套模板渲染器
def _render_column_items(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    items: list[dict[str, str]],
    layout: str,
    box: tuple[int, int, int, int],
    palette: dict[str, Any],
    *,
    allow_fetch: bool,
) -> None:
    if not items:
        return
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    n = len(items)

    if layout == "list":
        row_gap = 22
        row_h = max(80, (bh - row_gap * (n - 1)) // n)
        row_h = min(row_h, 290)
        total_h = row_h * n + row_gap * (n - 1)
        cur_y = y0 + max(0, (bh - total_h) // 2)
        img_col_w = int(bw * 0.52)
        text_x0 = x0 + img_col_w + 20
        for item in items:
            img = _load_item_image(item, img_col_w - 8, row_h - 8, palette, allow_fetch=allow_fetch)
            if img is not None:
                _paste_centered(canvas, img, (x0, cur_y, x0 + img_col_w, cur_y + row_h))
            label = item.get("label") or item.get("song_name") or ""
            if label:
                _draw_fitted_lines(
                    draw,
                    label,
                    (text_x0, cur_y + 8, x1, cur_y + row_h - 8),
                    palette["font_path"],
                    40,
                    palette["text"],
                    align="left",
                    valign="center",
                    max_lines=2,
                    min_size=22,
                )
            cur_y += row_h + row_gap
        return

    # grid（圖上字下）
    cols = 1 if n == 1 else (2 if n <= 4 else 3)
    rows = math.ceil(n / cols)
    gap_x, gap_y = 26, 20
    cell_w = max(80, (bw - gap_x * (cols - 1)) // cols)
    cell_h = max(100, (bh - gap_y * (rows - 1)) // rows)
    total_h = cell_h * rows + gap_y * (rows - 1)
    start_y = y0 + max(0, (bh - total_h) // 2)

    for idx, item in enumerate(items):
        r, c = divmod(idx, cols)
        # 最後一行不滿時自動置中
        row_count = min(cols, n - r * cols)
        row_w = row_count * cell_w + gap_x * (row_count - 1)
        row_x0 = x0 + (bw - row_w) // 2
        cx0 = row_x0 + c * (cell_w + gap_x)
        cy0 = start_y + r * (cell_h + gap_y)

        label_h = max(44, int(cell_h * 0.22))
        img_h = max(48, cell_h - label_h - 8)
        img = _load_item_image(item, cell_w - 12, img_h, palette, allow_fetch=allow_fetch)
        if img is not None:
            _paste_centered(canvas, img, (cx0, cy0, cx0 + cell_w, cy0 + img_h))
        label = item.get("label") or item.get("song_name") or ""
        if label:
            _draw_fitted_lines(
                draw,
                label,
                (cx0 + 4, cy0 + img_h + 4, cx0 + cell_w - 4, cy0 + cell_h),
                palette["font_path"],
                36 if cols <= 2 else 28,
                palette["text"],
                align="center",
                valign="top",
                max_lines=2,
                min_size=18,
            )


def _render_two_col_showcase(
    canvas: Image.Image, draw: ImageDraw.ImageDraw, tpl: dict, palette: dict, *, allow_fetch: bool
) -> None:
    x0, y0, x1, y1 = SAFE_BOX
    mid = (x0 + x1) // 2
    gutter = 44
    left_box = (x0, y0, mid - gutter // 2, y1)
    right_box = (mid + gutter // 2, y0, x1, y1)
    title_h = 80

    # 中間淡分隔線
    draw.line((mid, y0 + 20, mid, y1 - 20), fill=palette["divider"], width=2)

    for col_box, title_key, layout_key, items_key in (
        (left_box, "left_title", "left_layout", "left_items"),
        (right_box, "right_title", "right_layout", "right_items"),
    ):
        cx0, cy0, cx1, cy1 = col_box
        title = tpl.get(title_key) or ""
        if title:
            _draw_fitted_lines(
                draw,
                title,
                (cx0, cy0, cx1, cy0 + title_h),
                palette["font_path"],
                52,
                palette["text"],
                align="center",
                valign="center",
                max_lines=1,
                min_size=28,
            )
        _render_column_items(
            canvas,
            draw,
            tpl.get(items_key) or [],
            tpl.get(layout_key) or "grid",
            (cx0, cy0 + title_h + 14, cx1, cy1),
            palette,
            allow_fetch=allow_fetch,
        )


def _render_jacket_grid(
    canvas: Image.Image, draw: ImageDraw.ImageDraw, tpl: dict, palette: dict, *, allow_fetch: bool
) -> None:
    x0, y0, x1, y1 = SAFE_BOX
    cur_y = y0
    title = tpl.get("title") or ""
    subtitle = tpl.get("subtitle") or ""
    if title:
        _draw_fitted_lines(
            draw, title, (x0, cur_y, x1, cur_y + 68),
            palette["font_path"], 54, palette["text"], max_lines=1, min_size=30,
        )
        cur_y += 72
    if subtitle:
        _draw_fitted_lines(
            draw, subtitle, (x0, cur_y, x1, cur_y + 40),
            palette["font_path"], 28, palette["muted"], max_lines=1, min_size=18,
        )
        cur_y += 46
    cur_y += 12

    items = tpl.get("items") or []
    if not items:
        return
    n = len(items)
    cols = int(tpl.get("columns") or 0)
    if cols <= 0:
        cols = n if n <= 4 else (3 if n <= 6 else 4)
    cols = max(1, min(cols, n))
    rows = math.ceil(n / cols)

    bw, bh = x1 - x0, max(120, y1 - cur_y)
    gap_x, gap_y = 28, 22
    cell_w = max(100, (bw - gap_x * (cols - 1)) // cols)
    cell_h = max(120, (bh - gap_y * (rows - 1)) // rows)
    total_h = cell_h * rows + gap_y * (rows - 1)
    start_y = cur_y + max(0, (bh - total_h) // 2)

    for idx, item in enumerate(items):
        r, c = divmod(idx, cols)
        row_count = min(cols, n - r * cols)
        row_w = row_count * cell_w + gap_x * (row_count - 1)
        row_x0 = x0 + (bw - row_w) // 2
        cx0 = row_x0 + c * (cell_w + gap_x)
        cy0 = start_y + r * (cell_h + gap_y)

        has_sub = bool(item.get("sublabel"))
        text_h = 74 if has_sub else 50
        img_h = max(64, cell_h - text_h - 8)
        img = _load_item_image(item, cell_w - 16, img_h, palette, allow_fetch=allow_fetch)
        if img is not None:
            _paste_centered(canvas, img, (cx0, cy0, cx0 + cell_w, cy0 + img_h))
        label = item.get("label") or item.get("song_name") or ""
        if label:
            _draw_fitted_lines(
                draw, label,
                (cx0 + 6, cy0 + img_h + 6, cx0 + cell_w - 6, cy0 + img_h + 44),
                palette["font_path"], 30 if cols <= 4 else 24, palette["text"],
                align="center", valign="top", max_lines=1, min_size=16,
            )
        if has_sub:
            _draw_fitted_lines(
                draw, item["sublabel"],
                (cx0 + 6, cy0 + img_h + 44, cx0 + cell_w - 6, cy0 + cell_h),
                palette["font_path"], 22, palette["muted"],
                align="center", valign="top", max_lines=1, min_size=14,
            )


def _render_player_overview(
    canvas: Image.Image, draw: ImageDraw.ImageDraw, tpl: dict, palette: dict, *, allow_fetch: bool
) -> None:
    x0, y0, x1, y1 = SAFE_BOX
    bw = x1 - x0

    # 頂部標題
    title = tpl.get("title") or "CHUNITHM B50"
    _draw_fitted_lines(
        draw, title, (x0, y0, x1, y0 + 70),
        palette["font_path"], 52, palette["text"], align="center", max_lines=1,
    )

    # 上半部：玩家頭像 + 名稱 + 區服徽章
    hero_y0, hero_y1 = y0 + 96, y0 + 360
    draw.rounded_rectangle(
        (x0 + 40, hero_y0, x1 - 40, hero_y1),
        radius=26,
        fill=palette["card_fill"],
        outline=palette["card_border"],
        width=2,
    )
    av_box = (x0 + 84, hero_y0 + 32, x0 + 284, hero_y0 + 232)
    av_item = {
        "image_kind": tpl.get("avatar_kind") or "none",
        "song_id": tpl.get("avatar_song_id") or "",
        "song_name": tpl.get("avatar_song_name") or "",
        "image_path": tpl.get("avatar_path") or "",
        "label": tpl.get("player_name") or "P",
    }
    av_img = _load_item_image(av_item, 200, 200, palette, allow_fetch=allow_fetch, force_square=True)
    if av_img is None:
        av_img = _placeholder_tile((200, 200), (tpl.get("player_name") or "B50")[:4], palette)
    _paste_centered(canvas, av_img, av_box)

    info_x0 = x0 + 324
    info_x1 = x1 - 80
    _draw_fitted_lines(
        draw,
        tpl.get("player_name") or "PLAYER",
        (info_x0, hero_y0 + 40, info_x1, hero_y0 + 132),
        palette["font_path"], 64, palette["text"], align="left", valign="center", max_lines=1, min_size=32,
    )
    region = tpl.get("region") or ""
    sub = tpl.get("subtitle") or ""
    meta_line = f"[{region}]  {sub}".strip() if region else sub
    if meta_line:
        _draw_fitted_lines(
            draw, meta_line,
            (info_x0, hero_y0 + 144, info_x1, hero_y0 + 224),
            palette["font_path"], 32, palette["muted"], align="left", valign="center", max_lines=2, min_size=20,
        )

    # 中段：3 格數據卡（Rating / B30 均分 / N20 均分）
    stat_y0, stat_y1 = hero_y1 + 36, hero_y1 + 230
    stats = [
        ("RATING", tpl.get("rating") or "--"),
        ("B30 AVG", tpl.get("b30_avg") or "--"),
        ("N20 AVG", tpl.get("n20_avg") or "--"),
    ]
    gap = 32
    card_w = (bw - 80 - gap * 2) // 3
    for i, (k, v) in enumerate(stats):
        cx0 = x0 + 40 + i * (card_w + gap)
        cx1 = cx0 + card_w
        draw.rounded_rectangle(
            (cx0, stat_y0, cx1, stat_y1),
            radius=22,
            fill=palette["card_fill"],
            outline=palette["card_border"],
            width=2,
        )
        _draw_fitted_lines(
            draw, k, (cx0 + 16, stat_y0 + 22, cx1 - 16, stat_y0 + 68),
            palette["font_path"], 28, palette["muted"], align="center", max_lines=1,
        )
        _draw_fitted_lines(
            draw, v, (cx0 + 16, stat_y0 + 74, cx1 - 16, stat_y1 - 24),
            palette["font_path"], 60, palette["accent"] if i == 0 else palette["text"],
            align="center", max_lines=1, min_size=28,
        )

    # 底部：標籤膠囊
    badges = tpl.get("badges") or []
    if badges:
        pill_font = _load_font(palette["font_path"], 28)
        pill_h = 54
        pill_pad_x = 28
        pill_gap = 20
        widths = [_text_size(draw, b, pill_font)[0] + pill_pad_x * 2 for b in badges]
        total_w = sum(widths) + pill_gap * max(0, len(widths) - 1)
        px = x0 + max(40, (bw - total_w) // 2)
        py = min(y1 - pill_h - 10, stat_y1 + 42)
        for b, pw in zip(badges, widths):
            if px + pw > x1 - 20:
                break
            draw.rounded_rectangle(
                (px, py, px + pw, py + pill_h),
                radius=pill_h // 2,
                fill=palette["card_fill"],
                outline=palette["card_border"],
                width=2,
            )
            _draw_fitted_lines(
                draw, b, (px + 10, py + 4, px + pw - 10, py + pill_h - 4),
                palette["font_path"], 28, palette["text"], align="center", max_lines=1,
            )
            px += pw + pill_gap


def _render_credits_list(
    canvas: Image.Image, draw: ImageDraw.ImageDraw, tpl: dict, palette: dict, *, allow_fetch: bool
) -> None:
    del canvas, allow_fetch
    x0, y0, x1, y1 = SAFE_BOX
    cur_y = y0
    if tpl.get("title"):
        _draw_fitted_lines(
            draw, tpl["title"], (x0, cur_y, x1, cur_y + 70),
            palette["font_path"], 54, palette["text"], max_lines=1,
        )
        cur_y += 74
    if tpl.get("subtitle"):
        _draw_fitted_lines(
            draw, tpl["subtitle"], (x0, cur_y, x1, cur_y + 42),
            palette["font_path"], 28, palette["muted"], max_lines=1,
        )
        cur_y += 48
    cur_y += 20

    entries = [e for e in (tpl.get("entries") or []) if e.get("role") or e.get("value")]
    if not entries:
        return
    cols = 2 if int(tpl.get("columns") or 1) == 2 and len(entries) >= 2 else 1
    bw, bh = x1 - x0, max(120, y1 - cur_y)
    col_gap = 64
    col_w = (bw - col_gap * (cols - 1)) // cols
    per_col = math.ceil(len(entries) / cols)

    row_h = min(84, max(48, bh // max(1, per_col)))
    total_h = row_h * per_col
    start_y = cur_y + max(0, (bh - total_h) // 2)

    for idx, entry in enumerate(entries):
        c = idx // per_col
        r = idx % per_col
        cx0 = x0 + c * (col_w + col_gap) + (60 if cols == 1 else 10)
        cx1 = x0 + c * (col_w + col_gap) + col_w - (60 if cols == 1 else 10)
        ry0 = start_y + r * row_h
        ry1 = ry0 + row_h
        role_w = int((cx1 - cx0) * 0.34)
        _draw_fitted_lines(
            draw, entry.get("role") or "",
            (cx0, ry0 + 6, cx0 + role_w - 16, ry1 - 6),
            palette["font_path"], 34 if cols == 1 else 28, palette["accent"],
            align="right", valign="center", max_lines=1, min_size=18,
        )
        _draw_fitted_lines(
            draw, entry.get("value") or "",
            (cx0 + role_w + 16, ry0 + 6, cx1, ry1 - 6),
            palette["font_path"], 36 if cols == 1 else 30, palette["text"],
            align="left", valign="center", max_lines=1, min_size=18,
        )
        if r < per_col - 1:
            draw.line((cx0, ry1 - 1, cx1, ry1 - 1), fill=palette["divider"], width=1)


def _render_inline_richtext(
    canvas: Image.Image, draw: ImageDraw.ImageDraw, tpl: dict, palette: dict, *, allow_fetch: bool
) -> None:
    x0, y0, x1, y1 = SAFE_BOX
    cur_y = y0
    if tpl.get("title"):
        _draw_fitted_lines(
            draw, tpl["title"], (x0, cur_y, x1, cur_y + 70),
            palette["font_path"], 52, palette["text"], max_lines=1,
        )
        cur_y += 90

    body = str(tpl.get("body") or "")
    if not body.strip():
        return
    font_size = int(tpl.get("font_size") or 40)
    font = _load_font(palette["font_path"], font_size)
    thumb_side = int(round(font_size * 1.45))
    line_h = max(thumb_side + 14, int(round(font_size * 1.65)))
    pad_x = 40
    max_w = (x1 - x0) - pad_x * 2

    assets_by_alias = {
        a["alias"]: a for a in (tpl.get("assets") or []) if a.get("alias")
    }

    # 把每個段落拆成 token 串：("text", char) 或 ("img", Image)
    visual_lines: list[list[tuple[str, Any, int]]] = []
    for para in body.splitlines():
        tokens: list[tuple[str, Any, int]] = []
        pos = 0
        for m in _INLINE_TOKEN_RE.finditer(para):
            before = para[pos:m.start()]
            for ch in before:
                tokens.append(("ch", ch, _text_size(draw, ch, font)[0]))
            tag_type, tag_val = m.group(1), m.group(2).strip()
            if tag_type == "song":
                item = {"image_kind": "song", "song_id": "", "song_name": tag_val, "label": tag_val}
            else:
                a = assets_by_alias.get(tag_val)
                item = a if a else {"image_kind": "song", "song_id": "", "song_name": tag_val, "label": tag_val}
            thumb = _load_item_image(item, thumb_side, thumb_side, palette, allow_fetch=allow_fetch, force_square=True)
            if thumb is not None:
                tokens.append(("img", thumb, thumb.width + 12))
            pos = m.end()
        for ch in para[pos:]:
            tokens.append(("ch", ch, _text_size(draw, ch, font)[0]))

        if not tokens:
            visual_lines.append([])
            continue
        cur_line: list[tuple[str, Any, int]] = []
        cur_w = 0
        for tok in tokens:
            tw = tok[2]
            if cur_line and cur_w + tw > max_w:
                visual_lines.append(cur_line)
                cur_line = [tok]
                cur_w = tw
            else:
                cur_line.append(tok)
                cur_w += tw
        if cur_line:
            visual_lines.append(cur_line)

    avail_h = y1 - cur_y
    total_h = len(visual_lines) * line_h
    draw_y = cur_y + max(0, (avail_h - total_h) // 2)

    for line in visual_lines:
        if draw_y + line_h > y1 + 10:
            break
        line_w = sum(tok[2] for tok in line)
        draw_x = x0 + pad_x + max(0, (max_w - line_w) // 2)
        for kind, payload, tw in line:
            if kind == "ch":
                _, ch_h = _text_size(draw, payload, font)
                draw.text(
                    (draw_x, draw_y + (line_h - ch_h) // 2),
                    payload,
                    font=font,
                    fill=palette["text"],
                )
            else:
                canvas.alpha_composite(
                    payload,
                    (draw_x + 6, draw_y + (line_h - payload.height) // 2),
                )
            draw_x += tw
        draw_y += line_h


# --------------------------------------------------------------------- 對外主入口
def render_oped_template(
    template: dict | None,
    style_cfg: dict | None = None,
    *,
    size: tuple[int, int] = (1920, 1080),
    allow_fetch: bool = True,
) -> Image.Image | None:
    """將 `oped_template` 渲染成透明 RGBA 圖層（預設 1920×1080）。"""
    norm = normalize_oped_template(template)
    if not norm:
        return None

    base = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    draw = ImageDraw.Draw(base)
    palette = _extract_theme_palette(style_cfg)
    kind = norm["kind"]

    if kind == "two_col_showcase":
        _render_two_col_showcase(base, draw, norm, palette, allow_fetch=allow_fetch)
    elif kind == "jacket_grid":
        _render_jacket_grid(base, draw, norm, palette, allow_fetch=allow_fetch)
    elif kind == "player_overview":
        _render_player_overview(base, draw, norm, palette, allow_fetch=allow_fetch)
    elif kind == "credits_list":
        _render_credits_list(base, draw, norm, palette, allow_fetch=allow_fetch)
    elif kind == "inline_richtext":
        _render_inline_richtext(base, draw, norm, palette, allow_fetch=allow_fetch)

    if size != (1920, 1080):
        return base.resize(size, Image.Resampling.LANCZOS)
    return base


def get_template_preview_data_url(
    kind: str,
    style_cfg: dict | None = None,
    *,
    width: int = 320,
) -> str:
    """回傳指定模板的 16:9 預覽縮圖 `data:image/jpeg;base64,...`（依主題快取於記憶體）。"""
    import base64
    from io import BytesIO

    from core.preview import bg_frame_rgba, load_style_config

    cfg = style_cfg if isinstance(style_cfg, dict) else load_style_config(None)
    theme_name = str(cfg.get("themes") or "default")
    cache_key = (str(kind or "none"), theme_name, int(width))
    cached = _THUMB_CACHE.get(cache_key)
    if cached:
        return cached

    canvas = Image.new("RGBA", (1920, 1080), (18, 22, 32, 255))
    try:
        bg_im = bg_frame_rgba(cfg)
        if bg_im is not None:
            canvas.alpha_composite(bg_im.convert("RGBA").resize((1920, 1080), Image.Resampling.LANCZOS))
    except Exception:
        pass

    intro_theme = theme_name[7:] if theme_name.startswith("custom_") else theme_name
    intro_bg = _resolve_asset_dir("Base", "intro", intro_theme, "IntroBase.png")
    if is_artifact_valid(intro_bg):
        try:
            with Image.open(intro_bg) as ib:
                canvas.alpha_composite(ib.convert("RGBA").resize((1920, 1080), Image.Resampling.LANCZOS))
        except Exception:
            pass

    if kind in TEMPLATE_KINDS:
        tpl_img = render_oped_template(
            default_template_data(kind), cfg, allow_fetch=False,
        )
        if tpl_img is not None:
            canvas.alpha_composite(tpl_img)
    else:
        draw = ImageDraw.Draw(canvas)
        palette = _extract_theme_palette(cfg)
        _draw_fitted_lines(
            draw, "純文字介紹頁\nPlain Text", SAFE_BOX,
            palette["font_path"], 64, palette["muted"],
            align="center", valign="center", max_lines=2,
        )

    out_w = max(120, int(width))
    out_h = max(68, int(round(out_w * 9 / 16)))
    thumb = canvas.convert("RGB").resize((out_w, out_h), Image.Resampling.LANCZOS)
    buf = BytesIO()
    thumb.save(buf, "JPEG", quality=80, optimize=True)
    data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    _THUMB_CACHE[cache_key] = data_url
    return data_url


__all__ = [
    "TEMPLATE_KINDS",
    "TEMPLATE_SCHEMA_VERSION",
    "SAFE_BOX",
    "search_songs_for_template",
    "lookup_song_for_template",
    "resolve_song_jacket_path",
    "normalize_oped_template",
    "prefill_player_overview",
    "default_template_data",
    "template_render_signature",
    "render_oped_template",
    "get_template_preview_data_url",
]
