"""
从官方主页检测日服 / 国际服当前版本，拉取 db.chunirec.net 日服全曲库，
并结合 Google 定数表同步日服 / 国际服定数与新曲补充。

core 模块（2026-12-08 由旧 `utils/SheetConstantSync.py` 搬入）：只用标准库
（csv/io/json/os/re/unicodedata/urllib.request/datetime），不 import streamlit、
nicegui 或 utils，因此 core 与 cli 都能直接 import 它。

数据文件路径常量（SHEET_META_PATH 等）都是「相对数据根」的路径，函数也保留
base_dir="." 参数按原样拼接；旧版靠「进场先 chdir 到数据根」成立，cli 的
_DataRoot 会做这一步，单独调用时由调用方自己 enter_data_root。函数签名与原注释
未改，方便和旧档对照。
"""

import csv
import io
import json
import os
import re
import unicodedata
import urllib.request
from datetime import datetime

SPREADSHEET_ID = "1XK3_hjMlJk1YXLMRbSNAnZdVrGh986Qp5X0rXc2qSHQ"
JP_OFFICIAL_URL = "https://chunithm.sega.jp/"
INT_OFFICIAL_URL = "https://chunithm.sega.com/"
CHUNIREC_JP_URL = "https://static.chunisupport.net/compat/reiwa/1/chunirec_all.json"
KICHI_CHANGES_URL = "https://chuni.kichi2004.jp/changes"
MIRROR_URL_ENV = "CHUGEN_MIRROR_URL"
DEFAULT_MIRROR_URL = "https://chuni-data-mirror.oss-cn-hongkong.aliyuncs.com/chunithm/"
MIRROR_MANIFEST_NAME = "manifest.json"
MIRROR_JP_SONGS_NAME = "jp_songs_info.json"
MIRROR_INTL_SONGS_NAME = "intl_songs_info.json"
MIRROR_SHEET_CONSTANTS_NAME = "sheet_constants.json"

SHEET_META_PATH = os.path.join("music_datasets", "sheet_sync_meta.json")
SHEET_NEW_SONGS_PATH = os.path.join("music_datasets", "sheet_new_songs.json")
LEVEL_OVERRIDE_PATH = os.path.join("music_datasets", "level_override.json")
CONST_HISTORY_PATH = os.path.join("music_datasets", "const_history.json")
SONG_ALIASES_PATH = os.path.join("music_datasets", "song_aliases.json")
INTL_MUSIC_PATH = os.path.join("music_datasets", "intl_songs_info.json")
JP_MUSIC_PATH = os.path.join("music_datasets", "jp_songs_info.json")

DEFAULT_SONG_ALIASES = {
    "groups": [
        ['ピアノ協奏曲第1番"蠍火"', 'ピアノ協奏曲第１番”蠍火”'],
        ['ÅMARA(大未来電脳)', 'ÅMARA (大未来電脳)'],
        ['雷切 -RAIKIRI-', '雷切-RAIKIRI-'],
        ['おいでよ！高須らいむランド', 'おいでよ！ 高須らいむランド'],
        ['アイデンティティ (104期NEW Ver.)', 'アイデンティティ（104期NEW Ver.）'],
        ['ナイト・オブ・ナイツ(かめりあ\'s "ワンス・アポン・ア・ナイト"Remix)', 'ナイト・オブ・ナイツ (かめりあ’s“ワンス・アポン・ア・ナイト”Remix)'],
        ['Nyan cat', 'Nyan Cat'],
        ['†渚の小悪魔ラヴリィ〜レイディオ†', '†渚の小悪魔ラヴリィ～レイディオ†'],
        ['Satellite System ft. Diana Chiaki', 'Satellite System ft.Diana Chiaki'],
        ['Iudicium "Apocalypsis Mix"', 'Iudicium “Apocalypsis Mix”'],
        ['幾四音 -Ixion-', '幾四音-Ixion-'],
        ['DA’AT -The First Seeker of Souls-', "DA'AT -The First Seeker of Souls-"],
        ['We Are Us (IOSYS TRAX Remix)', 'We Are Us(IOSYS TRAX Remix)'],
        ['本能的Survivor', '本能的 Survivor'],
        ['One With One (Eden Ver.)', 'One with One (Eden ver.)'],
        ['Reach for the Stars', 'Reach For The Stars'],
        ['Surprising Thanks!! (Crazy:B Ver.)', 'Surprising Thanks!! (Crazy:B ver.)'],
        ['KNOT (104期 Ver.)', 'KNOT（104期Ver.）'],
        ['眩耀夜行 (104期 Ver.)', '眩耀夜行（104期Ver.）'],
        ['いただきバベル(Prod.ケンモチヒデフミ)', 'いただきバベル (Prod. ケンモチヒデフミ)'],
        ['ONLY YOUR STARS! (Trickstar Ver.)', 'ONLY YOUR STARS!（Trickstar Ver.）'],
        ['Breaking Dawn(feat.棗いつき)', 'Breaking Dawn (feat. 棗いつき)'],
        ['you (vocal)', 'you (Vocal)'],
        ['SQUAD-phvntom-', 'SQUAD-Phvntom-'],
        ['BRAND NEW STARS!! (ALKALOID Ver.)', 'BRAND NEW STARS!! (ALKALOID ver.)'],
        ['Bad Apple!! feat.nomico(REDALiCE Remix)', 'Bad Apple!! feat.nomico (REDALiCE Remix)'],
        ['スン(マイル)フラワー〜Sun(Mile)Flower', 'スン(マイル)フラワー～Sun(Mile)Flower'],
        ['君と夏色っ！～わんダフルバケーション〜', '君と夏色っ！～わんダフルバケーション～'],
        ['妖々跋扈～Who done it!!!', '妖々跋扈\u3000～ Who done it！！！'],
        ['Help me, ERINNNNNN!! (Band Ver.)', 'Help me, ERINNNNNN!!（Band ver.）'],
    ],
    "alias_to_canonical": {},
}

DIFF_ABBR = {
    "BAS": "BASIC",
    "ADV": "ADVANCED",
    "EXP": "EXPERT",
    "MAS": "MASTER",
    "ULT": "ULTIMA",
    "WE": "WORLD'S END",
}

# 曲庫落盤標準（meta + data）使用的難度縮寫鍵；WORLD'S END 以 WE 表示。
_SONG_LABEL_BY_ABBR = {
    "BAS": "BASIC",
    "ADV": "ADVANCED",
    "EXP": "EXPERT",
    "MAS": "MASTER",
    "ULT": "ULTIMA",
    "WE": "WORLD'S END",
}
_SONG_ABBR_BY_LABEL = {
    "BASIC": "BAS",
    "ADVANCED": "ADV",
    "EXPERT": "EXP",
    "MASTER": "MAS",
    "ULTIMA": "ULT",
    "WORLD'S END": "WE",
    "WE": "WE",
}
_SONG_LEGACY_TOP_FIELDS = {
    "id", "idx", "title", "artist", "genre", "release", "bpm", "img",
    "version", "deleted", "difficulty", "data", "meta",
}


def to_song_diff_abbr(key):
    """把難度鍵（縮寫或全名，不分大小寫）正規化成曲庫標準縮寫；認不出回空字串。"""
    text = str(key or "").strip().upper()
    if not text:
        return ""
    if text in _SONG_LABEL_BY_ABBR:
        return text
    return _SONG_ABBR_BY_LABEL.get(text, "")


def to_song_diff_label(key):
    """把難度鍵（縮寫或全名）正規化成完整標籤（BASIC／MASTER／WORLD'S END）。"""
    text = str(key or "").strip().upper()
    if not text:
        return ""
    if text in _SONG_LABEL_BY_ABBR:
        return _SONG_LABEL_BY_ABBR[text]
    return text


def _song_meta_view(song):
    """讀曲目 meta；舊式扁平國際服 {title, difficulty} 沒有 meta，從頂層欄位組出。"""
    if not isinstance(song, dict):
        return {}
    meta = song.get("meta")
    if isinstance(meta, dict) and meta:
        return meta
    return {k: song[k] for k in (
        "id", "idx", "title", "artist", "genre", "release", "bpm", "img",
        "version", "deleted",
    ) if k in song}


