"""頁面共用的純函式（Rating、B30 清洗、片頭片尾標記、存檔 meta 讀寫）。

由舊 `utils/PageUtils.py` 搬入（2026-12-08）。依賴全部收在 core：
路徑／配置讀寫走 core.paths，常量走 core.variables，ffmpeg 走 core.ffmpeg，
定數表同步走 core.sheet_constant_sync，曲庫版本表走 core.music_meta。
不碰 UI 框架與舊工具模組（tests/test_no_ui_imports.py 是守門測試）。

函式簽名、資料格式與原有註解（踩過的坑）都保持原樣；import 風格沿用舊版
（含函式內的延遲 import），方便和舊檔逐段對照。
"""
import os
import ast
import re, subprocess
import shutil
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from concurrent.futures import ThreadPoolExecutor
from core.paths import APP_ROOT, load_config, save_config
from core.sheet_constant_sync import (
    iter_song_consts,
    song_const_for_diff,
    song_entry_artist,
    song_entry_deleted,
    song_entry_id,
    song_entry_idx,
    song_entry_is_we,
    song_entry_title,
    song_entry_version,
    to_song_diff_label,
)
from core.variables import CHUNI_CHAIN_TYPES, CHUNI_COMBO_TYPES, LEVEL_LABELS, REVERSE_LEVEL_LABELS

# 三服定数持久化字段。旧存档只有 levels:{CN,JP,INT}，读取统一走 record_levels。
LEVEL_FIELDS = {"CN": "level_cn", "JP": "level_jp", "INT": "level_int"}

def escape_markdown_text(text: str) -> str:
    # 更全面的转义，包括 UI 渲染可能需要的额外字符
    special_chars = r'\_*[]()~`>#+-=|{}.!'
    return re.sub(f'([{re.escape(special_chars)}])', r'\\\1', text)

def remove_html_tags_and_invalid_chars(text: str) -> str:
    """去除字符串中的HTML标记和非法字符"""
    # 去除HTML标记
    clean = re.compile('<.*?>')
    text = re.sub(clean, ' ', text)

    # 去除非法字符
    invalid_chars = r'[<>:"/\\|?*【】]'  # 定义非法字符
    text = re.sub(invalid_chars, ' ', text)  # 替换为' '

    return text.strip()  # 去除首尾空白字符


# ============================================================================
# 片头/片尾文本内联标记
# ============================================================================

# 内联标记关键字 → 对应的片段配置键。写在片头/片尾的文本内容区，
# 用方括号（或中文方括号）整组包裹，如 [静音] [无底图] 或 [静音,无底图]。
# 标记**保留在文本中**（可见、可随时增删），由调用方在保存/渲染时解析。
_OPED_MARKER_KEYWORDS = {
    '静音': 'no_sound',
    '无底图': 'no_overlay',
}
_OPED_MARKER_GROUP_RE = re.compile(r'(\[([^\[\]]*)\]|【([^【】]*)】)')


def parse_oped_text_markers(text: str):
    """解析片头/片尾文本里的内联开关标记，返回 (clean_text, flags)。

    语法：方括号/中文方括号整组包裹的关键字列表，分隔符支持逗号/顿号/
    分号/空白，如 ``[静音]``、``[无底图]``、``[静音,无底图]``。

    规则：
    - 组内每一项都必须是已知关键字，整组才算标记；含任何未知内容
      （如 ``[Chorus]``）的原样保留，不影响正常方括号文本
    - 多组标记取并集；flags 里的布尔值 = 该关键字是否在全文出现
      （未出现 = False，即移除关键字即关闭对应行为）
    - clean_text 为剥离标记后的文本（用于渲染展示图——标记绝不上图）；
      **标记本身保留在原文本中**，调用方按需决定存取
    - 文本里没有任何标记组时，flags 为 None
    """
    if not text:
        return text, None
    found = set()

    def _consume(m: "re.Match") -> str:
        inner = m.group(2) if m.group(2) is not None else m.group(3)
        parts = [p.strip() for p in re.split(r'[,，、;；\s]+', inner) if p.strip()]
        if parts and all(p in _OPED_MARKER_KEYWORDS for p in parts):
            found.update(parts)
            return ''
        return m.group(0)

    clean = _OPED_MARKER_GROUP_RE.sub(_consume, text)
    if not found:
        return text, None
    return clean, {
        'no_overlay': '无底图' in found,
        'no_sound': '静音' in found,
    }

