"""① 存檔：把「從成績資料建一份新存檔」的業務流程收成 core（cli／UI 共用、零 UI 依賴）。

來源：凍結舊倉庫 `st_pages/1_Setup_Achivments.py`（三服建檔／CSV 貼分／油猴 JSON 上傳）。
這一版只搬資料與純邏輯：

- `list_sources()`：支援的兩種文字來源與欄位，給 cli／頁面組提示用。
- `parse_records(source, text)`：CSV／油猴（CHUNITHM-NET 抓包）JSON → 正規化成績記錄。
- `create_save(username, records, ...)`：實際落盤（`b30_datas/<user>/<save_id>/` 目錄樹、
  `b30_raw.json`、`b30_config.json`、`save_meta.json`、`customization.json`）。
- `build_video_config(save_paths, ...)`：成績＋卡片／素材 → `video_configs.json`；
  缺圖／缺影片改成回傳 `warnings`，不再印 UI。
- `save_from_text(...)`：parse + create +（可選）build 一條龍。
- `create_save_from_pool(...)`：國服查分器候選池（`data_utils.build_cn_pool` 的回傳）
  收斂成存檔；去重／排序／截斷的口徑只此一份，UI 與 cli 不再各寫一套。

刻意沒搬（都是 UI／舊 session 的事，見 HANDOFF_20261209_wave1.md 第 3 節）：
OAuth 授權與查分器取數（水魚／落雪）、`st.session_state` 導頁、`st.toast`／`st.error`、
解析結果預覽、缺 meta 曲名對話框、存檔下拉／切換／刪除、`_save_just_created` 這類旗標。
本模組只吃「呼叫方已經拿到的文字」並回純 dict/list；要不要顯示、下一步去哪裡由呼叫方決定。

路徑語義照舊：`b30_datas/...` 這類**相對路徑**是存檔格式的一部分（`video_configs.json`
存的就是相對路徑），回傳的 `paths` 也維持這個形狀。但**讀寫一律先過 `resolve_data_path`**
錨到 `DATA_ROOT`：呼叫方從哪個 cwd 進來、root 給相對還是絕對，落盤位置都一樣，不靠 cwd。
root 由呼叫方顯式傳入，預設 `core.paths.DEFAULT_SAVE_ROOT`。

唯一還沒拔掉的過渡依賴：`core.page_utils.records_to_best_new` 內部自己用
`core.variables` 的相對曲庫路徑（P2 才統一 resolver），所以建檔補全那一段會暫時
`chdir(DATA_ROOT)` 再還原（同 `core.paths.enter_data_root` 的過渡策略），不是長期改 cwd。
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
from contextlib import contextmanager
from datetime import datetime
from typing import Optional

from core.contracts import CoreError, NotReady
from core.data_utils import (
    _process_b50_data,
    gen_video_config,
    jp_music_info_path,
    load_config_with_types,
    music_info_path,
    save_config_with_types,
)
from core.page_utils import VALID_REGIONS, records_to_best_new, write_save_meta
from core.paths import (
    DATA_ROOT,
    DEFAULT_SAVE_ROOT,
    DOWNLOADS_DIR,
    get_data_paths,
    is_save_id,
    load_config,
    read_global_config,
    resolve_app_path,
    resolve_data_path,
    save_config,
)
from core.schema import B30Record, validate_b30_records
from core.variables import LEVEL_LABELS, REVERSE_LEVEL_LABELS

__all__ = [
    "list_sources",
    "parse_records",
    "create_save",
    "build_video_config",
    "save_from_text",
    "create_save_from_pool",
]

SOURCES = ("csv", "monkey")
SAVE_ID_FORMAT = "%Y%m%d_%H%M%S"

# 舊頁面 `_OTHER_DIFF_ALIASES`：CSV 的難度欄允許縮寫與中文（紫/红/綠/绿/青）。
_DIFF_ALIASES = {
    "B": "BASIC", "BASIC": "BASIC",
    "A": "ADVANCED", "ADVANCED": "ADVANCED",
    "E": "EXPERT", "EXPERT": "EXPERT",
    "M": "MASTER", "MASTER": "MASTER",
    "U": "ULTIMA", "ULTIMA": "ULTIMA",
    "紫": "MASTER", "红": "EXPERT", "綠": "ADVANCED", "绿": "ADVANCED", "青": "BASIC",
}
# 舊頁面 `_OTHER_HEADER_HINTS`：第一列像標題就跳過。
_HEADER_HINTS = ("曲名", "歌名", "title", "song", "分数", "分數", "score", "难度", "難度", "difficulty")
_SCORE_MAX = 1010000
_USERNAME_BAD_CHARS = set('\\/:*?"<>|')

# 連擊狀態的存檔寫法（與舊版一致）：None / fullcombo / alljustice。
_AJ_TOKENS = ("alljustice", "alljusticecritical", "aj", "ajc")
_FC_TOKENS = ("fullcombo", "fc")


# --------------------------------------------------------------------- 來源描述
def list_sources() -> dict:
    """支援的文字來源與所需欄位（給 cli `save sources`／頁面提示用，純資料）。"""
    return {
        "csv": {
            "label": "CSV／手填成績（無查分器）",
            "required": ["song_name|id", "score"],
            "optional": ["level_index", "full_combo"],
            "fields": {
                "song_name|id": "第一欄：曲名（日文原名）或曲庫 ID，例如 11450",
                "level_index": "難度 BASIC/ADVANCED/EXPERT/MASTER/ULTIMA 或 B/A/E/M/U，"
                               "省略時按 MASTER",
                "score": "分數 0–1010000，可帶千分位逗號",
                "full_combo": "可選的 AJ／FC 標記（可寫在任一欄）",
            },
            "delimiters": [",", ";", "\t"],
            "header_skipped": True,
            "comment_prefix": "#",
            "difficulty_default": "MASTER",
            "score_range": [0, _SCORE_MAX],
            "example": "天使のクローバー,MASTER,1009957\n11450,M,1007500,AJ",
        },
        "monkey": {
            "label": "油猴 JSON／CHUNITHM-NET 抓包成績",
            "required": ["song_name|title", "score"],
            "optional": ["level_index", "full_combo", "full_chain", "play_count", "id"],
            "fields": {
                "song_name|title": "曲名；另接受 id／idx／song_id／mid",
                "level_index": "level_index 數字，或 difficulty／level_name 難度名",
                "score": "分數 0–1010000",
                "full_combo": "isAllJustice/isFullCombo 布林，或 full_combo／fc 字串",
                "full_chain": "full_chain 字串，或 fullChainLv 索引（0/1/2）",
                "play_count": "play_count／playCount",
            },
            "accepts": ["records", "best/new", "top-level list"],
            "example": '{"records": [{"idx": 11450, "title": "天使のクローバー", '
                       '"difficulty": "MASTER", "score": 1009957, "isAllJustice": true}]}',
        },
    }


# --------------------------------------------------------------------- 小工具
def _io_path(path: str) -> str:
    """把存檔形狀的路徑換成實際 I/O 用的絕對路徑。

    存檔裡的 `b30_datas\\...` 是相對 `DATA_ROOT` 的格式；`resolve_data_path` 負責錨定，
    這樣不管誰從哪個 cwd 呼叫，讀寫都落在同一個資料根（也不會有「寫進呼叫方 cwd」的意外）。
    """
    if not path:
        return ""
    return path if os.path.isabs(path) else resolve_data_path(path)


@contextmanager
def _at_data_root():
    """暫時把 cwd 對齊 `DATA_ROOT`（只包住還用相對曲庫路徑的舊函式），結束一定還原。

    過渡期措施：`records_to_best_new` 內部 `from core.variables import music_info_path`
    拿到的是 `./music_datasets/...`（P2 才統一成 resolver），不 chdir 就會讀不到曲庫。
    這裡不讀 cwd 當路徑基準，只是替舊 callee 補上它假設的 cwd。
    """
    previous = os.getcwd()
    target = DATA_ROOT
    changed = False
    try:
        if target and os.path.isdir(target) and \
                os.path.normcase(os.path.abspath(previous)) != os.path.normcase(os.path.abspath(target)):
            os.chdir(target)
            changed = True
        yield
    finally:
        if changed:
            os.chdir(previous)


def _coerce_int(value) -> Optional[int]:
    """把 "1,009,957" / 1009957 / "1009957" 一律收成 int；收不了回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        text = str(value).strip().replace(",", "")
    except (TypeError, ValueError):
        return None
    if not text:
        return None
    try:
        return int(text)
    except (TypeError, ValueError):
        try:
            number = float(text)
        except (TypeError, ValueError):
            return None
        return int(number) if number.is_integer() else None