def song_entry_title(song):
    return str(_song_meta_view(song).get("title") or "").strip()


def song_entry_artist(song):
    return str(_song_meta_view(song).get("artist") or "").strip()


def song_entry_version(song):
    return str(_song_meta_view(song).get("version") or "").strip()


def song_entry_idx(song):
    """普通曲回官方 SONGID；WE 為 None。"""
    idx = _song_meta_view(song).get("idx")
    if idx is None or str(idx).strip() == "":
        return None
    return str(idx).strip()


def song_entry_id(song):
    sid = _song_meta_view(song).get("id")
    if sid is None or str(sid).strip() == "":
        return None
    return str(sid).strip()


def song_entry_deleted(song):
    return bool(_song_meta_view(song).get("deleted", False))


def song_entry_is_we(song):
    """是否 WORLD'S END 曲目（無官方 SONGID、帶 WE 譜面或標題 genre 為 WORLD'S END）。"""
    meta = _song_meta_view(song)
    if meta.get("we") is True or str(meta.get("genre") or "").strip().upper() == "WORLD'S END":
        return True
    data = song.get("data") if isinstance(song, dict) else None
    if isinstance(data, dict) and any(to_song_diff_abbr(k) == "WE" for k in data):
        return True
    difficulty = song.get("difficulty") if isinstance(song, dict) else None
    if isinstance(difficulty, dict) and any(to_song_diff_abbr(k) == "WE" for k in difficulty):
        return True
    return False


