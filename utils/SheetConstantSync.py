"""
从官方主页检测日服 / 国际服当前版本，拉取 db.chunirec.net 日服全曲库，
并结合 Google 定数表同步日服 / 国际服定数与新曲补充。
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
CHUNIREC_JP_URL = "https://reiwa.f5.si/chunirec_all.json"

SHEET_META_PATH = os.path.join("music_datasets", "sheet_sync_meta.json")
SHEET_NEW_SONGS_PATH = os.path.join("music_datasets", "sheet_new_songs.json")
LEVEL_OVERRIDE_PATH = os.path.join("music_datasets", "level_override.json")
INTL_MUSIC_PATH = os.path.join("music_datasets", "intl_songs_info.json")
JP_MUSIC_PATH = os.path.join("music_datasets", "jp_songs_info.json")

DIFF_ABBR = {
    "BAS": "BASIC",
    "ADV": "ADVANCED",
    "EXP": "EXPERT",
    "MAS": "MASTER",
    "ULT": "ULTIMA",
}

_VERSION_ALIAS = {
    "XVRSX": "XVERSEX",
    "XVRS": "XVERSE",
    "LMNSP": "LUMINOUSPLUS",
    "LMNS": "LUMINOUS",
    "SUNP": "SUNPLUS",
    "NEWP": "NEWPLUS",
}

_SKIP_TAB_KEYWORDS = ("レート計算", "定数変動", "シート")
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) chu-gen-videob30"


def _http_get_text(url, timeout=15, encoding="utf-8"):
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode(encoding, errors="replace")


def _norm_ver(name):
    """归一化版本号（忽略空格/连字符，并映射表格缩写）。"""
    if not name:
        return ""
    cleaned = re.sub(r"[\s\-_]+", "", str(name).upper())
    return _VERSION_ALIAS.get(cleaned, cleaned)


def _norm_title(title):
    """用于精确曲名未命中时的兜底比对。"""
    if not title:
        return ""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(title))).strip()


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
    }


def fetch_chunirec_jp_db(existing_jp_songs=None, timeout=25):
    """直接从 chunirec 导出的日服资料库拉取全曲目并保留既有的 version/aliases 字段。"""
    text = _http_get_text(CHUNIREC_JP_URL, timeout=timeout, encoding="utf-8-sig")
    raw = json.loads(text)
    songs = raw if isinstance(raw, list) else raw.get("songs", [])
    if not isinstance(songs, list) or not songs:
        raise ValueError("chunirec 日服曲库返回为空或格式异常")

    version_by_id = {}
    version_by_title = {}
    aliases_by_id = {}
    aliases_by_title = {}
    for s in existing_jp_songs or []:
        meta = s.get("meta") or {}
        sid = str(meta.get("id") or "")
        title = meta.get("title") or ""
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
        meta = dict(song.get("meta") or {})
        sid = str(meta.get("id") or "")
        title = meta.get("title") or ""
        if not meta.get("version"):
            preserved_ver = version_by_id.get(sid) or version_by_title.get(title)
            if preserved_ver:
                meta["version"] = preserved_ver

        raw_data = song.get("data") or {}
        converted_data = {
            DIFF_ABBR.get(k, k): v for k, v in raw_data.items()
        }
        aliases = song.get("aliases") or aliases_by_id.get(sid) or aliases_by_title.get(title) or []
        result.append({
            "meta": meta,
            "data": converted_data,
            "aliases": aliases,
        })
    return result


def choose_column(version_name, prev_col, curr_col, default="curr"):
    """按官网版本名选择试算表的 prev 或 curr 列。"""
    norm_target = _norm_ver(version_name)
    if norm_target:
        if curr_col and norm_target == _norm_ver(curr_col):
            return "curr"
        if prev_col and norm_target == _norm_ver(prev_col):
            return "prev"
    return default


def _build_norm_index(const_map):
    idx = {}
    for title, diffs in const_map.items():
        norm = _norm_title(title)
        if norm and norm not in idx:
            idx[norm] = diffs
    return idx


def _lookup_song_consts(title, const_map, norm_index):
    if not title:
        return None
    return const_map.get(title) or norm_index.get(_norm_title(title))


def sync_constants_from_sheet(base_dir=".", refresh_jp_from_chunirec=True):
    """检测官网版本、拉取 chunirec 日服曲库，并用定数表更新与补充新曲。"""
    intl_path = os.path.join(base_dir, INTL_MUSIC_PATH)
    jp_path = os.path.join(base_dir, JP_MUSIC_PATH)
    override_path = os.path.join(base_dir, LEVEL_OVERRIDE_PATH)
    meta_path = os.path.join(base_dir, SHEET_META_PATH)

    existing_jp = []
    if os.path.exists(jp_path):
        try:
            with open(jp_path, encoding="utf-8") as f:
                loaded_jp = json.load(f)
                if isinstance(loaded_jp, list):
                    existing_jp = loaded_jp
        except Exception:
            existing_jp = []

    ver = detect_official_versions()
    errors = list(ver["errors"])

    jp_source = "local_cache"
    if refresh_jp_from_chunirec:
        try:
            jp_songs = fetch_chunirec_jp_db(existing_jp_songs=existing_jp)
            jp_source = "chunirec+sheet"
        except Exception as exc:
            errors.append(f"chunirec 日服曲库拉取失败，改用本地缓存: {exc}")
            jp_songs = existing_jp
    else:
        jp_songs = existing_jp

    parsed = parse_sheet_constants()
    prev_col = parsed["prev_col"]
    curr_col = parsed["curr_col"]
    prev_map = parsed["prev_map"]
    curr_map = parsed["curr_map"]
    genre_map = parsed["genre_map"]

    jp_slot = choose_column(ver["jp_version"], prev_col, curr_col, default="curr")
    if ver["same_version"]:
        int_slot = jp_slot
    else:
        int_slot = choose_column(ver["int_version"], prev_col, curr_col, default="prev")

    jp_consts = curr_map if jp_slot == "curr" else prev_map
    int_consts = curr_map if int_slot == "curr" else prev_map

    # 1. 更新并补充日服曲库
    jp_charts_updated = 0
    jp_new_songs_added = 0
    jp_norm_idx = _build_norm_index(jp_consts)
    jp_existing_titles = set()
    jp_existing_norm = set()

    for song in jp_songs:
        title = (song.get("meta") or {}).get("title")
        if title:
            jp_existing_titles.add(title)
            jp_existing_norm.add(_norm_title(title))
        matched = _lookup_song_consts(title, jp_consts, jp_norm_idx)
        if not matched:
            continue
        data = song.setdefault("data", {})
        for diff, val in matched.items():
            if diff in data and isinstance(data[diff], dict):
                old_val = data[diff].get("const")
                try:
                    same = old_val is not None and abs(float(old_val) - val) < 1e-6
                except (TypeError, ValueError):
                    same = False
                if not same:
                    data[diff]["const"] = val
                    jp_charts_updated += 1
            else:
                data[diff] = {
                    "level": val,
                    "const": val,
                    "maxcombo": 0,
                    "is_const_unknown": 0,
                }
                jp_charts_updated += 1

    for title, diffs in jp_consts.items():
        if title in jp_existing_titles or _norm_title(title) in jp_existing_norm:
            continue
        jp_songs.append({
            "meta": {
                "id": f"sheet_{abs(hash(title)) & 0xFFFFFFFF:08x}",
                "title": title,
                "genre": genre_map.get(title, ""),
                "artist": "",
                "release": "",
                "bpm": 0,
                "idx": "",
            },
            "data": {
                diff: {
                    "level": val,
                    "const": val,
                    "maxcombo": 0,
                    "is_const_unknown": 0,
                }
                for diff, val in diffs.items()
            },
            "aliases": [],
        })
        jp_existing_titles.add(title)
        jp_existing_norm.add(_norm_title(title))
        jp_new_songs_added += 1

    if jp_songs:
        _atomic_write_json(jp_path, jp_songs)

    # 2. 更新并补充国际服曲库（新曲元数据优先补自日服曲库）
    jp_by_title = {}
    jp_by_norm = {}
    for song in jp_songs:
        t = (song.get("meta") or {}).get("title")
        if t:
            jp_by_title.setdefault(t, song)
            nt = _norm_title(t)
            if nt:
                jp_by_norm.setdefault(nt, song)

    intl_songs = []
    if os.path.exists(intl_path):
        try:
            with open(intl_path, encoding="utf-8") as f:
                loaded_intl = json.load(f)
                if isinstance(loaded_intl, list):
                    intl_songs = loaded_intl
        except Exception:
            intl_songs = []

    intl_charts_updated = 0
    intl_new_songs_added = 0
    int_norm_idx = _build_norm_index(int_consts)
    intl_existing_titles = set()
    intl_existing_norm = set()

    for song in intl_songs:
        title = song.get("title")
        if title:
            intl_existing_titles.add(title)
            intl_existing_norm.add(_norm_title(title))
        matched = _lookup_song_consts(title, int_consts, int_norm_idx)
        if not matched:
            continue
        diffs = song.setdefault("difficulty", {})
        for diff, val in matched.items():
            val_str = f"{val:.1f}"
            if diffs.get(diff) != val_str:
                diffs[diff] = val_str
                intl_charts_updated += 1

    for title, diffs in int_consts.items():
        if title in intl_existing_titles or _norm_title(title) in intl_existing_norm:
            continue
        jp_match = jp_by_title.get(title) or jp_by_norm.get(_norm_title(title))
        jp_meta = (jp_match or {}).get("meta") or {}
        intl_songs.append({
            "id": str(jp_meta.get("idx") or ""),
            "title": jp_meta.get("title") or title,
            "artist": jp_meta.get("artist") or "",
            "difficulty": {diff: f"{val:.1f}" for diff, val in diffs.items()},
            "genre": jp_meta.get("genre") or genre_map.get(title, ""),
            "version": jp_meta.get("version") or (ver["int_version"] or ""),
            "bpm": str(jp_meta.get("bpm") or ""),
            "note_designers": {},
        })
        intl_existing_titles.add(title)
        intl_existing_norm.add(_norm_title(title))
        intl_new_songs_added += 1

    if intl_songs:
        _atomic_write_json(intl_path, intl_songs)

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
        "int_source": "sheet+chunirec",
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