def _coerce_float(value) -> Optional[float]:
    """把 15 / "15.2" / "16,8543" 收成 float；收不了回 None。

    候選池的單曲 Rating 帶小數（`16.8543`），`_coerce_int` 會把它判成 None，
    排序與去重就全部退化成 0 —— 另開一個浮點版本，不改變既有整數欄位的口徑。
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(str(value).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def _level_index_from(value, default: Optional[int] = None) -> Optional[int]:
    """難度 → level_index：吃 int、'3'、'MASTER'、'M'、'紫'；認不出回 default。"""
    number = _coerce_int(value)
    if number is not None and 0 <= number <= 4:
        return number
    if isinstance(value, str):
        token = value.strip()
        if token:
            label = _DIFF_ALIASES.get(token.upper()) or _DIFF_ALIASES.get(token)
            if label:
                return LEVEL_LABELS[label]
    return default


def _normalize_combo(record: dict) -> Optional[str]:
    """把各來源的 AJ／FC 表示法收成存檔用的 `alljustice`／`fullcombo`／None。"""
    raw = record.get("full_combo")
    text = str(raw or "").strip().lower().replace("_", "")
    if text in _AJ_TOKENS:
        return "alljustice"
    if text in _FC_TOKENS:
        return "fullcombo"
    if record.get("isAllJustice"):
        return "alljustice"
    if record.get("isFullCombo"):
        return "fullcombo"
    return None


def _chain_label(record: dict) -> Optional[str]:
    """把 full_chain 字串或 fullChainLv 索引收成 `fullchain`／`fullchain2`／None。"""
    raw = record.get("full_chain")
    text = str(raw or "").strip().lower()
    if text in ("fullchain", "fullchain2"):
        return text
    number = _coerce_int(record.get("fullChainLv"))
    # CHUNI_CHAIN_TYPES = [None, "fullchain", "fullchain2"]；越界一律當未達成
    if number in (1, 2):
        return ("fullchain", "fullchain2")[number - 1]
    return None


def _chain_index(value) -> int:
    """存檔 `full_chain` → b30_raw 的 fullChainLv（0 是未達成）。"""
    if isinstance(value, bool):
        return 0
    number = _coerce_int(value if not isinstance(value, str) else None)
    if number in (1, 2):
        return number
    text = str(value or "").strip().lower()
    return {"fullchain": 1, "fullchain2": 2}.get(text, 0)


def _song_title_map() -> dict:
    """曲 ID → 日文原名：國服庫的 id，加上日服庫 meta.idx（兩邊編號同源）。

    舊頁面 `_other_song_id_map` 逐字照搬：CSV 可以寫曲庫 ID，補全前先換成曲名，
    否則 `records_to_best_new` 用曲名比對會一條都不中。
    """
    try:
        song_db = load_config(music_info_path, use_cache=True) or []
        jp_db = load_config(jp_music_info_path, use_cache=True) or []
    except Exception as exc:  # noqa: BLE001 - 曲庫壞掉是環境問題，轉成人話往上丟
        raise CoreError("song_db_unavailable", f"曲庫讀不到，無法補全成績：{exc}") from exc
    mapping = {}
    for song in song_db if isinstance(song_db, list) else []:
        if not isinstance(song, dict):
            continue
        if song.get("id") is not None and song.get("title"):
            mapping[str(song["id"])] = song["title"]
    for song in jp_db if isinstance(jp_db, list) else []:
        if not isinstance(song, dict):
            continue
        meta = song.get("meta") or {}
        if meta.get("idx") and meta.get("title"):
            mapping.setdefault(str(meta["idx"]), meta["title"])
    return mapping


def _song_id_by_title() -> dict:
    """曲名 → 曲庫 ID（`_song_title_map` 的反查）。

    舊 CSV 建檔的記錄沒有 idx，`_process_intl_data` 會寫出 `"id": None`，影片命名
    就變成 `None-MASTER.mp4`（永遠配不到素材）。這裡用同一份曲庫反查補上，
    只補空值、不動格式；查不到就維持 None（跟舊版一樣）。純數字 ID 轉回 int，
    跟其他來源的存檔一致（`B30Record.id` 允許 int | str，但下游慣例是 int）。
    """
    mapping = {}
    for song_key, title in _song_title_map().items():
        mapping.setdefault(str(title), int(song_key) if str(song_key).isdigit() else song_key)
    return mapping


# --------------------------------------------------------------------- CSV 解析
def _parse_csv_rows(text: str) -> tuple[list[dict], list[str], int]:
    """解析「曲名或曲ID,難度,分數[,FC/AJ]」的文字。

    逐字照搬舊頁面 `_parse_other_score_rows` 的規則（分隔符 Sniffer、標題列跳過、
    空欄丟掉、難度/分數/AJ／FC 可在任一欄）。回 `(rows, errors, 資料行數)`；
    rows 是 `{title, difficulty, score, isFullCombo, isAllJustice}`。
    """
    rows: list[dict] = []
    errors: list[str] = []
    raw_lines = [
        line for line in str(text or "").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not raw_lines:
        return rows, ["沒有任何資料行"], 0

    sample = "\n".join(raw_lines[:5])
    delimiter = ","
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except Exception:  # noqa: BLE001 - Sniffer 失敗就退回「Tab 比逗號多就用 Tab」
        if sample.count("\t") > sample.count(","):
            delimiter = "\t"
    parsed = list(csv.reader(io.StringIO("\n".join(raw_lines)), delimiter=delimiter))

    start = 0
    if parsed:
        head = " ".join(str(cell).strip().lower() for cell in parsed[0])
        # 標題列的特徵：命中提示字、而且整列沒有數字（有數字的列可能是「曲名含 score」的資料）
        if any(hint in head for hint in _HEADER_HINTS) and not any(ch.isdigit() for ch in head):
            start = 1

    for line_no, cells in enumerate(parsed[start:], start=start + 1):
        # 舊版直接把空欄濾掉：`曲名,,分數` 也能解析成兩欄，不要改成按位置取
        values = [str(cell).strip() for cell in cells if str(cell).strip() != ""]
        if not values:
            continue
        title = values[0]
        difficulty = None
        score = None
        full_combo = aj = False
        rest = values[1:]
        index = 0
        while index < len(rest):
            token = rest[index]
            plain = token.replace(",", "").strip()
            upper = plain.upper()
            if upper in _DIFF_ALIASES or plain in _DIFF_ALIASES:
                difficulty = _DIFF_ALIASES.get(upper) or _DIFF_ALIASES.get(plain)
                index += 1
                continue
            if plain.isdigit() and score is None:
                score = int(plain)
                index += 1
                continue
            low = upper.replace("_", "")
            if low in ("AJ", "AJC", "AJCRITICAL", "ALLJUSTICE", "ALLJUSTICECRITICAL"):
                aj = True
                full_combo = True
            elif low in ("FC", "FULLCOMBO"):
                full_combo = True
            index += 1
        if not title:
            errors.append(f"第 {line_no} 行：沒有曲名")
            continue
        if score is None:
            errors.append(f"第 {line_no} 行「{title}」：沒有分數")
            continue
        if score < 0 or score > _SCORE_MAX:
            errors.append(f"第 {line_no} 行「{title}」：分數 {score} 超出 0–{_SCORE_MAX}")
            continue
        rows.append({
            "title": title,
            "difficulty": difficulty or "MASTER",
            "score": score,
            "isFullCombo": full_combo,
            "isAllJustice": aj,
        })
    return rows, errors, len(parsed[start:])


def _csv_row_to_record(row: dict) -> B30Record:
    """CSV 的一列 → 成績記錄（純欄位，不定 rating；補全在 create_save 內做）。"""
    title = str(row.get("title") or "").strip()
    record: B30Record = {
        # 曲名欄可能是曲庫 ID，補全時再用曲庫換成曲名（舊頁面同一順序）
        "song_name": title,
        "level_index": _level_index_from(row.get("difficulty"), default=3) or 3,
        "score": int(row.get("score") or 0),
        "full_combo": "alljustice" if row.get("isAllJustice") else (
            "fullcombo" if row.get("isFullCombo") else None),
        "full_chain": None,
        "play_count": None,
    }
    song_id = _coerce_int(title)
    if song_id is not None:
        record["id"] = song_id
    return record


# --------------------------------------------------------------------- 猴子 JSON 解析
def _monkey_item_to_record(item: dict) -> Optional[B30Record]:
    """油猴／CHUNITHM-NET 的單筆成績 → 成績記錄；缺曲名或分數回 None（由呼叫端記錯）。"""
    if not isinstance(item, dict):
        return None
    title = str(item.get("song_name") or item.get("title") or item.get("name") or "").strip()
    if not title:
        return None
    score = _coerce_int(item.get("score"))
    if score is None or score < 0 or score > _SCORE_MAX:
        return None
    level_index = _level_index_from(item.get("level_index"))
    if level_index is None:
        level_index = _level_index_from(item.get("difficulty"))
    if level_index is None:
        level_index = _level_index_from(item.get("level_name"), default=3)
    record: B30Record = {
        "song_name": title,
        "level_index": level_index if level_index is not None else 3,
        "score": score,
        "full_combo": _normalize_combo(item),
        "full_chain": _chain_label(item),
        "play_count": _coerce_int(item.get("play_count", item.get("playCount"))),
    }
    song_id = item.get("id")
    if song_id is None:
        song_id = item.get("idx")
    if song_id is None:
        song_id = item.get("song_id")
    if song_id is None:
        song_id = item.get("mid")
    if song_id is not None:
        record["id"] = song_id
    return record


def _parse_monkey_records(text: str) -> tuple[list[B30Record], list[str], int]:
    """解析油猴 JSON。接受三種形狀（舊頁面實際吃過的）：

    1. `{"records": [...], "count": N, "diag": [...]}`：瀏覽器腳本抓包檔；
    2. `{"best": [...], "new": [...]}`：CHUNITHM-NET 匯出／已分組的成績；
    3. 最外層直接是陣列：手動整理過的成績清單。

    回 `(records, errors, 候選筆數)`。JSON 格式壞是 CoreError（不是空清單）。
    """
    body = str(text or "").lstrip("\ufeff")
    try:
        raw = json.loads(body)
    except ValueError as exc:
        raise CoreError("records_invalid", f"JSON 格式錯誤：{exc}") from exc

    candidates = None
    if isinstance(raw, list):
        candidates = raw
    elif isinstance(raw, dict):
        if isinstance(raw.get("records"), list):
            candidates = raw["records"]
        elif isinstance(raw.get("best"), list) or isinstance(raw.get("new"), list):
            # 舊頁面先讀 best 再讀 new；扁平化後由 create_save 重新按 rating 排名
            candidates = list(raw.get("best") or []) + list(raw.get("new") or [])
        else:
            raise CoreError(
                "records_invalid",
                "JSON 裡找不到成績：需要 records 陣列，或 best／new 兩個陣列。",
            )
    else:
        raise CoreError("records_invalid", f"JSON 最外層應該是物件或陣列（讀到 {type(raw).__name__}）。")

    records: list[B30Record] = []
    errors: list[str] = []
    for index, item in enumerate(candidates):
        record = _monkey_item_to_record(item)
        if record is None:
            reason = "缺少曲名" if not str((item or {}).get("title") or (item or {}).get("song_name") or "").strip() \
                else "缺少分數或分數超出 0–1010000"
            errors.append(f"第 {index + 1} 筆：{reason}")
            continue
        records.append(record)
    return records, errors, len(candidates)


# --------------------------------------------------------------------- 公開：解析
def parse_records(source: str, text: str) -> list[B30Record]:
    """把 CSV 或油猴 JSON 文字解析成成績記錄（純欄位，未補定數／rating）。

    格式錯（JSON 壞、整批都解析不出來）丟 `CoreError("records_invalid", 人話)`；
    內容是空的（沒資料行／空陣列）丟 `NotReady`。部分壞行會被略過，只回有效的那些
    （舊頁面也是這樣：逐行警告、能建的照建；這裡沒有 warnings 通道，所以只在全滅時報錯）。
    """
    key = str(source or "").strip().lower()
    if key not in SOURCES:
        raise CoreError("source_invalid", f"不支援的來源：{source!r}（可用：{'／'.join(SOURCES)}）")
    body = str(text or "").strip()
    if not body:
        raise NotReady("沒有可解析的成績文字", hint="貼上 CSV 或上傳 JSON 後再試")

    if key == "csv":
        rows, errors, data_rows = _parse_csv_rows(body)
        if not rows:
            if data_rows == 0:
                raise NotReady("CSV 裡沒有任何資料行", hint="每行一筆：曲名,難度,分數")
            detail = "；".join(errors[:5]) + ("…" if len(errors) > 5 else "")
            raise CoreError("records_invalid", f"CSV 解析失敗：{detail or '沒有可用的資料行'}")
        return [_csv_row_to_record(row) for row in rows]

    records, errors, candidates = _parse_monkey_records(body)
    if not records:
        if candidates == 0:
            raise NotReady("JSON 裡沒有任何成績記錄", hint="確認檔案包含 records 或 best/new 陣列")
        detail = "；".join(errors[:5]) + ("…" if len(errors) > 5 else "")
        raise CoreError("records_invalid", f"JSON 解析失敗：{detail or '沒有可用的成績記錄'}")
    return records


# --------------------------------------------------------------------- 建檔補全
def _record_is_enriched(record: dict) -> bool:
    """是否已是完整的 `b30_config.json` 記錄（有 clip_id／rating／level_index）。"""
    return (
        bool(str(record.get("clip_id") or "").strip())
        and record.get("rating") is not None
        and record.get("level_index") is not None
        and bool(str(record.get("song_name") or "").strip())
    )


def _to_ranking_record(record: dict, title_map_cache: dict) -> dict:
    """成績記錄 → `records_to_best_new` 吃的排名輸入（idx/title/difficulty/score/...）。"""
    title = str(record.get("song_name") or record.get("title") or "").strip()
    if not title:
        raise CoreError("records_invalid", "有一筆成績沒有曲名，無法建檔。")
    if title.isdigit():
        # CSV 可寫曲庫 ID：跟舊頁面一樣先換成曲名，否則曲名比對會整批落空
        if "map" not in title_map_cache:
            title_map_cache["map"] = _song_title_map()
        title = title_map_cache["map"].get(title, title)

    level_index = _level_index_from(record.get("level_index"))
    if level_index is None:
        level_index = _level_index_from(record.get("difficulty"))
    if level_index is None:
        level_index = 3
    label = REVERSE_LEVEL_LABELS.get(level_index, "MASTER")

    score = _coerce_int(record.get("score"))
    if score is None:
        raise CoreError("records_invalid", f"「{title}」沒有分數，無法建檔。")
    if score < 0 or score > _SCORE_MAX:
        raise CoreError("records_invalid", f"「{title}」分數 {score} 超出 0–{_SCORE_MAX}。")

    combo = _normalize_combo(record)
    song_id = record.get("id")
    if song_id in (None, ""):
        song_id = record.get("idx")
    if song_id in (None, ""):
        if "reverse" not in title_map_cache:
            title_map_cache["reverse"] = _song_id_by_title()
        song_id = title_map_cache["reverse"].get(title)
    return {
        "idx": song_id,
        "title": title,
        "difficulty": label,
        "score": score,
        "isFullCombo": combo in ("fullcombo", "alljustice"),
        "isAllJustice": combo == "alljustice",
        "fullChainLv": _chain_index(record.get("full_chain")),
        "play_count": _coerce_int(record.get("play_count")),
    }


def _raw_entry(record: dict) -> dict:
    """完整記錄 → `b30_raw.json` 的排名輸入形狀（欄位同舊頁面的抓包檔）。"""
    level_index = _level_index_from(record.get("level_index"), default=3) or 3
    combo = _normalize_combo(record)
    return {
        "idx": record.get("id"),
        "title": record.get("song_name"),
        "difficulty": REVERSE_LEVEL_LABELS.get(level_index, "MASTER"),
        "score": _coerce_int(record.get("score")),
        "isFullCombo": combo in ("fullcombo", "alljustice"),
        "isAllJustice": combo == "alljustice",
        "fullChainLv": _chain_index(record.get("full_chain")),
        "play_count": _coerce_int(record.get("play_count")),
    }


def _enrich_records(records: list[dict], *, region: str, save_paths: dict) -> list[dict]:
    """半成品記錄 → 完整 B30Record：曲庫補 artist／三服定數、算 rating、分 B30/N20。

    走的路徑與舊頁面 CSV／抓包檔完全同一條：
    `records_to_best_new`（排名）→ `_process_b50_data`（補全、寫 b30_raw／b30_config）。
    兩者都是既有 core 函式，這裡不重寫匹配或算分規則。
    """
    title_map_cache: dict = {}
    ranking = [_to_ranking_record(record, title_map_cache) for record in records]
    parts = [record.get("_part") for record in records]
    if parts and all(part in ("Best", "New", "Select") for part in parts):
        # 國服候選池已自帶查分器原分組（Best / New / Select），直接沿用不再重切
        best = [row for row, part in zip(ranking, parts) if part == "Best"]
        select = [row for row, part in zip(ranking, parts) if part == "Select"]
        new = [row for row, part in zip(ranking, parts) if part == "New"]
        clip_prefixes = ["Best"] * len(best) + ["Select"] * len(select) + ["New"] * len(new)
        raw_payload = {"best": best + select, "new": new}
    else:
        converted = records_to_best_new(ranking, region=region)
        best = list(converted.get("best") or [])
        new = list(converted.get("new") or [])
        if not best and not new:
            raise CoreError(
                "records_invalid",
                "沒有任何成績能算出 rating：曲名／難度對不上曲庫，或分數欄沒解析到。",
            )
        # 分組內連續編號：舊 `assign_clip_ids` 的預設全局規則在「B30 不滿 30 條」時會把
        # N20 編成 Best_21…（page_utils 的踩坑註解），建新檔一律顯式給前綴。
        clip_prefixes = ["Best"] * len(best) + ["New"] * len(new)
        raw_payload = {"best": best, "new": new}
    processed = _process_b50_data(
        raw_payload,
        "intr",
        save_paths["raw_file"],
        save_paths["data_file"],
        "全都要",
        clip_prefixes=clip_prefixes,
        region=region,
    )
    processed = list(processed or [])
    if not processed:
        raise CoreError("records_invalid", "建檔後沒有任何曲目：這批成績的曲名／難度都對不上曲庫。")
    return processed


# --------------------------------------------------------------------- 建檔寫盤
def _theme_style(theme: str) -> dict:
    """讀 `assets/themes/<theme>.json` 當 customization.json 的預設內容。"""
    name = str(theme or "default").strip() or "default"
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise CoreError("theme_invalid", f"主題名稱不合法：{theme!r}")
    path = resolve_app_path(os.path.join("assets", "themes", f"{name}.json"))
    if not os.path.isfile(path):
        raise CoreError("theme_invalid", f"找不到主題樣式：{name}（預期檔案：{path}）")
    style = load_config(path, use_cache=False)
    if not isinstance(style, dict):
        raise CoreError("theme_invalid", f"主題樣式不是物件：{name}")
    style = dict(style)
    # 檔名就是主題名；顯式寫回避免外部改過的主題檔留下不一致的 themes
    style["themes"] = name
    return style


def _validate_target(username, save_id, region) -> tuple[str, str, str]:
    name = str(username or "").strip()
    if not name:
        raise CoreError("username_invalid", "使用者名稱不能是空的。")
    bad = sorted(set(name) & _USERNAME_BAD_CHARS)
    if bad or name in (".", ".."):
        raise CoreError("username_invalid", f"使用者名稱不能包含 {''.join(bad) or '路徑片段'}：{name}")
    sid = save_id or datetime.now().strftime(SAVE_ID_FORMAT)
    sid = str(sid).strip()
    if not is_save_id(sid):
        raise CoreError("save_id_invalid", f"存檔 ID 形狀要是 YYYYmmdd_HHMMSS（收到 {sid!r}）。")
    zone = str(region or "").strip().upper()
    if zone not in VALID_REGIONS:
        raise CoreError("region_invalid", f"區服只接受 {'／'.join(VALID_REGIONS)}（收到 {region!r}）。")
    return name, sid, zone


def create_save(username, records, *, save_id=None, region="CN", server="lxns",
                theme="default", root=None) -> dict:
    """建立一份新存檔：目錄樹 + `b30_raw.json` + `b30_config.json` + `save_meta.json`
    + `customization.json`。

    `records` 接受兩種：

    - **半成品**（`parse_records` 的回傳）：逐筆補曲庫欄位、算 rating、分 B30/N20；
    - **完整 B30Record**（已帶 `clip_id` 與 `rating`，例如呼叫方自己整理好的）：
      直接落盤，不再重算（存檔數值以呼叫方為準）。

    建檔到一半失敗會把「這次新建的目錄」清掉，不留半截存檔。
    回 `{"username", "save_id", "paths"}`，`paths` 是 `core.paths.get_data_paths` 的形狀。
    """
    if not isinstance(records, (list, tuple)) or not records:
        raise NotReady("沒有任何成績記錄", hint="先用 parse_records 解析 CSV／JSON")
    records = [record for record in records if isinstance(record, dict)]
    if not records:
        raise CoreError("records_invalid", "成績記錄全部不是物件，無法建檔。")

    name, sid, zone = _validate_target(username, save_id, region)
    save_server = str(server or "").strip() or "unknown"
    save_root = root if root is not None else DEFAULT_SAVE_ROOT
    paths = get_data_paths(name, sid, save_root)
    # 回傳給呼叫方的是存檔形狀（可能是相對路徑）；實際讀寫一律錨到 DATA_ROOT。
    io_paths = {key: _io_path(value) for key, value in paths.items()}
    save_dir = os.path.dirname(io_paths["data_file"])

    if os.path.isdir(save_dir) and os.listdir(save_dir):
        raise CoreError("save_exists", f"存檔已存在：{name}/{sid}。請換一個 save_id，或先刪掉舊存檔。")

    created_dir = not os.path.isdir(save_dir)
    os.makedirs(save_dir, exist_ok=True)
    try:
        os.makedirs(io_paths["image_dir"], exist_ok=True)
        os.makedirs(io_paths["output_video_dir"], exist_ok=True)

        enriched_flags = [_record_is_enriched(record) for record in records]
        if all(enriched_flags):
            errors = validate_b30_records(records)
            if errors:
                raise CoreError("records_invalid", "成績記錄格式不對：" + "；".join(errors[:6]))
            # 完整記錄：拆回 b30_raw 的 best/new 形狀（Best_／New_ 前綴），存檔格式照舊
            best = [record for record in records
                    if not str(record.get("clip_id") or "").startswith("New_")]
            new = [record for record in records
                   if str(record.get("clip_id") or "").startswith("New_")]
            save_config(io_paths["raw_file"], {
                "best": [_raw_entry(record) for record in best],
                "new": [_raw_entry(record) for record in new],
            })
            save_config_with_types(io_paths["data_file"], records)
            enriched = records
        else:
            if any(enriched_flags):
                raise CoreError(
                    "records_invalid",
                    "成績記錄混合了「完整（有 clip_id/rating）」與「半成品」兩種格式，請統一。",
                )
            # 半成品：`_enrich_records` 內部的 `_process_b50_data` 會寫 b30_raw／b30_config；
            # 再走一次 save_config_with_types 是為了沿用「存檔一律經型別清洗」的舊口徑。
            # `_at_data_root`：`records_to_best_new` 還在用相對曲庫路徑（過渡期，見檔頭）。
            with _at_data_root():
                enriched = _enrich_records(records, region=zone, save_paths=io_paths)
            save_config_with_types(io_paths["data_file"], enriched)

        write_save_meta(io_paths["meta_file"], server=save_server, region=zone, source="build")
        save_config(io_paths["custom_style"], _theme_style(theme))
    except BaseException:
        # 建檔失敗不能留半截存檔（舊頁面也是整目錄刪掉再報錯）
        if created_dir:
            shutil.rmtree(save_dir, ignore_errors=True)
        raise

    return {"username": name, "save_id": sid, "paths": paths}


# --------------------------------------------------------------------- 影片配置
def _video_config_defaults() -> tuple:
    """舊頁面用的全域預設（CLIP_START_INTERVAL／CLIP_PLAY_TIME／佔位文字）。"""
    try:
        config = read_global_config() or {}
    except Exception:  # noqa: BLE001 - 設定檔缺失時交給 gen_video_config 的內建預設
        return None, None, False
    interval = config.get("CLIP_START_INTERVAL")
    if isinstance(interval, (list, tuple)) and len(interval) >= 2:
        try:
            interval = (int(interval[0]), int(interval[1]))
        except (TypeError, ValueError):
            interval = None
    else:
        interval = None
    try:
        play_time = int(config.get("CLIP_PLAY_TIME"))
    except (TypeError, ValueError):
        play_time = None
    placeholders = bool(config.get("DEFAULT_COMMENT_PLACEHOLDERS"))
    return interval, play_time, placeholders


def _archive_path(path) -> str:
    """把檢查用的絕對素材路徑換回存檔格式（`DATA_ROOT` 相對、反斜線）。

    存檔裡的 `main_image`／`video` 一律是相對路徑（例如 `b30_datas\\...\\Best_1.png`、
    `videos\\downloads\\1-MASTER.mp4`）；`resolve_data_path` 才負責在讀取時錨回資料根。
    gen_video_config 會把收到什麼就存什麼，所以這裡送絕對路徑讓「檔案存不存在」判斷
    不受 cwd 影響，寫回前再換回相對形式，格式不變。
    """
    if not path:
        return ""
    normalized = os.path.normpath(str(path))
    if not os.path.isabs(normalized):
        return normalized
    try:
        return os.path.normpath(os.path.relpath(normalized, resolve_data_path(".")))
    except ValueError:  # Windows 不同磁碟：留絕對路徑，至少不會誤判成相對
        return normalized


def build_video_config(save_paths: dict, *, clip_start_interval=None,
                       clip_play_time=None) -> dict:
    """用存檔的 `b30_config.json` ＋ 卡片圖／素材目錄產生 `video_configs.json`。

    缺圖／缺影片的警告收進回傳的 `warnings`（不印 UI、不中斷）。
    回 `{"created": bool, "warnings": [...], "main_count": N}`。
    存檔還沒有曲目資料時丟 `NotReady`（不是錯誤）。
    """
    if not isinstance(save_paths, dict):
        raise CoreError("save_paths_invalid", "save_paths 應該是 get_data_paths 形狀的 dict。")
    for key in ("data_file", "image_dir", "video_config"):
        if not str(save_paths.get(key) or "").strip():
            raise CoreError("save_paths_invalid", f"save_paths 缺少 {key}。")

    data_file = _io_path(save_paths["data_file"])
    if not os.path.isfile(data_file):
        raise NotReady("這份存檔還沒有曲目資料", hint="先完成 ① 存檔（生成成績配置）")
    songs = load_config_with_types(data_file)
    if not songs:
        raise NotReady("這份存檔的曲目清單是空的", hint="回 ① 存檔重新生成成績配置")

    default_interval, default_play_time, placeholders = _video_config_defaults()
    interval = clip_start_interval if clip_start_interval is not None else default_interval
    play_time = clip_play_time if clip_play_time is not None else default_play_time

    # 素材目錄：卡片在 save/images/background，影片是資料根的 videos/downloads。
    # 傳絕對路徑讓 is_artifact_valid 不看 cwd；寫回時再轉回存檔格式（見 _archive_path）。
    image_check_dir = _io_path(os.path.join(save_paths["image_dir"], "background"))
    video_check_dir = _io_path(DOWNLOADS_DIR)

    warnings: list[str] = []
    output_file = _io_path(save_paths["video_config"])
    config = gen_video_config(
        songs,
        image_check_dir,
        video_check_dir,
        output_file,
        interval,
        play_time,
        placeholders,
        on_warning=warnings.append,
    )

    main_clips = list(config.get("main") or [])
    for clip in main_clips:
        clip["main_image"] = _archive_path(clip.get("main_image"))
        clip["video"] = _archive_path(clip.get("video"))
    # gen_video_config 已寫過一次（絕對路徑）；換成存檔格式後再原子覆寫一次。
    save_config(output_file, config)

    return {"created": bool(main_clips), "warnings": warnings, "main_count": len(main_clips)}


# --------------------------------------------------------------------- 一條龍
def save_from_text(username, source, text, *, save_id=None, region="CN", server="lxns",
                   theme="default", make_config=True, root=None) -> dict:
    """parse + create（＋可選 build_video_config）一條龍。

    存檔建立成功後才可能丟 build 的 `NotReady`（例如卡片圖還沒生成）；
    此時存檔本身是好的，呼叫方可以只把建檔結果當成功、把配置生成當待辦。
    """
    records = parse_records(source, text)
    created = create_save(
        username, records, save_id=save_id, region=region, server=server,
        theme=theme, root=root,
    )
    result = {
        "username": created["username"],
        "save_id": created["save_id"],
        "paths": created["paths"],
        "source": str(source or "").strip().lower(),
        "record_count": len(records),
    }
    if make_config:
        result["video_config"] = build_video_config(created["paths"])
    return result


# --------------------------------------------------------------------- 候選池建檔
def _pool_item_to_record(item: dict) -> Optional[B30Record]:
    """候選池的規範化記錄 → `create_save` 吃的半成品成績；缺曲名／分數回 None。

    欄位只從 `core.filter_utils.CANON_KEYS` 那套底線鍵取（`_id`／`_title`／`_level_index`
    ／`_score`／`_fc`／`_chain`），那是兩家查分器 join 過曲庫之後的唯一共同形狀；
    不去讀 provider 原始欄位名，否則水魚與落雪各要一套、遲早漏一邊。
    """
    if not isinstance(item, dict):
        return None
    title = str(item.get("_title") or "").strip()
    score = _coerce_int(item.get("_score"))
    if not title or score is None or score < 0 or score > _SCORE_MAX:
        return None
    record: B30Record = {
        "song_name": title,
        "level_index": _level_index_from(item.get("_level_index"), default=3) or 3,
        "score": score,
        # 池裡的達成狀態已是存檔用的字串（fullcombo／alljustice／None），走同一支收斂器
        "full_combo": _normalize_combo({"full_combo": item.get("_fc")}),
        "full_chain": _chain_label({"full_chain": item.get("_chain")}),
        "play_count": None,  # 兩家候選池都不帶遊玩次數（不是漏抄）
    }
    song_id = item.get("_id")
    if song_id not in (None, ""):
        record["id"] = song_id
    part = item.get("_part")
    if part in ("Best", "New", "Select"):
        record["_part"] = part
    return record


def _pool_rank(item: dict) -> tuple:
    """候選池的比大小度量：(單曲 Rating, 分數)，與 `filter_utils.cap_parts` 同一口徑。

    同曲同難度取 Rating 高的那條、截斷也按 Rating 降序；Rating 缺值時才退回分數，
    兩者都沒有就是 0 —— 這種記錄下一步會被剔掉，不影響排序結果。
    """
    rating = _coerce_float(item.get("_rating"))
    score = _coerce_float(item.get("_score"))
    return (rating if rating is not None else 0.0, score if score is not None else 0.0)


def _pool_records(hits, limit: int) -> list:
    """命中記錄 → 去重（同曲同難度留高 Rating）→ Rating 降序取前 limit 筆。

    去重鍵用「換出來的記錄」而不是原始池記錄：`id` 缺了會退回曲名，這一步同時就是
    存檔實際寫下去的身分。同一首曲子的同一難度在完整歷史池裡本來就只會留一條。
    """
    best: dict = {}
    for item in hits:
        record = _pool_item_to_record(item)
        if record is None:
            continue
        key = (str(record.get("id") or record.get("song_name") or "").strip(),
               record.get("level_index"))
        current = best.get(key)
        if current is None or _pool_rank(item) > _pool_rank(current[0]):
            best[key] = (item, record)
    ordered = sorted(best.values(), key=lambda pair: _pool_rank(pair[0]), reverse=True)
    return [record for _, record in ordered[:limit]]


def create_save_from_pool(username, server, pool_result, *, save_id=None, limit=50,
                          make_config=True, root=None) -> dict:
    """國服查分器候選池 → 一份新存檔（`build_cn_pool` 的回傳直接餵進來）。

    為什麼要有這一層：候選池是「按條件篩過的候選」，不是存檔格式 —— `build_cn_pool`
    回 raw／hits／prefixes，`create_save` 只吃成績記錄。兩者之間那段「同曲同難度收斂、
    按 Rating 降序截斷、換成記錄欄位」是國服建檔獨有的口徑，放進 UI 會讓 cli 與 UI
    各寫一份而慢慢分叉，所以收在這裡。

    邊界：不取數（OAuth 授權與 HTTP 都在 `core.data_utils`）、不自己寫檔（落盤與失敗
    自清都在 `create_save`）、不猜欄位（只讀候選池的規範化鍵）。`limit` 是「最多建幾首」，
    小於 1 是呼叫方的錯，直接 `CoreError`；池是空的則是 `NotReady`（條件太窄，不是故障）。

    回傳鍵集合與 `save_from_text` 一致（`source` 固定為 `pool`），呼叫方不必為國服
    另寫一套結果處理。存檔建好後 `build_video_config` 才可能丟 `NotReady`（缺卡片圖），
    那時存檔本身是好的 —— 與 `save_from_text` 的既有契約相同。
    """
    count = _coerce_int(limit)
    if count is None or count < 1:
        raise CoreError("limit_invalid", f"取前幾首必須是 ≥1 的整數（收到 {limit!r}）。")
    if not isinstance(pool_result, dict):
        raise CoreError("pool_result_invalid",
                        "pool_result 應該是 build_cn_pool 回傳的 dict。")
    hits = list(pool_result.get("hits") or [])
    if not hits:
        raise NotReady("候選池是空的：沒有符合條件的成績",
                       hint="到 ① 存檔放寬篩選條件（難度／定數／評級）後再建立")

    records = _pool_records(hits, count)
    if not records:
        raise CoreError("records_invalid",
                        "候選池裡沒有可建檔的成績：曲名或分數讀不出來。")

    created = create_save(username, records, save_id=save_id, region="CN",
                          server=server, root=root)
    result = {
        "username": created["username"],
        "save_id": created["save_id"],
        "paths": created["paths"],
        "source": "pool",
        "record_count": len(records),
    }
    if make_config:
        result["video_config"] = build_video_config(created["paths"])
    return result