def _normalize_const(value):
    """把 const 值轉成 float；無法解析回 None。保留 0.0，不把刪曲改成 0.0 是資料責任。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_diff_entry(value):
    if isinstance(value, dict):
        entry = dict(value)
        for field in ("const", "level"):
            if field in entry:
                num = _normalize_const(entry[field])
                if num is not None:
                    entry[field] = num
        return entry
    const = _normalize_const(value)
    if const is None:
        return None
    return {"level": 0.0, "const": const, "maxcombo": 0, "is_const_unknown": 0}


def normalize_song_entry(song):
    """把一筆曲目正規化成標準 `meta + data`（縮寫難度鍵）結構。

    相容三種既有落盤形態：
    - 新制 `{meta, data: {BAS/ADV/...}}`
    - 舊日服 `{meta, data: {BASIC/ADVANCED/...}}`
    - 舊國際服 `{id, title, difficulty: {BASIC: "4.0", ...}}`
    """
    if not isinstance(song, dict):
        return None
    meta_in = song.get("meta")
    if isinstance(meta_in, dict) and meta_in:
        meta = dict(meta_in)
    else:
        meta = {k: song[k] for k in (
            "id", "idx", "title", "artist", "genre", "release", "bpm", "img",
            "version", "deleted",
        ) if k in song}
        # 舊式扁平國際服的 id 就是官方 SONGID，等價於新制的 meta.idx。
        if not meta.get("idx") and meta.get("id") not in (None, ""):
            meta["idx"] = str(meta["id"])
    if "idx" not in meta:
        meta["idx"] = None
    meta["deleted"] = bool(meta.get("deleted", False))

    result = {k: v for k, v in song.items() if k not in _SONG_LEGACY_TOP_FIELDS}
    result["meta"] = meta

    data = {}
    raw_data = song.get("data")
    if isinstance(raw_data, dict):
        for key, value in raw_data.items():
            abbr = to_song_diff_abbr(key)
            if not abbr:
                continue
            entry = _normalize_diff_entry(value)
            if entry is not None:
                data[abbr] = entry
    raw_difficulty = song.get("difficulty")
    if isinstance(raw_difficulty, dict):
        # 標準 meta + data 優先，只在缺該難度時才用舊式 difficulty 補。
        for key, value in raw_difficulty.items():
            abbr = to_song_diff_abbr(key)
            if not abbr or abbr in data:
                continue
            entry = _normalize_diff_entry(value)
            if entry is not None:
                data[abbr] = entry
    result["data"] = data
    return result


def normalize_song_library(songs):
    result = []
    for song in songs or []:
        entry = normalize_song_entry(song)
        if entry is not None:
            result.append(entry)
    return result


def _song_entry_key(song):
    """合併對齊鍵：meta.idx 優先，次 meta.id，無 ID 才用區分大小寫的精確曲名＋是否 WE。"""
    meta = _song_meta_view(song)
    idx = meta.get("idx")
    if idx is not None and str(idx).strip() != "":
        return ("idx", str(idx).strip())
    sid = meta.get("id")
    if sid is not None and str(sid).strip() != "":
        return ("id", str(sid).strip())
    return ("title", str(meta.get("title") or ""), song_entry_is_we(song))


def _merge_song_entry(local, upstream):
    merged = dict(local)
    merged.update({k: v for k, v in upstream.items() if k not in ("meta", "data")})
    meta = dict(local.get("meta") or {})
    meta.update(upstream.get("meta") or {})
    # 上游明確標 deleted 的沿用；上游現役曲目（true 不存在／false）一律平成 false。
    meta["deleted"] = bool((upstream.get("meta") or {}).get("deleted", False))
    merged["meta"] = meta
    # 上游資料是權威版本：整份 data 換成上游（含刪曲保留的最後定數）。
    merged["data"] = dict(upstream.get("data") or {})
    return merged


def merge_song_library(existing_songs, upstream_songs):
    """本機既有曲庫與上游同源曲庫增量合併（輸出標準 meta + data 縮寫鍵格式）。

    - 上游存在的曲目更新並標 `meta.deleted = false`（上游本身標 true 的已刪曲保留 true）。
    - 本機既有但上游消失的曲目整筆保留原定數，並標 `meta.deleted = true`。
    - 對齊用 `meta.idx`／`meta.id`，沒有 ID 才退回精確曲名（區分大小寫）＋是否 WE，
      避免 `FLOWER`／`Flower` 與多首 `RANDOM【分】` 互相覆蓋。
    """
    existing_norm = normalize_song_library(existing_songs)
    upstream_norm = normalize_song_library(upstream_songs)

    by_idx, by_id, by_title = {}, {}, {}
    for pos, entry in enumerate(existing_norm):
        meta = _song_meta_view(entry)
        idx = meta.get("idx")
        if idx is not None and str(idx).strip() != "":
            by_idx.setdefault(str(idx).strip(), []).append(pos)
        sid = meta.get("id")
        if sid is not None and str(sid).strip() != "":
            by_id.setdefault(str(sid).strip(), []).append(pos)
        title_key = (str(meta.get("title") or ""), song_entry_is_we(entry))
        by_title.setdefault(title_key, []).append(pos)

    used = set()

    def _take(bucket, key):
        for pos in bucket.get(key, ()):
            if pos not in used:
                used.add(pos)
                return existing_norm[pos]
        return None

    def _has_any_id(entry):
        meta = _song_meta_view(entry)
        return bool(
            (meta.get("idx") is not None and str(meta.get("idx")).strip() != "")
            or (meta.get("id") is not None and str(meta.get("id")).strip() != "")
        )

    def _take_title_bucket(title_key, upstream):
        for pos in by_title.get(title_key, ()):
            if pos in used:
                continue
            local = existing_norm[pos]
            # 兩邊都有 ID 卻對不上時，同名只是巧合（例如不同曲的 FLOWER／Flower 系列），
            # 只有至少一邊沒有 ID 才退回精確曲名＋是否 WE 對齊。
            if _has_any_id(local) and _has_any_id(upstream):
                continue
            used.add(pos)
            return local
        return None

    merged = []
    for upstream in upstream_norm:
        meta = _song_meta_view(upstream)
        idx = meta.get("idx")
        sid = meta.get("id")
        title_key = (str(meta.get("title") or ""), song_entry_is_we(upstream))
        local = None
        if idx is not None and str(idx).strip() != "":
            local = _take(by_idx, str(idx).strip())
        if local is None and sid is not None and str(sid).strip() != "":
            local = _take(by_id, str(sid).strip())
        if local is None:
            local = _take_title_bucket(title_key, upstream)
        if local is not None:
            merged.append(_merge_song_entry(local, upstream))
        else:
            merged.append(upstream)
    for pos, local in enumerate(existing_norm):
        if pos in used:
            continue
        kept = dict(local)
        meta = dict(local.get("meta") or {})
        meta["deleted"] = True
        kept["meta"] = meta
        merged.append(kept)
    return normalize_song_library(merged)


def song_const_for_diff(song, diff):
    """讀取曲目某難度的定數：優先標準 meta + data，向下相容舊式 title/difficulty。

    `diff` 可傳完整難度名（MASTER）、縮寫（MAS）或 0–4 難度索引。
    """
    if not isinstance(song, dict):
        return None
    if isinstance(diff, int) or (isinstance(diff, str) and diff.strip().isdigit()):
        idx = int(diff)
        label = {0: "BASIC", 1: "ADVANCED", 2: "EXPERT", 3: "MASTER", 4: "ULTIMA",
                 5: "WORLD'S END"}.get(idx)
        if not label:
            return None
    else:
        label = to_song_diff_label(diff)
    if not label:
        return None
    abbr = _SONG_ABBR_BY_LABEL.get(label)
    data = song.get("data")
    if isinstance(data, dict):
        keys = [k for k in (abbr, label) if k]
        # data 可能是舊制全名鍵或新制縮寫鍵；大小寫都試。
        lowered = {str(k).strip().upper(): k for k in data}
        for cand in keys:
            actual = lowered.get(cand.upper())
            if actual is not None:
                value = data[actual]
                if isinstance(value, dict):
                    return _normalize_const(value.get("const"))
                return _normalize_const(value)
    difficulty = song.get("difficulty")
    if isinstance(difficulty, dict):
        lowered = {str(k).strip().upper(): k for k in difficulty}
        for cand in (label, abbr):
            if not cand:
                continue
            actual = lowered.get(cand.upper())
            if actual is not None:
                value = difficulty[actual]
                if isinstance(value, dict):
                    return _normalize_const(value.get("const"))
                return _normalize_const(value)
    return None


def iter_song_consts(song):
    """逐個難度回傳 (完整難度名, 定數)：優先標準 meta + data，缺才讀舊式 difficulty。"""
    if not isinstance(song, dict):
        return
    seen = set()
    data = song.get("data")
    if isinstance(data, dict):
        for key, value in data.items():
            label = to_song_diff_label(key)
            if not label:
                continue
            val = _normalize_const(value.get("const")) if isinstance(value, dict) else _normalize_const(value)
            if val is None:
                continue
            seen.add(label)
            yield label, val
    difficulty = song.get("difficulty")
    if isinstance(difficulty, dict):
        for key, value in difficulty.items():
            label = to_song_diff_label(key)
            if not label or label in seen:
                continue
            val = _normalize_const(value.get("const")) if isinstance(value, dict) else _normalize_const(value)
            if val is None:
                continue
            seen.add(label)
            yield label, val

_VERSION_ALIAS = {
    "XVRSX": "XVERSEX",
    "XVRS": "XVERSE",
    "LMNSP": "LUMINOUSPLUS",
    "LMNS": "LUMINOUS",
    "SUNP": "SUNPLUS",
    "NEWP": "NEWPLUS",
    "MATEP": "MATEPLUS",
    "MATE+": "MATEPLUS",
}

_SKIP_TAB_KEYWORDS = ("レート計算", "定数変動", "シート")
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chuni-B50-Studio/2.0"


def _http_get_text(url, timeout=15, encoding="utf-8"):
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", None)
        if status is None:
            getcode = getattr(resp, "getcode", None)
            if callable(getcode):
                try:
                    status = getcode()
                except Exception:
                    status = None
        if status is not None and int(status) != 200:
            raise ValueError(f"HTTP {status}: {url}")
        return resp.read().decode(encoding, errors="replace")


def _normalize_mirror_base(url):
    """归一化镜像根地址，空值返回空字串（代表停用镜像）。"""
    text = str(url or "").strip()
    if not text:
        return ""
    return text if text.endswith("/") else text + "/"


def _mirror_base_url():
    """读取当前镜像根地址；环境变量未设置走默认，设为空白则停用。"""
    return _normalize_mirror_base(os.environ.get(MIRROR_URL_ENV, DEFAULT_MIRROR_URL))


def _norm_ver(name):
    """归一化版本号（忽略空格/连字符，并映射表格缩写）。"""
    if not name:
        return ""
    cleaned = re.sub(r"[\s\-_]+", "", str(name).upper())
    return _VERSION_ALIAS.get(cleaned, cleaned)


def _norm_title(title):
    """用于精确曲名未命中时的兜底比对（统一 NFKC/引号/波浪号/大小写/空白）。"""
    if not title:
        return ""
    s = unicodedata.normalize("NFKC", str(title))
    s = (
        s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2033", '"')
         .replace("\u2018", "'").replace("\u2019", "'").replace("\u2032", "'")
         .replace("\u301c", "~").replace("\uff5e", "~")
    )
    return re.sub(r"\s+", " ", s).strip().lower()


def _compact_title(title):
    """去除所有空白后的归一化曲名，解决括号/连字符前后空格差异。"""
    norm = _norm_title(title)
    return re.sub(r"\s+", "", norm) if norm else ""


def load_song_aliases(base_dir="."):
    """加载并合并默认与本地曲名别名表，返回 {key: [equivalent_titles...]} 索引。"""
    alias_path = os.path.join(base_dir, SONG_ALIASES_PATH)
    groups = [list(g) for g in DEFAULT_SONG_ALIASES["groups"]]
    a2c = dict(DEFAULT_SONG_ALIASES["alias_to_canonical"])

    if os.path.exists(alias_path):
        try:
            with open(alias_path, encoding="utf-8") as f:
                local = json.load(f)
            if isinstance(local, dict):
                for g in local.get("groups") or []:
                    if isinstance(g, list) and len(g) >= 2 and g not in groups:
                        groups.append(g)
                for k, v in (local.get("alias_to_canonical") or {}).items():
                    if k and v:
                        a2c[k] = v
        except Exception:
            pass
    else:
        try:
            _atomic_write_json(alias_path, DEFAULT_SONG_ALIASES)
        except Exception:
            pass

    all_groups = list(groups)
    for alias, canon in a2c.items():
        all_groups.append([alias, canon])

    equiv_map = {}
    for g in all_groups:
        cleaned = [str(x).strip() for x in g if x and str(x).strip()]
        if len(cleaned) < 2:
            continue
        for item in cleaned:
            for key in (item, _norm_title(item), _compact_title(item)):
                if not key:
                    continue
                bucket = equiv_map.setdefault(key, [])
                for cand in cleaned:
                    if cand not in bucket:
                        bucket.append(cand)
    return equiv_map


def _parse_float(raw):
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return round(float(text), 1)
    except ValueError:
        return None


def _atomic_write_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def detect_official_versions(timeout=15):
    """抓取日服与国际服官网，判断各自当前版本及两服是否同版。"""
    jp_version = None
    int_version = None
    int_launch_date = None
    errors = []

    try:
        jp_html = _http_get_text(JP_OFFICIAL_URL, timeout=timeout)
        title_m = re.search(r"<title[^>]*>(.*?)</title>", jp_html, re.S | re.I)
        if title_m:
            ver_m = re.search(
                r"CHUNITHM\s+([A-Za-z0-9\-+]+(?:\s+PLUS)?)",
                title_m.group(1),
                re.I,
            )
            if ver_m:
                jp_version = ver_m.group(1).strip()
    except Exception as exc:
        errors.append(f"JP官网抓取失败: {exc}")

    try:
        int_html = _http_get_text(INT_OFFICIAL_URL, timeout=timeout)
        launches = re.findall(
            r"(\d{4}\.\d{2}\.\d{2})\s*</p>\s*<p[^>]*top--update__text[^>]*>\s*"
            r"CHUNITHM\s+([A-Za-z0-9\-+]+(?:\s+PLUS)?)\s+International\s+Version\s+is\s+launched!",
            int_html,
            re.S | re.I,
        )
        if launches:
            launches.sort(key=lambda item: item[0])
            int_launch_date, int_version = launches[-1][0].strip(), launches[-1][1].strip()
        else:
            fallback_m = re.search(
                r"The\s+New\s+Elements\s+in.*?CHUNITHM\s+([A-Za-z0-9\-+]+(?:\s+PLUS)?)",
                int_html,
                re.S | re.I,
            )
            if fallback_m:
                int_version = fallback_m.group(1).strip()
    except Exception as exc:
        errors.append(f"国际服官网抓取失败: {exc}")

    same_version = bool(
        jp_version and int_version and _norm_ver(jp_version) == _norm_ver(int_version)
    )
    return {
        "jp_version": jp_version,
        "int_version": int_version,
        "int_launch_date": int_launch_date,
        "same_version": same_version,
        "errors": errors,
    }


def fetch_sheet_tabs(spreadsheet_id=SPREADSHEET_ID, timeout=20):
    """读取 Google 试算表 htmlview 中内嵌的分页列表 [(gid, name), ...]。"""
    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/htmlview"
    html = _http_get_text(url, timeout=timeout)
    return [(gid, name) for name, gid in re.findall(r'name:\s*"([^"]+)"[^\}]+?gid:\s*"([0-9]+)"', html)]


def parse_sheet_constants(spreadsheet_id=SPREADSHEET_ID, timeout=20):
    """解析试算表内所有定数分页，返回 prev_map / curr_map / genre_map 与对应列名。"""
    tabs = fetch_sheet_tabs(spreadsheet_id=spreadsheet_id, timeout=timeout)
    prev_col = None
    curr_col = None
    prev_map = {}
    curr_map = {}
    genre_map = {}
    new_song_charts = {}
    tabs_parsed = []

    for gid, name in tabs:
        if any(kw in name for kw in _SKIP_TAB_KEYWORDS):
            continue
        csv_url = (
            f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}"
            f"/export?format=csv&gid={gid}"
        )
        text = _http_get_text(csv_url, timeout=timeout, encoding="utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))

        hdr_idx = None
        for idx, row in enumerate(rows[:10]):
            stripped = [c.strip() for c in row]
            if "曲名" in stripped and "譜面" in stripped:
                hdr_idx = idx
                break
        if hdr_idx is None:
            continue

        hdr = rows[hdr_idx]
        blocks = []
        for c in range(len(hdr) - 4):
            if hdr[c].strip() == "曲名" and hdr[c + 1].strip() == "譜面":
                col3 = hdr[c + 3].strip()
                col4 = hdr[c + 4].strip()
                is_new_only = (col3 == "表示Lv" and col4 == "定数")
                if not is_new_only and col3 and col4:
                    prev_col = prev_col or col3
                    curr_col = curr_col or col4
                blocks.append((c, is_new_only))

        if not blocks:
            continue
        tabs_parsed.append(name)

        for row in rows[hdr_idx + 1:]:
            for c, is_new_only in blocks:
                if c + 4 >= len(row):
                    continue
                title = row[c].strip()
                diff = DIFF_ABBR.get(row[c + 1].strip().upper())
                if not title or not diff:
                    continue
                genre = row[c + 2].strip() if c + 2 < len(row) else ""
                if genre and title not in genre_map:
                    genre_map[title] = genre
                if is_new_only:
                    val = _parse_float(row[c + 4])
                    if val is not None:
                        curr_map.setdefault(title, {}).setdefault(diff, val)
                    diffs_list = new_song_charts.setdefault(title, [])
                    if diff not in diffs_list:
                        diffs_list.append(diff)
                else:
                    pv = _parse_float(row[c + 3])
                    cv = _parse_float(row[c + 4])
                    if pv is not None:
                        prev_map.setdefault(title, {})[diff] = pv
                    if cv is not None:
                        curr_map.setdefault(title, {})[diff] = cv

    return {
        "prev_col": prev_col,
        "curr_col": curr_col,
        "prev_map": prev_map,
        "curr_map": curr_map,
        "genre_map": genre_map,
        "new_song_charts": new_song_charts,
        "tabs_parsed": tabs_parsed,
        "source": "sheet",
    }


def _deref_nuxt_devalue(arr, idx, _cache=None):
    """按 Nuxt 3 devalue 规则解引用单层节点（不递归解引用基础类型整数）。"""
    if _cache is None:
        _cache = {}
    if not isinstance(idx, int) or idx < 0 or idx >= len(arr):
        return idx
    if idx in _cache:
        return _cache[idx]
    node = arr[idx]
    if isinstance(node, list):
        if (
            len(node) == 2
            and isinstance(node[0], str)
            and node[0] in ("ShallowReactive", "Reactive", "Ref", "ShallowRef", "EmptyRef")
        ):
            res = _deref_nuxt_devalue(arr, node[1], _cache)
            _cache[idx] = res
            return res
        res = []
        _cache[idx] = res
        for x in node:
            res.append(_deref_nuxt_devalue(arr, x, _cache))
        return res
    if isinstance(node, dict):
        res = {}
        _cache[idx] = res
        for k, v in node.items():
            res[k] = _deref_nuxt_devalue(arr, v, _cache)
        return res
    return node


def parse_kichi_changes_html(html):
    """解析 chuni.kichi2004.jp/changes 页面中的 __NUXT_DATA__ 定数变化表。"""
    m = re.search(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', html or "", re.S)
    if not m:
        raise ValueError("kichi2004 页面缺少 __NUXT_DATA__ 载荷")
    arr = json.loads(m.group(1))
    if not isinstance(arr, list) or not arr:
        raise ValueError("kichi2004 __NUXT_DATA__ 格式异常")

    container_idx = None
    for i, item in enumerate(arr):
        if isinstance(item, dict) and {"from", "to", "rows", "versions"}.issubset(item.keys()):
            container_idx = i
            break
    if container_idx is None:
        raise ValueError("kichi2004 页面未找到定数对比容器")

    cache = {}
    container = _deref_nuxt_devalue(arr, container_idx, cache)
    versions = container.get("versions") or []
    ver_name_by_id = {}
    version_releases = []
    for v in versions:
        if isinstance(v, dict) and v.get("id") is not None and v.get("name"):
            vname = str(v["name"]).strip()
            ver_name_by_id[v["id"]] = vname
            rdate = str(v.get("releaseDate") or "").strip()[:10]
            if rdate:
                version_releases.append((rdate, vname))
    version_releases.sort(key=lambda x: x[0])

    from_id = container.get("from")
    to_id = container.get("to")
    prev_col = ver_name_by_id.get(from_id) or str(from_id or "")
    curr_col = ver_name_by_id.get(to_id) or str(to_id or "")

    valid_diffs = set(DIFF_ABBR.values())
    prev_map = {}
    curr_map = {}
    genre_map = {}
    changes = []

    for row in container.get("rows") or []:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        raw_diff = str(row.get("difficulty") or "").strip().upper()
        diff = DIFF_ABBR.get(raw_diff, raw_diff)
        if not title or diff not in valid_diffs:
            continue
        genre = str(row.get("genre") or "").strip()
        if genre and title not in genre_map:
            genre_map[title] = genre
        pv = _parse_float(row.get("oldConstant"))
        cv = _parse_float(row.get("newConstant"))
        if pv is not None:
            prev_map.setdefault(title, {})[diff] = pv
        if cv is not None:
            curr_map.setdefault(title, {})[diff] = cv
        if pv is not None and cv is not None and abs(cv - pv) >= 1e-6:
            changes.append((title, diff, prev_col, curr_col, pv, cv))

    if not prev_map and not curr_map:
        raise ValueError("kichi2004 定数变化表为空")

    return {
        "prev_col": prev_col,
        "curr_col": curr_col,
        "prev_map": prev_map,
        "curr_map": curr_map,
        "genre_map": genre_map,
        "new_song_charts": {},
        "tabs_parsed": [f"kichi:{prev_col}->{curr_col}"],
        "changes": changes,
        "version_releases": version_releases,
        "source": "kichi",
    }


def _kichi_ver_to_tag(vname):
    """将 kichi2004 版本名归一化为 jp_songs_info 惯用版本标签。"""
    s = str(vname or "").strip()
    if not s:
        return ""
    if s.upper() == "CHUNITHM":
        return "無印"
    if s.upper() == "CHUNITHM PLUS":
        return "PLUS"
    if s.upper() == "PARADISE LOST":
        return "PARADISE×"
    if s.upper().endswith(" PLUS"):
        return s[:-5].strip() + "+"
    return s


def _infer_version_from_release(release_date, version_releases):
    """根据曲目发售日与版本发售日阶梯反推所属版本标签。"""
    rd = str(release_date or "").strip()[:10]
    if not rd or not version_releases:
        return ""
    matched = ""
    for vdate, vname in version_releases:
        if vdate <= rd:
            matched = vname
        else:
            break
    return _kichi_ver_to_tag(matched) if matched else ""


def fetch_kichi_changes(url=KICHI_CHANGES_URL, timeout=25):
    """抓取并解析 chuni.kichi2004.jp/changes 定数变化表。"""
    html = _http_get_text(url, timeout=timeout, encoding="utf-8")
    return parse_kichi_changes_html(html)


def _convert_chunirec_songs(songs, existing_jp_songs=None):
    """把 ChuniSupport 曲库转成 chu-gen-v2 本地标准 meta + data（缩写难度键）结构。"""
    version_by_id = {}
    version_by_title = {}
    aliases_by_id = {}
    aliases_by_title = {}
    for s in existing_jp_songs or []:
        meta = _song_meta_view(s)
        sid = str(meta.get("id") or meta.get("idx") or "")
        title = str(meta.get("title") or "")
        ver = meta.get("version")
        aliases = s.get("aliases")
        if ver:
            if sid:
                version_by_id[sid] = ver
            if title:
                version_by_title[title] = ver
        if aliases:
            if sid:
                aliases_by_id[sid] = aliases
            if title:
                aliases_by_title[title] = aliases

    result = []
    for song in songs:
        entry = normalize_song_entry(song)
        if entry is None:
            continue
        meta = entry["meta"]
        sid = str(meta.get("id") or meta.get("idx") or "")
        title = str(meta.get("title") or "")
        if not meta.get("version"):
            preserved_ver = version_by_id.get(sid) or version_by_title.get(title)
            if preserved_ver:
                meta["version"] = preserved_ver
        aliases = song.get("aliases") or aliases_by_id.get(sid) or aliases_by_title.get(title) or []
        entry["aliases"] = aliases
        result.append(entry)
    return result


def fetch_chunirec_jp_db(existing_jp_songs=None, timeout=25):
    """直接从 chunirec 导出的日服资料库拉取全曲目并保留既有的 version/aliases 字段。"""
    text = _http_get_text(CHUNIREC_JP_URL, timeout=timeout, encoding="utf-8-sig")
    raw = json.loads(text)
    if isinstance(raw, list):
        songs = raw
    elif isinstance(raw, dict):
        songs = raw.get("songs", [])
    else:
        songs = []
    if not isinstance(songs, list) or not songs:
        raise ValueError("chunirec 日服曲库返回为空或格式异常")
    return _convert_chunirec_songs(songs, existing_jp_songs)


def fetch_mirror_manifest(base_url=None, timeout=15):
    """读取 OSS manifest.json，回传版本、更新时间与曲目数（替代旧 Worker meta）。"""
    base = _normalize_mirror_base(base_url) if base_url is not None else _mirror_base_url()
    if not base:
        raise ValueError("未设置镜像根地址")
    text = _http_get_text(
        base + MIRROR_MANIFEST_NAME, timeout=timeout, encoding="utf-8"
    )
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("镜像 manifest 格式异常（应为 JSON 对象）")
    jp_version = str(raw.get("jp_version") or "").strip() or None
    int_version = str(raw.get("int_version") or "").strip() or None
    if not jp_version or not int_version:
        raise ValueError("镜像 manifest 缺少 jp_version 或 int_version")
    same_raw = raw.get("same_version")
    if isinstance(same_raw, bool):
        same_version = same_raw
    else:
        same_version = _norm_ver(jp_version) == _norm_ver(int_version)
    def _count(key):
        try:
            value = raw.get(key)
            return int(value) if value is not None and str(value).strip() != "" else None
        except (TypeError, ValueError):
            return None

    updated_at = str(raw.get("updated_at") or raw.get("updated") or "").strip() or None
    return {
        "jp_version": jp_version,
        "int_version": int_version,
        "int_launch_date": raw.get("int_launch_date"),
        "same_version": same_version,
        "updated_at": updated_at,
        "jp_songs_count": _count("jp_songs_count"),
        "intl_songs_count": _count("intl_songs_count"),
        "jp_deleted_count": _count("jp_deleted_count"),
        "intl_deleted_count": _count("intl_deleted_count"),
        "errors": [],
    }


def fetch_mirror_jp_songs(base_url=None, existing_jp_songs=None, timeout=25):
    """从镜像 jp_songs_info.json 拉取日服曲库（标准 meta + data，缩写难度键）。"""
    base = _normalize_mirror_base(base_url) if base_url is not None else _mirror_base_url()
    if not base:
        raise ValueError("未设置镜像根地址")
    text = _http_get_text(
        base + MIRROR_JP_SONGS_NAME, timeout=timeout, encoding="utf-8-sig"
    )
    raw = json.loads(text)
    if isinstance(raw, dict):
        raw = raw.get("songs", [])
    if (
        not isinstance(raw, list)
        or not raw
        or not isinstance(raw[0], dict)
        or not isinstance(raw[0].get("meta"), dict)
    ):
        raise ValueError("镜像日服曲库返回为空或格式异常")
    return normalize_song_library(raw)


def fetch_mirror_intl_songs(base_url=None, timeout=25):
    """从镜像 intl_songs_info.json 拉取国际服曲库（标准 meta + data，缩写难度键）。"""
    base = _normalize_mirror_base(base_url) if base_url is not None else _mirror_base_url()
    if not base:
        raise ValueError("未设置镜像根地址")
    text = _http_get_text(
        base + MIRROR_INTL_SONGS_NAME, timeout=timeout, encoding="utf-8-sig"
    )
    raw = json.loads(text)
    if isinstance(raw, dict):
        raw = raw.get("songs", [])
    if (
        not isinstance(raw, list)
        or not raw
        or not isinstance(raw[0], dict)
        or not isinstance(raw[0].get("meta"), dict)
    ):
        raise ValueError("镜像国际服曲库返回为空或格式异常")
    return normalize_song_library(raw)


def _normalize_mirror_const_map(raw_map):
    if not isinstance(raw_map, dict):
        raise ValueError("镜像定数表 prev_map/curr_map 格式异常")
    valid_diffs = set(DIFF_ABBR.values())
    result = {}
    for title, diffs in raw_map.items():
        title_text = str(title or "").strip()
        if not title_text or not isinstance(diffs, dict):
            continue
        converted = {}
        for key, value in diffs.items():
            raw_diff = str(key or "").strip().upper()
            diff = DIFF_ABBR.get(raw_diff, raw_diff)
            if diff not in valid_diffs:
                continue
            val = _parse_float(value)
            if val is not None:
                converted[diff] = val
        if converted:
            result[title_text] = converted
    return result


def fetch_mirror_sheet_constants(base_url=None, timeout=25):
    """读取镜像 sheet_constants.json 并转换为既有 parse_kichi_changes_html 结构。"""
    base = _normalize_mirror_base(base_url) if base_url is not None else _mirror_base_url()
    if not base:
        raise ValueError("未设置镜像根地址")
    text = _http_get_text(
        base + MIRROR_SHEET_CONSTANTS_NAME, timeout=timeout, encoding="utf-8"
    )
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("镜像定数表格式异常（应为 JSON 对象）")

    prev_col = str(raw.get("prev_col") or "").strip()
    curr_col = str(raw.get("curr_col") or "").strip()
    prev_map = _normalize_mirror_const_map(raw.get("prev_map") or {})
    curr_map = _normalize_mirror_const_map(raw.get("curr_map") or {})
    if not prev_map and not curr_map:
        raise ValueError("镜像定数表为空或格式异常")

    valid_diffs = set(DIFF_ABBR.values())
    changes = []
    for item in raw.get("changes") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        raw_diff = str(item.get("diff") or item.get("difficulty") or "").strip().upper()
        diff = DIFF_ABBR.get(raw_diff, raw_diff)
        if not title or diff not in valid_diffs:
            continue
        from_ver = str(item.get("from_ver") or item.get("from") or prev_col or "")
        to_ver = str(item.get("to_ver") or item.get("to") or curr_col or "")
        raw_old = item.get("old_const")
        if raw_old is None:
            raw_old = item.get("oldConstant")
        raw_new = item.get("new_const")
        if raw_new is None:
            raw_new = item.get("newConstant")
        old_val = _parse_float(raw_old)
        new_val = _parse_float(raw_new)
        if old_val is not None and new_val is not None:
            changes.append((title, diff, from_ver, to_ver, old_val, new_val))

    version_releases = []
    for item in raw.get("versions") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("tag") or "").strip()
        rdate = str(
            item.get("releaseDate") or item.get("release_date") or ""
        ).strip()[:10]
        if name and rdate:
            version_releases.append((rdate, name))
    version_releases.sort(key=lambda x: x[0])

    return {
        "prev_col": prev_col or None,
        "curr_col": curr_col or None,
        "prev_map": prev_map,
        "curr_map": curr_map,
        "genre_map": {},
        "new_song_charts": {},
        "tabs_parsed": [f"mirror:{prev_col}->{curr_col}"],
        "changes": changes,
        "version_releases": version_releases,
        "source": "mirror",
    }


def choose_column(version_name, prev_col, curr_col, default="curr"):
    """按官网版本名选择试算表的 prev 或 curr 列。"""
    norm_target = _norm_ver(version_name)
    if norm_target:
        if curr_col and norm_target == _norm_ver(curr_col):
            return "curr"
        if prev_col and norm_target == _norm_ver(prev_col):
            return "prev"
    return default


def _build_norm_index(const_map, alias_lookup=None):
    idx = {}
    for title, diffs in const_map.items():
        for k in (_norm_title(title), _compact_title(title)):
            if k and k not in idx:
                idx[k] = diffs
        if alias_lookup:
            for eq in (
                alias_lookup.get(title)
                or alias_lookup.get(_norm_title(title))
                or alias_lookup.get(_compact_title(title))
                or []
            ):
                for ek in (_norm_title(eq), _compact_title(eq)):
                    if ek and ek not in idx:
                        idx[ek] = diffs
    return idx


def _lookup_song_consts(title, const_map, norm_index, alias_lookup=None):
    if not title:
        return None
    hit = const_map.get(title) or norm_index.get(_norm_title(title)) or norm_index.get(_compact_title(title))
    if hit:
        return hit
    if alias_lookup:
        for eq in (
            alias_lookup.get(title)
            or alias_lookup.get(_norm_title(title))
            or alias_lookup.get(_compact_title(title))
            or []
        ):
            hit = const_map.get(eq) or norm_index.get(_norm_title(eq)) or norm_index.get(_compact_title(eq))
            if hit:
                return hit
    return None


def _title_in_set(title, exact_set, norm_set, compact_set, alias_lookup=None):
    if not title:
        return False
    if title in exact_set or _norm_title(title) in norm_set or _compact_title(title) in compact_set:
        return True
    if alias_lookup:
        for eq in (
            alias_lookup.get(title)
            or alias_lookup.get(_norm_title(title))
            or alias_lookup.get(_compact_title(title))
            or []
        ):
            if eq in exact_set or _norm_title(eq) in norm_set or _compact_title(eq) in compact_set:
                return True
    return False


def _register_title_keys(title, exact_set, norm_set, compact_set):
    if not title:
        return
    exact_set.add(title)
    nt = _norm_title(title)
    if nt:
        norm_set.add(nt)
    ct = _compact_title(title)
    if ct:
        compact_set.add(ct)


def parse_const_history(
    spreadsheet_id=SPREADSHEET_ID,
    prev_col=None,
    curr_col=None,
    prev_map=None,
    curr_map=None,
    existing_history=None,
    timeout=20,
    extra_changes=None,
    extra_source="kichi:changes",
    include_sheet_tabs=True,
):
    """合并定数变动历史记录（支持 kichi2004 变动表与 Google 试算表「定数変動」分页）。"""
    history = {}
    if isinstance(existing_history, dict):
        for song_title, diff_map in existing_history.items():
            if not isinstance(diff_map, dict):
                continue
            dst_diffs = history.setdefault(song_title, {})
            for diff_name, entries in diff_map.items():
                if isinstance(entries, list):
                    dst_diffs[diff_name] = list(entries)

    def _append_entry(song_title, diff_name, from_ver, to_ver, from_val, to_val, source):
        if not song_title or not diff_name or from_val is None or to_val is None:
            return
        delta = round(to_val - from_val, 1)
        if abs(delta) < 1e-6:
            return
        entries = history.setdefault(song_title, {}).setdefault(diff_name, [])
        key = (str(from_ver or ""), str(to_ver or ""), round(from_val, 1), round(to_val, 1))
        for e in entries:
            ek = (str(e.get("from_ver") or ""), str(e.get("to_ver") or ""), e.get("from"), e.get("to"))
            if ek == key:
                return
        entries.append({
            "from_ver": str(from_ver or ""),
            "to_ver": str(to_ver or ""),
            "from": round(from_val, 1),
            "to": round(to_val, 1),
            "delta": delta,
            "source": source,
        })

    if extra_changes:
        for title, diff, f_ver, t_ver, pv, cv in extra_changes:
            _append_entry(title, diff, f_ver, t_ver, pv, cv, extra_source)

    if include_sheet_tabs:
        tabs = fetch_sheet_tabs(spreadsheet_id=spreadsheet_id, timeout=timeout)
        for gid, name in tabs:
            if "定数変動" not in name and "変動" not in name:
                continue
            csv_url = (
                f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}"
                f"/export?format=csv&gid={gid}"
            )
            text = _http_get_text(csv_url, timeout=timeout, encoding="utf-8-sig")
            rows = list(csv.reader(io.StringIO(text)))

            hdr_idx = None
            for idx, row in enumerate(rows[:15]):
                stripped = [c.strip() for c in row]
                if "曲名" in stripped and "譜面" in stripped:
                    hdr_idx = idx
                    break
            if hdr_idx is None:
                continue

            hdr = [c.strip() for c in rows[hdr_idx]]
            blocks = []
            for c in range(len(hdr) - 4):
                if hdr[c] == "曲名" and hdr[c + 1] == "譜面":
                    # 常见列序: 曲名, 譜面, ジャンル, prev_ver, curr_ver, 変動
                    # 或无ジャンル列: 曲名, 譜面, prev_ver, curr_ver, 変動
                    if c + 4 < len(hdr) and _parse_float(rows[hdr_idx + 1][c + 3] if hdr_idx + 1 < len(rows) and c + 3 < len(rows[hdr_idx + 1]) else "") is not None:
                        blocks.append((c, c + 3, c + 4, hdr[c + 3], hdr[c + 4]))
                    elif c + 3 < len(hdr):
                        blocks.append((c, c + 2, c + 3, hdr[c + 2], hdr[c + 3]))

            for row in rows[hdr_idx + 1:]:
                for c_title, c_prev, c_curr, f_ver, t_ver in blocks:
                    if c_curr >= len(row):
                        continue
                    title = row[c_title].strip()
                    diff = DIFF_ABBR.get(row[c_title + 1].strip().upper())
                    if not title or not diff:
                        continue
                    pv = _parse_float(row[c_prev])
                    cv = _parse_float(row[c_curr])
                    _append_entry(title, diff, f_ver, t_ver, pv, cv, f"sheet:{name}")

    # 再合并主定数表 prev_map -> curr_map 的差异，避免变动分页遗漏
    if prev_map and curr_map and prev_col and curr_col:
        diff_source = extra_source if not include_sheet_tabs else "sheet:main_diff"
        for title, curr_diffs in curr_map.items():
            prev_diffs = prev_map.get(title) or {}
            for diff, cv in curr_diffs.items():
                pv = prev_diffs.get(diff)
                if pv is not None and cv is not None:
                    _append_entry(title, diff, prev_col, curr_col, pv, cv, diff_source)

    return history


def sync_constants_from_sheet(base_dir=".", refresh_jp_from_chunirec=True):
    """同步日服／国际服曲库与定数表。

    镜像可用时直接同源下载 manifest.json、jp_songs_info.json、intl_songs_info.json、
    sheet_constants.json，并把两份曲库与本机现有文件做增量合并（落盘为 meta + data 缩写键）。
    只有镜像读取失败才回退原站流程；回退分支保留「由日服曲库套用国际服定数」。
    """
    intl_path = os.path.join(base_dir, INTL_MUSIC_PATH)
    jp_path = os.path.join(base_dir, JP_MUSIC_PATH)
    override_path = os.path.join(base_dir, LEVEL_OVERRIDE_PATH)
    meta_path = os.path.join(base_dir, SHEET_META_PATH)

    def _load_song_list(path):
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            return loaded if isinstance(loaded, list) else []
        except Exception:
            return []

    existing_jp = _load_song_list(jp_path)
    existing_intl = _load_song_list(intl_path)

    errors = []
    mirror_url = _mirror_base_url()
    mirror_used = False
    mirror_fallback_reason = ""
    manifest = {}
    parsed = None
    const_source = ""
    jp_songs = []
    intl_songs = []
    jp_charts_updated = 0
    jp_new_songs_added = 0
    intl_charts_updated = 0
    intl_new_songs_added = 0

    if mirror_url:
        try:
            ver = fetch_mirror_manifest(base_url=mirror_url)
            manifest = dict(ver)
            if refresh_jp_from_chunirec:
                upstream_jp = fetch_mirror_jp_songs(base_url=mirror_url)
                existing_jp_norm = normalize_song_library(existing_jp)
                existing_jp_keys = {_song_entry_key(s) for s in existing_jp_norm}
                jp_new_songs_added = sum(
                    1 for s in upstream_jp if _song_entry_key(s) not in existing_jp_keys
                )
                jp_songs = merge_song_library(existing_jp_norm, upstream_jp)
            else:
                jp_songs = normalize_song_library(existing_jp)
            upstream_intl = fetch_mirror_intl_songs(base_url=mirror_url)
            existing_intl_norm = normalize_song_library(existing_intl)
            existing_intl_keys = {_song_entry_key(s) for s in existing_intl_norm}
            intl_new_songs_added = sum(
                1 for s in upstream_intl if _song_entry_key(s) not in existing_intl_keys
            )
            intl_songs = merge_song_library(existing_intl_norm, upstream_intl)
            parsed = fetch_mirror_sheet_constants(base_url=mirror_url)
            const_source = "mirror"
            mirror_used = True
        except Exception as exc:
            mirror_fallback_reason = f"{type(exc).__name__}: {exc}"
            errors.append(f"鏡像讀取失敗，回退原站流程: {mirror_fallback_reason}")

    if not mirror_used:
        ver = detect_official_versions()
        errors = list(ver["errors"]) + errors
        manifest = {}

        jp_source = "local_cache"
        existing_jp_norm = normalize_song_library(existing_jp)
        if refresh_jp_from_chunirec:
            try:
                jp_songs = fetch_chunirec_jp_db(existing_jp_songs=existing_jp_norm)
                jp_source = "chunisupport"
            except Exception as exc:
                errors.append(f"ChuniSupport 日服曲库拉取失败，改用本地缓存: {exc}")
                jp_songs = existing_jp_norm
        else:
            jp_songs = existing_jp_norm

        try:
            parsed = fetch_kichi_changes()
            const_source = "kichi"
        except Exception as exc:
            errors.append(f"kichi2004 定数变化表抓取失败，回退 Google 定数表: {exc}")
            parsed = parse_sheet_constants()
            const_source = "sheet"

        jp_source = f"{jp_source}+{const_source}" if jp_source != "local_cache" else const_source
        int_source = f"{const_source}+chunisupport"
    else:
        jp_source = "mirror" if refresh_jp_from_chunirec else "local_cache+mirror"
        int_source = "mirror"
    prev_col = parsed["prev_col"]
    curr_col = parsed["curr_col"]
    prev_map = parsed["prev_map"]
    curr_map = parsed["curr_map"]
    genre_map = parsed["genre_map"]
    alias_lookup = load_song_aliases(base_dir=base_dir)

    jp_slot = choose_column(ver["jp_version"], prev_col, curr_col, default="curr")
    if ver["same_version"]:
        int_slot = jp_slot
    else:
        int_slot = choose_column(ver["int_version"], prev_col, curr_col, default="prev")

    jp_consts = curr_map if jp_slot == "curr" else prev_map
    int_consts = curr_map if int_slot == "curr" else prev_map
    version_releases = parsed.get("version_releases") or []

    # 原站回退分支：仍用日服曲库元数据 + 定数表补国际服定数；镜像成功时直接用上游合并结果。
    if not mirror_used:
        # 1. 更新并补充日服曲库（先收集真实 chunirec 曲名并清理此前别名未对齐导致的重复 sheet_ 项）
        jp_norm_idx = _build_norm_index(jp_consts, alias_lookup=alias_lookup)
        jp_existing_titles = set()
        jp_existing_norm = set()
        jp_existing_compact = set()

        jp_songs = normalize_song_library(jp_songs)
        real_jp_titles, real_jp_norm, real_jp_compact = set(), set(), set()
        for song in jp_songs:
            meta = song.get("meta") or {}
            t = meta.get("title")
            sid = str(meta.get("id") or meta.get("idx") or "")
            if t and not sid.startswith("sheet_"):
                _register_title_keys(t, real_jp_titles, real_jp_norm, real_jp_compact)

        dedup_jp = []
        for song in jp_songs:
            meta = song.get("meta") or {}
            t = meta.get("title")
            sid = str(meta.get("id") or meta.get("idx") or "")
            if sid.startswith("sheet_") and _title_in_set(t, real_jp_titles, real_jp_norm, real_jp_compact, alias_lookup):
                continue
            dedup_jp.append(song)
        jp_songs = dedup_jp

        for song in jp_songs:
            meta = song.setdefault("meta", {})
            if not meta.get("version") and version_releases:
                inferred_ver = _infer_version_from_release(meta.get("release"), version_releases)
                if inferred_ver:
                    meta["version"] = inferred_ver
            title = meta.get("title")
            _register_title_keys(title, jp_existing_titles, jp_existing_norm, jp_existing_compact)
            matched = _lookup_song_consts(title, jp_consts, jp_norm_idx, alias_lookup=alias_lookup)
            if not matched:
                continue
            data = song.setdefault("data", {})
            for diff, val in matched.items():
                abbr = to_song_diff_abbr(diff)
                if not abbr:
                    continue
                if abbr in data and isinstance(data[abbr], dict):
                    old_val = data[abbr].get("const")
                    try:
                        same = old_val is not None and abs(float(old_val) - val) < 1e-6
                    except (TypeError, ValueError):
                        same = False
                    if not same:
                        data[abbr]["const"] = val
                        jp_charts_updated += 1
                else:
                    data[abbr] = {
                        "level": val,
                        "const": val,
                        "maxcombo": 0,
                        "is_const_unknown": 0,
                    }
                    jp_charts_updated += 1

        for title, diffs in jp_consts.items():
            if _title_in_set(title, jp_existing_titles, jp_existing_norm, jp_existing_compact, alias_lookup):
                continue
            data = {}
            for diff, val in diffs.items():
                abbr = to_song_diff_abbr(diff)
                if abbr:
                    data[abbr] = {
                        "level": val,
                        "const": val,
                        "maxcombo": 0,
                        "is_const_unknown": 0,
                    }
            jp_songs.append({
                "meta": {
                    "id": f"sheet_{abs(hash(title)) & 0xFFFFFFFF:08x}",
                    "idx": None,
                    "title": title,
                    "genre": genre_map.get(title, ""),
                    "artist": "",
                    "release": "",
                    "bpm": 0,
                    "deleted": False,
                },
                "data": data,
                "aliases": [],
            })
            _register_title_keys(title, jp_existing_titles, jp_existing_norm, jp_existing_compact)
            jp_new_songs_added += 1
        jp_songs = normalize_song_library(jp_songs)

        # 2. 更新并补充国际服曲库（新曲元数据优先补自日服曲库）
        jp_by_title = {}
        jp_by_norm = {}
        for song in jp_songs:
            t = (song.get("meta") or {}).get("title")
            if t:
                jp_by_title.setdefault(t, song)
                for k in (_norm_title(t), _compact_title(t)):
                    if k:
                        jp_by_norm.setdefault(k, song)

        intl_songs = normalize_song_library(existing_intl)
        real_intl_titles, real_intl_norm, real_intl_compact = set(), set(), set()
        for song in intl_songs:
            meta = song.get("meta") or {}
            t = meta.get("title")
            if t and (meta.get("id") or meta.get("idx")):
                _register_title_keys(t, real_intl_titles, real_intl_norm, real_intl_compact)
        intl_songs = [
            s for s in intl_songs
            if (s.get("meta") or {}).get("id") or (s.get("meta") or {}).get("idx")
            or not _title_in_set((s.get("meta") or {}).get("title"), real_intl_titles,
                                 real_intl_norm, real_intl_compact, alias_lookup)
        ]

        int_norm_idx = _build_norm_index(int_consts, alias_lookup=alias_lookup)
        intl_existing_titles = set()
        intl_existing_norm = set()
        intl_existing_compact = set()

        for song in intl_songs:
            meta = song.setdefault("meta", {})
            title = meta.get("title")
            _register_title_keys(title, intl_existing_titles, intl_existing_norm, intl_existing_compact)
            matched = _lookup_song_consts(title, int_consts, int_norm_idx, alias_lookup=alias_lookup)
            if not matched:
                continue
            data = song.setdefault("data", {})
            for diff, val in matched.items():
                abbr = to_song_diff_abbr(diff)
                if not abbr:
                    continue
                entry = data.get(abbr)
                old_val = entry.get("const") if isinstance(entry, dict) else None
                try:
                    same = old_val is not None and abs(float(old_val) - val) < 1e-6
                except (TypeError, ValueError):
                    same = False
                if not same:
                    if isinstance(entry, dict):
                        entry["const"] = val
                    else:
                        data[abbr] = {
                            "level": val,
                            "const": val,
                            "maxcombo": 0,
                            "is_const_unknown": 0,
                        }
                    intl_charts_updated += 1

        for title, diffs in int_consts.items():
            if _title_in_set(title, intl_existing_titles, intl_existing_norm, intl_existing_compact, alias_lookup):
                continue
            jp_match = jp_by_title.get(title) or jp_by_norm.get(_norm_title(title)) or jp_by_norm.get(_compact_title(title))
            if not jp_match:
                for eq in (alias_lookup.get(title) or alias_lookup.get(_norm_title(title)) or []):
                    jp_match = jp_by_title.get(eq) or jp_by_norm.get(_norm_title(eq)) or jp_by_norm.get(_compact_title(eq))
                    if jp_match:
                        break
            jp_meta = (jp_match or {}).get("meta") or {}
            data = {}
            for diff, val in diffs.items():
                abbr = to_song_diff_abbr(diff)
                if abbr:
                    data[abbr] = {
                        "level": val,
                        "const": val,
                        "maxcombo": 0,
                        "is_const_unknown": 0,
                    }
            new_entry = normalize_song_entry({
                "meta": {
                    "id": str(jp_meta.get("id") or jp_meta.get("idx") or ""),
                    "idx": jp_meta.get("idx"),
                    "title": jp_meta.get("title") or title,
                    "artist": jp_meta.get("artist") or "",
                    "genre": jp_meta.get("genre") or genre_map.get(title, ""),
                    "version": jp_meta.get("version") or (ver["int_version"] or ""),
                    "bpm": jp_meta.get("bpm") or 0,
                    "deleted": False,
                },
                "data": data,
                "note_designers": {},
            })
            if new_entry:
                intl_songs.append(new_entry)
            _register_title_keys(title, intl_existing_titles, intl_existing_norm, intl_existing_compact)
            intl_new_songs_added += 1
        intl_songs = normalize_song_library(intl_songs)

    if jp_songs:
        _atomic_write_json(jp_path, normalize_song_library(jp_songs))
    if intl_songs:
        _atomic_write_json(intl_path, normalize_song_library(intl_songs))

    # 3. 定数变动历史表（定数変動まとめ + 本轮 prev/curr 变化）
    history_path = os.path.join(base_dir, CONST_HISTORY_PATH)
    existing_history = {}
    if os.path.exists(history_path):
        try:
            with open(history_path, encoding="utf-8") as f:
                loaded_hist = json.load(f)
                if isinstance(loaded_hist, dict):
                    existing_history = loaded_hist
        except Exception:
            existing_history = {}
    try:
        const_history = parse_const_history(
            prev_col=prev_col,
            curr_col=curr_col,
            prev_map=prev_map,
            curr_map=curr_map,
            existing_history=existing_history,
            extra_changes=parsed.get("changes"),
            extra_source="kichi:changes",
            include_sheet_tabs=(const_source == "sheet"),
        )
        _atomic_write_json(history_path, const_history)
    except Exception as exc:
        errors.append(f"定数变动历史抓取失败: {exc}")
        const_history = existing_history

    # 3. 合并覆盖表 level_override.json 与新曲列表 sheet_new_songs.json
    new_songs_path = os.path.join(base_dir, SHEET_NEW_SONGS_PATH)
    new_song_charts = parsed.get("new_song_charts") or {}
    if new_song_charts:
        _atomic_write_json(new_songs_path, {
            "version": curr_col,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "charts": new_song_charts,
        })

    existing_override = {}
    if os.path.exists(override_path):
        try:
            with open(override_path, encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    existing_override = loaded
        except Exception:
            existing_override = {}
    for title, diffs in curr_map.items():
        slot = existing_override.setdefault(title, {})
        for diff, val in diffs.items():
            slot[diff] = val
    _atomic_write_json(override_path, existing_override)

    sheet_curr_charts = sum(len(d) for d in curr_map.values())
    meta = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "jp_source": jp_source,
        "int_source": int_source,
        "jp_version": ver["jp_version"],
        "int_version": ver["int_version"],
        "int_launch_date": ver["int_launch_date"],
        "same_version": ver["same_version"],
        "sheet_prev_col": prev_col,
        "sheet_curr_col": curr_col,
        "jp_col_used": curr_col if jp_slot == "curr" else prev_col,
        "int_col_used": curr_col if int_slot == "curr" else prev_col,
        "tabs_parsed": parsed["tabs_parsed"],
        "sheet_curr_songs": len(curr_map),
        "sheet_curr_charts": sheet_curr_charts,
        "jp_total_songs": len(jp_songs),
        "intl_total_songs": len(intl_songs),
        "jp_new_songs_added": jp_new_songs_added,
        "intl_new_songs_added": intl_new_songs_added,
        "jp_charts_updated": jp_charts_updated,
        "intl_charts_updated": intl_charts_updated,
        "override_songs": len(existing_override),
        "const_history_songs": len(const_history),
        "mirror_used": mirror_used,
        "mirror_url": mirror_url,
        "mirror_fallback_reason": mirror_fallback_reason,
        "mirror_updated_at": manifest.get("updated_at") if mirror_used else None,
        "mirror_jp_songs_count": manifest.get("jp_songs_count") if mirror_used else None,
        "mirror_intl_songs_count": manifest.get("intl_songs_count") if mirror_used else None,
        "mirror_jp_deleted_count": manifest.get("jp_deleted_count") if mirror_used else None,
        "mirror_intl_deleted_count": manifest.get("intl_deleted_count") if mirror_used else None,
        "errors": errors,
    }
    _atomic_write_json(meta_path, meta)
    return meta


def read_sheet_sync_meta(base_dir="."):
    """读取上次定数表同步状态；不存在或损坏时返回 None。"""
    path = os.path.join(base_dir, SHEET_META_PATH)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


if __name__ == "__main__":
    result = sync_constants_from_sheet()
    print(json.dumps(result, ensure_ascii=False, indent=2))
