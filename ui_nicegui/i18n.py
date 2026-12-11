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


__all__ = ["DEFAULT_LANG", "SUPPORTED_LANGS", "LOCALES", "current_lang", "js_messages",
           "normalize_lang", "set_current_lang", "t"]