def get_ffmpeg_version():
    try:
        # 调用 ffmpeg -version 命令
        try:  # 没装 GPU 后端时也要能报出版本，这只是个展示用的探测
            from core.ffmpeg import get_ffmpeg_binary
            ffmpeg_bin = get_ffmpeg_binary('ffmpeg')
        except Exception:
            # 拿不到 core.ffmpeg 时不能只信 PATH：随包的 ffmpeg.exe 在应用根，而裸 'ffmpeg'
            # 在 Windows 上只按当前目录解析，启动方式一变就把明明装了的 ffmpeg 报成"未安装"。
            bundled = os.path.join(APP_ROOT, 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
            ffmpeg_bin = next((c for c in (bundled, shutil.which('ffmpeg')) if c and os.path.exists(c)),
                              'ffmpeg')
        result = subprocess.run([ffmpeg_bin, '-version'], 
                              capture_output=True, 
                              text=True, 
                              check=True)
        
        # 从输出中提取版本号
        version_match = re.search(r'ffmpeg version (\S+)', result.stdout)
        if version_match:
            return version_match.group(1)
        else:
            return "未找到版本信息"
            
    except FileNotFoundError:
        return "FFmpeg 未安装或不在 PATH 中"
    except subprocess.CalledProcessError as e:
        return f"命令执行错误: {e}"

def format_time_difference(seconds):
    """
    格式化时间差，隐藏为 0 的单位
    """
    if seconds < 1:
        return f"{seconds * 1000:.1f}ms"
    
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    seconds_remaining = seconds % 60
    
    parts = []
    
    if hours > 0:
        parts.append(f" {hours} 小时")
    if minutes > 0:
        parts.append(f" {minutes} 分")
    if seconds_remaining > 0 or not parts:  # 如果没有其他单位，至少显示秒
        # 如果有更高级单位，秒取整；否则显示小数
        if parts:
            parts.append(f" {int(seconds_remaining)} 秒")
        else:
            parts.append(f" {seconds_remaining:.2f} 秒")
    
    return "".join(parts)

# Rating 自动计算功能
def calculate_rating(score: int, constant: float) -> float:
    """ CHUNITHM Rating计算（严格遵循官方Wiki规则） """
    if score >= 1_009_000:  # SSS+
        return _truncate(constant + 2.15)
    elif score >= 1_007_500:  # SSS
        delta = ((score - 1_007_500) // 100) * 0.01
        return _truncate(constant + 2.0 + delta)
    elif score >= 1_005_000:  # SS+
        delta = ((score - 1_005_000) // 50) * 0.01
        return _truncate(constant + 1.5 + delta)
    elif score >= 1_000_000:  # SS
        delta = ((score - 1_000_000) // 100) * 0.01
        return _truncate(constant + 1.0 + delta)
    elif score >= 990_000:  # S+ (实际应为 990,000 ~ 999,999)
        delta = ((score - 990_000) // 250) * 0.01
        return _truncate(constant + 0.6 + delta)
    elif score >= 975_000:  # S (975,000 ~ 989,999)
        delta = ((score - 975_000) // 250) * 0.01
        return _truncate(constant + delta)
    elif score >= 950_000:  # AAA
        return _truncate(constant - 1.5)
    elif score >= 925_000:  # AA
        return _truncate(constant - 3.0)
    elif score >= 900_000:  # A
        return _truncate(constant - 5.0)
    elif score >= 800_000:  # BBB
        return _truncate((constant - 5.0) / 2)
    else:  # C/D级
        return 0.0

def _truncate(value: float) -> float:
    """ 强制保留两位小数（直接截断） """
    return float(Decimal(str(value)).quantize(Decimal('0.00'), rounding=ROUND_HALF_UP))

def assign_clip_ids(b50_data, best_or_new, clip_prefixes=None):
    """
    给每条成绩分配 clip_id。

    传入 clip_prefixes（"Best" / "New" / "Select"）时，在各前缀内按原顺序连续编号；
    未传入时沿用旧的全局下标规则，外服上传与历史调用方行为逐字不变。

    旧规则用 `i < 30` 判 b30/n20 边界，依据的是全局下标而非各组实际条数，
    所以一经筛选（b30 只剩 12 条）就会错号 —— 国服筛选链路必须显式传前缀列表。
    """
    if clip_prefixes is None:
        return [
            f"Best_{i + 1}" if best_or_new == "仅旧曲"
            else f"New_{i + 1}" if best_or_new == "仅新曲"
            else (f"Best_{i + 1}" if i < 30 else f"New_{i - 29}")
            for i in range(len(b50_data))
        ]

    counters = {}
    clip_ids = []
    for prefix in clip_prefixes:
        counters[prefix] = counters.get(prefix, 0) + 1
        clip_ids.append(f"{prefix}_{counters[prefix]}")
    return clip_ids

def _is_worlds_end_song(song) -> bool:
    """判斷國服曲庫條目是否為 WORLD'S END（僅含 difficulty=5 或 id>=8000）。"""
    if not isinstance(song, dict):
        return False
    diffs = song.get("difficulties")
    if isinstance(diffs, list) and diffs and all(
        isinstance(d, dict) and d.get("difficulty") == 5 for d in diffs
    ):
        return True
    try:
        return int(song.get("id") or 0) >= 8000
    except (TypeError, ValueError):
        return False


def _compat_jp_view(song):
    """索引內保留原始標準 data（縮寫鍵），另補完整難度名給仍讀全名的既有呼叫方。"""
    if not isinstance(song, dict):
        return song
    data = song.get("data")
    if not isinstance(data, dict):
        return song
    compat_data = dict(data)
    for key, value in data.items():
        label = to_song_diff_label(key)
        if label and label not in compat_data:
            compat_data[label] = value
    view = dict(song)
    view["data"] = compat_data
    return view


def _compat_intl_view(song):
    """標準 meta + data 國際服曲目另補舊式扁平欄位（id/title/difficulty）給既有呼叫方。"""
    if not isinstance(song, dict):
        return song
    meta = song.get("meta")
    if not isinstance(meta, dict) or not meta:
        return song
    idx = song_entry_idx(song)
    sid = song_entry_id(song)
    view = dict(song)
    view.setdefault("title", song_entry_title(song))
    view.setdefault("artist", song_entry_artist(song))
    view.setdefault("id", idx if idx is not None else sid)
    view.setdefault("genre", meta.get("genre") or "")
    view.setdefault("version", meta.get("version") or "")
    view.setdefault("bpm", meta.get("bpm"))
    if "difficulty" not in view:
        view["difficulty"] = {label: val for label, val in iter_song_consts(song)}
    return view


def _entry_preference(song):
    """同名曲索引優先序：現役一般曲 > 現役 WE > 已刪一般曲 > 已刪 WE。"""
    return (
        0 if not song_entry_deleted(song) else 1,
        0 if not song_entry_is_we(song) else 1,
    )


def build_song_indexes(song_db, jp_song_db, intl_song_db):
    """三份曲库的查表索引。国服按 id 对齐（成绩里的 id 与曲库同源），日服与国际服只有曲名可对齐。

    CN_TITLE / INT_ID 是给跨服场景用的：成绩 id 只保证与**自己那一服**的库同源，
    国际服编号撞上国服 id 时曲名对不上（backfill 以前就在这道门上整条跳过）。
    跨服一律以曲名为准，INT_ID 只用于「这份存档来自哪一服」的收录差集推断。
    """
    cn_songs = song_db or []
    intl_songs = intl_song_db or []
    cn_title = {}
    for s in cn_songs:
        title = s.get("title")
        if not title:
            continue
        # 同名 WORLD'S END（id>=8000 / difficulty=5）不得覆蓋本體曲的定數與曲師
        if title not in cn_title or not _is_worlds_end_song(s):
            cn_title[title] = s
    jp_index = {}
    jp_rank = {}
    for song in jp_song_db or []:
        if not isinstance(song, dict):
            continue
        title = song_entry_title(song)
        if not title:
            continue
        rank = _entry_preference(song)
        if title not in jp_index or rank > jp_rank[title]:
            jp_index[title] = _compat_jp_view(song)
            jp_rank[title] = rank

    intl_index = {}
    intl_rank = {}
    intl_id = {}
    for song in intl_songs:
        if not isinstance(song, dict):
            continue
        title = song_entry_title(song)
        view = _compat_intl_view(song) if title else song
        if title:
            rank = _entry_preference(song)
            if title not in intl_index or rank > intl_rank[title]:
                intl_index[title] = view
                intl_rank[title] = rank
        idx = song_entry_idx(song)
        sid = song_entry_id(song)
        for legacy_id in (idx, sid):
            if legacy_id is not None and str(legacy_id).strip() != "":
                intl_id[str(legacy_id)] = view

    return {
        "CN": {str(s.get("id")): s for s in cn_songs},
        "CN_TITLE": cn_title,
        "JP": jp_index,
        "INT": intl_index,
        "INT_ID": intl_id,
    }


def _legacy_levels_dict(value):
    """旧 levels 可能被数据编辑器转成 Python repr 字符串，能还原就还原。"""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = ast.literal_eval(value.strip())
        except (ValueError, SyntaxError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def record_levels(record: dict) -> dict:
    """读三服定数：level_cn / level_jp / level_int 优先，旧 levels 字段兜底。"""
    levels = {server: record.get(field) for server, field in LEVEL_FIELDS.items()}
    legacy = _legacy_levels_dict(record.get("levels"))
    for server in LEVEL_FIELDS:
        if levels[server] is None:
            levels[server] = legacy.get(server)
    return levels


def apply_record_levels(record: dict, levels: dict) -> None:
    for server, field in LEVEL_FIELDS.items():
        record[field] = levels.get(server)


def migrate_record_levels(record: dict) -> None:
    """把旧 levels 拆成三个字段；旧字符串形态也在这里恢复。"""
    apply_record_levels(record, record_levels(record))
    record.pop("levels", None)


SAVE_META_SCHEMA = 1
VALID_REGIONS = ("CN", "INT", "JP")
REGION_LABELS = {"CN": "国服", "INT": "国际服", "JP": "日服"}
# 建档入口决定区域：水鱼/落雪走国服，CHUNITHM-NET 导出走国际服/日服。
# 落雪（lxns）只服务国服（2026-11-03 用户确认），映射到 CN 没有歧义。
SERVER_REGION = {"fish": "CN", "lxns": "CN", "intr": "INT"}


def read_save_meta(meta_file):
    """读存档元数据；文件不存在/损坏/形状不对都返回 None，由调用方决定怎么补。"""
    if not meta_file or not os.path.exists(meta_file):
        return None
    try:
        meta = load_config(meta_file, use_cache=False)
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def write_save_meta(meta_file, server, region, source="build"):
    """写存档元数据。sidecar 与 b30_config.json 同目录，复制存档目录时会一起带走。"""
    meta = {
        "schema": SAVE_META_SCHEMA,
        "server": server,
        "region": region,
        "region_source": source,
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    save_config(meta_file, meta)
    return meta


def infer_region(records, indexes):
    """旧存档没有 save_meta 时，用 id 的收录差集推断区域。

    三库共用同一套编号，CN 独有 / INT 独有的 id 只可能来自对应服；全落在交集就判不出，
    返回 None（交给界面让用户选一次，别猜）。同一份存档同时命中两边 = 混合/手工存档，也不猜。
    """
    int_ids = set(indexes.get("INT_ID", {}))
    cn_ids = set(indexes.get("CN", {}))
    if not cn_ids or not int_ids:
        return None
    cn_only = cn_ids - int_ids
    int_only = int_ids - cn_ids
    votes = {"CN": 0, "INT": 0}
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        rec_id = str(rec.get("id"))
        if rec_id in cn_only:
            votes["CN"] += 1
        elif rec_id in int_only:
            votes["INT"] += 1
    if votes["CN"] and votes["INT"]:
        return None
    if votes["CN"]:
        return "CN"
    if votes["INT"]:
        return "INT"
    return None


def ensure_save_meta(meta_file, records, indexes, server_hint=None):
    """读存档元数据；缺就按入口或 id 差集推断一次并写回（写失败只在内存里用，不阻断）。"""
    meta = read_save_meta(meta_file)
    if meta and meta.get("region") in VALID_REGIONS:
        return meta
    region = SERVER_REGION.get(server_hint or "") or infer_region(records, indexes)
    if region is None:
        return meta
    meta = {
        "schema": SAVE_META_SCHEMA,
        "server": server_hint,
        "region": region,
        "region_source": "inferred",
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        save_config(meta_file, meta)
    except OSError as exc:
        print(f"提示：存档元数据写入失败（按推断值继续）：{exc}")
    return meta


def lookup_song_fields(song_id, song_name, level_index, indexes, *, cn_by_title=False):
    """按当前曲库算出 (artist, levels)。建档与存档回填共用这一份口径，两边不许各写一套匹配规则。

    cn_by_title=True 用于跨服回填：国际服成绩的 id 在国服库里不可信（另一套编号），
    但曲名仍能对上国服库——此时按曲名补 artist/CN 定数，而不是整条跳过。
    """
    artist = None
    # 标注成 dict：不写就被推成 dict[str, None]，后面每塞一个定数都报"值类型是 None"
    levels: dict = {"CN": None, "JP": None, "INT": None}

    cn_song = indexes["CN"].get(str(song_id))
    if cn_song is None and cn_by_title:
        cn_song = indexes.get("CN_TITLE", {}).get(song_name)
    if cn_song:
        artist = cn_song["artist"]
        for diff in cn_song.get("difficulties", []):
            if diff.get("difficulty") == level_index:
                level_value = diff["level_value"]
                levels["CN"] = float(level_value) if isinstance(level_value, int) else level_value
                break
    elif not cn_by_title:
        # 跨服回填（cn_by_title）本来就允许国服库没有这首歌，跳过是正常结果，
        # 逐条打印会把控制台刷满；整条记录最终是否跳过由调用方统一报告。
        print(f"提示：未找到［{song_name}］的国服（曲师，难度）信息")

    jp_song = indexes["JP"].get(song_name)
    if jp_song:
        jp_const = song_const_for_diff(jp_song, level_index)
        if jp_const is not None:
            levels["JP"] = jp_const
    intl_song = indexes["INT"].get(song_name)
    if intl_song:
        intl_const = song_const_for_diff(intl_song, level_index)
        if intl_const is not None:
            levels["INT"] = intl_const

    return artist, levels


def _process_cn_data(b50_data, fields, best_or_new, song_db, jp_song_db, intl_song_db, clip_prefixes=None):
    """处理国服数据（水鱼/落雪）- 保持原有逻辑不变"""
    processed_data = []
    clip_ids = assign_clip_ids(b50_data, best_or_new, clip_prefixes)
    indexes = build_song_indexes(song_db, jp_song_db, intl_song_db)
    
    def process_song(song, i, clip_id):
        try:
            # 基础信息提取
            processed_song = {
                "clip_id": clip_id,
                "id": song[fields["id"]],
                "song_name": song[fields["song_name"]],
                "artist": None,
                "score": song[fields["score"]],
                "rating": song[fields["rating"]],  # 直接使用API返回的rating
                "levels": {"CN": None, "JP": None, "INT": None},  # 三服定数
                "level_index": song[fields["level_index"]],
                "full_combo": song.get(fields["fc"], None),
                "full_chain": song.get(fields["fchain"], None) if song.get(fields["fchain"]) not in [None, ""] else None,  # 国服暂不支持full_chain
                "play_count": None
            }

            # 从曲库补曲师与三服定数（只用于补充信息，不影响rating）
            processed_song["artist"], processed_song["levels"] = lookup_song_fields(
                processed_song["id"], processed_song["song_name"], processed_song["level_index"], indexes)
            migrate_record_levels(processed_song)

            return processed_song
            
        except Exception as e:
            print(f"处理国服曲目 {i} 时出错: {e}")
            return None
    
    # 多线程处理
    with ThreadPoolExecutor() as executor:
        futures = [executor.submit(process_song, song, i, clip_ids[i]) for i, song in enumerate(b50_data)]
        for future in futures:
            if result := future.result():
                processed_data.append(result)
    
    return processed_data

def _parse_play_count(song):
    """提取游玩次数（兼容 play_count / playCount），无效则返回 None。"""
    if not isinstance(song, dict):
        return None
    raw_pc = song.get("play_count")
    if raw_pc is None:
        raw_pc = song.get("playCount")
    try:
        return int(raw_pc) if raw_pc not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _process_intl_data(b50_data, fields, best_or_new, song_db, jp_song_db, intl_song_db, clip_prefixes=None, region="INT"):
    """处理国际服 / 日服数据 - 使用三库合并查找，补全三服定数并按所选区服计算 rating"""
    processed_data = []
    clip_ids = assign_clip_ids(b50_data, best_or_new, clip_prefixes)
    # 三张表只建一次索引：三服定数各自独立补齐，不互相跳过。
    indexes = build_song_indexes(song_db, jp_song_db, intl_song_db)
    _region_upper = str(region or "INT").upper()
    if _region_upper == "JP":
        _rating_order = ("JP", "INT", "CN")
    elif _region_upper == "CN":
        _rating_order = ("CN", "JP", "INT")
    else:
        _rating_order = ("INT", "JP", "CN")
    
    def process_intl_song(song, i, clip_id):
        try:
            # 基础信息提取
            processed_song = {
                "clip_id": clip_id,
                "id": song[fields["id"]],
                "song_name": song[fields["song_name"]],
                "artist": None,      # 曲师：优先国服，其次日服，再国际服
                "score": song[fields["score"]],
                "rating": None,      # 需要计算
                "levels": {"CN": None, "JP": None, "INT": None},  # 三服定数
                "level_index": LEVEL_LABELS[song[fields["level_index"]].upper()],
                "full_combo": CHUNI_COMBO_TYPES[2] if song.get("isAllJustice") else (CHUNI_COMBO_TYPES[1] if song.get("isFullCombo") else None),
                "full_chain": CHUNI_CHAIN_TYPES[song.get(fields["fchain"], None)],   
                "play_count": _parse_play_count(song)
            }
            level_label = REVERSE_LEVEL_LABELS.get(processed_song["level_index"])
            
            # 1. 查找国服数据库（曲师 + CN 定数）
            song_info = indexes["CN_TITLE"].get(processed_song["song_name"])
            if song_info:
                processed_song["artist"] = song_info.get("artist")
                for diff in song_info.get("difficulties", []):
                    if diff.get("difficulty") == processed_song["level_index"]:
                        level_value = diff["level_value"]
                        cn_level = float(level_value) if isinstance(level_value, (int, float, str)) and str(level_value).replace('.', '').isdigit() else level_value
                        processed_song["levels"]["CN"] = cn_level
                        break

            # 2. 查找日服数据库（始终补齐 level_jp，缺失曲师时也补上）
            jp_song_info = indexes["JP"].get(processed_song["song_name"])
            if jp_song_info:
                if not processed_song["artist"]:
                    processed_song["artist"] = song_entry_artist(jp_song_info)
                jp_const = song_const_for_diff(jp_song_info, processed_song["level_index"])
                if jp_const is not None:
                    processed_song["levels"]["JP"] = jp_const

            # 3. 查找国际服数据库（补齐 level_int，缺失曲师时也补上）
            intl_song_info = indexes["INT"].get(processed_song["song_name"])
            if intl_song_info:
                if not processed_song["artist"]:
                    processed_song["artist"] = song_entry_artist(intl_song_info)
                intl_const = song_const_for_diff(intl_song_info, processed_song["level_index"])
                if intl_const is not None:
                    processed_song["levels"]["INT"] = intl_const

            # 4. 按区服优先级计算单曲 rating（JP 优先 JP，INT 优先 INT，CN 优先 CN）
            ref_level = next(
                (processed_song["levels"].get(k) for k in _rating_order if processed_song["levels"].get(k) is not None),
                None,
            )
            if ref_level is not None:
                processed_song["rating"] = calculate_rating(song[fields["score"]], ref_level)
            else:
                print(f"错误：无法获取【{processed_song['song_name']}】的定数，rating设为0")
                processed_song["rating"] = 0

            migrate_record_levels(processed_song)
            return processed_song
            
        except Exception as e:
            print(f"处理国际服曲目 {i} 时出错: {e}")
            return None
    
    # 多线程处理
    with ThreadPoolExecutor() as executor:
        futures = [executor.submit(process_intl_song, song, i, clip_ids[i]) for i, song in enumerate(b50_data)]
        for future in futures:
            if result := future.result():
                processed_data.append(result)
    
    return processed_data

def records_to_best_new(records, best_n=30, new_n=20, region="CN"):
    """把「按难度抓回来的原始成绩」转成 App 认的 {best, new}。

    CHUNITHM-NET 的成绩页只给曲名/难度/分数，不给名次；名次得按 rating 排，
    而 rating 要用定数算。定数在三服曲库里，所以这一步必须留在 App 内做，
    不能塞进浏览器脚本。

    返回 {"best": [...], "new": [...]}，元素字段与 intr 源一致：
    idx / title / difficulty / score / isFullCombo / isAllJustice。
    """
    from core.variables import music_info_path, jp_music_info_path, intl_music_info_path

    song_db = load_config(music_info_path, use_cache=True) or []
    jp_song_db = load_config(jp_music_info_path, use_cache=True) or []
    try:
        intl_song_db = load_config(intl_music_info_path, use_cache=True) or []
    except Exception:
        intl_song_db = []
    indexes = build_song_indexes(song_db, jp_song_db, intl_song_db)

    # wiki 抓來的定數表（music_datasets/level_override.json）優先：
    # 官方曲庫會落後遊戲版本（HERA 遊戲裡 15.1、曲庫還寫 15.0）
    override = {}
    try:
        import json as _json
        import os as _os
        _ov_path = _os.path.join("music_datasets", "level_override.json")
        if _os.path.exists(_ov_path):
            with open(_ov_path, encoding="utf-8") as _f:
                override = _json.load(_f)
    except Exception:
        override = {}

    def _const_from_server(server_key, title, diff_index, name):
        if server_key == "INT":
            info_int = indexes["INT"].get(title)
            if info_int:
                val = song_const_for_diff(info_int, name or diff_index)
                if val is not None:
                    return val
        elif server_key == "CN":
            info = indexes["CN_TITLE"].get(title)
            if info:
                for d in info.get("difficulties", []):
                    if d.get("difficulty") == diff_index:
                        try:
                            return float(d.get("level_value"))
                        except (TypeError, ValueError):
                            pass
        elif server_key == "JP":
            jp = indexes["JP"].get(title)
            if jp:
                val = song_const_for_diff(jp, name or diff_index)
                if val is not None:
                    return val
        return None

    _region_upper = str(region).upper()
    if _region_upper == "JP":
        _db_order = ("JP", "INT", "CN")
    elif _region_upper == "INT":
        _db_order = ("INT", "JP", "CN")
    else:
        _db_order = ("CN", "JP", "INT")

    def level_of(title, difficulty):
        diff_index = LEVEL_LABELS.get(str(difficulty).upper())
        name = REVERSE_LEVEL_LABELS.get(diff_index)
        # 优先依区服查找已同步的分服曲库定数（国服优先 CN，国际服优先 INT，日服优先 JP）
        for server_key in _db_order:
            val = _const_from_server(server_key, title, diff_index, name)
            if val is not None:
                return val
        # 三服曲库均未命中时，仅对非国服再用覆盖表兜底
        if name and _region_upper != "CN":
            ov = (override.get(title) or {}).get(name)
            try:
                if ov not in (None, ""):
                    return float(ov)
            except (TypeError, ValueError):
                pass
        return None

    scored = []
    missing = 0
    for r in records:
        try:
            score = int(str(r.get("score")).replace(",", ""))
        except (TypeError, ValueError):
            continue
        diff = str(r.get("difficulty") or "").upper()
        title = str(r.get("title") or "").strip()
        if not title or diff not in LEVEL_LABELS:
            continue
        const = level_of(title, diff)
        rating = calculate_rating(score, const) if const else 0.0
        if not const:
            missing += 1
        scored.append({
            "idx": r.get("idx"),
            "title": title,
            "difficulty": diff,
            "score": score,
            "isFullCombo": bool(r.get("isFullCombo")),
            "isAllJustice": bool(r.get("isAllJustice")),
            "fullChainLv": int(r.get("fullChainLv") or 0),
            "play_count": _parse_play_count(r),
            "_rating": rating,
        })

    scored.sort(key=lambda x: x["_rating"], reverse=True)

    # 新旧曲：
    # - 国际服 / 日服优先读取从 Google 定数表「新曲のみ」同步来的当期新曲列表（如 Mate），
    #   避免拿国服滞后版本（如 X-VERSE）误判老曲为 New20；
    # - 国服或缺少表时走水鱼版本表逻辑。
    def _deleted_only_titles(songs):
        active, deleted = set(), set()
        for song in songs or []:
            if not isinstance(song, dict):
                continue
            title = song_entry_title(song)
            if not title:
                continue
            if song_entry_deleted(song):
                deleted.add(title)
            else:
                active.add(title)
        return deleted - active

    deleted_titles = (
        _deleted_only_titles(jp_song_db) | _deleted_only_titles(intl_song_db)
    )

    used_versions = []
    new_pool = None
    if _region_upper in ("INT", "JP"):
        try:
            import json as _json
            import os as _os
            from core.sheet_constant_sync import SHEET_NEW_SONGS_PATH, read_sheet_sync_meta, _norm_title, _norm_ver
            _sync_meta = read_sheet_sync_meta() or {}
            _col_key = "int_col_used" if _region_upper == "INT" else "jp_col_used"
            _ver_key = "int_version" if _region_upper == "INT" else "jp_version"
            _region_col = _sync_meta.get(_col_key) or ""
            _region_ver = _sync_meta.get(_ver_key) or _region_col

            _new_path = _os.path.join(SHEET_NEW_SONGS_PATH)
            if _os.path.exists(_new_path):
                with open(_new_path, encoding="utf-8") as _f:
                    _new_doc = _json.load(_f)
                _charts = _new_doc.get("charts") or {}
                _sheet_ver = _new_doc.get("version") or ""
                if _charts and (not _sheet_ver or not _region_col or _norm_ver(_region_col) == _norm_ver(_sheet_ver)):
                    _norm_charts = {_norm_title(t): set(ds) for t, ds in _charts.items() if t}
                    new_pool = [
                        r for r in scored
                        if r["difficulty"] in (_charts.get(r["title"]) or _norm_charts.get(_norm_title(r["title"])) or ())
                    ]
                    used_versions = [_sheet_ver or "SheetNew"]

            # 若国际服滞后日服 1 个版本（sheet_new_songs 为日服新版），按本服曲库的 version 字段判定新曲
            if new_pool is None and _region_ver:
                _target_norm = _norm_ver(_region_ver)
                _new_titles = set()
                if _region_upper == "INT":
                    for _s in intl_song_db or []:
                        if _norm_ver(song_entry_version(_s)) == _target_norm \
                                and not song_entry_deleted(_s) and song_entry_title(_s):
                            _new_titles.add(song_entry_title(_s))
                else:
                    for _s in jp_song_db or []:
                        if _norm_ver(song_entry_version(_s)) == _target_norm \
                                and not song_entry_deleted(_s) and song_entry_title(_s):
                            _new_titles.add(song_entry_title(_s))
                if _new_titles:
                    _new_norm_titles = {_norm_title(t) for t in _new_titles}
                    new_pool = [
                        r for r in scored
                        if r["title"] in _new_titles or _norm_title(r["title"]) in _new_norm_titles
                    ]
                    used_versions = [_region_ver]
        except Exception:
            new_pool = None

    if new_pool is None:
        ver_of = {}
        for song in song_db:
            title = song.get("title")
            if not title:
                continue
            try:
                ver_val = int(song.get("version") or 0)
            except (TypeError, ValueError):
                continue
            # 同名 WORLD'S END 譜面不得覆蓋本體曲的版本號，否則舊曲會被誤判進 New 20
            if title not in ver_of or not _is_worlds_end_song(song):
                ver_of[title] = ver_val
        versions = sorted({v for v in ver_of.values() if v}, reverse=True)
        latest_titles, version_titles = set(), {}
        try:
            from core.music_meta import cn_version_titles
            from core.variables import fish_latest_version_path
            latest_titles = set((load_config(fish_latest_version_path, use_cache=True) or {}).get("version") or [])
            version_titles = cn_version_titles() or {}
        except Exception:
            latest_titles, version_titles = set(), {}
        if latest_titles and version_titles:
            used_versions = [v for v in versions if version_titles.get(v) in latest_titles]
            if not used_versions:
                used_versions = versions[:2]
        else:
            used_versions = versions[:2]
        new_pool = [r for r in scored if ver_of.get(r["title"], 0) in set(used_versions)]
    if deleted_titles:
        # 已刪曲（meta.deleted == true）仍可查定數、算進 Best 30，但不得誤入當期 New 20。
        new_pool = [r for r in new_pool if r["title"] not in deleted_titles]
    new = new_pool[:new_n]

    # VERSE / X-VERSE 起 Best 30 為舊曲（排除當期新曲池），避免新曲重複佔用 Best 與 New
    new_ids = {id(r) for r in new_pool}
    best = [r for r in scored if id(r) not in new_ids][:best_n]
    for item in scored:
        item.pop("_rating", None)
    return {
        "best": best,
        "new": new,
        "_missing_levels": missing,
        "_new_versions": used_versions,
    }
