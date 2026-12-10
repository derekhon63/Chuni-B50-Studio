"""樣式參數編輯與成績板預覽的 core 入口（③ 剪輯「樣式」tab 的存檔層）。

## 這支在做什麼

舊版把「座標／顏色／字級編輯 + 即時預覽」整段寫在 streamlit 頁面裡（`Custom_Video_Style.py`），
換 UI 就得整段重寫一次，而且**模板有哪些鍵**也抄死在頁面上：新模板多一個元素，編輯器就少一格。
這裡改成「從模板 JSON 的實際鍵結構推導欄位」＋「flat 鍵白名單寫回」，UI 只負責畫表單：

1. `get_style_editor_state()`：讀存檔 `customization.json`，用 `assets/themes/<模板>.json`
   的實際鍵結構推導出可編輯欄位（key／人話標籤／分組／型別／範圍／單位／目前值）。
2. `enable_custom_style()`：把目前模板解鎖成 `custom_<模板>`（存檔 `themes` 加前綴）。
3. `update_style_params()`：吃 flat patch（key＝欄位的 key），白名單校驗 → 轉巢狀 →
   交給 `theme_jobs.update_customization_file`（深度合併、`.bak`、原子寫、`custom_` 前綴）。
4. `clear_custom_style()`：刪掉存檔的 `customization.json`（限定 `DATA_ROOT` 之內）。
5. `render_style_preview_png()`：用第一筆成績真的畫一張成績板 PNG 回 bytes，全程在臨時目錄，
   **不落任何檔到存檔目錄或 `_data`**。

## 幾個刻意作出的決定（UI 層照這個寫）

- **顏色採「單一 key 帶三元組」**（`value` 是 `[R, G, B]`），不是 `.0/.1/.2` 三個鍵：
  UI 一個顏色選擇器對一個 key，patch 一次帶整組，少掉「三個通道要一起提交」的同步問題；
  白名單與 `_check_field_value` 也按三元組校驗。
- **`position.video` 不出現在 fields**：那幾個值（`height`／`intro`／`overlay`／`content`）
  是相對輸出畫面的比例，改了渲染器也不會重算，屬唯讀區塊。
- **根 `size.*` 與 `styleConfig.<段>.size` 分成兩個 group**（`size_root`／`size_style`）：
  兩者是不同來源（元素像素 vs 該段文字字級），欄位與 note 都分開，互不覆蓋。
- **字體 `styleConfig.<段>.font` 歸在 `size_style` 分組**：分組清單只有七個值，
  它是「該段文字樣式」的一部分，跟著字級放在同一欄最直覺（note 有寫明是字體檔名）。
- **預覽缺樣式檔 → 讓 `read_customization` 的 `CoreError` 照拋**：樣式編輯器本來就是
  「先套模板才有得編」，缺檔要引導去套模板（`customization_missing` 已是 UI 認得的碼），
  不要偽裝成 NotReady 讓兩條錯誤路徑分岔。
- **`enable_custom_style` 套用失敗回 `ok=False` + `message`**（跟 `apply_preset_theme`
  同一套），但讀檔／檔案結構壞掉仍然照拋 `CoreError`：那些是「這份存檔有問題」，
  不是「這個模板套不上」。
"""
from __future__ import annotations

import copy
import os
import shutil
import tempfile

from core import paths, settings_ops, theme_jobs
from core.contracts import CoreError, NotReady

# 座標／尺寸的合理上限：px 座標與字級都按 0～4000 夾住（畫面是 1920×1080，
# 4000 已經遠超可視範圍，再大只是打字錯誤）。
PIXEL_RANGE = (0, 4000)
SIZE_RANGE = (1, 4000)
MAX_WIDTH_RANGE = (1, 4000)
# 描邊線寬與渲染器（core.text_render）的夾取範圍對齊：超出這個範圍寫進去也不會生效
STROKE_WIDTH_RANGE = (0, 12)
RATIO_RANGE = (0.0, 1.0)
H_ALIGNS = ("left", "center", "right")
V_ALIGNS = ("top", "center", "bottom")

# 分組（UI 分欄用）→ 人話標題；UI 可以用這份，也可以自己排。
GROUP_LABELS = {
    "position": "座標",
    "color": "顏色",
    "size_root": "元素尺寸（根 size）",
    "size_style": "文字樣式",
    "maxWidth": "最大寬度",
    "align": "對齊",
    "stroke": "描邊",
}

