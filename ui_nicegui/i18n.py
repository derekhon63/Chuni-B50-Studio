"""全站 UI 的輕量 i18n：英文鍵 + 兩個純 Python 詞檔，默認簡體中文。

- `t(key, lang=None, **kwargs)`：取詞並做 `{name}` 格式化；缺鍵回退簡中，再回退鍵名。
- `js_messages(lang)`：只抽 `js.*` 鍵給前端（`window.__chugenI18n`），保留完整鍵名。
- `set_current_lang()`／`current_lang()`：給沒有 session 參數的共用小元件（通知、確認框）
  使用；頁面層仍應顯式傳 `session.language`。
"""
from __future__ import annotations

from ui_nicegui.locales import zh_cn, zh_tw

DEFAULT_LANG = "zh-CN"
SUPPORTED_LANGS = ("zh-CN", "zh-TW")
LOCALES = {"zh-CN": zh_cn.MESSAGES, "zh-TW": zh_tw.MESSAGES}

_current_lang = DEFAULT_LANG


def normalize_lang(lang=None) -> str:
    """把 `zh_cn`／`zh-tw`／`zh-Hant` 等寫法收斂成兩個正式代碼；未知值回簡中。"""
    text = str(lang or "").strip().lower().replace("_", "-")
    if text in {"zh-tw", "zh-hant", "zh-hk", "tw"}:
        return "zh-TW"
    return "zh-CN"


def current_lang() -> str:
    return _current_lang


def set_current_lang(lang=None) -> str:
    """設定本次請求的語言；只給共用小元件與無 session 的 helper 使用。"""
    global _current_lang
    _current_lang = normalize_lang(lang)
    return _current_lang


def _messages(lang=None) -> dict:
    return LOCALES.get(normalize_lang(lang if lang is not None else _current_lang),
                       LOCALES[DEFAULT_LANG])


def t(key: str, lang=None, **kwargs) -> str:
    """取翻譯字串；`kwargs` 對應詞檔內的 `{name}` 佔位符。"""
    name = str(key or "")
    text = _messages(lang).get(name)
    if text is None:
        text = LOCALES[DEFAULT_LANG].get(name, name)
    if not kwargs:
        return text
    try:
        return text.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return text


def js_messages(lang=None) -> dict[str, str]:
    """抽 `js.*` 鍵（保留完整鍵名）給前端元件。"""
    prefix = "js."
    return {key: value for key, value in _messages(lang).items()
            if str(key).startswith(prefix)}


_LIB_SERVER_KEYS = {
    "国服": "library.server.cn",
    "国际服": "library.server.intl",
    "日服": "library.server.jp",
}
_LIB_SOURCE_KEYS = {
    "落雪": "library.source.lxns",
    "水鱼": "library.source.fish",
}
_THEME_CAP_KEYS = {
    "Best 序号": "theme.cap.best_index",
    "Best/NEW 序号": "theme.cap.best_new_index",
    "曲名": "theme.cap.title",
    "曲名（多行）": "theme.cap.title_multiline",
    "曲师": "theme.cap.composer",
    "难度与定数": "theme.cap.diff_const",
    "分数": "theme.cap.score",
    "rating": "theme.cap.rating",
    "RATING": "theme.cap.rating_upper",
    "rating（含新旧对比）": "theme.cap.rating_diff",
    "rating（含新旧对比 / B30 变化）": "theme.cap.rating_diff_b30",
    "rating 新旧对比（B30 变化）": "theme.cap.rating_delta",
    "FC/AJ": "theme.cap.fc_aj",
    "Chain": "theme.cap.chain",
    "游玩次数": "theme.cap.play_count",
    "游玩次数（PC 数）": "theme.cap.play_count_pc",
    "排名": "theme.cap.rank",
    "谱面确认框架": "theme.cap.chart_frame",
    "谱面确认框架（与难度框合并）": "theme.cap.chart_frame_merged",
    "难度框": "theme.cap.diff_box",
    "版本 Logo": "theme.cap.version_logo",
    "曲绘": "theme.cap.jacket",
    "曲绘（开关）": "theme.cap.jacket_toggle",
    "底图（舞台图 Background.png）": "theme.cap.bg_stage",
    "底图（替换文件，本页不上传）": "theme.cap.bg_file_only",
    "背景视频（全屏底图会盖住它）": "theme.cap.bg_video_covered",
}


def stage_label(stage: str, lang=None, fallback: str = "") -> str:
    """將 `save_state` 階段碼翻譯成目前語言；未知碼回退 fallback 或原值。"""
    code = str(stage or "").strip()
    if not code:
        return str(fallback or "—")
    key = f"save_state.stage.{code}"
    if key in LOCALES[DEFAULT_LANG]:
        return t(key, lang)
    return str(fallback or code)


def save_details(plan: dict, lang=None) -> list[str]:
    """將 `save_state.detail_items` 翻譯成目前語言；缺結構化項目時退回原 `details`。"""
    items = (plan or {}).get("detail_items")
    if items:
        lines: list[str] = []
        for item in items:
            code = str((item or {}).get("code") or "").strip()
            params = dict((item or {}).get("params") or {})
            key = f"save_state.detail.{code}"
            if code and key in LOCALES[DEFAULT_LANG]:
                lines.append(t(key, lang, **params))
        if lines:
            return lines
    return [str(x) for x in ((plan or {}).get("details") or [])]


def run_stage_label(stage: str, lang=None, fallback: str = "") -> str:
    """將背景任務子階段（search／download）翻譯成目前語言。"""
    code = str(stage or "").strip()
    key = f"run.stage.{code}"
    if code and key in LOCALES[DEFAULT_LANG]:
        return t(key, lang)
    return str(fallback or "")


def library_brief(info: dict, lang=None, fallback: str = "") -> str:
    """依 `music_library_status()` 的結構化 rows／problems 組裝在地化摘要。"""
    data = info or {}
    problems = data.get("problems") or []
    if problems:
        return t("library.brief.problems", lang, count=len(problems))
    rows = data.get("rows") or []
    if not rows:
        return str(data.get("brief") or fallback)
    grouped: list[tuple[str, list[tuple[str | None, str]]]] = []
    for row in rows:
        raw_server, _, bracket = str(row[0]).partition("[")
        raw_source = bracket.rstrip("]") or None
        server = t(_LIB_SERVER_KEYS[raw_server], lang) if raw_server in _LIB_SERVER_KEYS else raw_server
        source = (t(_LIB_SOURCE_KEYS[raw_source], lang)
                  if raw_source in _LIB_SOURCE_KEYS else raw_source)
        count = str(row[2])
        if grouped and grouped[-1][0] == server:
            grouped[-1][1].append((source, count))
        else:
            grouped.append((server, [(source, count)]))
    parts = []
    for server, items in grouped:
        if len(items) == 1:
            parts.append(f"{server} {items[0][1]}")
        else:
            parts.append(f"{server}（" + " · ".join(f"{s} {c}" for s, c in items) + "）")
    joined = ""
    for i, part in enumerate(parts):
        joined += ("" if i == 0 else "· " if joined.endswith("）") else " · ") + part
    return t("library.brief.ready", lang, joined=joined)


def theme_capability_label(text: str, lang=None) -> str:
    """翻譯內建模板 JSON 的能力條目；自訂模板未知條目原樣保留。"""
    raw = str(text or "")
    key = _THEME_CAP_KEYS.get(raw)
    return t(key, lang) if key else raw


__all__ = ["DEFAULT_LANG", "SUPPORTED_LANGS", "LOCALES", "current_lang", "js_messages",
           "library_brief", "normalize_lang", "run_stage_label", "save_details",
           "set_current_lang", "stage_label", "t", "theme_capability_label"]