# 元素名 → 人話。**這只是顯示用的字典，不是鍵清單**：模板有哪些鍵一律從 JSON 結構推導，
# 這裡沒收錄的名字就原樣顯示（新模板不會因為少一個翻譯就消失）。
_NAME_WORDS = {
    "score": "分數",
    "rating": "Rating",
    "title": "曲名",
    "artist": "曲師",
    "bestNum": "Best 序號",
    "playCount": "遊玩次數",
    "combo": "FC/AJ",
    "chain": "Chain",
    "level": "難度",
    "integer": "定數（整數）",
    "current": "現定數",
    "next": "下版定數",
    "frame": "譜面框",
    "base": "底圖",
    "text": "文字",
    "prefix": "前綴",
    "number": "編號",
    "content": "正文",
    "intro": "片頭片尾",
    "main": "主片",
    "ending": "片尾",
}

# 這幾個是「容器名」，人話標籤不重複念一次（否則會出現「座標 · 圖片 · 分數 X」）。
_CONTAINER_NAMES = frozenset({"position", "image", "video", "styleConfig", "layoutConfig",
                              "AlignConfig", "themes", "capabilities", "darkness"})


# --------------------------------------------------------------------- 讀寫小工具


def _is_number(value) -> bool:
    """數字（bool 不算：`True` 會被當成 1 混進座標）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_rgb(value) -> bool:
    """`[R, G, B]`：長度 3、每通道 0～255 的整數。"""
    return (isinstance(value, (list, tuple)) and len(value) == 3
            and all(isinstance(ch, int) and not isinstance(ch, bool) and 0 <= ch <= 255
                    for ch in value))


def _is_pair(value) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == 2
            and all(_is_number(v) for v in value))


def _name(segs) -> str:
    """路徑 → 人話（跳過容器名與數字段）。"""
    words = []
    for seg in segs:
        text = str(seg)
        if text in _CONTAINER_NAMES or text.isdigit():
            continue
        words.append(_NAME_WORDS.get(text, text))
    return " · ".join(words)


def _field(segs, *, label: str, group: str, kind: str, value, low, high, step: float,
           unit: str = "", options=(), note: str = "", allow_decimal: bool = False) -> dict:
    """一個可編輯欄位（鍵一律是「點號路徑」，整數段＝list 索引）。"""
    return {
        "key": ".".join(str(seg) for seg in segs),
        "label": label,
        "group": group,
        "kind": kind,
        "value": value,
        "min": low,
        "max": high,
        "step": step,
        "unit": unit,
        "options": list(options),
        "note": note,
        "allow_decimal": bool(allow_decimal),
    }


def _template_path(theme_name: str) -> str:
    directory = paths.resolve_app_path(theme_jobs.themes_dir())
    return os.path.join(directory, f"{theme_name}.json")


def _theme_structure(theme_name: str) -> dict:
    """模板 JSON 的鍵結構；沒有模板檔（自訂模板名／舊存檔）就回空 dict（呼叫端退回看存檔結構）。"""
    name = str(theme_name or "").strip()
    if not name:
        return {}
    path = _template_path(name)
    if not os.path.exists(path):
        return {}
    try:
        data = paths.load_config(path, use_cache=False)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------- 欄位推導


def _position_field(segs, raw) -> dict:
    if isinstance(raw, float) and RATIO_RANGE[0] <= raw <= RATIO_RANGE[1]:
        kind, unit, step, low, high = "ratio", "ratio", 0.1, RATIO_RANGE[0], RATIO_RANGE[1]
        note = "0～1 的相對比例（相對輸出畫面）"
    else:
        kind, unit, step, low, high = "int", "px", 1, PIXEL_RANGE[0], PIXEL_RANGE[1]
        note = "像素座標（模板值是浮點，允許小數）" if isinstance(raw, float) else "像素座標"
    axis = "X" if str(segs[-1]) == "0" else "Y"
    return _field(segs, label=f"{_name(segs[:-1])} {axis}", group="position", kind=kind,
                  value=raw, low=low, high=high, step=step, unit=unit, note=note,
                  allow_decimal=isinstance(raw, float))


def _collect_position(node, cur, prefix, fields):
    if isinstance(node, dict):
        for key, val in node.items():
            _collect_position(val, cur.get(key) if isinstance(cur, dict) else None,
                              prefix + (str(key),), fields)
        return
    if not _is_pair(node):
        return
    values = cur if _is_pair(cur) else node
    for idx in (0, 1):
        raw = values[idx] if _is_number(values[idx]) else node[idx]
        fields.append(_position_field(prefix + (str(idx),), raw))


def _collect_size_root(node, cur, fields):
    if not isinstance(node, dict):
        return
    for key, val in node.items():
        if not _is_number(val):
            continue
        value = cur.get(key) if isinstance(cur, dict) and _is_number(cur.get(key)) else val
        fields.append(_field(("size", str(key)), label=f"{_NAME_WORDS.get(str(key), key)} 字級",
                             group="size_root", kind="int", value=value,
                             low=SIZE_RANGE[0], high=SIZE_RANGE[1], step=1, unit="px",
                             note="根 size（各元素 px）"))


def _collect_color(node, cur, prefix, fields):
    if isinstance(node, dict):
        for key, val in node.items():
            _collect_color(val, cur.get(key) if isinstance(cur, dict) else None,
                           prefix + (str(key),), fields)
        return
    if not _is_rgb(node):
        return
    value = list(cur) if _is_rgb(cur) else list(node)
    fields.append(_field(prefix, label=f"{_name(prefix[1:])} 顏色", group="color",
                         kind="rgb", value=value, low=0, high=255, step=1,
                         note="R／G／B 三個 0～255 的整數"))


def _collect_max_width(node, cur, fields):
    if not isinstance(node, dict):
        return
    for key, val in node.items():
        if not _is_number(val):
            continue
        value = cur.get(key) if isinstance(cur, dict) and _is_number(cur.get(key)) else val
        fields.append(_field(("maxWidth", str(key)),
                             label=f"{_NAME_WORDS.get(str(key), key)} 最大寬度",
                             group="maxWidth", kind="int", value=value,
                             low=MAX_WIDTH_RANGE[0], high=MAX_WIDTH_RANGE[1], step=1,
                             unit="px", note="maxWidth.<元素>（px，最少 1）"))


def _collect_align(node, cur, fields):
    if not isinstance(node, dict):
        return
    for key, val in node.items():
        if not isinstance(val, str):
            continue
        value = cur.get(key) if isinstance(cur, dict) and isinstance(cur.get(key), str) else val
        fields.append(_field(("align", str(key)), label=f"{_NAME_WORDS.get(str(key), key)} 對齊",
                             group="align", kind="enum", value=value, low=None, high=None,
                             step=1, options=H_ALIGNS, note="水平對齊（left／center／right）"))


def _collect_style_config(styles, cur, fields):
    if not isinstance(styles, dict):
        return
    for section, node in styles.items():
        _collect_style_section(str(section), node,
                               cur.get(section) if isinstance(cur, dict) else None, fields)


def _collect_style_section(section: str, node, cur, fields):
    if not isinstance(node, dict):
        return
    base = ("styleConfig", section)
    for key, val in node.items():
        segs = base + (str(key),)
        here = cur.get(key) if isinstance(cur, dict) else None
        if key == "font":
            value = here if isinstance(here, str) and here.strip() else val
            if not isinstance(value, str):
                continue
            fields.append(_field(segs, label=f"{_NAME_WORDS.get(section, section)} 字體",
                                 group="size_style", kind="text", value=value,
                                 low=None, high=None, step=1,
                                 note=f"styleConfig.{section}.font（該段文字的字體檔名）"))
        elif key == "size":
            if not _is_number(val):
                continue
            value = here if _is_number(here) else val
            fields.append(_field(segs, label=f"{_NAME_WORDS.get(section, section)} 字級",
                                 group="size_style", kind="int", value=value,
                                 low=SIZE_RANGE[0], high=SIZE_RANGE[1], step=1, unit="px",
                                 note=f"styleConfig.{section}.size（該段文字字級）"))
        elif key == "color":
            if not _is_rgb(val):
                continue
            value = list(here) if _is_rgb(here) else list(val)
            fields.append(_field(segs, label=f"{_NAME_WORDS.get(section, section)} 文字顏色",
                                 group="color", kind="rgb", value=value, low=0, high=255,
                                 step=1, note=f"styleConfig.{section}.color（文字顏色 R／G／B）"))
        elif key == "stroke" and isinstance(val, dict):
            _collect_stroke(section, val, here, segs, fields)
        elif _is_number(val):
            # 模板多出沒收錄的數值鍵：照樣給一格（不因為翻譯表沒有就吞掉）
            value = here if _is_number(here) else val
            fields.append(_field(segs, label=f"{_NAME_WORDS.get(section, section)} · {key}",
                                 group="size_style", kind="int", value=value,
                                 low=-SIZE_RANGE[1], high=SIZE_RANGE[1], step=1,
                                 note=f"styleConfig.{section}.{key}（未分類的數值參數）"))
        elif isinstance(val, str):
            value = here if isinstance(here, str) and here else val
            fields.append(_field(segs, label=f"{_NAME_WORDS.get(section, section)} · {key}",
                                 group="size_style", kind="text", value=value,
                                 low=None, high=None, step=1,
                                 note=f"styleConfig.{section}.{key}（未分類的文字參數）"))


def _collect_stroke(section, node, cur, prefix, fields):
    for key, val in node.items():
        segs = prefix + (str(key),)
        here = cur.get(key) if isinstance(cur, dict) else None
        if key == "enable" and isinstance(val, bool):
            value = here if isinstance(here, bool) else val
            fields.append(_field(segs, label=f"{_NAME_WORDS.get(section, section)} 描邊開關",
                                 group="stroke", kind="enum", value=value, low=None, high=None,
                                 step=1, options=(True, False),
                                 note=f"styleConfig.{section}.stroke.enable（布林）"))
        elif key == "width" and _is_number(val):
            value = here if _is_number(here) else val
            fields.append(_field(segs, label=f"{_NAME_WORDS.get(section, section)} 描邊線寬",
                                 group="stroke", kind="int", value=value,
                                 low=STROKE_WIDTH_RANGE[0], high=STROKE_WIDTH_RANGE[1], step=1,
                                 unit="px", note=f"styleConfig.{section}.stroke.width（0～12）"))
        elif key == "color" and _is_rgb(val):
            value = list(here) if _is_rgb(here) else list(val)
            fields.append(_field(segs, label=f"{_NAME_WORDS.get(section, section)} 描邊顏色",
                                 group="color", kind="rgb", value=value, low=0, high=255, step=1,
                                 note=f"styleConfig.{section}.stroke.color（描邊 R／G／B）"))


def _collect_layout(layouts, cur, fields):
    if not isinstance(layouts, dict):
        return
    for section, node in layouts.items():
        if not isinstance(node, dict):
            continue
        align = node.get("AlignConfig")
        if not isinstance(align, dict):
            continue
        curalign = (cur.get(section) or {}).get("AlignConfig") if isinstance(cur, dict) and isinstance(cur.get(section), dict) else None
        for key, val in align.items():
            if not isinstance(val, str):
                continue
            options = V_ALIGNS if key == "vertical" else H_ALIGNS
            value = curalign.get(key) if isinstance(curalign, dict) and isinstance(curalign.get(key), str) else val
            axis = "垂直" if key == "vertical" else "水平"
            fields.append(_field(("layoutConfig", str(section), "AlignConfig", str(key)),
                                 label=f"{_NAME_WORDS.get(str(section), section)} {axis}對齊",
                                 group="align", kind="enum", value=value, low=None, high=None,
                                 step=1, options=options,
                                 note=f"layoutConfig.{section}.AlignConfig.{key}"
                                      f"（{'／'.join(options)}）"))


def _build_fields(structure: dict, current: dict) -> list[dict]:
    """從「模板 JSON 的實際鍵結構」推導可編輯欄位（值取目前存檔，缺了退回模板值）。"""
    structure = structure if isinstance(structure, dict) else {}
    current = current if isinstance(current, dict) else {}
    fields: list[dict] = []

    position = structure.get("position")
    if isinstance(position, dict):
        for key, val in position.items():
            if str(key) == "video":
                continue  # 只讀：影片區塊的比例跟著輸出解析度，改了不生效
            _collect_position(val, (current.get("position") or {}).get(key)
                              if isinstance(current.get("position"), dict) else None,
                              ("position", str(key)), fields)

    _collect_size_root(structure.get("size"), current.get("size"), fields)
    _collect_color(structure.get("color"), current.get("color"), ("color",), fields)
    _collect_max_width(structure.get("maxWidth"), current.get("maxWidth"), fields)
    _collect_align(structure.get("align"), current.get("align"), fields)
    _collect_style_config(structure.get("styleConfig"), current.get("styleConfig"), fields)
    _collect_layout(structure.get("layoutConfig"), current.get("layoutConfig"), fields)
    return fields


# --------------------------------------------------------------------- flat ↔ 巢狀


def _tree_from_flat(patch: dict) -> dict:
    """flat key（`position.image.score.0`）→ 只含被改動葉節點的樹。"""
    root: dict = {}
    for key, value in patch.items():
        node = root
        segments = str(key).split(".")
        for seg in segments[:-1]:
            child = node.get(seg)
            if not isinstance(child, dict):
                child = {}
                node[seg] = child
            node = child
        node[segments[-1]] = value
    return root


def _index(container, idx: int):
    if isinstance(container, (list, tuple)) and 0 <= idx < len(container):
        return container[idx]
    return None


def _materialize(tree: dict, existing, fallback) -> dict:
    """把樹變成可安全深度合併的 patch。

    `_deep_merge` 對非映射值是**整份取代**：只送 `{"score": [500]}` 會把 `[x, y]` 截成一個元素。
    所以凡是「列表索引」的改動，這裡一律先複製完整的現有列表（缺了就退回模板值）再改那一格，
    送出去的永遠是完整陣列。
    """
    out: dict = {}
    for seg, child in tree.items():
        cur = existing.get(seg) if isinstance(existing, dict) else None
        fall = fallback.get(seg) if isinstance(fallback, dict) else None
        if isinstance(child, dict):
            if child and all(str(k).isdigit() for k in child):
                base = list(cur) if isinstance(cur, list) else (
                    list(fall) if isinstance(fall, list) else [])
                for idx_key in sorted(child, key=lambda k: int(k)):
                    idx = int(idx_key)
                    item = child[idx_key]
                    while len(base) <= idx:
                        base.append(None)
                    if isinstance(item, dict):
                        base[idx] = _materialize(item, base[idx], _index(fall, idx))
                    else:
                        base[idx] = copy.deepcopy(item)
                out[seg] = base
            else:
                out[seg] = _materialize(child, cur, fall)
        else:
            out[seg] = copy.deepcopy(child)
    return out


# --------------------------------------------------------------------- 值校驗


def _value_error(key: str, message: str, value) -> CoreError:
    return CoreError("style_value_invalid", f"樣式參數【{key}】{message}（讀到 {value!r}）")


def _check_value(field: dict, value):
    """單一欄位的值域校驗；不合法丟 `CoreError("style_value_invalid")`。"""
    key = str(field.get("key") or "")
    kind = field.get("kind")
    low, high = field.get("min"), field.get("max")

    if kind == "int":
        if field.get("allow_decimal"):
            if not _is_number(value):
                raise _value_error(key, "必須是數字", value)
            number = float(value) if isinstance(value, float) else int(value)
        else:
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or float(value) != int(value)):
                raise _value_error(key, "必須是整數", value)
            number = int(value)
        if low is not None and high is not None and not low <= number <= high:
            raise _value_error(key, f"必須介於 {low}～{high}", value)
        return number

    if kind == "ratio":
        if not _is_number(value):
            raise _value_error(key, "必須是數字（0～1 的比例）", value)
        number = float(value)
        if not RATIO_RANGE[0] <= number <= RATIO_RANGE[1]:
            raise _value_error(key, f"必須介於 {RATIO_RANGE[0]}～{RATIO_RANGE[1]}", value)
        return number

    if kind == "rgb":
        if not isinstance(value, (list, tuple)) or len(value) != 3:
            raise _value_error(key, "必須是 [R, G, B] 三個整數", value)
        channels = []
        for channel in value:
            if (isinstance(channel, bool) or not isinstance(channel, int)
                    or not 0 <= channel <= 255):
                raise _value_error(key, "每個色階都必須是 0～255 的整數", value)
            channels.append(int(channel))
        return channels

    if kind == "enum":
        options = field.get("options") or []
        for option in options:
            # 型別也要對：True 不該被當成 1，字串不該被當成 bool
            if type(option) is type(value) and option == value:
                return value
        raise _value_error(key, "只能是 " + "／".join(str(o) for o in options), value)

    if kind == "text":
        if not isinstance(value, str) or not value.strip():
            raise _value_error(key, "必須是非空字串", value)
        return value.strip()

    raise _value_error(key, f"不支援的欄位型別（{kind!r}）", value)


# 存檔 dict 裡的路徑鍵：相對值一律錨在資料根，不能跟著行程的 cwd 走
# （`get_data_paths` 產生的就是這種路徑；直接拿相對值開檔會讀錯存檔）。
_SAVE_PATH_KEYS = (
    "raw_file", "data_file", "meta_file", "config_yt", "config_bi",
    "custom_style", "video_config", "old_video_config",
    "exported_b30_search_config", "image_dir", "output_video_dir",
)


def _resolved_save_paths(save_paths):
    """把存檔路徑 dict 的相對值解析成資料根下的絕對路徑；非 dict 原樣回。"""
    if not isinstance(save_paths, dict):
        return save_paths
    resolved = dict(save_paths)
    for key in _SAVE_PATH_KEYS:
        value = resolved.get(key)
        if isinstance(value, str) and value:
            resolved[key] = paths.resolve_data_path(value)
    return resolved


# --------------------------------------------------------------------- 1. 讀目前狀態


def get_style_editor_state(save_paths) -> dict:
    """樣式編輯器的初始狀態：目前樣式＋從模板結構推導出的可編輯欄位。

    回傳：
        {"exists": bool, "is_custom": bool, "theme_name": str,
         "customization": dict, "fields": [ {...}, ... ]}

    - `exists=False`（存檔還沒有 `customization.json`）時 `customization={}`、`fields=[]`、
      `is_custom=False`、`theme_name=""`，**不丟錯**：UI 要顯示「先套模板」而不是紅字。
    - 其他讀檔錯誤（`save_paths_invalid`／`customization_unreadable`／
      `customization_invalid`）照 `settings_ops.read_customization` 的 `CoreError` 拋出。
    - `is_custom`＝存檔 `themes` 以 `custom_` 開頭；`theme_name`＝去掉前綴的模板名
      （`custom_mmj` → `mmj`），欄位結構就是從 `assets/themes/<theme_name>.json` 推導；
      沒有這個模板檔（使用者自訂名／舊存檔）就退回「只看目前 customization 的結構」。
    - 欄位值一律取自**目前存檔**（缺了才退回模板值），且全部 JSON 可序列化。
    - `position.video` 不在欄位裡（唯讀，改了渲染器也不理）。
    """
    # 存檔路徑可能是相對的（例如 `b30_datas/...`）：先錨到資料根再讀，
    # 否則 cwd 一換就讀到別份存檔或直接缺檔。
    save_paths = _resolved_save_paths(save_paths)
    try:
        customization = settings_ops.read_customization(save_paths)
    except CoreError as exc:
        if exc.code == "customization_missing":
            return {"exists": False, "is_custom": False, "theme_name": "",
                    "customization": {}, "fields": []}
        raise

    theme = str(customization.get("themes") or "").strip()
    is_custom = theme.startswith("custom_")
    theme_name = theme[7:] if is_custom else theme
    structure = _theme_structure(theme_name) or customization
    return {
        "exists": True,
        "is_custom": is_custom,
        "theme_name": theme_name,
        "customization": customization,
        "fields": _build_fields(structure, customization),
    }


# --------------------------------------------------------------------- 2. 解鎖自訂


def enable_custom_style(save_paths, *, regen: bool = False) -> dict:
    """把目前模板解鎖成 `custom_<模板>`（存檔 `themes` 寫成 `custom_xxx`）。

    - 已經是 `custom_` 就原樣回成功（**不重寫檔案**，避免把已調好的參數蓋回模板原值）。
    - `regen=False` 走 `theme_jobs.apply_preset_theme(customize=True)`：複製
      `assets/themes/<模板>.json` 成存檔 `customization.json`，舊檔先備份成 `.bak`。
      沒走 `settings_ops.apply_theme` 是因為它會要求 `meta_file`／寫 manifest run，
      單純解鎖不需要那一圈。
    - `regen=True` 走 `settings_ops.apply_theme(..., regen=True)`：同一套「換模板＋重畫
      已生成的成績板與評論文字圖」，進度寫 manifest。**這條會真的重畫**，等同重新套模板。
    - 回傳 `{"ok", "theme", "is_custom", "message"}`；模板檔不存在／套用失敗 → `ok=False`
      ＋人話 `message`（跟 `apply_preset_theme` 一致，不拋）；讀檔壞掉／路徑不完整仍照拋
      `CoreError`（那是「這份存檔有問題」，不是「模板套不上」）。
    """
    if not isinstance(save_paths, dict) or not save_paths.get("custom_style"):
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 customization.json 路徑）")
    state = get_style_editor_state(save_paths)
    current = str((state.get("customization") or {}).get("themes") or "").strip()
    if state.get("is_custom") and current:
        return {"ok": True, "theme": current, "is_custom": True, "message": ""}

    template = str(state.get("theme_name") or "").strip() or "default"
    target = f"custom_{template}"
    if regen:
        try:
            settings_ops.apply_theme(save_paths, target, regen=True)
        except CoreError as exc:
            return {"ok": False, "theme": target, "is_custom": False,
                    "message": exc.message or str(exc)}
    else:
        applied = theme_jobs.apply_preset_theme(save_paths, template, customize=True)
        if not applied.get("ok"):
            return {"ok": False, "theme": target, "is_custom": False,
                    "message": str(applied.get("message") or "套用模板失敗")}

    try:
        written = settings_ops.read_customization(save_paths)
    except CoreError as exc:
        return {"ok": False, "theme": target, "is_custom": False,
                "message": f"模板已複製但讀不回樣式檔：{exc.message}"}
    theme_now = str(written.get("themes") or "").strip()
    return {"ok": True, "theme": theme_now or target,
            "is_custom": theme_now.startswith("custom_"), "message": ""}


# --------------------------------------------------------------------- 3. 寫參數


def _refresh_save_state(save_paths) -> None:
    """寫檔後同步 `save_manifest.json`；manifest 失敗不該讓「已經寫進去」回報成失敗。"""
    try:
        from core import save_state  # 延遲 import：只有寫入路徑才需要
        save_state.refresh_manifest(save_paths)
    except Exception as exc:  # noqa: BLE001 - 樣式已落盤，manifest 只是摘要
        print(f"[樣式] manifest 更新失敗（樣式檔已寫入）：{exc}")


def update_style_params(save_paths, patch: dict) -> dict:
    """把 flat 的樣式參數寫進存檔 `customization.json`（深度合併，未提到的鍵一個都不動）。

    `patch`：`{欄位的 key: 值}`，key 就是 `get_style_editor_state()["fields"]` 的 `key`
    （例如 `position.image.score.0`、`styleConfig.content.color`（三元組））。
    白名單嚴格＝當下推導出的欄位集合，其他鍵 → `CoreError("style_key_invalid")`；
    空 patch → `CoreError("no_change")`；值域不合法 → `CoreError("style_value_invalid")`。

    寫檔、`.bak` 備份、原子替換、`custom_` 前綴都交給
    `theme_jobs.update_customization_file`（不在這裡另寫一套），成功後同步 manifest。

    回傳 `{"customization": 寫回後的完整 dict, "themes": 最終 themes 值,
    "updated_keys": [已寫入的 key]}`
    """
    if not isinstance(save_paths, dict) or not save_paths.get("custom_style"):
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 customization.json 路徑）")
    if not isinstance(patch, dict):
        raise CoreError("style_key_invalid",
                        "樣式參數必須是一個映射（key → 值），讀到 "
                        f"{type(patch).__name__}")
    if not patch:
        raise CoreError("no_change", "沒有任何樣式參數要寫入")

    state = get_style_editor_state(save_paths)
    if not state.get("exists"):
        raise CoreError("customization_missing",
                        "這份存檔還沒有樣式檔（請先在 ② 準備頁套用模板）")
    fields = {field["key"]: field for field in state["fields"]}
    unknown = sorted(str(key) for key in patch if str(key) not in fields)
    if unknown:
        examples = sorted(fields)[:8]
        raise CoreError(
            "style_key_invalid",
            "不認識的樣式鍵：" + "、".join(unknown)
            + "；可用的鍵（例）：" + ("、".join(examples) if examples
                                     else "（這份模板沒有可編輯的鍵）"))

    normalized = {str(key): _check_value(fields[str(key)], value)
                  for key, value in patch.items()}
    structure = _theme_structure(str(state.get("theme_name") or "")) or state["customization"]
    nested = _materialize(_tree_from_flat(normalized), state["customization"], structure)
    merged = theme_jobs.update_customization_file(str(save_paths["custom_style"]), nested)
    _refresh_save_state(save_paths)
    return {
        "customization": merged,
        "themes": str(merged.get("themes") or ""),
        "updated_keys": sorted(normalized),
    }


# --------------------------------------------------------------------- 4. 清除自訂


def _within_data_root(absolute_path: str) -> bool:
    """路徑是否真的在 `paths.data_root()` 之內（normcase＋abspath 後比 commonpath）。

    不用字串前綴（`...\\data_root2` 會被誤判），也不把資料根本身算成「之內」：
    呼叫端要刪的是根以下的單一存檔檔，不是整個資料根。
    """
    try:
        root = os.path.normcase(os.path.abspath(paths.data_root()))
        target = os.path.normcase(os.path.abspath(absolute_path))
        return os.path.commonpath([root, target]) == root and target != root
    except (OSError, ValueError):
        # Windows 跨磁碟會 ValueError；那種路徑一定不在資料根裡
        return False


def clear_custom_style(save_paths) -> dict:
    """刪掉存檔的 `customization.json`（＝回到「還沒套模板」的狀態）。

    **只刪這一個檔**：`customization.json.bak` 與其他存檔檔一律不動。
    `save_paths["custom_style"]` 先經 `paths.resolve_data_path()` 錨到資料根，再驗證
    解析後的路徑真的在 `paths.data_root()` 之內（normcase＋abspath＋commonpath）；
    越界或等於資料根都 `CoreError("path_outside_data_root")`。
    檔案不存在視為已清除（`removed=False`）。
    回傳 `{"ok": True, "removed": bool, "path": "<解析後的絕對路徑>"}`；成功刪除後同步 manifest。
    """
    if not isinstance(save_paths, dict) or not save_paths.get("custom_style"):
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 customization.json 路徑）")
    raw = str(save_paths["custom_style"])
    resolved = paths.resolve_data_path(raw)
    if not _within_data_root(resolved):
        raise CoreError("path_outside_data_root",
                        f"拒絕刪除資料根（DATA_ROOT）以外的檔案：{resolved}")
    absolute = os.path.realpath(resolved)
    # manifest 同步也要用解析後的路徑，否則相對 save_paths 會把 manifest 寫進 cwd
    save_paths = _resolved_save_paths(save_paths)

    removed = False
    if os.path.isfile(absolute):
        try:
            os.remove(absolute)
            removed = True
        except OSError as exc:
            raise CoreError("style_clear_failed", f"樣式檔刪不掉：{exc}") from exc
    if removed:
        _refresh_save_state(save_paths)
    return {"ok": True, "removed": removed, "path": absolute}


# --------------------------------------------------------------------- 5. 成績板預覽


def render_style_preview_png(save_paths) -> bytes:
    """用存檔第一筆成績真的畫一張成績板 PNG，回 bytes（不落任何檔到存檔目錄）。

    - 成績資料：`save_paths["data_file"]`（`b30_config.json`）；缺檔或空清單 → `NotReady`
      （人話＋hint，UI 顯示引導而不是紅字）。
    - 樣式：`settings_ops.read_customization`（缺檔讓它的 `CoreError("customization_missing")`
      照拋——編輯器本來就要求先套模板）。
    - 畫圖：`generate_single_image(record, style_config, <臨時目錄>)`（它的 `output_path`
      是目錄、檔名由 `clip_id` 決定），從臨時目錄撈出 PNG 讀成 bytes，最後整包刪掉；
      找不到產物／產物是空檔／畫失敗 → `CoreError("preview_failed")`。
    """
    if not isinstance(save_paths, dict) or not save_paths.get("data_file"):
        raise CoreError("save_paths_invalid", "存檔路徑不完整（缺 b30_config.json 路徑）")
    save_paths = _resolved_save_paths(save_paths)
    # 相對的 data_file 一律錨在資料根；直接開檔會讀到 cwd 下的同名檔
    data_file = paths.resolve_data_path(str(save_paths["data_file"]))
    if not os.path.isfile(data_file):
        raise NotReady("這份存檔還沒有成績資料（b30_config.json）",
                       "先在 ① 資料 完成成績上傳與配置，再回來看樣式預覽")

    from core.data_utils import load_config_with_types

    records = load_config_with_types(data_file)
    if not isinstance(records, list) or not records:
        raise NotReady("這份存檔的成績資料是空的",
                       "先完成成績配置（b30_config.json 至少一筆），才有成績板可預覽")
    record = dict(records[0])
    clip_id = str(record.get("clip_id") or "")
    if "_" not in clip_id:
        raise CoreError("preview_failed",
                        f"第一筆記錄缺少可用的 clip_id（應形如 Best_1，讀到 {clip_id!r}），"
                        "無法決定預覽檔名")

    style_config = settings_ops.read_customization(save_paths)

    tmpdir = tempfile.mkdtemp(prefix="chugen_style_preview_")
    try:
        from core.image_utils import generate_single_image  # 延遲 import：會背 PIL

        try:
            generate_single_image(record, style_config, tmpdir)
        except (CoreError, NotReady):
            raise
        except Exception as exc:  # noqa: BLE001 - 渲染器例外一律收成同一個錯誤碼
            raise CoreError("preview_failed", f"成績板預覽生成失敗：{exc}") from exc

        try:
            names = sorted(name for name in os.listdir(tmpdir)
                           if name.lower().endswith(".png"))
        except OSError as exc:
            raise CoreError("preview_failed", f"預覽目錄讀不到：{exc}") from exc
        if not names:
            raise CoreError("preview_failed", "預覽沒有產出任何 PNG（渲染器沒有落盤）")
        target = os.path.join(tmpdir, names[0])
        try:
            with open(target, "rb") as handle:
                data = handle.read()
        except OSError as exc:
            raise CoreError("preview_failed", f"預覽 PNG 讀不到：{exc}") from exc
        if not data:
            raise CoreError("preview_failed", "預覽 PNG 是空檔")
        return data
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


__all__ = [
    "GROUP_LABELS",
    "PIXEL_RANGE",
    "SIZE_RANGE",
    "MAX_WIDTH_RANGE",
    "STROKE_WIDTH_RANGE",
    "RATIO_RANGE",
    "H_ALIGNS",
    "V_ALIGNS",
    "get_style_editor_state",
    "enable_custom_style",
    "update_style_params",
    "clear_custom_style",
    "render_style_preview_png",
]
